import { btn, esc, icon } from "./art.js"
import { recoveryLabel } from "./turnRecovery.js"

// Keys include the session and request, so a cancellation cannot redirect a click.
export function attentionItems(s) {
  const liveIds = new Set()
  const items = []
  for (const live of s.open || []) {
    if (live.readOnly || !live.id) continue
    liveIds.add(live.id)
    liveIds.add(live.stored)
    const recovery = recoveryLabel(live)
    if (recovery) items.push({ key: encodeURIComponent(JSON.stringify([live.id, "recovery", true])),
      live, card: null, session: null, recovery })
    for (const card of live.decisions || []) {
      const key = encodeURIComponent(JSON.stringify([live.id, card.request_id]))
      items.push({ key, live, card, session: null })
    }
  }
  for (const session of s.sessions || []) {
    if (!liveIds.has(session.id) && (session.needs_you || session.status === "waiting"))
      items.push({ key: encodeURIComponent(JSON.stringify([session.id])), live: null, card: null, session })
  }
  return items
}

export function attentionPanel(s) {
  const items = attentionItems(s)
  if (!items.length)
    return '<div class="emptyInbox">' + icon("done") + '<strong>All caught up</strong>' +
      '<span>Approvals, interviews and interrupted turns appear here for this profile.</span></div>'
  return '<div class="requests">' + items.map(({ live, card, session, key, recovery }) => {
    const isInterview = card?.kind === "clarify"
    const label = recovery || (!card ? "Waiting" : isInterview ? "Interview" : "Approval")
    const count = card?.questions?.length
    const subject = live?.title || session?.title || live?.info?.title ||
      live?.messages?.find(m => m.role === "user")?.text || "Conversation"
    const path = live?.info?.cwd || session?.cwd
    const folder = path?.split(/[\\/]/).filter(Boolean).pop()
    const disabled = live?.gap || card?.sending || session?.resumable === false
    const text = live?.gap ? "Reconnect to review this request" : card?.sending ? "Sending answer…" :
      disabled ? "Review in the original client" : recovery ? "Check the last turn and review recovery options" :
      card?.prompt || "Open to check the current request"
    return btn("openRequest:" + key,
      icon(!card ? "clock" : isInterview ? "chat" : "shield") +
      '<span class="requestText"><span class="row"><b>' + label + (count > 1 ? " · " + count : "") +
      '</b><span class="clip">' + esc(String(subject).slice(0, 120)) + '</span>' +
      (folder ? '<span class="clip end">' + esc(folder) + '</span>' : "") +
      '</span><span class="requestPrompt">' + esc(String(text).slice(0, 260)) + '</span></span>' +
      (disabled ? "" : icon("right")), "requestRow listitem", "", !!disabled)
  }).join("") + "</div>"
}
