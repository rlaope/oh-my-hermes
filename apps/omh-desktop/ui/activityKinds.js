import { webAddress } from "./links.js"

const terminals = new Set(["terminal", "shell", "run_command", "exec_command", "shell_command"])
export const isTerminal = name => terminals.has(name)

export const serviceNames = {
  slack: "Slack", discord: "Discord", telegram: "Telegram", gmail: "Gmail",
  gdrive: "Google Drive", gcalendar: "Google Calendar", gdocs: "Google Docs",
  gsheets: "Google Sheets", gslides: "Google Slides", notion: "Notion",
  linear: "Linear", gitlab: "GitLab", figma: "Figma", youtube: "YouTube",
  jira: "Jira", confluence: "Confluence", sentry: "Sentry", asana: "Asana", todoist: "Todoist",
}

// Only exact server + operation pairs qualify. In particular, a search for
// "Slack" on another server or a generic calendar tool has no Slack/Google identity.
const services = new Map()
function operations(group, names, ...aliases) {
  for (const server of [group, ...aliases])
    for (const [kind, keys] of Object.entries(names))
      for (const key of keys.split(" ")) services.set(server + "_" + key, [group, kind])
}

operations("slack", {
  search: "search search_messages search_all search_channels search_users search_public search_public_and_private",
  read: "list_channels list_messages read_channel read_thread read_file get_channel_history get_thread_replies conversations_history conversations_replies",
  send: "post post_message send_message chat_post_message conversations_add_message sends_a_message sends_a_message_to_a_slack_channel",
  change: "edit_message delete_message delete_a_file deletes_a_message updates_a_slack_message schedule_message add_reaction",
})
const discord = { search: "search_members", read: "fetch_messages", change: "create_thread" }
const discordAdmin = {
  read: "list_guilds server_info list_channels channel_info list_roles member_info list_pins",
  change: "pin_message unpin_message delete_message add_role remove_role",
}
operations("discord", discord)
operations("discord", discordAdmin)
operations("discord", { search: "search_messages", read: "read_messages get_messages list_messages", send: "send_message post_message" })
operations("telegram", {
  search: "search_messages", read: "list_chats get_chat get_messages get_history get_chat_history list_messages",
  send: "send_message reply_to_message", change: "edit_message delete_message",
})
operations("gmail", {
  search: "search search_emails search_email_ids search_messages search_gmail_messages",
  read: "get_message get_thread get_profile fetch_emails fetch_message_by_thread_id list_messages list_threads read_email read_email_thread batch_read_email batch_read_email_threads list_drafts list_labels",
  send: "send_email send_message send_draft reply_to_thread forward_emails",
  change: "create_email_draft create_draft update_draft archive_emails delete_emails",
})
operations("gdrive", {
  search: "search search_files find_file find_files search_drive_files",
  read: "fetch list_files list_folder list_folder_page list_drives get_file get_file_metadata get_file_content read_file download_file export_file",
  change: "create_file create_file_from_text create_folder upload_file update_file move_file copy_file delete_file share_file",
})
operations("gcalendar", {
  search: "search search_events find_event", read: "fetch list_events list_calendars get_event read_event batch_read_event get_availability get_freebusy",
  change: "create_event update_event respond_event delete_event",
})
// The Drive connector also exposes Docs, Sheets and Slides operations.
operations("gdocs", {
  read: "get_document get_document_text get_document_tables get_document_comments get_doc_content",
  change: "create_document batch_update_document update_document import_document insert_text",
}, "gdrive", "google_workspace")
operations("gsheets", {
  search: "search_spreadsheet_rows", read: "get_spreadsheet get_spreadsheet_metadata get_spreadsheet_cells get_spreadsheet_range get_spreadsheet_ranges get_sheet_values get_values batch_get",
  change: "create_spreadsheet batch_update_spreadsheet update_values append_values import_spreadsheet",
}, "gdrive", "google_workspace")
operations("gslides", {
  read: "get_presentation get_presentation_text get_presentation_outline get_slide get_slide_thumbnail",
  change: "create_presentation create_presentation_from_template batch_update_presentation import_presentation",
}, "gdrive", "google_workspace")
operations("gmail", { search: "search_gmail_messages", read: "get_gmail_message_content get_gmail_thread_content", send: "send_gmail_message" }, "google_workspace")
operations("gdrive", { search: "search_drive_files", read: "get_drive_file_content list_drive_items" }, "google_workspace")
operations("gcalendar", { read: "get_events list_calendars", change: "create_event modify_event delete_event" }, "google_workspace")
operations("notion", {
  search: "search api_post_search", read: "fetch get_page retrieve_page api_retrieve_a_page list_block_children query_database",
  change: "create_page create_pages update_page create_file_upload append_block_children",
})
operations("linear", {
  search: "search_issues search_documents", read: "get_issue list_issues list_teams list_comments get_project list_projects",
  change: "create_issue update_issue save_issue create_comment",
})
operations("gitlab", {
  search: "search_projects search_repositories", read: "get_issue list_issues get_merge_request list_merge_requests get_file_contents list_commit_files list_pipelines get_pipeline",
  change: "create_issue update_issue create_merge_request update_merge_request create_commit create_commit_note",
})
operations("figma", { read: "get_design_context get_screenshot get_metadata get_variable_defs get_figjam get_file get_file_nodes", change: "generate_diagram generate_figma_design" })
operations("youtube", { search: "search search_videos", read: "get_transcript get_video get_video_details list_videos list_channels list_playlist_items" })
operations("jira", { search: "search_jira_issues_using_jql", read: "get_jira_issue", change: "create_jira_issue edit_jira_issue add_comment_to_jira_issue" }, "atlassian")
operations("confluence", { search: "search_confluence_using_cql", read: "get_confluence_page get_confluence_spaces", change: "create_confluence_page update_confluence_page" }, "atlassian")
operations("jira", { search: "search search_issues", read: "get_issue list_projects", change: "create_issue update_issue add_comment" })
operations("confluence", { search: "search search_pages", read: "get_page list_spaces", change: "create_page update_page" })
operations("sentry", { search: "search_issues search_events", read: "get_issue_details get_issue get_event list_issues find_projects", change: "update_issue" })
operations("asana", { search: "search_tasks", read: "get_task list_tasks get_project list_projects", change: "create_task update_task" })
operations("todoist", { search: "find_tasks search_tasks", read: "get_tasks list_tasks get_task get_projects", change: "add_tasks create_task update_task update_tasks complete_tasks" })

function summary(group, kind) {
  const label = serviceNames[group]
  const [running, done] = kind === "send" ? ["Sending via ", "Requested send via "] :
    kind === "change" ? ["Requesting changes in ", "Requested changes in "] :
    kind === "search" ? ["Searching ", "Searched "] : ["Reading ", "Read "]
  return { glyph: group, group, running: running + label, done: done + label, subject: "" }
}

function workspaceActivity(name, args) {
  // Older Hermes histories include send_message. The target is an address,
  // never a subject. Listing destinations or asking for origin is not a send.
  if (name === "send_message") {
    if ((args.action !== undefined && args.action !== "send") || typeof args.target !== "string" || args.target.length > 256) return null
    const target = /^(slack|discord|telegram)(?::[^\s:/]+){0,2}$/i.exec(args.target)
    return target ? summary(target[1].toLowerCase(), "send") : null
  }
  if (name === "discord" || name === "discord_admin") {
    const actions = name === "discord" ? discord : discordAdmin
    const kind = Object.keys(actions).find(k => actions[k].split(" ").includes(args.action))
    return kind ? summary("discord", kind) : null
  }
  const key = name.replace(/([a-z])([A-Z])/g, "$1_$2").toLowerCase().replace(/[_\-.]+/g, "_")
    .replace(/^(?:mcp_codex_apps|mcp|connectors)_/, "")
    .replace(/^([a-z]+)_\1_/, "$1_")
    .replace(/^google_?(drive|calendar|docs|sheets|slides)_/, "g$1_")
    .replace(/^atlassian_(jira|confluence)_/, "$1_")
  const match = services.get(key)
  return match ? summary(...match) : null
}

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
    return verbs ? { glyph: "branch", running: verbs[0], done: verbs[1], subject: "", group: "git" } : null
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
  return match ? connector(match[1].replace(/^get_an?_/, "get_"), args) : workspaceActivity(name, args)
}
