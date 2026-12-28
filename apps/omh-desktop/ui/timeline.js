import { esc } from "./art.js"

const phases = {
  armed: "Ready", active: "Round started", waiting: "Waiting for next round",
  paused: "Paused", done: "Completed", stopped: "Stopped",
}

function duration(total) {
  if (!Number.isFinite(total) || total < 0) return ""
  const t = Math.floor(total)
  const hours = Math.floor(t / 3600)
  const minutes = Math.floor(t / 60) % 60
  return (hours ? hours + "h " : "") + (minutes || hours ? minutes + "m " : "") + t % 60 + "s"
}

function costText(cost) {
  if (!Number.isFinite(cost?.usd) || cost.usd < 0) return "Not recorded"
  return (cost.partial ? "≥ " : "") + (cost.estimated ? "~" : "") + "$" + cost.usd.toFixed(4)
}

export function persistentDetails(goal) {
  if (!goal) return '<p class="muted">No active goal in this conversation.</p>'
  const rounds = goal.rounds ?? goal.turns
  const limit = goal.max_rounds ?? goal.max_turns
  const elapsed = duration(goal.status === "running" || goal.state === "paused"
    ? goal.elapsed_seconds : goal.duration_seconds)
  const cost = goal.session_cost
  const budget = goal.spend_limit
  const metrics = [
    ["Rounds", rounds == null ? "" : rounds + (limit ? " of " + limit : ""), goal.progress],
    ["Elapsed", elapsed, goal.max_seconds ? "Limit " + duration(goal.max_seconds) : ""],
    ["Session cost", costText(cost), Number.isFinite(budget) ? "Limit $" + budget :
      cost?.partial ? "Partial records" : cost?.estimated ? "Estimate" : "Includes child runs"],
  ].filter(([, value]) => value)
  const timeline = goal.timeline || []
  const current = phases[goal.state] || goal.status || "Unknown"
  return '<section class="goalLog"><header class="row"><b>' + esc(current) +
    '</b><span class="end">' + esc(goal.strategy || "") + '</span></header><h3>' +
    esc(goal.objective || goal.title || "") + '</h3><div class="goalStats">' + metrics.map(([label, val, note]) =>
      '<div><span>' + label + '</span><strong>' + esc(val) + '</strong><small>' + esc(note || "") + '</small></div>'
    ).join("") + '</div><div class="goalNote">Session cost counts recorded usage before and during this goal.</div>' +
    (goal.review ? '<div class="row goalReview">Review <span>' + esc(goal.review) + '</span></div>' : "") +
    (goal.reason ? '<p>' + esc(goal.reason) + '</p>' : "") +
    (goal.wait_seconds > 0 ? '<p>Next check in ' + duration(goal.wait_seconds) + '</p>' : "") +
    (timeline.length ? '<h4>Progress</h4><ol>' + timeline.map((event, index) => {
      const prev = timeline[index - 1]
      const label = event.state === "active" && prev?.round === event.round && prev.state === "active"
        ? "Progress recorded" : phases[event.state] || "Checkpoint"
      return '<li class="row"><time>+' + duration(event.elapsed) + '</time><b>' + label +
        '</b><span class="end">Round ' + esc(event.round) + ' · ' + esc(event.steps) +
        (event.steps === 1 ? ' step' : ' steps') +
        (event.cost ? ' · ' + costText(event.cost) : "") + '</span></li>'
    }).join("") + "</ol>" : "") +
    (goal.timeline_saved === false ? '<p>History unavailable on disk. Showing this window’s observations.</p>' : "") +
    '</section>'
}
