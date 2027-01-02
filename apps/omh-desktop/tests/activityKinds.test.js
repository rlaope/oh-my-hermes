import assert from "node:assert/strict"
import test from "node:test"
import { serviceActivity, serviceNames } from "../ui/activityKinds.js"

const shell = (command, cwd = "/repo") => serviceActivity("terminal", { command }, cwd)
const ci = { glyph: "github", running: "Checking CI", done: "Checked CI", subject: "#42", group: "github" }

test("GitHub tool prefixes and CLI produce the same safe PR and checks labels", () => {
  for (const name of ["mcp_github_get_pull_request", "mcp__github__pull_request_read",
    "connectors__github__GITHUB_GET_A_PULL_REQUEST", "mcp__codex_apps__github_fetch_pr",
    "github_get_pr", "github_get_pr_info", "mcp__github_enterprise__get_pull_request"]) {
    const args = Object.freeze({ pullNumber: 42, method: "get", body: "private", url: "https://example.org/?token=private" })
    assert.deepEqual(serviceActivity(name, args), {
      glyph: "github", running: "Reading PR", done: "Read PR", subject: "#42", group: "github",
    }, name)
  }
  assert.deepEqual(serviceActivity("mcp__github__pull_request_read", { method: "get_status", pull_number: "42" }), ci)
  assert.deepEqual(serviceActivity("github_get_pr_checks", { pr_number: 42 }), ci)
  for (const name of ["shell", "run_command", "exec_command", "shell_command"])
    assert.deepEqual(serviceActivity(name, { cmd: "gh pr checks 42 --watch" }), ci)
})

test("connector workflow runs and jobs never appear as PR numbers or expose raw identifiers", () => {
  const args = { pr_number: 42, workflow_run_id: 2345, workflow_job_id: 6789, commit_sha: "private" }
  for (const [key, done, subject] of [
    ["fetch_commit_workflow_runs", "Checked CI", ""],
    ["fetch_workflow_run_jobs", "Checked CI", "Run 2345"],
    ["fetch_workflow_job_logs", "Read CI logs", "Job 6789"],
    ["rerun_failed_workflow_run_jobs", "Requested CI rerun", "Run 2345"],
    ["list_pull_request_reviews", "Read PR reviews", "#42"],
  ]) {
    const row = serviceActivity("mcp__codex_apps__github_" + key, args)
    assert.equal(row.done, done)
    assert.equal(row.subject, subject)
  }
})

test("workspace cd and repository flags are recognized without treating flag values as PR numbers", () => {
  for (const command of ["cd /repo && gh pr checks 42", "gh --repo team/repo pr checks 42",
    "gh -R org/repo pr checks 42", "gh pr checks -R org/repo --watch 42", "gh --repo=team/repo pr checks 42",
    "gh pr checks --interval 5 --watch 42", "gh pr checks --watch --interval=7 42",
    "gh pr checks 42 --json state --jq '.[] | .state'"]) {
    assert.deepEqual(shell(command), ci, command)
  }
  assert.deepEqual(shell("cd '/repo with spaces' && gh pr checks 42", "/repo with spaces"), ci)
  for (const command of ["gh pr checks --interval 5", "gh pr checks -R org/repo --watch",
    "gh pr checks feature/42", "gh pr checks --json status --jq '42'", "gh pr checks 42abc"])
    assert.deepEqual(shell(command), { ...ci, subject: "" }, command)
})

test("issues, releases, workflows and API activity never project titles, branches, flags or command output", () => {
  assert.equal(serviceActivity("mcp_github_issue_read", { issue_number: 123, body: "private" }).subject, "#123")
  assert.equal(serviceActivity("github_issue_write", { method: "create", title: "private" }).done, "Created issue")
  assert.equal(serviceActivity("mcp_github_actions_list", { method: "list_workflows" }).done, "Checked workflows")
  assert.equal(serviceActivity("mcp_github_actions_get", { method: "get_workflow_run", run_id: "5897643" }).subject, "Run 5897643")
  assert.equal(serviceActivity("mcp_github_get_latest_release", {}).done, "Checked releases")
  assert.equal(shell("gh pr merge 42 --auto").done, "Requested PR merge")
  for (const [command, done, subject] of [
    ["gh issue view 17 --repo org/repo", "Read issue", "#17"],
    ["gh pr create --title 'private' --body 'more private'", "Created PR", ""],
    ["gh workflow list", "Checked workflows", ""],
    ["gh release view private", "Checked releases", ""],
    ["gh run watch 957234 --interval 10", "Checked CI", "Run 957234"],
    ["gh api repos/team/repo/issues?private=true -H 'Authorization: private'", "Called GitHub API", ""],
    ["gh api 'repos/team/repo/issues?state=open&token=private'", "Called GitHub API", ""],
  ]) {
    const summary = shell(command)
    assert.equal(summary.done, done)
    assert.equal(summary.subject, subject)
    assert.doesNotMatch(JSON.stringify(summary), /private|Authorization|team\/repo/)
  }
  for (const number of ["42\nsecret", "token=private", "-2", 0, 0.5, ["42"], null, {}, "1234567890123456"]) {
    assert.equal(serviceActivity("github_get_issue", { number }).subject, "")
  }
})

test("unknown tools, shell fragments, help and dry runs cannot masquerade as a service operation", () => {
  for (const command of ["echo gh pr checks 42", "printf 'git push'", "bash -c 'gh issue list'", "command -v gh",
    "cd /elsewhere && gh pr checks 42", "true && gh pr list", "gh pr view 5; echo done", "gh pr view 5\nfalse",
    "gh unknown op", "gh get pull_request 42", "gh pr merge --help", "git push --dry-run", "git push -n",
    "gh pr create --web", "gh issue create -w", "gh pr create --web=true",
    "gh pr checks 42 | tail", "gh pr create --title 'unterminated", "git foo", null])
    assert.equal(shell(command), null, command)
  for (const name of ["mcp__unknown__get_issue", "not_github_get_issue", "mcp__github__unknown",
    "mcp__other__github_get_issue", "web_search", "browser_exec", "tool_call", null])
    assert.equal(serviceActivity(name, { command: "gh pr checks 42" }), null)
  assert.equal(serviceActivity("github_actions_get", { method: "create_issue" }), null)
})

test("Git arguments stay private and browser navigation reports only a valid host", () => {
  assert.deepEqual(shell('git -C "/private folder" status --short'), {
    glyph: "branch", running: "Checking Git status", done: "Checked Git status", subject: "", group: "git",
  })
  assert.equal(shell("git diff -- private.txt").subject, "")
  assert.equal(shell("git commit -m 'private'").done, "Ran git commit")
  assert.equal(shell("git push").done, "Ran git push")
  assert.deepEqual(serviceActivity("browser_navigate", { url: "https://example.org/secret?token=private#id" }), {
    glyph: "globe", running: "Opening page", done: "Opened page", subject: "example.org", group: "browse",
  })
  for (const url of ["https://user:secret@example.org/", "data:text/plain,private", "javascript:alert(0)", null])
    assert.equal(serviceActivity("browser_open", { url }).subject, "")
})

test("explicit MCP and connector operations keep their own identity and never project private fields", () => {
  const examples = {
    slack: "mcp__codex_apps__slack_slack_search_public_and_private", discord: "mcp__discord__get_messages",
    telegram: "mcp_telegram_list_chats", gmail: "connectors__gmail__GMAIL_FETCH_EMAILS",
    gdrive: "connectors__googledrive__GOOGLEDRIVE_LIST_FILES", gcalendar: "mcp__google_calendar__list_events",
    gdocs: "mcp__codex_apps__google_drive_get_document", gsheets: "mcp__google_workspace__get_sheet_values",
    gslides: "connectors__googleslides__GET_PRESENTATION", notion: "mcp__notion__notion-fetch",
    linear: "mcp_linear_get_issue", gitlab: "mcp__gitlab__get_issue", figma: "mcp__figma__get_design_context",
    youtube: "mcp__youtube__get_transcript", jira: "mcp__atlassian__getJiraIssue",
    confluence: "mcp__atlassian__confluence_get_page", sentry: "mcp__sentry__get_issue_details",
    asana: "connectors__asana__ASANA_GET_TASK", todoist: "mcp__todoist__find-tasks",
  }
  assert.deepEqual(Object.keys(serviceNames).sort(), Object.keys(examples).sort())
  for (const [group, name] of Object.entries(examples)) {
    const row = serviceActivity(name, { title: "private", query: "private", url: "https://private", number: 42 })
    assert.equal(row?.group, group, name)
    assert.equal(row.glyph, group)
    assert.ok(row.done.includes(serviceNames[group]))
    assert.equal(row.subject, "")
    assert.doesNotMatch(JSON.stringify(row), /private|42/)
  }
})

test("Hermes native Discord actions and historic send targets expose no addresses or delivery claims", () => {
  assert.equal(serviceActivity("discord", { action: "fetch_messages" }).done, "Read Discord")
  assert.equal(serviceActivity("discord_admin", { action: "list_guilds" }).group, "discord")
  for (const target of ["slack", "slack:C123:1731.2", "discord:999:777", "telegram:-10023:32"]) {
    const group = target.split(":")[0]
    const row = serviceActivity("send_message", { action: "send", target, message: "private" })
    assert.equal(row.group, group)
    assert.equal(row.subject, "")
    assert.equal(row.done, "Requested send via " + serviceNames[group])
  }
  for (const name of ["connectors__slack__SLACK_POST_MESSAGE", "mcp__slack__chat_postMessage",
    "mcp__codex_apps__gmail_send_email", "mcp__linear__create_issue", "connectors__notion__UPDATE_PAGE",
    "mcp__codex_apps__google_drive_batch_update_spreadsheet", "mcp__google_calendar__create_event"]) {
    const row = serviceActivity(name, { subject: "private", message: "private" })
    assert.match(row.done, /^Requested /, name)
    assert.doesNotMatch(JSON.stringify(row), /private|delivered|sent/i)
  }
})

test("addresses, payloads and partial names cannot assign a service to unrelated or unknown operations", () => {
  for (const target of ["origin", "slack://bad", "slack:", "telegram:1:2:3", "discord-app", null, {}])
    assert.equal(serviceActivity("send_message", { target }), null)
  assert.equal(serviceActivity("send_message", { action: "list", target: "slack" }), null)
  assert.equal(serviceActivity("discord", { action: "delete_message" }), null)
  assert.equal(serviceActivity("discord_admin", { action: "send_message" }), null)
  for (const name of ["connectors__execute", "mcp__calendar__list_events", "mcp__other__slack_search",
    "mcp__slack__not_a_real_operation", "drive_preview", "react_to_message", "mcp__atlassian__search", "slackbot_send_message"])
    assert.equal(serviceActivity(name, { target: "slack", action: "send", description: "Gmail", query: "Jira" }), null, name)
})
