import { esc, icon } from "./art.js"

const monitor = '<svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4"/></svg>'
const storageKey = profile => "omh.gateway.hosts.v1." + (profile || "default")
export const validMachine = value => typeof value === "string" && /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$/.test(value)

export function savedMachines(profile) {
  try {
    const list = JSON.parse(localStorage.getItem(storageKey(profile)))
    return Array.isArray(list) ? [...new Set(list.filter(validMachine))].slice(0, 32) : []
  } catch { return [] }
}

export function saveMachines(profile, list) {
  try {
    localStorage.setItem(storageKey(profile), JSON.stringify(list))
    return true
  } catch { return false }
}

export function machineButton(g) {
  const name = g.alias || "This computer"
  return `<button class="gw-machine" data-gw="machines" title="Switch machine · ${esc(name)}" aria-label="Machines · ${esc(name)}">
    ${monitor}<span class="clip">${esc(name)}</span>${icon("down")}</button>`
}

export function machineStrip(g) {
  const choice = alias => `<button data-gw="switchMachine" data-key="${esc(alias)}" aria-pressed="${alias === (g.alias || "")}"
    title="${esc(alias || "This computer")}">${alias ? icon("term") : monitor}<span class="clip">${esc(alias || "This computer")}</span></button>`
  return `<div class="gw-machines" role="group" aria-label="Machines">
    <div>${["", ...(g.machines || [])].map(choice).join("")}</div>
    <button data-gw="machines" data-key="add">${icon("plus")}Add machine</button></div>`
}

function machineList(g) {
  return ["", ...g.machines].map(alias => {
    const label = esc(alias || "This computer")
    const selected = alias === g.alias
    return `<div class="gwm-row">
      <button type="button" data-host="${esc(alias)}" aria-pressed="${selected}">
        ${alias ? icon("term") : monitor}<span class="clip" title="${label}">${label}</span>
        <small>${alias ? "SSH · Read only" : "Local"}</small>${selected ? icon("tick") : icon("right")}</button>
      ${alias ? `<button type="button" data-forget="${esc(alias)}" title="Forget ${label}" aria-label="Forget ${label}">${icon("x")}</button>` : ""}
    </div>`
  }).join("")
}

export function machineDialog(root, g, {connect, forget, add, closed}) {
  const box = document.createElement("dialog")
  box.className = "gw-confirm gwm"
  box.setAttribute("aria-label", "Gateway machines")
  box.innerHTML = `<header><h2>Machines</h2><button aria-label="Close machines" type="button" data-dismiss>${icon("x")}</button></header>
    <section>${machineList(g)}</section>
    <form><label for="gw-alias">Add machine</label>
    <p>Use a trusted SSH host with OMH installed. Desktop reads its bots, conversations, files and usage over SSH. Only the host name is saved.</p>
    <div><input id="gw-alias" required maxlength="128" placeholder="SSH alias or hostname" autocomplete="off" autocapitalize="none" spellcheck="false">
      <button type="submit">Connect</button></div>
    <small>Uses your SSH configuration and an existing trusted host key. No password prompts.</small></form>`
  root.append(box)
  const input = box.querySelector("input")
  const select = alias => { box.close(); void connect(alias) }
  box.onclick = e => {
    e.stopPropagation()
    const button = e.target.closest("button")
    if (!button) return
    const {host, forget: alias, dismiss} = button.dataset
    if (dismiss != null) return box.close()
    if (host != null) return select(host)
    if (alias) {
      const selected = alias === g.alias
      forget(alias)
      if (selected) return select("")
      box.querySelector("section").innerHTML = machineList(g)
      input.focus()
    }
  }
  input.oninput = () => input.setCustomValidity("")
  box.querySelector("form").onsubmit = e => {
    e.preventDefault()
    const alias = input.value.trim()
    if (!validMachine(alias) || (g.machines.length >= 32 && !g.machines.includes(alias))) {
      input.setCustomValidity(validMachine(alias) ? "Forget another machine first." :
        "Enter the SSH host only. Configure the username and port in your SSH config.")
      input.reportValidity()
      return
    }
    select(alias)
  }
  box.onclose = () => { box.remove(); closed() }
  box.showModal()
  if (add || !g.machines.length) input.focus()
  else box.querySelector('[aria-pressed="true"]')?.focus()
  return box
}
