#!/usr/bin/env python3
import os
import json
import re
import time
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from flask_sqlalchemy import SQLAlchemy
import requests

# ------------------------------
# Config
# ------------------------------
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "app.db"
CUSTOM_FIELDS_PATH = BASE_DIR / "customfields" / "custom_fields.json"

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{DB_PATH}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

# ------------------------------
# Models
# ------------------------------
class Expression(db.Model):
	id: int = db.Column(db.Integer, primary_key=True)
	name: str = db.Column(db.String(200), unique=True, nullable=False)
	code: str = db.Column(db.Text, default="", nullable=False)
	description: str = db.Column(db.Text, default="", nullable=False)
	jql_mode: bool = db.Column(db.Boolean, default=False, nullable=False)
	jql_true_query: str = db.Column(db.Text, default="", nullable=False)
	jql_true_help: str = db.Column(db.Text, default="", nullable=False)
	jql_false_query: str = db.Column(db.Text, default="", nullable=False)
	jql_false_help: str = db.Column(db.Text, default="", nullable=False)

	def to_dict(self) -> dict:
		return {
			"id": self.id,
			"name": self.name,
			"code": self.code,
			"description": self.description,
			"jql_mode": bool(self.jql_mode),
			"jql_true_query": self.jql_true_query,
			"jql_true_help": self.jql_true_help,
			"jql_false_query": self.jql_false_query,
			"jql_false_help": self.jql_false_help,
		}

class Test(db.Model):
	id: int = db.Column(db.Integer, primary_key=True)
	expression_id: int = db.Column(
		db.Integer, db.ForeignKey("expression.id"), index=True, nullable=False
	)
	issue_key: str = db.Column(db.String(64), nullable=False)
	expected_result: bool = db.Column(db.Boolean, default=False, nullable=False)
	test_name: str = db.Column(db.String(200), default="", nullable=False)
	from_jql: bool = db.Column(db.Boolean, default=False, nullable=False)

	expression = db.relationship(
		Expression,
		backref=db.backref("tests", cascade="all, delete-orphan", order_by="Test.id"),
	)

	def to_dict(self) -> dict:
		return {
			"id": self.id,
			"expression_id": self.expression_id,
			"issue_key": self.issue_key,
			"expected_result": bool(self.expected_result),
			"test_name": self.test_name,
			"from_jql": bool(self.from_jql),
		}

# ------------------------------
# Helpers
# ------------------------------
_cf_cache: dict[str, str] | None = None

def load_custom_field_map() -> dict[str, str]:
	"""Return {customfield_XXXXX: Friendly Name}. Caches on first load."""
	global _cf_cache
	if _cf_cache is not None:
		return _cf_cache
	mapping: dict[str, str] = {}
	if CUSTOM_FIELDS_PATH.exists():
		try:
			data = json.loads(CUSTOM_FIELDS_PATH.read_text("utf-8"))
			# Accept either a list of entries or a dict keyed by id
			if isinstance(data, list):
				for item in data:
					cid = item.get("id")
					name = item.get("name")
					if cid and name:
						mapping[cid] = name
			elif isinstance(data, dict):
				for cid, item in data.items():
					name = item.get("name") if isinstance(item, dict) else str(item)
					mapping[cid] = name
		except Exception:
			mapping = {}
	_cf_cache = mapping
	return mapping

_html_escape_table = {
	"&": "&amp;",
	"<": "&lt;",
	">": "&gt;",
	'"': "&quot;",
	"'": "&#x27;",
}

def html_escape(s: str) -> str:
	return "".join(_html_escape_table.get(ch, ch) for ch in s)

_cf_token_re = re.compile(r"customfield_\d+")

def parsed_code_html(raw_code: str) -> str:
	"""Return HTML for the expression with customfield IDs replaced by pretty chips."""
	cf_map = load_custom_field_map()
	out: list[str] = []
	last = 0
	for m in _cf_token_re.finditer(raw_code):
		start, end = m.span()
		out.append(html_escape(raw_code[last:start]))
		cid = m.group(0)
		label = cf_map.get(cid, cid)
		chip = f"<span class=\"cf-chip\" title=\"{html_escape(cid)}\">{html_escape(label)}</span>"
		out.append(chip)
		last = end
	out.append(html_escape(raw_code[last:]))
	return "".join(out)

# --- Jira API ---

def auth_header() -> str:
	"""Resolve Authorization header value."""
	token = os.getenv("AUTH_TOKEN", "").strip()
	if token:
		return token
	# Fallback: build Basic header from email + api token
	email = os.getenv("JIRA_EMAIL", "").strip()
	api_token = os.getenv("JIRA_API_TOKEN", "").strip()
	if email and api_token:
		import base64
		b64 = base64.b64encode(f"{email}:{api_token}".encode()).decode()
		return f"Basic {b64}"
	raise RuntimeError("Missing AUTH_TOKEN or JIRA_EMAIL + JIRA_API_TOKEN env vars")

def evaluate_request(issue_key: str, expression: str, timeout: float = 20.0) -> dict:
	"""POST to Jira Expression evaluate API. Returns response JSON dict."""
	instance = os.getenv("INSTANCE_NAME", "").strip()
	if not instance:
		raise RuntimeError("Missing INSTANCE_NAME env var (e.g., company.atlassian.net)")
	url = f"https://{instance}.atlassian.net/rest/api/3/expression/evaluate"
	resp = requests.post(
		url=url,
		headers={
			"Accept": "application/json",
			"Content-Type": "application/json",
			"Authorization": auth_header(),
		},
		json={
			"context": {"issue": {"key": issue_key}},
			"expression": expression,
		},
		timeout=timeout,
	)
	if not resp.ok:
		# Surface the error payload for the fallback panel
		try:
			return {"error": True, "status": resp.status_code, "body": resp.json()}
		except Exception:
			return {"error": True, "status": resp.status_code, "body": resp.text}
	try:
		return resp.json()
	except Exception:
		return {"error": True, "status": resp.status_code, "body": resp.text}

def fetch_issues_from_jql(jql: str, max_results: int = 20, timeout: float = 20.0) -> list[str]:
	"""Fetch issue keys from Jira using JQL. Returns list of issue keys."""
	instance = os.getenv("INSTANCE_NAME", "").strip()
	if not instance:
		raise RuntimeError("Missing INSTANCE_NAME env var (e.g., company.atlassian.net)")
	url = f"https://{instance}.atlassian.net/rest/api/3/search"
	resp = requests.get(
		url=url,
		headers={
			"Accept": "application/json",
			"Authorization": auth_header(),
		},
		params={
			"jql": jql,
			"maxResults": max_results,
			"fields": "key",
		},
		timeout=timeout,
	)
	if not resp.ok:
		try:
			error_body = resp.json()
			raise RuntimeError(f"JQL query failed: {error_body}")
		except Exception as e:
			if isinstance(e, RuntimeError):
				raise
			raise RuntimeError(f"JQL query failed with status {resp.status_code}: {resp.text}")
	try:
		data = resp.json()
		issues = data.get("issues", [])
		return [issue["key"] for issue in issues]
	except Exception as e:
		raise RuntimeError(f"Failed to parse JQL response: {e}")

# ------------------------------
# Routes: UI
# ------------------------------
@app.route("/")
def index() -> str:
	return render_template("index.html")

# ------------------------------
# Routes: Expressions CRUD
# ------------------------------
@app.get("/api/expressions")
def list_expressions() -> tuple[dict, int]:
	items = [e.to_dict() for e in Expression.query.order_by(Expression.name).all()]
	return jsonify({"items": items}), 200

@app.post("/api/expressions")
def create_expression() -> tuple[dict, int]:
	payload = request.get_json(force=True) or {}
	name = (payload.get("name") or "Untitled").strip()
	code = payload.get("code") or ""
	desc = payload.get("description") or ""
	e = Expression(name=name, code=code, description=desc)
	db.session.add(e)
	db.session.commit()
	return jsonify(e.to_dict()), 201

@app.get("/api/expressions/<int:expr_id>")
def get_expression(expr_id: int) -> tuple[dict, int]:
	e = Expression.query.get_or_404(expr_id)
	return jsonify({
		"expression": e.to_dict(),
		"tests": [t.to_dict() for t in e.tests],
	}), 200

@app.put("/api/expressions/<int:expr_id>")
def update_expression(expr_id: int) -> tuple[dict, int]:
	e = Expression.query.get_or_404(expr_id)
	payload = request.get_json(force=True) or {}
	if "name" in payload:
		e.name = payload.get("name") or e.name
	if "code" in payload:
		e.code = payload.get("code") or ""
	if "description" in payload:
		e.description = payload.get("description") or ""
	if "jql_mode" in payload:
		e.jql_mode = bool(payload.get("jql_mode"))
	if "jql_true_query" in payload:
		e.jql_true_query = payload.get("jql_true_query") or ""
	if "jql_true_help" in payload:
		e.jql_true_help = payload.get("jql_true_help") or ""
	if "jql_false_query" in payload:
		e.jql_false_query = payload.get("jql_false_query") or ""
	if "jql_false_help" in payload:
		e.jql_false_help = payload.get("jql_false_help") or ""
	db.session.commit()
	return jsonify(e.to_dict()), 200

@app.delete("/api/expressions/<int:expr_id>")
def delete_expression(expr_id: int) -> tuple[dict, int]:
	e = Expression.query.get_or_404(expr_id)
	db.session.delete(e)
	db.session.commit()
	return jsonify({"ok": True}), 200

# ------------------------------
# Routes: Tests CRUD
# ------------------------------
@app.post("/api/expressions/<int:expr_id>/tests")
def create_test(expr_id: int) -> tuple[dict, int]:
	Expression.query.get_or_404(expr_id)
	payload = request.get_json(force=True) or {}
	issue_key = (payload.get("issue_key") or "").strip()
	if not issue_key:
		return jsonify({"error": "issue_key required"}), 400
	expected = bool(payload.get("expected_result", False))
	name = (payload.get("test_name") or "").strip()
	t = Test(expression_id=expr_id, issue_key=issue_key, expected_result=expected, test_name=name)
	db.session.add(t)
	db.session.commit()
	return jsonify(t.to_dict()), 201

@app.put("/api/tests/<int:test_id>")
def update_test(test_id: int) -> tuple[dict, int]:
	t = Test.query.get_or_404(test_id)
	payload = request.get_json(force=True) or {}
	if "issue_key" in payload:
		t.issue_key = (payload.get("issue_key") or t.issue_key).strip()
	if "expected_result" in payload:
		t.expected_result = bool(payload.get("expected_result"))
	if "test_name" in payload:
		t.test_name = (payload.get("test_name") or t.test_name).strip()
	db.session.commit()
	return jsonify(t.to_dict()), 200

@app.delete("/api/tests/<int:test_id>")
def delete_test(test_id: int) -> tuple[dict, int]:
	t = Test.query.get_or_404(test_id)
	db.session.delete(t)
	db.session.commit()
	return jsonify({"ok": True}), 200

@app.post("/api/expressions/<int:expr_id>/source-jql")
def source_via_jql(expr_id: int) -> tuple[dict, int]:
	"""
	Source tests via JQL queries.
	Expects: {
		"jql_true_query": "...",
		"jql_true_help": "...",
		"jql_false_query": "...",
		"jql_false_help": "..."
	}
	"""
	e = Expression.query.get_or_404(expr_id)
	payload = request.get_json(force=True) or {}

	jql_true = payload.get("jql_true_query", "").strip()
	jql_true_help = payload.get("jql_true_help", "").strip()
	jql_false = payload.get("jql_false_query", "").strip()
	jql_false_help = payload.get("jql_false_help", "").strip()

	if not jql_true or not jql_false:
		return jsonify({"error": "Both JQL queries are required"}), 400

	# Fetch issues from both queries
	try:
		true_issues = fetch_issues_from_jql(jql_true, max_results=20)
		false_issues = fetch_issues_from_jql(jql_false, max_results=20)
	except RuntimeError as ex:
		return jsonify({"error": str(ex)}), 400

	# Delete existing JQL-sourced tests for this expression
	Test.query.filter_by(expression_id=expr_id, from_jql=True).delete()

	# Create new tests from true query
	for issue_key in true_issues:
		t = Test(
			expression_id=expr_id,
			issue_key=issue_key,
			expected_result=True,
			test_name=jql_true_help,
			from_jql=True,
		)
		db.session.add(t)

	# Create new tests from false query
	for issue_key in false_issues:
		t = Test(
			expression_id=expr_id,
			issue_key=issue_key,
			expected_result=False,
			test_name=jql_false_help,
			from_jql=True,
		)
		db.session.add(t)

	# Update expression with JQL mode and queries
	e.jql_mode = True
	e.jql_true_query = jql_true
	e.jql_true_help = jql_true_help
	e.jql_false_query = jql_false
	e.jql_false_help = jql_false_help

	db.session.commit()

	# Return updated expression and tests
	return jsonify({
		"expression": e.to_dict(),
		"tests": [t.to_dict() for t in e.tests],
	}), 200

# ------------------------------
# Routes: Parsing & Evaluate
# ------------------------------
@app.post("/api/parse")
def api_parse() -> tuple[dict, int]:
	payload = request.get_json(force=True) or {}
	code = payload.get("code") or ""
	return jsonify({"html": parsed_code_html(code)}), 200

@app.post("/api/expressions/<int:expr_id>/evaluate")
def api_evaluate(expr_id: int) -> tuple[dict, int]:
	"""
	Evaluate expression against all tests.
	- If FIRST evaluation doesn't yield a boolean, return a fallback dump and skip the rest.
	"""
	e = Expression.query.get_or_404(expr_id)
	payload = request.get_json(silent=True) or {}
	# Allow ad-hoc unsaved code from the editor
	code = payload.get("code") if isinstance(payload, dict) else None
	code_str: str = code if isinstance(code, str) else e.code

	tests = Test.query.filter_by(expression_id=expr_id).all()
	results: list[dict] = []
	fallback: dict | None = None

	def _pull_bool(resp: dict) -> tuple[bool | None, dict | None]:
		"""Try to extract a bool from Jira response; return (value, raw_on_failure)."""
		if not isinstance(resp, dict):
			return None, {"note": "non-dict response", "raw": resp}
		if "value" in resp and isinstance(resp["value"], bool):
			return bool(resp["value"]), None
		return None, resp

	for idx, t in enumerate(tests):
		resp = evaluate_request(t.issue_key, code_str)
		val, raw = _pull_bool(resp)
		if idx == 0 and (val is None):
			fallback = raw or {"note": "no boolean value returned"}
			break
		if val is None:
			# treat as failure w/ unknown
			results.append({
				"test_id": t.id,
				"issue_key": t.issue_key,
				"expected_result": bool(t.expected_result),
				"value": None,
				"matches": False,
				"raw": raw,
			})
		else:
			results.append({
				"test_id": t.id,
				"issue_key": t.issue_key,
				"expected_result": bool(t.expected_result),
				"value": bool(val),
				"matches": bool(val) == bool(t.expected_result),
			})
		# Be nice to rate limits if users hammer keys quickly
		time.sleep(0.05)

	return jsonify({
		"results": results,
		"fallback": fallback,
	}), 200

# ------------------------------
# Init
# ------------------------------
with app.app_context():
	db.create_all()

if __name__ == "__main__":
	app.run(host="0.0.0.0", port=10101, debug=True)