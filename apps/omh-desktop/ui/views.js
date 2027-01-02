import { wallLayer } from "./appearance-view.js"
import { distinctModelLabels } from "./modelLabel.js"
import { familyKey } from "./modelContext.js"
import { shopPage } from "./shop.js"
import { catalogFor, suggestionMenu } from "./invocations.js"
import { modelButton, modelEffort, pickedModel, settingsPage } from "./controls.js"
import { filePrompt } from "./uploads.js"
import { draftFiles } from "./media.js"
import { dictating, dictationControls } from "./dictation.js"
import { intro } from "./welcome.js"
import { projectArgs, projectFolders } from "./project.js"
import { keys } from "./shortcuts.js"
import { recoveryBar } from "./turnRecovery.js"
import { sidebar, title, projectLabels } from "./sidebar.js"
import { mentionMenu } from "./mentions.js"
import { queueStrip } from "./queue.js"
import { tabStrip } from "./tabStrip.js"
import { chatSearchBar } from "./searchBar.js"
import { workbenchPanel, collectArtifacts } from "./workbenchPanel.js"
import { diffLineStats } from "./fileReview.js"
import { collectPullRequests, prIconName } from "./pullRequests.js"
import { proofreadBar } from "./omhTools.js"
import { placesPage } from "./placesView.js"
export { title }
import { textOf } from "./state.js"
import { interview } from "./interview.js"
import { icon, btn, ic, mini, esc, brand, spin } from "./art.js"
import { mark, transcript, taskView, persistent, details } from "./render.js"
import { dockOpen } from "./taskDock.js"

export const base = (path) =>
  String(path || "")
    .split(/[\\/]/)
    .filter(Boolean)
    .at(-1) ||
  path ||
  "Choose folder"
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
  ["new", "plus", "New conversation", keys.new],
  ["newTab", "chat", "New conversation here", keys.newTab],
  ["reopenTab", "stack", "Reopen closed conversation", keys.reopenTab],
  ["project", "folder", "Choose project", keys.project],
  ["files", "file", "Files", keys.files],
  ["review", "review", "Review changes"],
  ["terminal", "term", "Terminal activity"],
  ["commandHistory", "clock", "Command history", keys.commandHistory],
  ["browser", "globe", "Browser"],
  ["gateway", "gateway", "Gateway conversations and bots", keys.gateway],
  ["agentWork", "agents", "Agent activity"],
  ["btw", "chat", "Ask a side question"],
  ["models", "box", "Switch model"],
  ["interrupt", "close", "Stop response"],
  ["fork", "branch", "Fork conversation"],
  ["share", "share", "Share conversation"],
  ["accountUsage", "usage", "Usage and limits"],
  ["attention", "inbox", "Inbox", keys.attention],
  ["automations", "clock", "Automations"],
  ["plugins", "puzzle", "Plugins"],
  ["shop", "puzzle", "Plugin shop"],
  ["appearance", "palette", "Appearance"],
  ["versions", "refresh", "Versions and updates"],
  ["routing", "route", "Model routing"],
  ["settings", "gear", "Settings and memory", keys.settings],
  ["shortcuts", "keyboard", "Keyboard shortcuts", keys.shortcuts],
  ["profiles", "agents", "Switch profile"],
  ["collapse", "side", "Toggle sidebar", keys.collapse],
  ["overview", "panel", "Toggle overview", keys.overview],
]
export { workflows } from "./invocations.js"

function projectButton(c) {
  const folder = projectArgs(c)
  if (folder?.project !== "folder") return ""
  return btn("project", icon("folder") + '<span class="clip">' + esc(base(folder.cwd)) + "</span>",
    "crumb projectChoice", folder.cwd + " · Start a new conversation elsewhere")
}

function draftLocation(s) {
  const target = projectArgs(s.c)
  const path = target?.cwd
  const name = path ? base(path) : target ? "No Project" : "Choose Project"
  const busy = !!(s.c.creating || s.restoring || s.updating)
  return (
    '<div class="draftLocation">' +
    btn("profiles", icon("computer") + '<span>This Computer</span>' + mini(), "localProfiles",
      "This Computer · Hermes profiles" + (s.profile ? " · " + s.profile : ""), busy) +
    '<button type="button" data-action="project" aria-haspopup="dialog" aria-expanded="' + (s.menu === "projects") +
    '" title="' + esc((path || "Choose project") + " · " + keys.project) + '"' + (busy ? " disabled" : "") + '>' +
    '<span class="clip">' + esc(name) + "</span>" + mini() + "</button>" +
    (s.menu === "projects" ? menu(s) : "") +
    "</div>"
  )
}

export function projectMenu(s) {
  const c = s.c
  const selected = projectArgs(c)
  const folders = s.projectChoices || projectFolders(s)
  const labels = projectLabels(folders)
  const choice = (action, glyph, label, hint, active) => {
    const checked = active == null || c.id ? null : active
    return btn(action, icon(glyph) + '<span class="space clip">' + esc(label) + "</span>" +
      (checked ? icon("tick") : ""), "wide listitem", hint, false, checked)
  }
  return (
    '<div class="projects">' +
    (c.id ? caption("Start a new conversation") : "") +
    (folders.length ? '<div class="projectRecents scroll">' + folders.map((path, i) =>
      choice("recentProject:" + i, "folder", labels[i], path, selected?.cwd === path),
    ).join("") + "</div><hr>" : "") +
    choice("browseProject", "folderPlus", "New Project", "New Project · Open or create a folder") +
    "<hr>" +
    choice("noProject", "folderOff", "No Project", "No Project · Use a separate folder for this chat", selected?.project === "none") +
    "</div>"
  )
}

function topbar(s) {
  const c = s.c
  const showTasks = c.tasks.todos?.length || c.tasks.dag
  const pages = { plugins: "Plugins", automations: "Automations", routing: "Model routing",
    memory: "Settings", general: "Settings", appearance: "Settings", agentWork: "Settings", versions: "Settings", providerUsage: "Settings", shop: "Plugin shop" }
  const name = pages[s.page] || (s.offline && !c.id ? "Local history" : c.id ? title(c) : "")
  return (
    '<div class="top ' +
    (s.collapsed ? "withLights" : "") +
    '" data-tauri-drag-region>' +
    (s.collapsed ? ic("collapse", "side", "Show sidebar") : ic("collapse", "side", "Show sidebar", "mobile")) +
    (s.page ? ic("backToChat", "left", "Back to conversation") :
      !s.offline && c.id ? projectButton(c) : "") +
    (name ? '<span class="subject clip" title="' + esc(name) + '">' + esc(name) + "</span>" : "") +
    '<div class="space" data-tauri-drag-region></div>' +
    (!s.page && showTasks
      ? ic(
          "collapseTasks",
          c.tasks.todos?.length ? "todo" : "dag",
          "Toggle tasks",
          dockOpen(c) ? "sel" : "",
        )
      : "") +
    ic("search", "search", "Find actions and work (" + keys.search + ")") +
    (s.offline
      ? '<small class="tag">Local history · Read only</small>'
      : ic("overview", "panel", "Overview", s.drawer ? "sel" : "")) +
    "</div>"
  )
}

export function overview(s) {
  const c = s.c
  const diff = diffLineStats(c)
  const prs = collectPullRequests(c)
  const artifacts = collectArtifacts(c)
  const bgJobs = [...(c.tasks.background || []), ...c.jobs]
  const diffBadge = diff.added || diff.removed
    ? '<span class="diffCounts ovDelta"><span class="diffPlus">+' + diff.added + '</span> <span class="diffMinus">-' + diff.removed + "</span></span>"
    : ""
  const primaryRows = [
    btn("review", icon("review") + '<span>Review</span>' + diffBadge, "wide ovRow"),
    btn("files", icon("file") + "Files", "wide ovRow"),
    btn("terminal", icon("term") + "Terminal", "wide ovRow"),
    btn("browser", icon("globe") + "Browser", "wide ovRow"),
    btn("plugins", icon("plug") + '<span class="space">Plugins</span>' + mini("right"), "wide ovRow"),
  ].join("")

  const prSection = prs.length
    ? '<div class="group ovSection"><div class="ovSecHead row"><span>Pull Requests</span><small class="tag">' + prs.length + "</small></div>" +
      prs.slice(0, 4).map(pr =>
        '<div class="ovPrRow row" data-pr-key="' + esc(pr.key) + '">' +
        '<button type="button" class="ovPrMain row space clip" data-action="prOpen:' + encodeURIComponent(pr.url) + '" data-pr-key="' + esc(pr.key) + '" title="' + esc(pr.key + (pr.title ? " · " + pr.title : "")) + '">' +
        icon(prIconName(pr.state), "prGlyph " + pr.state) +
        '<span class="ovPrNum">#' + pr.number + "</span>" +
        '<span class="clip ovPrTitle">' + esc(pr.title || pr.repo) + "</span></button>" +
        '<button type="button" class="icon ovPrExt" data-action="prOpen:' + encodeURIComponent(pr.url) + '" aria-label="Open ' + esc(pr.key) + '">' +
        icon("external") + "</button></div>"
      ).join("") +
      (prs.length > 4 ? btn("prListAll", "See all", "ovSeeAll") : "") +
      "</div>"
    : ""

  const section = (key, label, items) =>
    items.length
      ? '<div class="group ovSection">' +
        btn(key, '<span class="ovSecLabel">' + label + '</span><small class="tag">' + items.length + "</small>" + mini("right"), "wide ovSecBtn") +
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

  const artSection = artifacts.length
    ? '<div class="group ovSection"><div class="ovSecHead row"><span>Artifacts</span><small class="tag">' + artifacts.length + "</small></div>" +
      artifacts.slice(0, 4).map(a =>
        btn(
          "wbJumpArt:" + esc(a.id),
          icon(a.kind === "diff" ? "review" : "file") + '<span class="clip">' + esc(a.title) + "</span>",
          "wide sideitem",
        )
      ).join("") +
      (artifacts.length > 4 ? btn("wbTab:artifacts", "See all", "ovSeeAll") : "") +
      "</div>"
    : ""

  const extraSection =
    '<div class="group ovSection ovFoot">' +
    btn("commandHistory", icon("clock") + "Command history", "wide sideitem") +
    btn("agentWork", icon("agents") + "Agent work", "wide sideitem") +
    (c.id && !c.readOnly ? btn("activityRefresh", icon("refresh") + "Refresh activity", "wide sideitem") : "") +
    "</div>"

  const inner = primaryRows + prSection + section("agents", "Subagents", c.agents) + section("jobs", "Background tasks", bgJobs) + artSection + extraSection
  return workbenchPanel(s, inner)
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
  if (s.menu === "models") {
    const models = s.models
    const selected = pickedModel(s)
    const labels = models && distinctModelLabels(models)
    return (
      '<div class="pop modelPicker scroll" role="dialog" aria-label="Model &amp; reasoning">' +
      '<div class="row modelsearch">' + icon("search") +
      '<input id="modelQuery" autocorrect="off" autocapitalize="off" spellcheck="false" autocomplete="off" aria-label="Find a model" placeholder="Search models or providers">' +
      ic("refreshModels", "refresh", "Refresh models") + '</div>' +
      '<div class="modelRows scroll">' + (!models
        ? '<div class="waiting">' + spin + "Loading models</div>"
        : models.length
          ? models
              .map((m, i) => {
                const current = selected && familyKey(m) === familyKey(selected)
                return btn(
                  "model:" + i,
                  mark(m.model, m.provider) +
                    '<span class="modelIdentity space"><span class="clip">' +
                    esc(labels[i]) +
                    (m.unavailable
                      ? '<small class="modeltype">Unavailable</small>'
                      : m.vision
                        ? icon("view", "modeltype")
                        : "") +
                    '</span><small class="clip">' +
                    esc((m.provider_name || m.provider || "").replace(/ \(subscription\)$/i, "")) +
                    "</small></span>" +
                    (m.unavailable || m.configured === false
                      ? icon("shield")
                      : icon("right", "modelNext")),
                  "wide choice" + (current ? " sel" : ""),
                  [m.provider_name, m.provider, ...(m.variants?.map(r => r.model) || [m.model]), ...modelFeatures(m)]
                    .filter(Boolean).join(" · "), false, !!current,
                )
              })
              .join("") + '<p class="modelEmpty" role="status">No matching models</p>'
          : '<p class="inset">No available models reported by Hermes.</p>') +
      '</div>' + (models?.length ? modelEffort(s) : "") +
      "</div>"
    )
  }
  if (s.menu === "projects")
    return '<div class="pop scroll projectPop" role="dialog" aria-label="Choose project">' + projectMenu(s) + "</div>"
  if (s.menu === "add")
    return (
      '<div class="pop">' +
      [
        ["attach", "paperclip", "Attach images & files"],
        ["project", "folder", s.c.id ? "New chat in folder…" : s.c.info.project === "folder" ? "Change folder…" : "Add folder…"],
        ["files", "file", "Browse workspace"],
        ["proofread", "pencil", "Proofread draft"],
        ["btw", "chat", "Ask a side question"],
        ["commands", "term", "Commands"],
        ["commandHistory", "clock", "Command history"],
      ]
        .map(([k, i, t]) => btn(k, icon(i) + t, "wide"))
        .join("") +
      "</div>"
    )
  if (s.menu === "slash") return suggestionMenu(s.pick)
  if (s.menu === "mention") return mentionMenu(s.mentionPick)
  return ""
}

function decision(c) {
  const d = c.decisions[0]
  if (!d) return ""
  if (d.questions?.length) return interview(d)
  return (
    '<section class="decision scroll" data-key="' +
    esc(d.request_id) +
    '" aria-label="Waiting for your answer"><h3>' +
    esc(d.prompt || d.kind) +
    "</h3>" +
    (d.description ? "<p>" + esc(d.description) + "</p>" : "") +
    (d.command ? "<pre>" + esc(d.command) + "</pre>" : "") +
    '<div class="row">' +
    (d.choices || []).map((label, i) => btn("decision:" + i, esc(label), "soft")).join("") +
    (!d.choices?.length || /clarif/.test(d.kind)
      ? '<input id="answer" type="text" aria-label="Your answer" placeholder="Your answer" value="' +
        esc(d.answerDraft || "") + '">' +
        btn("decision", "Reply", "primary")
      : "") +
    "</div></section>"
  )
}

function composer(s, home) {
  const c = s.c
  if (c.readOnly) return '<div class="readonly">' + icon("view") + "Read-only transcript</div>"
  if (c.gap)
    return (
      '<div class="readonly">Hermes paused delivery. Reopen the session to check the latest turn.' +
      btn("reloadSession", "Reopen", "soft") +
      "</div>"
    )
  const showLocation = home && !c.id && !c.stored
  return (
    '<div class="wrap ' +
    (home ? "" : "bottom") +
    '">' +
    decision(c) +
    (s.restoring ? "" : recoveryBar(c)) +
    persistent(c) +
    queueStrip(c) +
    proofreadBar(s) +
    (showLocation ? '<div class="draftComposer">' + draftLocation(s) : "") +
    (s.snow === false
      ? '<div class="composer">'
      : '<div class="composer winter"><canvas class="snowfall" aria-hidden="true" width="0" height="0"></canvas>') +
    draftFiles(c) +
    (c.files.length && c.running ? '<div class="fileNotice">Attachments can be sent when this turn finishes.</div>' : "") +
    '<div class="draftEditor"><div class="draftHighlight" aria-hidden="true"></div>' +
    '<textarea id="draft" aria-autocomplete="list" aria-controls="' + (s.menu === "mention" ? "mentions" : "invocations") +
    '" autocapitalize="off" autocorrect="off" spellcheck="false" autocomplete="off" aria-label="Message" placeholder="' +
    (c.pasting ? "Adding images…" : c.files.length ? filePrompt : home
      ? "Ask Hermes anything, / for commands, $ for skills, @ for files"
      : "Reply to Hermes…") +
    '">' +
    esc(c.draft) +
    '</textarea></div><div class="row tools">' +
    ic("add", "plus", "Add context") +
    modelButton(c) +
    '<span class="space"></span>' +
    dictationControls(s) +
    btn(
      "send",
      icon("arrow"),
      "icon send",
      !c.id && !projectArgs(c)
        ? "Choose a project or select No project before sending"
        : c.running && s.queueFollowups && !c.draft.trimStart().startsWith("/") ? "Queue follow-up" : "Send message",
      s.restoring || s.updating || dictating() || c.pasting || c.pending || (c.running && c.files.length > 0) || (!c.id && !projectArgs(c)),
    ) +
    '</div><div id="popup">' +
    (showLocation && s.menu === "projects" ? "" : menu(s)) +
    "</div></div>" +
    (showLocation ? "</div>" : "") +
    "</div>"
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
    (cron ? "" : btn("shop", icon("puzzle") + "Plugin shop", "soft end")) +
    ic(s.page, "refresh", "Refresh") +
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

export function body(s, includeSidebar = true) {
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
    s.offline && !c.id && !s.page
      ? '<div class="home">' +
        brand() +
        "<h3>Choose a conversation from the sidebar</h3><p>Connect to Hermes to continue a session.</p></div>"
      : s.page
        ? s.page === "shop" ? shopPage(s) :
            s.page === "places" ? placesPage(s) :
            ["memory", "general", "appearance", "agentWork", "routing", "versions", "providerUsage"].includes(s.page) ? settingsPage(s) : integrations(s)
        : home
          ? '<div class="home">' + brand() + composer(s, true) + "</div>"
          : chatSearchBar(s.chatSearch) +
            '<div class="content scroll"><div class="threadCanvas">' +
            transcript(c, catalogFor(s), s.compactUpdates) +
            "</div></div>" +
            taskView(c, s.snow !== false && !s.restoring && !s.offline) +
            composer(s, false)
  return (
    (!includeSidebar || s.collapsed ? "" : sidebar(s)) +
    "<main>" +
    topbar(s) +
    tabStrip(s) +
    '<div class="deck"><div class="stage">' +
    (!s.page && !s.offline ? wallLayer(home) : "") +
    stage +
    "</div>" +
    (s.drawer ? overview(s) : "") +
    "</div></main>" +
    (s.restoring && !s.updating ? '<div class="busy recovery" role="status">' + spin +
      (s.restoreError ? esc(s.restoreError) + btn("retryConnection", "Retry now", "soft") :
        "Reconnecting to Hermes…") + "</div>" : "") +
    (s.busy && !s.restoring ? '<div class="busy">' + spin + esc(s.busy) + "</div>" : "")
  )
}
export { menu }
