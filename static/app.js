const qs = (sel, el=document) => el.querySelector(sel);
const qsa = (sel, el=document) => Array.from(el.querySelectorAll(sel));

// Debounce helper
function debounce(fn, wait=450) {
	let t;
	return (...args) => {
		clearTimeout(t);
		t = setTimeout(() => fn(...args), wait);
	};
}

const state = {
	currentId: null,
	pendingEval: null,
	jqlMode: false,
};

async function api(path, opts={}) {
	const res = await fetch(path, {
		method: opts.method || 'GET',
		headers: { 'Content-Type': 'application/json' },
		body: opts.body ? JSON.stringify(opts.body) : undefined,
	});
	if (!res.ok) throw new Error(`HTTP ${res.status}`);
	return res.json();
}

async function refreshList() {
	const data = await api('/api/expressions');
	const list = qs('#exprList');
	list.innerHTML = '';
	data.items.forEach(e => {
		const li = document.createElement('li');
		li.textContent = e.name;
		li.dataset.id = e.id;
		li.addEventListener('click', () => selectExpr(e.id, li));
		list.appendChild(li);
	});
}

async function selectExpr(id, liEl=null) {
	state.currentId = id;
	qsa('#exprList li').forEach(li => li.classList.toggle('active', li.dataset.id == id));
	const data = await api(`/api/expressions/${id}`);
	qs('#emptyPanel').classList.add('hidden');
	qs('#editorPanel').classList.remove('hidden');
	qs('#fallback').classList.add('hidden');

	// Fill fields
	qs('#exprName').value = data.expression.name;
	qs('#exprDesc').value = data.expression.description || '';
	qs('#exprCode').value = data.expression.code || '';

	// Track JQL mode and update button visibility
	state.jqlMode = data.expression.jql_mode || false;
	updateTestButtonsVisibility();

	await updateParsed();
	renderTests(data.tests);
	debouncedEvaluate();
}

function updateTestButtonsVisibility() {
	const testButtons = qs('#testButtons');
	if (state.jqlMode) {
		testButtons.classList.add('hidden');
	} else {
		testButtons.classList.remove('hidden');
	}
}

function renderTests(tests) {
	const tbody = qs('#testsTable tbody');
	tbody.innerHTML = '';
	tests.forEach(t => tbody.appendChild(rowForTest(t)));
}

function rowForTest(t) {
	const tr = document.createElement('tr');
	tr.dataset.id = t.id;
	const isFromJql = t.from_jql || false;
	const disabledAttr = isFromJql ? 'disabled' : '';
	tr.innerHTML = `
		<td><button class="btn delbtn" title="Remove">－</button></td>
		<td><input type="text" class="text-issue-key" value="${t.issue_key}" /></td>
		<td style="text-align:center"><input type="checkbox" ${t.expected_result ? 'checked' : ''} ${disabledAttr} /></td>
		<td><input type="text" class="text-test-name" value="${t.test_name || ''}" /></td>
		<td class="result small">—</td>
	`;
	const [delBtn, issueInput, expectedCb, nameInput] = [
		qs('button', tr), qs('td:nth-child(2) input', tr), qs('td:nth-child(3) input', tr), qs('td:nth-child(4) input', tr)
	];
	// Delete
	delBtn.addEventListener('click', async () => {
		await api(`/api/tests/${t.id}`, { method: 'DELETE' });
		tr.remove();
	});
	// Edits
	issueInput.addEventListener('change', async () => {
		await api(`/api/tests/${t.id}`, { method: 'PUT', body: { issue_key: issueInput.value } });
		debouncedEvaluate();
	});
	if (!isFromJql) {
		expectedCb.addEventListener('change', async () => {
			await api(`/api/tests/${t.id}`, { method: 'PUT', body: { expected_result: expectedCb.checked } });
			debouncedEvaluate();
		});
	}
	nameInput.addEventListener('change', async () => {
		await api(`/api/tests/${t.id}`, { method: 'PUT', body: { test_name: nameInput.value } });
	});
	return tr;
}

async function addTest() {
	if (!state.currentId) return;
	const key = prompt('Issue key (e.g., PROJ-123):');
	if (!key) return;
	const t = await api(`/api/expressions/${state.currentId}/tests`, { method: 'POST', body: { issue_key: key, expected_result: false, test_name: '' } });
	qs('#testsTable tbody').appendChild(rowForTest(t));
}

function openJqlModal() {
	const modal = qs('#jqlModal');
	modal.classList.remove('hidden');
	// Clear previous values
	qs('#jqlTrueQuery').value = '';
	qs('#jqlTrueHelp').value = '';
	qs('#jqlFalseQuery').value = '';
	qs('#jqlFalseHelp').value = '';
}

function closeJqlModal() {
	const modal = qs('#jqlModal');
	modal.classList.add('hidden');
}

async function submitJqlSource() {
	if (!state.currentId) return;

	const jqlTrueQuery = qs('#jqlTrueQuery').value.trim();
	const jqlTrueHelp = qs('#jqlTrueHelp').value.trim();
	const jqlFalseQuery = qs('#jqlFalseQuery').value.trim();
	const jqlFalseHelp = qs('#jqlFalseHelp').value.trim();

	if (!jqlTrueQuery || !jqlFalseQuery) {
		alert('Both JQL queries are required');
		return;
	}

	try {
		const data = await api(`/api/expressions/${state.currentId}/source-jql`, {
			method: 'POST',
			body: {
				jql_true_query: jqlTrueQuery,
				jql_true_help: jqlTrueHelp,
				jql_false_query: jqlFalseQuery,
				jql_false_help: jqlFalseHelp,
			},
		});

		// Update state and UI
		state.jqlMode = true;
		updateTestButtonsVisibility();
		renderTests(data.tests);
		closeJqlModal();
		debouncedEvaluate();
	} catch (err) {
		alert(`Error fetching issues: ${err.message}`);
	}
}

async function updateParsed() {
	const code = qs('#exprCode').value;
	const data = await api('/api/parse', { method: 'POST', body: { code } });
	qs('#parsedCode').innerHTML = data.html;
}

const debouncedParsed = debounce(updateParsed, 250);
const debouncedEvaluate = debounce(runEvaluate, 500);

async function runEvaluate() {
	if (!state.currentId) return;
	const code = qs('#exprCode').value;
	const { results, fallback } = await api(`/api/expressions/${state.currentId}/evaluate`, { method: 'POST', body: { code } });
	const tbody = qs('#testsTable tbody');
	qsa('tr', tbody).forEach(tr => {
		tr.classList.remove('mismatch', 'pass');
		qs('.result', tr).textContent = '—';
	});
	if (fallback) {
		const fb = qs('#fallback');
		fb.classList.remove('hidden');
		fb.textContent = JSON.stringify(fallback, null, 2);
		return;
	}
	qs('#fallback').classList.add('hidden');
	for (const r of results) {
		const tr = qs(`tr[data-id="${r.test_id}"]`);
		if (!tr) continue;
		const cell = qs('.result', tr);
		if (r.matches === true) {
			cell.innerHTML = `<span class="badge-ok">✅ true</span>`;
		} else if (r.matches === false) {
			cell.innerHTML = `<span class="badge-bad">❌ false</span>`;
		} else {
			cell.textContent = '—';
		}
		if (r.matches) tr.classList.add('pass'); else tr.classList.add('mismatch');
	}
}

async function persistNameDesc() {
	if (!state.currentId) return;
	await api(`/api/expressions/${state.currentId}`, { method: 'PUT', body: {
		name: qs('#exprName').value,
		description: qs('#exprDesc').value,
		code: qs('#exprCode').value,
	}});
}

const debouncedPersist = debounce(persistNameDesc, 800);

// Init
window.addEventListener('DOMContentLoaded', async () => {
	await refreshList();
	qs('#newExprBtn').addEventListener('click', async () => {
		const name = prompt('Name your expression:') || 'Untitled';
		const e = await api('/api/expressions', { method: 'POST', body: { name, code: '', description: '' } });
		await refreshList();
		// Find the LI and select it
		const li = qsa('#exprList li').find(li => Number(li.dataset.id) === e.id);
		if (li) li.click();
	});
	qs('#addTestBtn').addEventListener('click', addTest);
	qs('#sourceJqlBtn').addEventListener('click', openJqlModal);
	qs('#jqlCancelBtn').addEventListener('click', closeJqlModal);
	qs('#jqlSubmitBtn').addEventListener('click', submitJqlSource);
	qs('#exprCode').addEventListener('input', () => { debouncedParsed(); debouncedEvaluate(); debouncedPersist(); });
	qs('#exprName').addEventListener('input', debouncedPersist);
	qs('#exprDesc').addEventListener('input', debouncedPersist);
	// Close modal on background click
	qs('#jqlModal').addEventListener('click', (e) => {
		if (e.target.id === 'jqlModal') closeJqlModal();
	});
});