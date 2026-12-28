import { btn, esc, icon, spin } from "./art.js"
import { allChats } from "./tabs.js"

const labels = { both: "Update both", hermes: "Update Hermes", omh: "Update OMH" }
const reconnect = "Desktop reconnects automatically. Shared gateways keep running and may need a restart later."

const offlineNotice = "Offline history cannot check active work. Verify your sessions are idle before updating. Desktop will reopen local history."

function activeChat(c) {
  const { dag, persistent, background } = c.tasks || {}
  return c.running || c.pending || c.creating || c.pasting || c.decisions?.length || c.activeAgents?.size ||
    dag?.status === "running" || dag?.nodes?.some(node => node.status === "running") ||
    ["running", "armed"].includes(persistent?.status) ||
    background?.some(task => task.status === "running" || task.kanban_status === "running")
}

function updateBlock(s) {
  if (s.updating) return "An update is already in progress."
  if (s.restoring) return "Wait for Desktop to reconnect before updating."
  if (!s.connected) return "Open a profile before updating."
  if (s.busy || s.routing?.pending) return "Wait for the current operation to finish before updating."
  if (allChats(s).some(activeChat) || s.sessions?.some(row => row.active || row.running || row.needs_you))
    return "Finish active work and answer pending requests before updating."
  return ""
}

function versionRow(s, target, title, version, disabled) {
  const step = s.updateSteps?.find(item => item.target === target)
  const status = s.updating === target ? spin + "Updating…" :
    step?.ok === true ? icon("tick", "green") + "Finished" :
    step?.activated ? icon("refresh", "amber") + "Needs repair" :
    step?.ok === false ? icon("x", "amber") + "Failed" : ""
  return '<div class="versionRow row">' + icon(target === "hermes" ? "box" : "stack") +
    '<div class="space"><b>' + title + '</b><div class="versionNumber mono">' +
    esc(version || "Version unavailable") + '</div></div>' +
    '<span class="updateState row" role="status">' + status + '</span>' +
    btn("update:" + target, labels[target], "soft", "", disabled) + "</div>"
}

export function versionsPage(s) {
  const block = updateBlock(s)
  const drafts = !!s.saveDrafts
  return '<div class="generalPane scroll versionsPane">' +
    '<div class="row"><h2 class="space">Updates &amp; recovery</h2>' +
    btn("update:both", icon("refresh") + labels.both, "primary", "", !!block) + "</div>" +
    '<h3>Installed versions</h3><div class="versionList">' +
    versionRow(s, "hermes", "Hermes Agent", s.env?.hermes_version, !!block) +
    versionRow(s, "omh", "Oh-My-Hermes", s.env?.version, !!block) + "</div>" +
    (s.updateError ? '<p class="updateError" role="alert">' + esc(s.updateError) + "</p>" : "") +
    (block && !s.updating ? '<p class="updateHold" role="status">' + block + "</p>" : "") +
    '<p>Choose <b>Update both</b> to run <code>hermes update</code> followed by <code>omh update</code>. ' + (s.offline ? offlineNotice : reconnect) + "</p>" +
    '<h3>Recovery</h3>' +
    btn("toggleDrafts", icon("file") + 'Keep drafts after quitting<span class="end">' +
      (drafts ? "On" : "Off") + '</span><i aria-hidden="true" class="settingSwitch' +
      (drafts ? " active" : "") + '"></i>', "wide preferenceAction", "Keep drafts after quitting",
      !!(s.restoring || s.updating || s.offline), drafts) +
    '<p>Desktop saves open session IDs to reopen tabs automatically. Turn this on to save unsent text ' +
    'in plaintext on this device for this profile. Attachments are never saved and drafts are never sent automatically.</p></div>'
}

export function requestUpdate(s, target, { confirmAction, render, notify, invoke, recover }) {
  if (typeof target !== "string" || !Object.hasOwn(labels, target)) return notify("Choose Hermes, OMH, or both.")
  const block = updateBlock(s)
  if (block) return notify(block)
  const offline = !!s.offline
  const epoch = s.epoch
  const profile = s.profile
  const order = target === "both" ? ["hermes", "omh"] : [target]
  const command = order.map(tool => tool + " update").join(", then ")
  const label = labels[target]
  let used = false
  return confirmAction(label + "?", "Run " + command + " for the installed tools on this device?\n\n" +
    (offline ? offlineNotice : reconnect), label, async () => {
      if (used) return
      used = true
      if (epoch !== s.epoch || profile !== s.profile || offline !== !!s.offline) return notify("The connection changed. Review the update again.")
      const blocked = updateBlock(s)
      if (blocked) return notify(blocked)
      s.updating = order[0]
      s.updateSteps = []
      s.updateError = ""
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
        if (s.restoring || s.updateSteps.some(step => step.ok === true || step.activated === true)) {
          try {
            await recover(true)
          } catch (error) {
            s.updateError = [s.updateError, error?.message || String(error)].filter(Boolean).join(" ")
          }
        }
        render()
        if (s.updateError && s.page !== "versions") notify(s.updateError)
      }
    })
}
