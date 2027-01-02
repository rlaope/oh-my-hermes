import { backgrounds, DEFAULT_FONT_SIZE, FONT_SIZE_PRESETS, MAX_FONT_SIZE, MIN_FONT_SIZE, themes, icons, maxTransparency } from "./appearance.js"
import { maxZoom, minZoom } from "./zoom.js"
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

function adjust(a,key,name,max,unit,min = 0) {
  return `<label class="look-adjust"><span>${name}</span>
    <input type="range" data-adjust="${key}" id="look-${key}" aria-label="${name}" min="${min}" max="${max}" step="1" value="${a[key]}">
    <output for="look-${key}">${a[key]}${unit}</output></label>`
}

function zoomSettings({zoom = 100}) {
  const presets = [80, 90, 100, 110, 125].map(n =>
    btn("look-zoom:" + n, n + "%", "soft fontPreset", "Set UI zoom to " + n + "%", false, zoom === n)
  ).join("")
  return `<section class="look-section look-font"><div class="look-title"><h3>UI zoom</h3>
    <small class="dim">Cmd/Ctrl + / − / 0</small></div>
    <div class="font-presets row" role="group" aria-label="UI zoom">
      ${btn("look-zoom:out", "−", "soft fontPreset", "Zoom out", zoom === minZoom)}
      <output aria-label="Current UI zoom">${zoom}%</output>
      ${btn("look-zoom:in", "+", "soft fontPreset", "Zoom in", zoom === maxZoom)}
      ${presets}
    </div></section>`
}

function fontSettings(a) {
  const presets = FONT_SIZE_PRESETS.map(size =>
    btn(
      "look-fontSize:" + size,
      size === DEFAULT_FONT_SIZE ? size + "px (Default)" : size + "px",
      "soft fontPreset" + (a.fontSize === size ? " sel" : ""),
      "Set text size to " + size + "px",
      false,
      a.fontSize === size,
    )
  ).join("")
  return `<section class="look-section look-font"><div class="look-title"><h3>Text size</h3></div>
    ${adjust(a, "fontSize", "Chat & editor font size", MAX_FONT_SIZE, "px", MIN_FONT_SIZE)}
    <div class="font-presets row" role="group" aria-label="Text size presets">${presets}</div></section>`
}

function windowSettings(a) {
  return `<section class="look-section look-window">
    ${adjust(a, "transparency", "Window transparency", maxTransparency, "%")}
    <p class="look-transparency-note">The whole window fades slightly so you can see what’s behind it.</p>
    <p class="look-reduced">Reduce Transparency is on in macOS. Your window stays opaque and chat backgrounds are hidden.</p>
  </section>`
}

function preview(a) {
  const thread = a.preview === "thread"
  const sample = thread
    ? '<div class="wall-sample-thread"><span>How do I change themes?</span><span>Open Settings → Appearance.</span></div>'
    : `<div class="wall-eyes"><i></i><i></i></div>
        <div class="wall-logo">${wing}<span>Oh-My-Hermes</span>${wing}</div>`
  return `<div><div class="wall-preview" aria-label="${thread ? "Conversation" : "New chat"} preview">
      ${wallLayer(!thread)}
      <div class="wall-sample">${sample}
        <div class="wall-sample-input">${icon("plus")}<i></i>${icon("arrow")}</div></div>
    </div>
    <div class="wall-preview-modes" role="group" aria-label="Preview background">
      ${btn("look-preview:new", "New chat", "", "Preview a new chat", false, !thread)}
      ${btn("look-preview:thread", "Conversation", "", "Preview a conversation", false, thread)}
    </div></div>`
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
      ${preview(a)}
      <div class="look-options">
        <div class="wall-options" role="group" aria-label="Background style">${list}</div>
        ${swatch}
        ${a.background === "plain" ? "" : adjust(a, "strength", "Opacity", 100, "%")}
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
    ${schemeGrid(a)}${zoomSettings(a)}${fontSettings(a)}${s.setupAvailable ? windowSettings(a) : ""}${scene(a,s.setupAvailable)}
    ${s.setupAvailable ? dockGrid(a) : ""}
    </div></div>`
}
