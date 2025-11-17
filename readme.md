
# Jira Expression Helper

- Safe: data only goes between app and cloud server (no third party or AI involved).
- Fast: Just define your API token and cloud instance and you're ready!


![](img/custom-field-resolution.png)

![](img/verify-your-assumptions-with-multiple-issues.png)

![](img/attribs-on-issue.png)

![](img/dump-object.png)


## Setup

1. Get your API token, logged in as the user you will need access as. So don't use your @company.com email if you only have access as your client's email domain.
https://id.atlassian.com/manage-profile/security/api-tokens

2. Define the vars in the "start-server.sh"

3. Get your instance's custom fields. Copy and paste JSON from here:
https://[your-instance].atlassian.net/rest/api/2/field/search

4. Get python packages: `python3 -m pip install --user -r requirements.txt` 

5. `./start-server.sh`

6. [Go to your Jira Expression App](http://localhost:10101/)

## Essential Reference

[Jira Expressions overview](https://developer.atlassian.com/cloud/jira/software/jira-expressions/)

[Jira Expression Types](https://developer.atlassian.com/cloud/jira/platform/jira-expressions-type-reference/)

## TODO:

 ▢ Frequently used snippets search functionality

 ▢ Add Jira instance name to UI
