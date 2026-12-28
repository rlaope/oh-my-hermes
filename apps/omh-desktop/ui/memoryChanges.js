import { btn, esc, ic, icon, spin } from "./art.js"
import { projectArgs } from "./project.js"

const when = ms => new Date(ms).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "medium" })

function decisions(view) {
  if (view.confirm) {
    const prompt = view.confirm === "restore" ? "Replace " + esc(view.name) + " with this version?" :
      view.confirm === "approve" ? "Save this change to memory?" : "Discard this proposal?"
    return '<div class="memDecide row" role="group" aria-label="Confirm change">' +
      '<span class="space">' + prompt + '</span>' + btn("memoryCancel", "Cancel") +
      btn("memoryConfirm", "Confirm " + view.confirm, "memPrimary") + '</div>'
  }
  if (view.changes === "history")
    return '<div class="memDecide row"><small class="space">A copy of the current file will be kept.</small>' +
      btn("memoryDecide:restore", "Restore version", "memPrimary") + '</div>'
  return '<div class="memDecide row">' +
    (!view.cards[view.index].canApprove ? '<small>Approval unavailable for this change.</small>' : '') +
    btn("memoryDecide:reject", "Reject", "end") +
    btn("memoryDecide:approve", "Approve", "memPrimary", "", !view.cards[view.index].canApprove) + '</div>'
}

function diff(rows) {
  const cell = (text, style) => '<div class="' + style + '" dir="auto">' + esc(text) + '</div>'
  return '<div class="memDiff memBox"><b>Current</b><b>Selected version</b>' +
    rows.map(([tag, before, after]) => tag === "gap" ? '<small>…</small><small>…</small>' :
      cell(before, tag !== "equal" && before ? "memRemoved" : "") +
      cell(after, tag !== "equal" && after ? "memAdded" : "")).join("") + '</div>'
}

function history(view) {
  const result = view.comparison
  if (result) {
    return '<div class="row memFileTitle">' + ic("memoryHistory", "left", "Back to history") +
      '<h3>' + esc(view.name) + '</h3><small class="end">' + when(view.versions[view.index].saved) + '</small></div>' +
      (result.missing ? '<p>The current file is missing. Restoring will recreate it.</p>' : '') +
      (result.identical ? '<p>Identical to your current file.</p>' :
        (result.rows.length ? diff(result.rows) : '<p>Only the file encoding or line endings differ.</p>') +
        decisions(view))
  }
  return '<div class="row memFileTitle"><h3>' + esc(view.name) + ' history</h3>' +
    btn("memoryFile:" + view.name, "View file", "end") + '</div>' +
    '<p>History keeps up to 20 local versions per file. Opening history saves changes. ' +
    'Desktop also saves copies when you approve or restore a change.</p>' +
    (view.versions.length ? view.versions.map((version, i) =>
      btn("memoryCompare:" + i, icon("clock") + '<span class="space">' + when(version.saved) + '</span>' +
        (version.current ? '<small>Current</small>' : '<small>Compare</small>') + icon("right"),
      "memRow memVersion")).join("") : '<p class="memEmpty">No saved versions yet.</p>')
}

function proposal(card) {
  if (card.edits) {
    return '<small>' + (card.background ? 'Background review' : 'Hermes') + ' · ' + esc(card.name) + '</small>' +
      card.edits.map(edit => {
        const text = (label, value, c) => '<div class="memEdit ' + c + '"><small>' + label +
          '</small><div dir="auto">' + esc(value) + '</div></div>'
        return '<div class="memEditHead">' + esc(edit.action) + '</div>' +
          (edit.entry ? text("Original entry", edit.entry, "") : "") +
          (edit.action === "patch" ? text("Replace this text", edit.match, "memRemoved") : "") +
          (edit.action !== "remove" ? text(edit.action === "patch" ? "With" : "Proposed entry", edit.content, "memAdded") : "")
      }).join("")
  }
  const details = [card.subject, card.wing, card.room, ...(card.tags || []),
    card.duplicate && "Duplicate of " + card.duplicate, card.unresolved ? "Unresolved question" : "",
    card.due && "Review due " + card.due, card.expiry && "Expires " + card.expiry]
  return '<small>' + [card.store, card.kind, card.date, card.safety].map(esc).join(" · ") + '</small>' +
    '<p dir="auto">' + esc(card.summary) + '</p><small>' + details.filter(Boolean).map(esc).join(" · ") + '</small>' +
    (card.warning ? '<p class="amber">' + esc(card.warning) + '</p>' : '')
}

function review(view) {
  const card = view.cards[view.index]
  const skipped = view.skipped ? '<p>Not shown here: ' + view.skipped +
    '. Refresh after reviewing these items or check the source queue.</p>' : ""
  if (!card) return skipped + '<p class="memEmpty">' + (view.skipped ? "No reviewable changes." : "No pending changes.") + '</p>'
  return skipped + '<div class="row memTools"><h3>Pending changes</h3><div class="row end memPager">' +
    (view.cards.length > 1 ? ic("memoryPage:prev", "left", "Previous proposal") : '') +
    '<small>' + (view.index + 1) + ' / ' + view.cards.length + '</small>' +
    (view.cards.length > 1 ? ic("memoryPage:next", "right", "Next proposal") : '') + '</div></div>' +
    '<section class="memProposal memBox">' + proposal(card) + '</section>' + decisions(view)
}

export function changesView(panel) {
  const view = panel.file
  const queues = [["hermes", "Hermes"], ["profile", "OMH personal"]]
  if (panel.graph?.project) queues.push(["project", "OMH project"])
  const header = view.changes === "review" ? '<div class="memSegments">' +
    queues.map(([scope, label]) => btn("memoryQueue:" + scope, label, "", "", !!view.saving, view.scope === scope)).join("") +
    '</div>' + (view.scope === "project" ? '<p class="clip">' + esc(panel.graph.project) + '</p>' : '') : ''
  if (view.busy) return header + '<p role="status">' + spin + (view.saving ? ' Saving…' : ' Loading…') + '</p>'
  if (view.error) return header + '<p role="alert">' + esc(view.error) + '</p>' + btn("memoryRefresh", "Refresh")
  return header + (view.changes === "history" ? history(view) : review(view))
}

// The pending body never enters the graph, chat state, persistent UI storage or a URL.
export async function changeAction(s, key, idx, { rpc, render, notify }) {
  const panel = s.memory
  let view = panel.file
  if (view?.saving) return
  if (key === "memoryHistory" && ["USER.md", "MEMORY.md"].includes(view?.name)) {
    view = panel.file = { changes: "history", name: view.name }
  } else if (key === "memoryQueue" && ["hermes", "profile", "project"].includes(idx)) {
    const context = idx === "project" ?
      (s.c.id && !s.c.readOnly ? { session_id: s.c.id } : projectArgs(s.c)) : {}
    view = panel.file = { changes: "review", name: "review", scope: idx, target: { ...context, scope: idx } }
  } else if (!view?.changes || view.busy) return

  if (view.error && key !== "memoryRefresh") return
  if (key === "memoryConfirm" && !view.confirm) return
  const isHistory = view.changes === "history"
  const card = view.cards?.[view.index]
  const version = view.versions?.[view.index]
  if (key === "memoryPage" && card) {
    view.index = (view.index + (idx === "prev" ? -1 : 1) + view.cards.length) % view.cards.length
    view.confirm = ""
    return render()
  }
  if (key === "memoryCancel" || key === "memoryDecide") {
    if (key === "memoryCancel") view.confirm = ""
    else if ((idx === "restore" && version && view.comparison && !view.comparison.identical) ||
             (idx === "approve" && card?.canApprove) || (idx === "reject" && card)) view.confirm = idx
    return render()
  }
  if (!["memoryQueue", "memoryHistory", "memoryRefresh", "memoryCompare", "memoryConfirm"].includes(key)) return
  const epoch = s.epoch, profile = s.profile
  const active = () => s.memory === panel && panel.file === view && s.epoch === epoch &&
    s.profile === profile && s.page === "memory"
  view.busy = true
  view.error = ""
  const decision = view.confirm
  view.confirm = ""
  view.saving = key === "memoryConfirm" && !!decision
  render()
  try {
    if (key === "memoryCompare" && view.versions?.[idx]) {
      view.index = Number(idx)
      const result = await rpc("memory.compare", { name: view.name, version: view.versions[idx].id })
      if (active()) view.comparison = result
      return
    }
    if (view.saving) {
      const result = isHistory ? await rpc("memory.restore", {
        name: view.name, version: version.id, revision: view.comparison.revision, confirmed: true,
      }) : await rpc("memory.review", {
        ...view.target, decision, id: card.id, revision: card.revision, confirmed: true,
      })
      if (!active()) return
      if (isHistory ? !result.restored : result.decision !== decision) throw Error()
      panel.needsRefresh = true
      notify(isHistory ? "Restored " + view.name + "." : decision === "approve" ? "Memory approved." : "Proposal rejected.")
    }
    const data = isHistory ? await rpc("memory.history", { name: view.name }) :
      await rpc("memory.pending", view.target)
    if (active()) Object.assign(view, data, { comparison: null, index: 0 })
  } catch {
    if (active()) view.error = isHistory ?
      "Could not verify this version. Check the current file, profile settings and memory limits, then refresh." :
      "Could not verify the pending changes. Refresh and review the current proposal."
  } finally {
    if (active()) {
      view.saving = view.busy = false
      render()
    }
  }
}
