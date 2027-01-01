// Places Hub view: Work Board, Signals (watches/incidents/executions/suggestions/conduit),
// Cron Inbox, and cross-session Artifacts — read-only projections from OMH Places store + gateway RPC.
import { btn, esc, ic, icon, spin } from "./art.js"

function fmtTime(epoch) {
  if (!epoch || !Number.isFinite(Number(epoch))) return ""
  try {
    return new Date(Number(epoch) * 1000).toLocaleString([], {
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    })
  } catch {
    return ""
  }
}

function renderWorkBoard(data) {
  const wb = data?.work_board
  if (!wb) {
    return '<p class="dim placesEmpty">No live Work Board units reported by the connected gateway.</p>'
  }
  const sections = [
    ["active", "Active units"],
    ["units", "Work units"],
    ["initiatives", "Initiatives"],
    ["cards", "Kanban cards"],
    ["runs", "Active runs"],
    ["blocked", "Blocked"],
    ["items", "Items"],
  ].filter(([k]) => Array.isArray(wb[k]) && wb[k].length)
  if (!sections.length) {
    return '<div class="omhCard"><p>' + esc(wb.summary || "Work Board is connected with no open units.") + "</p></div>"
  }
  return sections.map(([key, heading]) =>
    '<section class="placesGroup"><h3>' + heading + ' <small class="tag">' + wb[key].length + "</small></h3>" +
    '<div class="placesList">' +
    wb[key].map(item =>
      '<div class="placesRow"><div class="row">' + icon("dag") +
      '<b class="clip space">' + esc(item.title || item.name || item.id || item.task_id || item.run_id || "Unit") + "</b>" +
      (item.status || item.state || item.column
        ? '<small class="tag">' + esc(item.status || item.state || item.column) + "</small>"
        : "") +
      "</div>" +
      '<div class="placesMeta dim">' +
      esc([item.board, item.owner || item.agent, item.model, item.reason].filter(Boolean).join(" · ")) +
      "</div></div>"
    ).join("") + "</div></section>"
  ).join("")
}

function renderSignals(data) {
  const sig = data?.signals || {}
  const watches = sig.watches || []
  const incidents = sig.incidents || []
  const executions = sig.executions || []
  const suggestions = sig.suggestions || []
  const conduit = sig.conduit_events || []
  if (!watches.length && !incidents.length && !executions.length && !suggestions.length && !conduit.length) {
    return '<p class="dim placesEmpty">No watches, cron incidents, executions, or suggestions recorded for this profile.</p>'
  }
  let html = ""
  if (incidents.length) {
    html += '<section class="placesGroup"><h3>Incidents <small class="tag">' + incidents.length + '</small></h3><div class="placesList">' +
      incidents.slice(0, 20).map(inc =>
        '<div class="placesRow sev-error"><div class="row">' + icon("shield") +
        '<b class="clip space">' + esc(inc.job_id || inc.id) + '</b><small class="tag">' + esc(inc.state) + "</small></div>" +
        (inc.error ? '<p class="placesPreview">' + esc(inc.error) + "</p>" : "") +
        '<small class="dim">' + esc([inc.failure_type, fmtTime(inc.last_seen_at)].filter(Boolean).join(" · ")) + "</small></div>"
      ).join("") + "</div></section>"
  }
  if (watches.length) {
    html += '<section class="placesGroup"><h3>Watches <small class="tag">' + watches.length + '</small></h3><div class="placesList">' +
      watches.slice(0, 20).map(w =>
        '<div class="placesRow"><div class="row">' + icon("clock") +
        '<b class="clip space">' + esc(w.job_name || w.job_id) + '</b><small class="tag">' + esc(w.health) + "</small></div>" +
        (w.summary ? '<p class="placesPreview">' + esc(w.summary) + "</p>" : "") +
        (w.last_run_at ? '<small class="dim">' + esc(fmtTime(w.last_run_at)) + "</small>" : "") + "</div>"
      ).join("") + "</div></section>"
  }
  if (suggestions.length) {
    html += '<section class="placesGroup"><h3>Suggestions <small class="tag">' + suggestions.length + '</small></h3><div class="placesList">' +
      suggestions.map(sug =>
        '<div class="placesRow"><div class="row">' + icon("spark") +
        '<b class="clip space">' + esc(sug.title) + '</b><small class="tag">' + esc(sug.source) + "</small></div>" +
        (sug.description ? '<p class="placesPreview">' + esc(sug.description) + "</p>" : "") + "</div>"
      ).join("") + "</div></section>"
  }
  if (executions.length) {
    html += '<section class="placesGroup"><h3>Recent executions <small class="tag">' + executions.length + '</small></h3><div class="placesList">' +
      executions.slice(0, 15).map(ex =>
        '<div class="placesRow"><div class="row">' + icon("term") +
        '<b class="clip space">' + esc(ex.job_id || ex.execution_id) + '</b><small class="tag">' + esc(ex.status || "run") + "</small></div>" +
        (ex.error ? '<p class="placesPreview">' + esc(ex.error) + "</p>" : "") +
        '<small class="dim">' + esc([ex.source, fmtTime(ex.ended_at || ex.started_at)].filter(Boolean).join(" · ")) + "</small></div>"
      ).join("") + "</div></section>"
  }
  if (conduit.length) {
    html += '<section class="placesGroup"><h3>Conduit events <small class="tag">' + conduit.length + '</small></h3><div class="placesList">' +
      conduit.slice(0, 15).map(ev =>
        '<div class="placesRow"><div class="row">' + icon("inbox") +
        '<b class="clip space">' + esc(ev.title || ev.kind || ev.id) + '</b><small class="dim">' + esc(ev.device) + "</small></div>" +
        (ev.text ? '<p class="placesPreview">' + esc(ev.text) + "</p>" : "") + "</div>"
      ).join("") + "</div></section>"
  }
  return html
}

function renderInbox(data) {
  const inbox = data?.inbox || {}
  const items = inbox.items || []
  const note = inbox.read_only_fallback
    ? '<p class="dim">Showing local read-only SQLite cron inbox fallback.</p>'
    : ""
  if (!items.length) return note + '<p class="dim placesEmpty">Cron inbox is empty for this profile.</p>'
  return note + '<div class="placesList">' +
    items.map(item =>
      '<div class="placesRow' + (item.unread ? " unread" : "") + '"><div class="row">' +
      icon("inbox") + '<b class="clip space">' + esc(item.job_name || item.session_id) + "</b>" +
      (item.unread ? '<small class="tag">Unread</small>' : "") +
      '<small class="dim">' + esc(fmtTime(item.delivered_at)) + "</small></div>" +
      (item.preview ? '<p class="placesPreview">' + esc(item.preview) + "</p>" : "") + "</div>"
    ).join("") + "</div>"
}

function renderArtifacts(data) {
  const items = data?.artifacts || []
  if (!items.length) return '<p class="dim placesEmpty">No cross-session artifacts recorded for this profile.</p>'
  return '<div class="placesList">' +
    items.map(art =>
      '<div class="placesRow"><div class="row">' + icon("file") +
      '<b class="clip space">' + esc(art.title || art.id) + '</b><small class="tag">' + esc(art.kind.replaceAll("_", " ")) + "</small></div>" +
      (art.preview_text ? '<pre class="placesCode">' + esc(art.preview_text) + "</pre>" : "") +
      '<small class="dim">' + esc([art.source, art.content_type, fmtTime(art.created_at)].filter(Boolean).join(" · ")) + "</small></div>"
    ).join("") + "</div>"
}

export function placesPage(s) {
  const pl = s.places || {}
  const tab = pl.tab || "board"
  const data = pl.data
  const sigCount = (data?.signals?.incidents?.length || 0) + (data?.signals?.watches?.length || 0) +
    (data?.signals?.suggestions?.length || 0)
  const inboxCount = data?.inbox?.unread_count || data?.inbox?.items?.length || 0
  const artCount = data?.artifacts?.length || 0
  const tabs = [
    ["board", "Work Board"],
    ["signals", "Signals" + (sigCount ? " (" + sigCount + ")" : "")],
    ["inbox", "Cron Inbox" + (inboxCount ? " (" + inboxCount + ")" : "")],
    ["artifacts", "Artifacts" + (artCount ? " (" + artCount + ")" : "")],
  ]
  const body = pl.loading && !data
    ? '<div class="waiting">' + spin + "Loading Places…</div>"
    : pl.error
      ? '<p class="updateError" role="alert">' + esc(pl.error) + "</p>"
      : tab === "signals"
        ? renderSignals(data)
        : tab === "inbox"
          ? renderInbox(data)
          : tab === "artifacts"
            ? renderArtifacts(data)
            : renderWorkBoard(data)
  return '<div class="newpanel placesPane scroll">' +
    '<div class="row"><h2>Places</h2>' +
    '<small class="dim space">' + esc(s.profile) + " · Work Board, Signals, Cron Inbox &amp; Artifacts</small>" +
    ic("placesRefresh", "refresh", "Refresh Places") + "</div>" +
    '<div class="placesTabs row" role="tablist" aria-label="Places sections">' +
    tabs.map(([id, label]) =>
      btn("placesTab:" + id, esc(label), "soft placesTab" + (tab === id ? " sel" : ""), "", false, tab === id)
    ).join("") + "</div>" +
    '<div class="placesBody">' + body + "</div></div>"
}
