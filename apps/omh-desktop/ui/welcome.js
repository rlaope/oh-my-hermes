import { brand, btn, esc, icon, mini, spin } from "./art.js"
import { mark } from "./render.js"
import { modelLabel } from "./modelLabel.js"

// Native setup offers fixed operations only. An arbitrary bridge error must never
// look like a missing installation or invite someone to reinstall over it.
export function setupStep(s) {
  if (s.connected || !s.setupAvailable) return null
  const p = s.env?.profiles.find(p => p.name === s.profile)
  if (s.missingRuntime || s.env?.hermes === false) return {
    mode: "install", title: "Set up on this Mac", action: "Install Oh-My-Hermes",
    text: "Use the official installer to add OMH and any missing Hermes components.",
    consent: "Terminal will download and install or update OMH for your account. It can also install Hermes Agent if missing and guide you through model setup. Return here when it finishes.",
  }
  if (!p || !s.env.hermes) return null
  if (!p.configured) return {
    mode: "configure", title: "Set up Hermes", action: "Set up Hermes Agent",
    text: "Connect a model to your Hermes profile to start chatting.",
    consent: "Hermes setup will open in Terminal for the “" + s.profile + "” profile. Choose your provider and sign in there, then return to the app.",
  }
  if (!p.omh) return {
    mode: "connect", title: "Connect your profile", action: "Enable Oh-My-Hermes",
    text: "Your Hermes profile is ready for the OMH plugin.",
    consent: "Terminal will run OMH setup for the “" + s.profile + "” profile and install its plugin and skills. Return here when setup finishes.",
  }
  return null
}

function row(i, name, value, state = "") {
  return '<div class="row">' + icon(i) + name + '<span class="end clip ' +
    state + '">' + esc(value) + "</span></div>"
}

export function intro(s) {
  const p = s.env?.profiles.find(p => p.name === s.profile)
  const step = setupStep(s)
  const manual = !s.setupAvailable && (s.missingRuntime || s.env?.hermes === false || (p && (!p.configured || !p.omh)))
  const waiting = s.setupOpened && step?.mode === s.setupOpened
  const title = waiting ? "Finish setup in Terminal" : step?.title || "Open Oh-My-Hermes"
  const text = manual ? "Install Hermes Agent and OMH, then run omh setup in a terminal and check again." :
    waiting ? "When the installer finishes, check this Mac again." :
    step?.text || "Use the profiles and models already set up on this computer."
  const shell = '<div class="intro scroll"><div class="drag" data-tauri-drag-region></div>' + brand()
  if (s.busy) return shell + '<div class="waiting" role="status">' + spin + esc(s.busy) + "</div></div>"
  const status = s.missingRuntime ?
    row("spark", "Oh-My-Hermes", "Not installed") + row("stack", "Hermes Agent", "Install if needed") :
    s.env ? row("stack", "Hermes Agent", s.env.hermes ? "Detected" : "Not found", s.env.hermes ? "green" : "amber") +
      row("spark", "Oh-My-Hermes", p?.omh ? "Plugin detected" : "Setup needed", p?.omh ? "green" : "amber") +
      btn("profiles", icon("agents") + 'Profile<span class="end clip">' + esc(s.profile) + "</span>" + mini(), "row") +
      (p?.model ? '<div class="row">' + icon("box") + 'Default model<span class="end row clip">' +
        mark(p.model, p.provider) + esc(modelLabel(p.model)) + "</span></div>" : "") : ""
  const primary = manual || waiting || (!s.env && !step)
    ? btn("retry", icon("refresh") + "Check again", "primary")
    : step ? btn("setup", step.action + icon("right"), "primary")
    : btn("connect", "Continue " + icon("right"), "primary")
  const retry = step ? waiting ? btn("setup", "Reopen Terminal", "historyLink") :
    btn("retry", "Check again", "historyLink") : ""
  return shell + '<div class="introbox"><h1>' + title + "</h1><p>" + text + "</p>" +
    (status ? '<div class="introcard line">' + status + "</div>" : "") +
    (s.error ? '<p class="error" role="alert">' + esc(s.error) + "</p>" : "") +
    primary + '<div class="setupLinks">' + retry + (manual ? btn("installGuide", "Installation guide", "historyLink") : "") +
    (s.env ? btn("offline", "Browse local history", "historyLink") : "") +
    "</div></div></div>"
}
