import { backgrounds, themes, icons } from "./appearance.js"
import { btn, esc, icon, wing } from "./art.js"

function toggle(key, label, enabled) {
  return btn("look-" + key, label + '<i class="settingSwitch' + (enabled ? " active" : "") +
    '" aria-hidden="true"></i>', "look-toggle", label, false, enabled)
}

function schemeGrid(a) {
  const items = Object.entries(themes).map(([key, [label]]) => {
    const selected = key === a.resolved
    const preview = `<span class="scheme-window" data-palette="${key}" aria-hidden="true">
      <span class="scheme-side"><i></i><i></i><i></i></span>
      <span class="scheme-main"><span><i></i><i></i></span><b></b><b></b><i>${icon("arrow")}</i></span>
      </span><span class="scheme-name">${label}${selected ? icon("tick") : ""}</span>`
    return btn("look-theme:" + key, preview, "scheme-item", label + " theme", false, selected)
  })
  return `<section class="look-section"><div class="look-title"><h3>Theme</h3>
    ${toggle("system","Follow system",a.theme === "system")}</div>
    <div class="scheme-grid" role="group" aria-label="Color themes">${items.join("")}</div></section>`
}

function dockGrid(a) {
  const items = Object.entries(icons).map(([key, label]) => {
    const preview = `<span><img src="./assets/appearance/${key}.svg" alt="" draggable="false"></span>${label}`
    return btn("look-icon:" + key, preview, "dock-item", label + " Dock icon", false, key === a.resolvedIcon)
  })
  return `<section class="look-section"><div class="look-title"><h3>Dock icon</h3>
    ${toggle("match","Match theme",a.icon === "match")}</div>
    <div class="dock-grid" role="group" aria-label="Dock icons">${items.join("")}</div></section>`
}

export function wallLayer(home = false) {
  return `<div aria-hidden="true" class="wall-layer ${home ? "wall-home" : "wall-thread"}"><i></i></div>`
}

function adjust(a,key,name,max,unit) {
  return `<label class="look-adjust"><span>${name}</span>
    <input type="range" data-adjust="${key}" id="look-${key}" aria-label="${name}" min="0" max="${max}" step="1" value="${a[key]}">
    <output for="look-${key}">${a[key]}${unit}</output></label>`
}

function scene(a, mac) {
  const photo = a.background === "photo"
  const list = Object.entries(backgrounds).filter(([key]) => mac || key !== "photo").map(([key, label]) => {
    const selected = key === a.background
    return btn("look-background:" + key, (key === "photo" ? icon("photo") : "") + label, "",
      label + " background", a.loading, selected)
  }).join("")
  const tools = !mac ? "" : `<div class="look-image-tools">
    ${btn("look-photo:pick", icon("photo") + (a.loading ? "Reading photo…" : a.savedPhoto ? "Change photo…" : "Choose photo…"),
      "look-upload", "", a.loading)}
    ${a.savedPhoto ? btn("look-photo:clear","Remove photo","look-remove","Remove the saved copy",a.loading) :
      "<small>Stored on this Mac</small>"}</div>`
  const crop = !photo ? "" : `<div class="look-selects">
    <label>Size<select id="look-fit" data-look="fit" aria-label="Photo size">
    <option value="cover" ${a.fit === "cover" ? "selected" : ""}>Fill</option>
    <option value="contain" ${a.fit === "contain" ? "selected" : ""}>Fit</option></select></label>
    <label>Align<select id="look-position" data-look="position" aria-label="Photo alignment">
    ${["center","top","bottom","left","right"].map(p =>
      `<option value="${p}" ${p === a.position ? "selected" : ""}>${p[0].toUpperCase() + p.slice(1)}</option>`).join("")}
    </select></label></div>`
  const swatch = a.background === "solid" ? `<label class="look-color">Background color
    <span class="mono">${esc(a.tint)}</span><input type="color" data-adjust="tint" id="look-tint" value="${esc(a.tint)}"></label>` : ""
  return `<section class="look-section"><div class="look-title"><h3>Chat background</h3>
    ${toggle("homeOnly","New chats only",a.homeOnly)}</div>
    <div class="look-scene">
      <div class="wall-preview" aria-label="New chat preview">${wallLayer(true)}
        <div class="wall-sample"><div class="wall-eyes"><i></i><i></i></div>
        <div class="wall-logo">${wing}<span>Oh-My-Hermes</span>${wing}</div>
        <div class="wall-sample-input">${icon("plus")}<i></i>${icon("arrow")}</div></div>
      </div>
      <div class="look-options">
        <div class="wall-options" role="group" aria-label="Background style">${list}</div>
        ${swatch}
        ${a.background === "plain" ? "" : adjust(a, "strength", "Intensity", 100, "%")}
        ${photo ? adjust(a, "blur", "Blur", 32, " px") : ""}
        ${crop}${tools}
      </div>
    </div></section>`
}

export function appearancePage(s) {
  const a = s.appearance
  return `<div class="appearancePane scroll"><div class="look-body">
    <header class="look-head"><h2>Appearance</h2>
    ${btn("look-reset",icon("refresh") + "Restore defaults","look-reset","Restore appearance defaults",a.loading)}</header>
    ${schemeGrid(a)}${s.setupAvailable ? dockGrid(a) : ""}${scene(a,s.setupAvailable)}
    </div></div>`
}
