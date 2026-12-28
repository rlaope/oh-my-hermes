import { esc } from "./art.js"

export function restartTarget(bots, profile) {
  const selected = bots.find(b => b.name === profile)
  const host = bots.find(b => b.name === selected?.host && b.state === "online")
  if (!host?.pid || !host.started) return null
  const members = bots.filter(b => b.host === host.name)
  return {
    profile, name: host.name, pid: host.pid, started: host.started, agents: host.agents, running: host.running,
    names: members.map(b => b.name).sort(),
    connected: members.flatMap(b => b.platforms.filter(p => p.state === "connected").map(p => [b.name, p.name])),
  }
}

export function restartReason(planned, current) {
  if (!planned || !current || current.name !== planned.name || current.started !== planned.started ||
      current.pid !== planned.pid || current.names.join() !== planned.names.join())
    return "The gateway or its profiles changed. Review the restart again."
  if (current.running) return "A restart is already in progress."
  if (current.agents) return "Wait for active agents to finish before restarting."
  return ""
}

export function replaced(target, bots) {
  const next = restartTarget(bots, target.profile)
  return !!next && next.name === target.name && !next.running &&
    (next.pid !== target.pid || next.started > target.started) &&
    target.names.every(n => next.names.includes(n)) &&
    target.connected.every(([name, platform]) =>
      next.connected.some(([n, p]) => name === n && platform === p))
}

export function restartReview(target, block) {
  return `<h2>Restart ${esc(target.name)} gateway?</h2>
    <p>${target.names.length} profile${target.names.length === 1 ? "" : "s"} · ${target.agents} active agents · PID ${target.pid}</p>
    <div class="gw-roster">${target.names.map(n => `<span>${esc(n)}</span>`).join("")}</div>
    <p>These profiles may briefly disconnect. Hermes checks for live work before restarting.</p>
    ${block ? `<p class="gw-warn">${esc(block)}</p>` : ""}
    <div class="gw-line"><button data-gw="cancel">Cancel</button>
    <button data-gw="confirm" class="primary" ${block ? "disabled" : ""}>Restart gateway</button></div>`
}

// Admission is not completion. Wait through disappearance, connection loss
// and partial multiplexer startup until the affected roster is back.
export async function restartAndVerify(target, { read, block, invoke, progress, now = Date.now,
  wait = ms => new Promise(resolve => setTimeout(resolve, ms)) }) {
  const snapshot = await read()
  const current = restartTarget(snapshot.bots, target.profile)
  const reason = restartReason(target, current) || block()
  if (reason) throw Error(reason)
  progress("Requesting restart of " + target.name + "…")
  const result = await invoke("desktop_restart", {scope: "gateway", profile: current.name, confirmed: true})
  if (result?.ok !== true) throw Error(result?.message || "Hermes declined the restart.")
  progress("Waiting for the gateway and its profiles to reconnect…")
  const end = now() + 90000
  while (now() < end) {
    await wait(1200)
    let report
    try { report = await read() } catch { continue }
    if (replaced(target, report.bots) && replaced(current, report.bots)) return report
  }
  throw Error("Restart requested. Recovery is still unconfirmed. Check the gateway and its platforms before retrying.")
}
