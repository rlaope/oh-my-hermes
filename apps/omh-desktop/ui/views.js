import { projectArgs } from "./project.js"
import { sessionGroup } from "./inbox.js"
import { textOf } from "./state.js"
import { icon, btn, ic, mini, esc, brand, spin } from "./art.js"
import { mark, transcript, taskView, persistent, details } from "./render.js"

export const base = (path) =>
  String(path || "")
    .split(/[\\/]/)
    .filter(Boolean)
    .at(-1) ||
  path ||
  "Choose folder"
export const title = (s) =>
  s.title || s.preview || s.messages?.find((m) => m.role === "user")?.text || "New conversation"
export const item = (key, i, label, meta = "", end = "") =>
  btn(
    key,
    icon(i) +
      '<span class="space clip">' +
      esc(label) +
      (meta ? '<small class="clip">' + esc(meta) + "</small>" : "") +
      "</span>" +
      end,
    "wide listitem",
  )
export const caption = (text) => '<div class="caption">' + esc(text) + "</div>"
export const ref = (s, session) => s.open.find((t) => t.stored === session.id || t.id === session.id)
export const commands = [
  ["new", "plus", "New conversation", "⌘N"],
  ["project", "folder", "Choose project", "⌘O"],
  ["files", "file", "Files", "⌘P"],
  ["review", "review", "Review changes"],
  ["terminal", "term", "Terminal activity"],
  ["browser", "globe", "Browser activity"],
  ["btw", "chat", "Ask a side question"],
  ["models", "box", "Switch model"],
  ["usage", "usage", "Session usage"],
  ["fork", "branch", "Fork conversation"],
  ["automations", "clock", "Automations"],
  ["plugins", "puzzle", "Plugins"],
  ["profiles", "agents", "Switch profile"],
  ["overview", "panel", "Toggle overview", "⌘⌥O"],
]
export const workflows = [
  ["/todos", "Show session Todo"],
  ["/dag", "View the graph or enter a task to run"],
  ["/agents", "Delegate a task"],
  ["/persistent start", "Continue toward a goal"],
  ["/persistent status", "Check progress"],
  ["/persistent pause", "Pause this goal"],
  ["/persistent resume", "Resume this goal"],
  ["/persistent stop", "Stop this goal"],
  ["/persistent background", "Request a background goal"],
  ["/btw", "Ask a side question"],
]

function ago(raw) {
  if (!raw) return ""
  const date = Number(raw) ? Number(raw) * (Number(raw) < 1e12 ? 1000 : 1) : Date.parse(raw)
  if (!Number.isFinite(date)) return ""
  const m = Math.max(0, Math.round((Date.now() - date) / 60000))
  return m < 1 ? "now" : m < 60 ? m + "m" : m < 1440 ? Math.floor(m / 60) + "h" : Math.floor(m / 1440) + "d"
}
function intro(s) {
  const p = s.env?.profiles.find((p) => p.name === s.profile)
  const row = (i, n, v, ok) =>
    '<div class="row">' +
    icon(i) +
    n +
    '<span class="end clip ' +
    (ok ? "green" : "amber") +
    '">' +
    esc(v) +
    "</span></div>"
  return (
    '<div class="intro scroll"><div class="drag" data-tauri-drag-region></div>' +
    brand() +
    '<div class="introbox"><h1>Open Oh-My-Hermes</h1><p>Use the profiles and models already set up on this computer.</p>' +
    (s.env
      ? '<div class="introcard line">' +
        row("stack", "Hermes Agent", s.env.hermes ? "Detected" : "Not found", s.env.hermes) +
        row("spark", "Oh-My-Hermes", p?.omh ? "Plugin detected" : "Check OMH setup", p?.omh) +
        btn(
          "profiles",
          icon("agents") + 'Profile<span class="end clip">' + esc(s.profile) + "</span>" + mini(),
          "row",
        ) +
        (p?.model
          ? '<div class="row">' +
            icon("box") +
            'Default model<span class="end row clip">' +
            mark(p.model, p.provider) +
            esc(p.model) +
            "</span></div>"
          : "") +
        "</div>"
      : "") +
    (s.error ? '<p class="error" role="alert">' + esc(s.error) + "</p>" : "") +
    (s.busy
      ? '<div class="waiting">' + spin + esc(s.busy) + "</div>"
      : s.env
        ? btn("connect", "Continue " + icon("right"), "primary") +
          btn("offline", "Browse local history", "historyLink")
        : btn("retry", "Check again", "primary")) +
    "</div></div>"
  )
}

function sidebar(s) {
  const groups = { "Needs you": [], Working: [], Unread: [], Idle: [] }
  s.sessions.forEach((session, i) => {
    const live = ref(s, session)
    const group = sessionGroup(session, live, s.inbox)
    const state =
      group === "Working"
        ? spin
        : group !== "Idle"
          ? '<i class="status ' + (group === "Unread" ? "cyan" : "amber") + '"></i>'
          : "<small>" +
            (session.resumable === false ? icon("view") : esc(ago(session.updated))) +
            "</small>"
    groups[group].push(
      btn(
        "session:" + i,
        '<span class="clip">' + esc(live?.title || title(session)) + "</span>" + state,
        "wide thread " + (!s.page && s.c === live ? "sel" : ""),
        title(session),
      ),
    )
  })
  return (
    '<nav><div class="row navtop" data-tauri-drag-region><span class="space" data-tauri-drag-region></span>' +
    ic("collapse", "side", "Hide sidebar") +
    ic("search", "search", "Search conversations and actions") +
    "</div>" +
    (s.offline
      ? [["reconnect", "refresh", "Reconnect to Hermes"]]
      : [
          ["new", "plus", "New conversation"],
          ["automations", "clock", "Automations"],
          ["plugins", "grid", "Plugins"],
        ]
    )
      .map(([key, i, n]) =>
        btn(
          key,
          icon(i) + n + (key === "new" ? '<kbd class="end">⌘N</kbd>' : ""),
          "wide navmain " + (s.page === key || (!s.page && key === "new" && !s.c.id) ? "sel" : ""),
        ),
      )
      .join("") +
    '<div class="scroll">' +
    Object.entries(groups)
      .map(([group, rows]) =>
        rows.length || group === "Idle"
          ? '<div class="caption row">' +
            group +
            (rows.length ? '<span class="groupCount">' + rows.length + "</span>" : "") +
            (group === "Idle" ? ic("refresh", "refresh", "Refresh sessions", "end") : "") +
            "</div>" +
            rows.join("")
          : "",
      )
      .join("") +
    (s.nextPage
      ? btn("older", "More conversations", "wide dim")
      : !s.sessions.length
        ? '<p class="muted">' +
          (s.listing ? "Loading conversations…" : "No recent sessions in this profile.") +
          "</p>"
        : "") +
    '</div><div class="profile row">' +
    btn(
      "profiles",
      '<div class="avatar">' +
        esc(s.profile.slice(0, 1).toUpperCase()) +
        '</div><span class="clip">' +
        esc(s.profile) +
        "<small>Hermes profile</small></span>" +
        mini(),
      "",
      "Choose Hermes profile",
    ) +
    ic("settings", "gear", "Connection details") +
    "</div></nav>"
  )
}

function projectButton(c) {
  const selection = projectArgs(c)
  const none = selection?.project === "none"
  const label = none ? "No project" : c.info.cwd ? base(c.info.cwd) : c.id ? "Session" : "Choose project"
  return btn(
    "project",
    icon(none ? "chat" : "folder") + '<span class="clip">' + esc(label) + "</span>" + mini(),
    c.id ? "crumb" : "projectChoice" + (selection ? "" : " required"),
    c.id
      ? (c.info.cwd || label) + " · Start a new conversation elsewhere"
      : c.info.cwd ||
          (none
            ? "No project · Separate folder for this conversation"
            : "Choose project or work without one (⌘O)"),
  )
}

export function projectMenu(s) {
  const c = s.c
  const selected = projectArgs(c)
  const tick = (yes) => (yes && !c.id ? icon("tick", "pink") : "")
  const folders = s.recents || []
  return (
    '<div class="projects">' +
    caption(c.id ? "Start a new conversation" : "Choose a project") +
    item("browseProject", "folder", "Open folder…") +
    item(
      "noProject",
      "chat",
      "No project",
      "Use a separate folder for this chat",
      tick(selected?.project === "none"),
    ) +
    (folders.length
      ? "<hr>" +
        caption("Recent projects") +
        folders
          .map((path, i) =>
            item("recentProject:" + i, "clock", base(path), path, tick(selected?.cwd === path)),
          )
          .join("")
      : "") +
    "</div>"
  )
}

function topbar(s) {
  const c = s.c
  const showTasks = c.tasks.todos?.length || c.tasks.dag
  const name =
    s.offline && !s.c.id
      ? "Local history"
      : s.page === "plugins"
        ? "Plugins"
        : s.page === "automations"
          ? "Automations"
          : title(c)
  return (
    '<div class="top ' +
    (s.collapsed ? "withLights" : "") +
    '" data-tauri-drag-region>' +
    (s.collapsed ? ic("collapse", "side", "Show sidebar") : "") +
    (c.id && !s.page && !s.offline ? projectButton(c) + '<span class="slash">/</span>' : "") +
    '<span class="subject clip">' +
    esc(name) +
    '</span><div class="space" data-tauri-drag-region></div>' +
    (!s.page && showTasks
      ? ic(
          "collapseTasks",
          c.tasks.todos?.length ? "todo" : "dag",
          "Toggle tasks",
          c.collapsed ? "" : "sel",
        )
      : "") +
    (c.id && !s.page && !c.readOnly ? ic("fork", "branch", "Fork conversation") : "") +
    ic("search", "search", "Find actions and work") +
    (s.offline
      ? '<small class="tag">Local history · Read only</small>'
      : ic("overview", "panel", "Overview", s.drawer ? "sel" : "")) +
    "</div>"
  )
}

export function overview(s) {
  const c = s.c
  const section = (key, label, items) =>
    items.length
      ? '<div class="group">' +
        btn(key, label + '<small class="tag">' + items.length + "</small>" + mini("right"), "wide") +
        items
          .slice(0, 4)
          .map((t, i) =>
            btn(
              key + ":" + i,
              icon(key === "agents" ? "agents" : "term") +
                '<span class="clip">' +
                esc(t.name || t.title || t.task || t.command || t.task_id || t.id || t.status) +
                "</span>",
              "wide sideitem",
            ),
          )
          .join("") +
        "</div>"
      : ""
  return (
    '<aside class="scroll"><div class="overview"><div class="caption row">Overview' +
    ic("overview", "x", "Close overview", "end") +
    "</div>" +
    commands
      .filter(([key]) => ["review", "files", "terminal", "browser", "plugins"].includes(key))
      .map(([key, i, n]) => btn(key, icon(i) + n, "wide"))
      .join("") +
    section("agents", "Subagents", c.agents) +
    section("jobs", "Background tasks", [...(c.tasks.background || []), ...c.jobs]) +
    (c.id && !c.readOnly
      ? '<div class="group">' +
        btn("usage", icon("usage") + "Session usage", "wide") +
        btn("activityRefresh", icon("refresh") + "Refresh activity", "wide") +
        "</div>"
      : "") +
    "</div></aside>"
  )
}

function modelFeatures(model) {
  const features = []
  if (model.vision) features.push("Vision")
  if (model.reasoning) features.push("Reasoning")
  if (model.local) features.push("Local")
  if (model.context) features.push(model.context.toLocaleString() + " context")
  if (model.unavailable) features.push("Unavailable")
  return features
}

function menu(s) {
  const c = s.c
  if (s.menu === "projects")
    return (
      '<div class="pop scroll projectPop" role="dialog" aria-label="Choose project">' +
      projectMenu(s) +
      "</div>"
    )
  if (s.menu === "models") {
    const models = s.models
    return (
      '<div class="pop scroll" role="dialog" aria-label="Model selection"><div class="caption row">Model' +
      ic("refreshModels", "refresh", "Refresh models", "end") +
      '</div><div class="row modelsearch">' +
      icon("search") +
      '<input id="modelQuery" autocorrect="off" autocapitalize="off" spellcheck="false" autocomplete="off" aria-label="Find a model" placeholder="Search models or providers"></div>' +
      (!models
        ? '<div class="waiting">' + spin + "Loading models</div>"
        : models.length
          ? models
              .map((m, i) => {
                const current =
                  m.model === c.info.model && (!c.info.provider || c.info.provider === m.provider)
                return btn(
                  "model:" + i,
                  mark(m.model, m.provider) +
                    '<span class="clip space">' +
                    esc(m.name || m.model) +
                    (m.unavailable
                      ? '<small class="modeltype">Unavailable</small>'
                      : m.vision
                        ? icon("view", "modeltype")
                        : "") +
                    '</span><small class="clip">' +
                    esc(m.provider) +
                    "</small>" +
                    (current
                      ? icon("tick", "pink")
                      : m.unavailable || m.configured === false
                        ? icon("shield")
                        : ""),
                  "wide choice" + (current ? " sel" : ""),
                  [m.provider, m.model, ...modelFeatures(m)].filter(Boolean).join(" · "),
                )
              })
              .join("")
          : '<p class="inset">No available models reported by Hermes.</p>') +
      '<div class="modelActions row">' +
      btn("effort", icon("spark") + "Reasoning effort", "wide") +
      (c.id ? btn("usage", icon("usage") + "View usage", "wide") : "") +
      "</div>" +
      "</div>"
    )
  }
  if (s.menu === "add")
    return (
      '<div class="pop">' +
      [
        ["attach", "plus", "Attach images"],
        ["files", "file", "Browse workspace"],
        ["btw", "chat", "Ask a side question"],
        ["commands", "term", "Commands"],
      ]
        .map(([k, i, t]) => btn(k, icon(i) + t, "wide"))
        .join("") +
      "</div>"
    )
  if (s.menu === "slash") {
    const matches = s.catalog
      .map(([name, desc], i) =>
        name.startsWith(c.draft.trim())
          ? btn("insert:" + i, esc(name) + '<small class="clip">' + esc(desc) + "</small>", "wide")
          : "",
      )
      .filter(Boolean)
    return matches.length ? '<div class="pop scroll">' + matches.join("") + "</div>" : ""
  }
  return ""
}

function decision(c) {
  const d = c.decisions[0]
  if (!d) return ""
  if (d.questions?.length)
    return (
      '<section class="decision scroll">' +
      d.questions
        .map(
          (q, i) =>
            '<fieldset id="q' +
            i +
            '"><legend>' +
            esc(q.question) +
            "</legend>" +
            (q.choices || [])
              .map(
                (option, index) =>
                  '<label><input type="' +
                  (q.multi_select ? "checkbox" : "radio") +
                  '" name="q' +
                  i +
                  '" value="' +
                  index +
                  '">' +
                  esc(option) +
                  "</label>",
              )
              .join("") +
            (q.omh_closed_choices
              ? ""
              : '<input type="text" aria-label="Your answer" placeholder="Your answer">') +
            "</fieldset>",
        )
        .join("") +
      btn("decision", "Reply", "primary") +
      "</section>"
    )
  return (
    '<section class="decision scroll" aria-label="Waiting for your answer"><h3>' +
    esc(d.prompt || d.kind) +
    "</h3>" +
    (d.description ? "<p>" + esc(d.description) + "</p>" : "") +
    (d.command ? "<pre>" + esc(d.command) + "</pre>" : "") +
    '<div class="row">' +
    (d.choices || []).map((label, i) => btn("decision:" + i, esc(label), "soft")).join("") +
    (!d.choices?.length || /clarif/.test(d.kind)
      ? '<input id="answer" type="text" aria-label="Your answer" placeholder="Your answer">' +
        btn("decision", "Reply", "primary")
      : "") +
    "</div></section>"
  )
}

function composer(s, home) {
  const c = s.c
  const model = c.info.model
  const effort = c.info.reasoning_effort || (c.info.reasoning_effort_wire ? "Reasoning" : "")
  if (c.readOnly) return '<div class="readonly">' + icon("view") + "Read-only transcript</div>"
  if (c.gap)
    return (
      '<div class="readonly">Hermes paused delivery. Reopen the session to check the latest turn.' +
      btn("reloadSession", "Reopen", "soft") +
      "</div>"
    )
  return (
    '<div class="wrap ' +
    (home ? "" : "bottom") +
    '">' +
    decision(c) +
    persistent(c) +
    '<div class="composer">' +
    (c.files.length
      ? '<div class="attachments">' +
        c.files
          .map((file, i) => btn("remove:" + i, icon("file") + esc(base(file)) + icon("x"), "soft", file))
          .join("") +
        "</div>"
      : "") +
    '<textarea id="draft" autocapitalize="off" autocorrect="off" spellcheck="false" autocomplete="off" aria-label="Message" placeholder="' +
    (home
      ? "Ask Hermes anything, or type / for commands"
      : c.running
        ? "Steer this turn"
        : "Reply to Hermes…") +
    '">' +
    esc(c.draft) +
    '</textarea><div class="row tools">' +
    ic("add", "plus", "Add context") +
    btn(
      "models",
      mark(model, c.info.provider) +
        '<span class="clip">' +
        esc(model || "Choose model") +
        "</span>" +
        mini(),
      "model",
      "Session model",
    ) +
    (effort ? btn("effort", esc(effort) + mini(), "eff mini", "Reasoning effort") : "") +
    '<span class="space"></span>' +
    (!c.id ? projectButton(c) : "") +
    (c.running ? ic("interrupt", "close", "Interrupt", "soft") : "") +
    (c.id ? ic("usage", "usage", "Session usage") : "") +
    btn(
      "send",
      icon("arrow"),
      "icon send",
      !c.id && !projectArgs(c)
        ? "Choose a project or select No project before sending"
        : c.running
          ? "Steer this turn"
          : "Send message",
      c.pending || (!c.id && !projectArgs(c)),
    ) +
    '</div><div id="popup">' +
    menu(s) +
    "</div></div></div>"
  )
}

function integrations(s) {
  const cron = s.page === "automations"
  const list = s.items
  return (
    '<div class="newpanel scroll"><div class="row"><h2>' +
    (cron ? "Automations" : "Plugins") +
    "</h2>" +
    (cron ? btn("addJob", icon("plus") + "New automation", "soft end") : "") +
    ic(s.page, "refresh", "Refresh", cron ? "" : "end") +
    "</div><p>" +
    esc(s.profile) +
    " · " +
    (cron ? "Hermes scheduled jobs" : "Installed Hermes plugins") +
    "</p>" +
    (!list
      ? '<div class="waiting">' + spin + "Loading</div>"
      : list.length
        ? list
            .map(
              (t, i) =>
                '<div class="row integration">' +
                item(
                  "item:" + i,
                  cron ? "clock" : "puzzle",
                  t.name || t.key || t.job_id,
                  textOf(cron ? t.schedule : t.version),
                  "<small>" +
                    (t.enabled === false ? "Disabled" : t.enabled === true ? "Enabled" : "") +
                    "</small>",
                ) +
                (cron && t.job_id && typeof t.enabled === "boolean"
                  ? btn("cron:" + i, t.enabled ? "Pause" : "Resume", "soft")
                  : "") +
                "</div>",
            )
            .join("")
        : "<p>Nothing listed for this profile.</p>") +
    "</div>"
  )
}

export function body(s) {
  const c = s.c
  if (!s.connected) return "<main>" + intro(s) + "</main>"
  const home =
    !c.messages.length &&
    !c.running &&
    !c.readOnly &&
    !c.gap &&
    !c.pending &&
    !c.decisions.length &&
    !c.tasks.todos?.length &&
    !c.tasks.dag &&
    !c.tasks.persistent
  const stage =
    s.offline && !c.id
      ? '<div class="home">' +
        brand() +
        "<h3>Choose a conversation from the sidebar</h3><p>Connect to Hermes to continue a session.</p></div>"
      : s.page
        ? integrations(s)
        : home
          ? '<div class="home">' + brand() + composer(s, true) + "</div>"
          : '<div class="content scroll"><div class="threadCanvas">' +
            transcript(c) +
            "</div></div>" +
            taskView(c) +
            composer(s, false)
  return (
    (s.collapsed ? "" : sidebar(s)) +
    "<main>" +
    topbar(s) +
    '<div class="deck"><div class="stage">' +
    stage +
    "</div>" +
    (s.drawer ? overview(s) : "") +
    "</div></main>" +
    (s.busy ? '<div class="busy">' + spin + esc(s.busy) + "</div>" : "")
  )
}
export { menu }
