import { webAddress } from "./links.js"

const terminals = new Set(["terminal", "shell", "run_command", "exec_command", "shell_command"])
export const isTerminal = name => terminals.has(name)

// The caller owns outcome and tense. Nothing here inspects output or assumes a
// recorded tool succeeded. Only named operations and typed identifiers surface.
const github = new Map()
function activity(keys, running, done, identity = "") {
  for (const key of keys.split(" ")) github.set(key, { running, done, identity })
}

activity("pr_checks get_pull_request_status get_pull_request_checks get_pr_checks get_pr_status list_check_runs", "Checking CI", "Checked CI", "pr")
activity("pr_view pull_request_read get_pull_request fetch_pr get_pr get_pr_info get_pr_comments list_pr_comments", "Reading PR", "Read PR", "pr")
activity("get_pull_request_reviews list_pull_request_reviews", "Reading PR reviews", "Read PR reviews", "pr")
activity("pr_diff get_pull_request_diff get_pull_request_files get_pr_diff", "Reading PR changes", "Read PR changes", "pr")
activity("pr_list pr_status list_pull_requests search_prs search_pull_requests", "Checking PRs", "Checked PRs")
activity("pr_create create_pull_request create_pr", "Creating PR", "Created PR")
activity("pr_comment add_pull_request_comment", "Posting PR comment", "Posted PR comment", "pr")
activity("pr_review create_pull_request_review", "Reviewing PR", "Reviewed PR", "pr")
activity("pr_merge merge_pr merge_pull_request", "Requesting PR merge", "Requested PR merge", "pr")
activity("pr_edit update_pull_request update_pr", "Updating PR", "Updated PR", "pr")
activity("issue_view get_issue issue_read get_issue_comments list_issue_comments fetch_issue", "Reading issue", "Read issue", "issue")
activity("issue_list list_issues search_issues", "Checking issues", "Checked issues")
activity("issue_create create_issue", "Creating issue", "Created issue")
activity("issue_comment add_issue_comment create_issue_comment", "Posting comment", "Posted comment", "issue")
activity("issue_edit update_issue", "Updating issue", "Updated issue", "issue")
activity("release_list list_releases release_view get_release get_latest_release get_release_by_tag", "Checking releases", "Checked releases")
activity("release_create create_release", "Creating release", "Created release")
activity("release_upload upload_release_asset", "Uploading release assets", "Uploaded release assets")
activity("workflow_view workflow_list get_workflow list_workflows", "Checking workflows", "Checked workflows")
activity("workflow_run run_workflow dispatch_workflow", "Starting workflow", "Requested workflow run")
activity("run_view run_watch get_workflow_run get_workflow_run_logs fetch_workflow_run_jobs", "Checking CI", "Checked CI", "run")
activity("get_job_logs fetch_workflow_job_logs", "Reading CI logs", "Read CI logs", "job")
activity("run_list list_workflow_runs list_workflow_jobs fetch_commit_workflow_runs", "Checking CI", "Checked CI")
activity("run_rerun rerun_workflow_run rerun_failed_workflow_run_jobs", "Requesting CI rerun", "Requested CI rerun", "run")
activity("repo_view get_repository get_repo", "Checking repository", "Checked repository")
activity("get_file_contents fetch_file", "Reading GitHub file", "Read GitHub file")
activity("search_code search", "Searching GitHub", "Searched GitHub")
activity("get_commit list_commits", "Checking commits", "Checked commits")
activity("api", "Calling GitHub API", "Called GitHub API")

const git = new Map([
  ["status", ["Checking Git status", "Checked Git status"]],
  ["diff", ["Comparing changes", "Compared changes"]],
  ["log", ["Reading commit history", "Read commit history"]],
  ["show", ["Inspecting revision", "Inspected revision"]],
  ["fetch", ["Fetching changes", "Fetched changes"]],
  ["pull", ["Pulling changes", "Ran git pull"]],
  ["push", ["Pushing changes", "Ran git push"]],
  ["add", ["Staging changes", "Ran git add"]],
  ["commit", ["Committing changes", "Ran git commit"]],
])

function githubAction(key, id) {
  const entry = github.get(key)
  if (!entry) return null
  const { running, done, identity } = entry
  const numeric = (typeof id === "string" || Number.isSafeInteger(id)) && /^[1-9]\d{0,14}$/.test(id)
  const prefix = identity === "run" ? "Run " : identity === "job" ? "Job " : "#"
  const subject = identity && numeric ? prefix + id : ""
  return { glyph: "github", running, done, subject, group: "github" }
}

function connector(key, args) {
  if (key === "pull_request_read") {
    if (["get_status", "get_check_runs", "get_checks"].includes(args.method)) key = "pr_checks"
    if (["get_diff", "get_files"].includes(args.method)) key = "pr_diff"
  }
  if (key === "actions_get" || key === "actions_list") {
    if (typeof args.method !== "string" || !/^(?:get|list)_(?:workflow|job_logs)/.test(args.method)) return null
    key = args.method
  }
  if (key === "issue_write" && ["create", "update"].includes(args.method)) key = args.method + "_issue"
  const identity = github.get(key)?.identity
  const id = identity === "run" ? args.run_id ?? args.runId ?? args.workflow_run_id :
    identity === "job" ? args.job_id ?? args.jobId ?? args.workflow_job_id :
    identity === "issue" ? args.issue_number ?? args.issueNumber ?? args.number :
    args.pull_number ?? args.pullNumber ?? args.pr_number ?? args.prNumber ?? args.number
  return githubAction(key, id)
}

// Do not parse shell programs, arbitrary wrappers, or command text in arguments.
// Skip only the current workspace's redundant cd and a few unambiguous options.
function commandActivity(command, cwd) {
  if (typeof command !== "string" || command.length > 8192 || /[\r\n]/.test(command)) return null
  let line = command.trim()
  if (cwd && line.startsWith("cd ")) {
    const match = /^cd\s+(?:"([^"]+)"|'([^']+)'|(\S+))\s*&&\s*/.exec(line)
    if (!match || (match[1] || match[2] || match[3]) !== cwd) return null
    line = line.slice(match[0].length)
  }
  if (!/^(?:git|gh)\s/.test(line)) return null
  // Keep a quoted body, path or jq filter in its own argument slot. A pipe
  // inside a filter is data, whereas a shell pipeline has no single outcome.
  line = line.replace(/"[^"\\]*"|'[^']*'/g, "_")
  if (/[;&|\x60<>"']|\$\(/.test(line)) return null
  if (/\s(?:--help|-h|--dry-run|--web|-w)(?:[=\s]|$)/.test(line)) return null
  const words = line.split(/\s+/)
  if (words[0] === "git") {
    const op = words[words[1] === "-C" ? 3 : 1]
    if (["push", "add"].includes(op) && /\s-n(?:\s|$)/.test(line)) return null
    const verbs = git.get(op)
    return verbs ? { glyph: "git", running: verbs[0], done: verbs[1], subject: "", group: "git" } : null
  }
  let i = 1
  const next = () => {
    while (words[i] === "--repo" || words[i] === "-R" || words[i]?.startsWith("--repo="))
      i += words[i].includes("=") ? 1 : 2
    return words[i++]
  }
  const noun = next()
  if (noun === "api") return githubAction("api")
  if (!["pr", "issue", "release", "workflow", "run", "search", "repo"].includes(noun)) return null
  const key = noun + "_" + next()
  let id = next()
  while (["--watch", "--required", "--fail-fast", "--interval", "-i"].includes(id) || id?.startsWith("--interval=")) {
    if (id === "--interval" || id === "-i") i++
    id = next()
  }
  return githubAction(key, id)
}

export function serviceActivity(name, args, cwd) {
  if (typeof name !== "string" || name.length > 180) return null
  args = args || {}
  if (isTerminal(name)) return commandActivity(args.command || args.cmd, cwd)
  if (name === "browser_navigate" || name === "browser_open")
    return { glyph: "globe", running: "Opening page", done: "Opened page",
      subject: webAddress(args.url)?.hostname || "", group: "browse" }
  const normalized = name.toLowerCase().replace(/[_\-.]+/g, "_")
  const match = /^(?:(?:mcp|mcp_codex_apps|connectors)_)?github_(?:enterprise_)?(?:github_)?(.+)$/.exec(normalized)
  return match ? connector(match[1].replace(/^get_an?_/, "get_"), args) : null
}
