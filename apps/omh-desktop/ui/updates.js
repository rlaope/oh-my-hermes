import { btn, esc, icon, spin } from "./art.js"
import { activeChat, allChats } from "./tabs.js"
import { doctorSection } from "./omhTools.js"

const labels = { both: "Update both", hermes: "Update Hermes", omh: "Update OMH", desktop: "Update Desktop" }
const reconnect = "Desktop reconnects automatically. Shared gateways keep running and may need a restart later."

const offlineNotice = "Offline history cannot check active work. Verify your sessions are idle before updating. Desktop will reopen local history."
const manualDesktop = s => s.setupAvailable === false || s.canUpdateDesktop === false

function updateBlock(s) {
  if (s.restarting || s.gatewayRestarting) return "A restart is already in progress."
  if (s.updating) return "An update is already in progress."
  if (s.restoring) return "Wait for Desktop to reconnect before updating."
  if (!s.connected) return "Open a profile before updating."
  if (s.busy || s.routing?.pending) return "Wait for the current operation to finish before updating."
  if (allChats(s).some(activeChat) || s.sessions?.some(row => row.active || row.running || row.needs_you))
    return "Finish active work and answer pending requests before updating."
  return ""
}

// Offline history and opted-out users retain explicit manual maintenance.
// A failed online check, however, is never an invitation to reinstall.
function updateCandidate(s, target) {
  if (s.updateChecking) return null
  if (target !== "desktop" && (s.offline || s.updateAvailable?.disabled)) return "manual"
  if (target === "desktop" && manualDesktop(s)) return null
  return availableUpdates(s).find(item => item.target === target)?.version || null
}

function versionRow(s, target, title, version, disabled) {
  const step = s.updateSteps?.find(item => item.target === target)
  const newer = availableUpdates(s).find(item => item.target === target)
  const manual = target === "desktop" && newer && manualDesktop(s)
  const unavailable = s.updateCheckError || s.updateAvailable?.unavailable?.includes(target)
  const state = s.updateChecking ? "Checking…" : unavailable ? "Check unavailable" :
    s.updateAvailable && !s.updateAvailable.disabled ? "Up to date" : ""
  const status = s.updating === target ? spin + "Updating…" :
    step?.ok === true ? icon("tick", "green") + "Finished" :
    step?.activated ? icon("refresh", "amber") + "Needs repair" :
    step?.ok === false ? icon("x", "amber") + "Failed" : ""
  return '<div class="versionRow row">' + icon(target === "hermes" ? "box" : "stack") +
    '<div class="space"><b>' + title + '</b><div class="versionNumber mono">' +
    esc(version || "Version unavailable") + (newer ? '<span class="newVersion"> → ' + esc(newer.version) + " available</span>" : "") + '</div></div>' +
    (target === "desktop" ? btn("whatsNew", icon("spark") + "What’s new", "releaseLink") : "") +
    '<span class="updateState row" role="status">' + status + '</span>' +
    (manual ? btn("desktopDownloads", "Downloads" + icon("right"), "soft", "Get Desktop for this computer") :
      updateCandidate(s, target) ? btn("update:" + target, labels[target], "soft", "", disabled) :
        '<span class="updateState">' + state + "</span>") + "</div>"
}

export function versionsPage(s) {
  const block = updateBlock(s)
  const both = updateCandidate(s, "hermes") && updateCandidate(s, "omh")
  const drafts = !!s.saveDrafts
  const recovery = !!s.saveRecovery
  return '<div class="generalPane scroll versionsPane">' +
    '<div class="row"><h2 class="space">Updates &amp; recovery</h2>' +
    btn("checkUpdates", (s.updateChecking ? spin : icon("refresh")) + "Check for updates", "soft", "", !!(s.updateChecking || s.updating || s.offline || s.restoring)) +
    (both ? btn("update:both", labels.both, "primary", "", !!block) : "") + "</div>" +
    '<h3>Installed versions</h3><div class="versionList">' +
    versionRow(s, "hermes", "Hermes Agent", s.env?.hermes_version, !!block) +
    versionRow(s, "omh", "Oh-My-Hermes", s.env?.version, !!block) +
    versionRow(s, "desktop", "Desktop", s.desktopVersion, !!block) + "</div>" +
    updateProgress(s) + checkStatus(s) +
    (s.updateError ? '<p class="updateError" role="alert">' + esc(s.updateError) + "</p>" : "") +
    (block && !s.updating ? '<p class="updateHold" role="status">' + block + "</p>" : "") +
    "<p>" + (both ? 'Choose <b>Update both</b> to run <code>hermes update</code> followed by <code>omh update</code>. ' : "") +
    (s.offline ? offlineNotice : reconnect) + "</p>" +
    '<h3>Recovery</h3>' +
    (s.env?.gateway_restart_pending ? '<p class="updateHold" role="status">Shared gateway restart needed. Hermes may still be using old code.</p>' +
      (s.restartRetry ? btn("cancelGatewayRetry", "Cancel idle restart", "soft") : "") : "") +
    '<div class="restartRow row"><span class="space">' + (s.restartReady ? "Updates are ready. Restart when convenient." : "Reopen your saved conversations after restarting.") + "</span>" +
    btn("restart", icon("refresh") + "Restart Desktop…", "soft", "", !!restartBlock(s)) + "</div>" +
    (restartBlock(s) ? '<p class="updateHold">' + esc(restartBlock(s)) + "</p>" : "") +
    btn("restartShared", "Restart shared gateway…", "soft gatewayRestart", "", !!restartBlock(s, "gateway")) +
    (s.restartError ? '<p class="updateError" role="alert">' + esc(s.restartError) + "</p>" : "") +
    btn("toggleDrafts", icon("file") + 'Keep drafts after quitting<span class="end">' +
      (drafts ? "On" : "Off") + '</span><i aria-hidden="true" class="settingSwitch' +
      (drafts ? " active" : "") + '"></i>', "wide preferenceAction", "Keep drafts after quitting",
      !!(s.restoring || s.updating || s.offline), drafts) +
    '<p>Desktop saves open session IDs to reopen conversations automatically. Turn this on to save unsent text ' +
    'in plaintext on this device for this profile. Attachments are never saved and drafts are never sent automatically.</p>' +
    btn("toggleRecovery", icon("clock") + 'Keep interrupted prompts after quitting<span class="end">' +
      (recovery ? "On" : "Off") + '</span><i aria-hidden="true" class="settingSwitch' +
      (recovery ? " active" : "") + '"></i>', "wide preferenceAction", "Keep interrupted prompts after quitting",
      !!(s.restoring || s.updating || s.offline), recovery) +
    '<p>Save one pending or interrupted prompt per open session in local plaintext for this profile. ' +
    'Prompts over 32,768 characters, attachments and terminal output are excluded. You choose what to resend.</p>' +
    '<h3>Diagnostics</h3>' +
    '<div class="row diagnosticsActions">' +
    btn("showDiagnostics", icon("term") + "View diagnostics log", "soft") +
    btn("copyDiagnostics", icon("copy") + "Copy diagnostics", "soft") +
    '</div><p>Shows Desktop version, platform and redacted adapter logs from this device. No secrets or chat transcripts are included.</p>' +
    doctorSection(s) + '</div>'
}

export function requestUpdate(s, target, { confirmAction, render, notify, invoke, recover, restartPrompt }) {
  if (target === "desktop" && manualDesktop(s))
    return notify("Open Downloads to get Desktop for this computer.")
  if (typeof target !== "string" || !Object.hasOwn(labels, target)) return notify("Choose Hermes, OMH, both, or Desktop.")
  const block = updateBlock(s)
  if (block) return notify(block)
  const offline = !!s.offline
  const epoch = s.epoch
  const profile = s.profile
  const order = target === "both" ? ["hermes", "omh"] : [target]
  const versions = order.map(tool => updateCandidate(s, tool))
  if (versions.includes(null)) return notify("Check for a newer version first.")
  const command = target === "desktop" ? "omh desktop install" : order.map(tool => tool + " update").join(", then ")
  const label = labels[target]
  let used = false
  const advice = offline ? offlineNotice : target === "desktop" ?
    "You’ll choose when to restart Desktop after installation." : reconnect
  return confirmAction(label + "?", "Run " + command + " on this device?\n\n" + advice, label, async () => {
      if (used) return
      used = true
      if (epoch !== s.epoch || profile !== s.profile || offline !== !!s.offline) return notify("The connection changed. Review the update again.")
      const blocked = updateBlock(s)
      if (blocked) return notify(blocked)
      if (order.some((tool, i) => updateCandidate(s, tool) !== versions[i]))
        return notify("Available updates changed. Review the update again.")
      s.updating = order[0]
      s.updateSteps = []
      s.updateError = ""
      s.updateStarted = Date.now()
      s.updateFinished = 0
      s.updatePhase = "Starting update"
      s.restartReady = false
      try {
        render()
        const result = await invoke("desktop_update", { target, confirmed: true })
        if (Array.isArray(result?.steps)) s.updateSteps = result.steps.filter((step, index) =>
          step?.target === order[index] && typeof step?.ok === "boolean")
        const failed = s.updateSteps.find(step => !step.ok)
        if (failed) s.updateError = failed.message || "Update failed."
        else if (s.updateSteps.length !== order.length)
          s.updateError = "Update result incomplete. Check the installed versions before retrying."
      } catch (error) {
        s.updateError = error?.message || String(error)
      } finally {
        s.updating = ""
        s.updatePhase = "Reconnecting to Hermes"
        if (s.restoring || (target !== "desktop" && s.updateSteps.some(step => step.ok === true || step.activated === true))) {
          try {
            await recover(true)
          } catch (error) {
            s.updateError = [s.updateError, error?.message || String(error)].filter(Boolean).join(" ")
          }
        }
        s.updateFinished = Date.now()
        if (!s.updateError && s.updateSteps.length === order.length) {
          if (s.restoring) s.updateError = "Updates finished. Reconnect to Hermes before restarting."
          else {
            s.restartReady = true
            s.restartRuntime = target !== "desktop"
            if (!s.updateAvailable?.disabled) s.updateAvailable = null
            s.updateChecked = 0
          }
        }
        render()
        if (s.updateError && s.page !== "versions") notify(s.updateError)
        if (s.restartReady && !s.modal) restartPrompt?.()
      }
    })
}

const names = { hermes: "Hermes Agent", omh: "OMH", desktop: "Desktop" }
const checkInterval = 60 * 60 * 1000
const versionParts = value => typeof value === "string" && /^v?\d+(?:\.\d+){1,3}$/.test(value)
  ? value.replace(/^v/, "").split(".").map(Number) : null
export function isNewer(latest, installed) {
  const a = versionParts(latest), b = versionParts(installed)
  if (!a || !b || [...a, ...b].some(n => !Number.isSafeInteger(n))) return false
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    if ((a[i] || 0) !== (b[i] || 0)) return (a[i] || 0) > (b[i] || 0)
  }
  return false
}
function installedVersions(s) {
  return { hermes: s.env?.hermes_version, omh: s.env?.version, desktop: s.desktopVersion }
}
export function availableUpdates(s) {
  if (s.updateCheckError || s.updateAvailable?.disabled) return []
  const current = installedVersions(s)
  return Object.keys(names).filter(target => !s.updateAvailable?.unavailable?.includes(target) &&
    isNewer(s.updateAvailable?.[target], current[target]))
    .map(target => ({ target, name: names[target], version: s.updateAvailable[target] }))
}

export function updateNotice(s) {
  if (s.env?.gateway_restart_pending)
    return btn("versions", icon("refresh") + '<i class="updateDot" aria-hidden="true"></i>', "icon sidebarUpdate",
      s.restartRetry ? "Gateway restart waiting for idle" : "Shared gateway restart needed", !!(s.updating || s.restarting || s.restoring))
  const updates = availableUpdates(s)
  if (!updates.length || s.restartReady || s.offline) return ""
  const label = "Update available · " + updates.map(item => item.name + " " + item.version).join(" · ")
  const glyph = icon("download") + '<i class="updateDot" aria-hidden="true"></i>'
  return btn("showUpdatePrompt", glyph, "icon sidebarUpdate", label,
    !!(s.updating || s.restarting || s.restoring))
}

export function showUpdatePrompt(s, actions) {
  if (s.restartReady) return actions.restartPrompt()
  const updates = availableUpdates(s)
  if (!updates.length) return actions.notify("No newer version is available.")
  // Desktop installs separately. "Update both" always means Hermes and OMH.
  const desktop = updates.find(item => item.target === "desktop")
  const selected = desktop ? [desktop] : updates
  const target = selected.length === 2 ? "both" : selected[0].target
  const current = installedVersions(s)
  const rows = selected.map(item => '<div class="row updateRelease"><b class="space">' + item.name +
    '</b><span class="mono">' + esc(current[item.target]) + '</span>' + icon("right") +
    '<strong class="mono">' + esc(item.version) + "</strong></div>").join("")
  const manual = desktop && manualDesktop(s)
  const block = manual ? "" : updateBlock(s)
  const prompt = (title, text, label, confirm) => actions.modal(title,
    rows + '<p class="updateAdvice">' + esc(text) + "</p>" +
    (block ? '<p class="updateHold" role="status">' + esc(block) + "</p>" : "") +
    '<div class="row">' + btn("versions", "All updates", "releaseLink") +
    btn("close", "Later", "soft end") + btn(manual ? "desktopDownloads" : "confirm", label, "primary", "", !!block) +
    "</div>", { updatePrompt: true, confirm })
  if (manual) return prompt("Desktop update available", "Get the latest installer for this computer.", "Downloads")
  if (block) return prompt(labels[target] + "?", "Your current work will stay open.", labels[target])
  return requestUpdate(s, target, {
    ...actions,
    confirmAction: (title, text, label, accept) => prompt(title, text, label, () => {
      const latest = availableUpdates(s)
      if (selected.some(item => !latest.some(next => next.target === item.target && next.version === item.version)) ||
        (desktop && manualDesktop(s))) return actions.notify("Available updates changed. Review the update again.")
      return accept()
    }),
  })
}
export async function checkUpdates(s, { invoke, render, now = Date.now }, refresh = false) {
  if (!s.connected || s.offline || s.updating || s.restoring || s.restarting || s.updateChecking) return
  if (!refresh && s.updateChecked && now() - s.updateChecked < checkInterval) return
  const epoch = s.epoch, profile = s.profile
  const versions = { hermes: s.env?.hermes_version || "", omh: s.env?.version || "" }
  const request = {}
  s.updateCheckRequest = request
  s.updateChecking = true
  s.updateCheckError = ""
  render()
  try {
    const result = await invoke("desktop_check_updates", { refresh, versions })
    if (epoch !== s.epoch || profile !== s.profile || !s.connected || s.offline) return
    if (!result || typeof result !== "object" || Array.isArray(result) ||
      Object.keys(names).some(key => typeof result[key] !== "string") || !Array.isArray(result.unavailable))
      throw Error("Update check unavailable.")
    s.desktopVersion = typeof result.currentDesktop === "string" ? result.currentDesktop : s.desktopVersion
    s.canUpdateDesktop = result.canUpdateDesktop
    s.updateAvailable = Object.fromEntries(Object.keys(names).map(key => [key, typeof result[key] === "string" ? result[key] : ""]))
    if (result.disabled === true) s.updateAvailable.disabled = true
    s.updateAvailable.unavailable = Array.isArray(result.unavailable) ? result.unavailable.filter(key => Object.hasOwn(names, key)) : []
  } catch {
    if (epoch === s.epoch && profile === s.profile) {
      s.updateAvailable = null
      s.updateCheckError = "Could not check for updates. Try again when online."
    }
  } finally {
    if (s.updateCheckRequest === request) s.updateChecking = false
    if (epoch === s.epoch && profile === s.profile) s.updateChecked = now()
    render()
  }
}
function checkStatus(s) {
  if (s.updateAvailable?.disabled) return '<p class="updateCheckResult">Version checks are off in your OMH settings.</p>'
  if (s.updateCheckError) return '<p class="updateHold" role="status">' + esc(s.updateCheckError) + "</p>"
  if (s.updateAvailable?.unavailable?.length) return '<p class="updateCheckResult">Could not check ' +
    s.updateAvailable.unavailable.map(key => names[key]).join(", ") + ". Try Check for updates again.</p>"
  if (s.updateAvailable && !s.updateChecking && !availableUpdates(s).length)
    return '<p class="updateCheckResult">You’re up to date.</p>'
  return ""
}
export function updateProgress(s, now = Date.now()) {
  if (!s.updateStarted) return ""
  const seconds = Math.max(0, Math.floor(((s.updateFinished || now) - s.updateStarted) / 1000))
  const elapsed = seconds < 60 ? seconds + "s" : Math.floor(seconds / 60) + "m " + String(seconds % 60).padStart(2, "0") + "s"
  const phase = s.updating || s.restoring ? s.updatePhase || "Updating " + (names[s.updating] || "installed tools") :
    s.updateError ? "Update needs attention" : "Update finished"
  return '<div class="updateProgress" role="status"><div class="row">' +
    (s.updating || s.restoring ? spin : icon(s.updateError ? "shield" : "tick")) +
    '<span class="space">' + esc(phase) + '</span><span class="mono">' + elapsed + '</span></div>' +
    (s.setupAvailable !== false && s.updating && seconds >= 30 ? '<p>If progress pauses, check for a macOS permission window behind the app.</p>' : "") + "</div>"
}
export function restartBlock(s, scope = "app") {
  const block = updateBlock(s)
  if (block) return block
  if (s.offline) return "Reconnect to Hermes before restarting so current work can be checked."
  if (scope !== "gateway" && allChats(s).some(c => c.draft || c.files?.length))
    return "Send or clear unsent drafts and attachments before restarting Desktop."
  return ""
}
function restartContent(s, gatewayOnly) {
  const scope = gatewayOnly ? "gateway" : s.restartGateway ? "both" : "app"
  const blocked = restartBlock(s, scope)
  return '<p>' + (gatewayOnly ? "Restart the shared Hermes gateway and reconnect this app?" :
    (s.restartReady ? "Update installed. " : "") + "Your saved conversations will reopen. Persistent work may need Resume.") + "</p>" +
    (s.env?.gateway_restart_pending ? '<p class="updateHold">Shared gateway restart needed. If you select it and Hermes reports live work, Desktop will retry only the gateway when idle. Cancel in Settings → Updates.</p>' : "") +
    (!gatewayOnly ? btn("restartGateway", icon(s.restartGateway ? "tick" : "box") +
      '<span class="space">Also restart the shared Hermes gateway</span>', "restartChoice wide",
      "Also restart the shared Hermes gateway", false, !!s.restartGateway) : "") +
    '<p class="restartNote">The gateway can serve other profiles and apps. Busy work blocks its restart. No running task is force-stopped.</p>' +
    (blocked ? '<p class="updateHold" role="status">' + esc(blocked) + "</p>" : "") +
    '<div class="row">' + btn("close", "Later", "soft end") +
    btn("confirm", gatewayOnly ? "Restart gateway" : "Restart Desktop", "primary", "", !!blocked) + "</div>"
}
export function requestRestart(s, { modal, render, notify, invoke, remember, recover }, gatewayOnly = false) {
  s.restartGateway = false
  s.restartError = ""
  const epoch = s.epoch, profile = s.profile
  let used = false
  return modal(gatewayOnly ? "Restart shared gateway?" : "Restart Desktop?", restartContent(s, gatewayOnly), {
    restart: true, gatewayOnly,
    confirm: async () => {
      if (used) return
      used = true
      if (epoch !== s.epoch || profile !== s.profile) return notify("The connection changed. Review the restart again.")
      const scope = gatewayOnly ? "gateway" : s.restartGateway ? "both" : "app"
      const block = restartBlock(s, scope)
      if (block) return notify(block)
      s.restartRetry = null
      await performRestart(s, scope, { render, notify, invoke, remember, recover })
    },
  })
}

async function performRestart(s, scope, { render, notify, invoke, remember, recover }) {
  const epoch = s.epoch, profile = s.profile, marker = s.env?.gateway_restart_pending
  s.restarting = true
  s.restartError = ""
  render()
  try {
    if (scope !== "gateway") remember?.()
    const result = await invoke("desktop_restart", { confirmed: true, scope, profile: profile || "default" })
    if (epoch !== s.epoch || profile !== s.profile) return
    if (result?.busy === true && scope !== "app") {
      if (marker && marker === s.env?.gateway_restart_pending) {
        s.restartRetry = { epoch, profile, marker }
        return notify("Hermes is busy. Desktop will retry the gateway restart when idle.")
      }
      throw Error("Hermes has running work. Try again when idle.")
    }
    if (result?.ok !== true) throw Error(result?.message || "Restart could not be confirmed.")
    if (scope === "gateway") {
      s.restartRuntime = false
      await recover?.(true)
      notify(result.message || "Hermes accepted the gateway restart.")
    }
  } catch (error) {
    s.restartError = error?.message || String(error)
    notify(s.restartError)
  } finally {
    s.restarting = false
    render()
  }
}

// Consent lasts for one update on one connected profile. A detached restart
// being accepted does not prove the fleet has replaced the old processes.
export async function checkRestartDebt(s, actions) {
  const marker = s.env?.gateway_restart_pending
  if (!marker || !s.connected || s.restoring || s.updating || s.restarting || s.checkingRestart) return
  const epoch = s.epoch, profile = s.profile, retry = s.restartRetry
  s.checkingRestart = true
  try {
    const env = await actions.environment()
    if (s.epoch !== epoch || s.profile !== profile || marker !== s.env?.gateway_restart_pending ||
        s.restoring || s.updating || s.restarting || typeof env?.gateway_restart_pending !== "string") return
    if (env.gateway_restart_pending !== marker) {
      s.restartRetry = null
      s.env.gateway_restart_pending = env.gateway_restart_pending
      actions.render()
      return
    }
    if (!retry || retry !== s.restartRetry) return
    if (retry.epoch !== epoch || retry.profile !== profile || retry.marker !== marker) {
      s.restartRetry = null
      actions.render()
      return
    }
    if (s.modal || restartBlock(s, "gateway")) return
    s.restartRetry = null
    await performRestart(s, "gateway", actions)
  } finally {
    s.checkingRestart = false
  }
}
export function toggleRestartGateway(s, render) {
  if (!s.modal?.restart || s.modal.gatewayOnly) return
  s.restartGateway = !s.restartGateway
  s.modal.content = restartContent(s, false)
  render()
}
