import { connectZoom } from "./zoom.js"
import { themeMotion } from "./themeMotion.js"

// Device preferences only. Never write an image, a filesystem path or a
// gateway setting to the browser store.
export const themes = {
  dark: ["Dark", "classic"], light: ["Light", "pearl"], rose: ["OMH Rose", "classic"],
  amethyst: ["Amethyst", "amethyst"], black: ["Pure Black", "obsidian"],
  graphite: ["Graphite", "glass"], burgundy: ["Burgundy", "wine"], hermes: ["Hermes Agent", "amber"],
}
export const icons = {
  classic: "Classic", pearl: "Light", glass: "Glass", amethyst: "Violet",
  obsidian: "Obsidian", wine: "Wine", amber: "Gold", tide: "Tide",
}
export const backgrounds = {
  plain: "None", glow: "Aurora", contour: "Contours", dots: "Dots", solid: "Color", photo: "Photo",
}
// AppKit fades text as well as the background. Keep this limit in sync with appearance.m.
export const maxTransparency = 15
export const DEFAULT_FONT_SIZE = 14
export const MIN_FONT_SIZE = 12
export const MAX_FONT_SIZE = 20
export const FONT_SIZE_PRESETS = [12, 13, 14, 15, 16, 18]

const storeKey = "omh.desktop.appearance.v1"
const oneOf = (item, choices, fallback) => typeof item === "string" && choices.includes(item) ? item : fallback
const bound = (value, max, fallback) => Number.isFinite(value) ? Math.min(max, Math.max(0, Math.round(value))) : fallback
const fontBound = (value, fallback = DEFAULT_FONT_SIZE) => {
  const n = Number(value)
  return Number.isFinite(n) && value !== null && value !== "" && typeof value !== "boolean"
    ? Math.min(MAX_FONT_SIZE, Math.max(MIN_FONT_SIZE, Math.round(n)))
    : fallback
}
const color = value => typeof value === "string" && /^#[a-f0-9]{6}$/i.test(value) ? value : "#7646a9"

export function appearanceValues(raw) {
  const v = raw && typeof raw === "object" ? raw : {}
  return {
    theme: oneOf(v.theme, [...Object.keys(themes), "system"], "dark"),
    icon: oneOf(v.icon, [...Object.keys(icons), "match"], "classic"),
    background: oneOf(v.background, Object.keys(backgrounds), "plain"),
    fontSize: fontBound(v.fontSize, DEFAULT_FONT_SIZE),
    transparency: Number.isInteger(v.transparency) && v.transparency >= 0 && v.transparency <= maxTransparency
      ? v.transparency : 0,
    strength: bound(v.strength, 100, 40), blur: bound(v.blur, 32, 0),
    tint: color(v.tint), fit: oneOf(v.fit, ["cover", "contain"], "cover"),
    position: oneOf(v.position, ["top", "center", "bottom", "left", "right"], "center"),
    homeOnly: v.homeOnly === true, savedPhoto: v.savedPhoto === true,
  }
}

// The canvas loops read these cached colors without a style/layout read per frame.
export const pigments = ["#c9a3ff", "#ed8cca", "#76d6ec", "#f3f4f6"]
function readPigments(root) {
  if (!globalThis.getComputedStyle) return
  const style = getComputedStyle(root)
  const names = ["--violet", "--pink", "--cyan", "--ink"]
  names.forEach((name, index) => { pigments[index] = style.getPropertyValue(name).trim() })
}

export function createAppearance({root, system, mac, invoke, notify, redraw, storage}) {
  const shade = themeMotion(root)
  let saved
  try { saved = JSON.parse((storage ?? globalThis.localStorage).getItem(storeKey)) } catch {}
  const state = { ...appearanceValues(saved), resolved: "", loading: false, preview: "new" }
  let hasImage = false, imageJob = 0, warningShown = false, dockBusy = false
  let currentIcon = "classic", pendingSave
  let currentTransparency = 0, windowBusy = false
  if (!mac) state.transparency = 0
  if (!mac && state.background === "photo") state.background = "plain"

  const zoom = connectZoom({state, view:root?.ownerDocument?.defaultView, storage, invoke, redraw, notify})

  function persist() {
    clearTimeout(pendingSave)
    try { (storage ?? globalThis.localStorage).setItem(storeKey, JSON.stringify(appearanceValues(state))) }
    catch {
      if (!warningShown) notify("Appearance changes will last until you quit Desktop. Local storage is unavailable.")
      warningShown = true
    }
  }

  // Coalesce rapid clicks while the previous main-thread icon request is pending.
  async function syncIcon() {
    if (!mac || dockBusy) return
    dockBusy = true
    try {
      while (currentIcon !== state.resolvedIcon) {
        const variant = state.resolvedIcon
        try {
          const result = await invoke("desktop_icon", {variant})
          if (!result?.ok) throw Error()
          currentIcon = variant
        } catch {
          if (variant !== state.resolvedIcon) continue
          state.icon = state.resolvedIcon = currentIcon
          persist()
          notify("Could not change the Dock icon. The previous icon is still selected.")
          redraw()
        }
      }
    } finally { dockBusy = false }
  }

  // A drag can outpace the main thread. Always apply the newest request
  // after the outstanding one settles, including a reset back to opaque.
  async function syncTransparency() {
    if (!mac || windowBusy) return
    windowBusy = true
    try {
      while (currentTransparency !== state.transparency) {
        const transparency = state.transparency
        try {
          const result = await invoke("desktop_transparency", {transparency})
          if (!result?.ok) throw Error()
          currentTransparency = transparency
        } catch {
          if (transparency !== state.transparency) continue
          state.transparency = currentTransparency
          surface()
          persist()
          notify("Could not change window transparency. The previous setting is still in use.")
          redraw()
        }
      }
    } finally { windowBusy = false }
  }

  function surface() {
    if (!root?.style) return
    if (root.dataset) root.dataset.translucent = String(state.transparency > 0)
    root.style.setProperty("--chat-font-size", state.fontSize + "px")
    root.style.setProperty("--window-blend", String(state.transparency / maxTransparency))
    root.style.setProperty("--wall-strength", String(state.strength / 100))
    root.style.setProperty("--wall-blur", state.blur + "px")
    root.style.setProperty("--wall-tint", state.tint)
    root.style.setProperty("--wall-fit", state.fit)
    root.style.setProperty("--wall-position", state.position)
  }

  function apply(refresh = false, origin) {
    const resolved = state.theme === "system" ? (system.matches ? "light" : "dark") : state.theme
    const changed = resolved !== state.resolved
    state.resolved = resolved
    state.resolvedIcon = state.icon === "match" ? themes[resolved][1] : state.icon
    function paint() {
      if (root?.dataset) {
        root.dataset.palette = state.resolved
        root.dataset.wall = state.background
        root.dataset.wallScope = state.homeOnly ? "new" : "all"
      }
      if (changed) readPigments(root)
      surface()
      if (refresh) redraw()
    }
    const painted = refresh && changed ? shade(origin, paint) : paint()
    return Promise.all([syncIcon(), syncTransparency(), painted])
  }

  async function photo(action) {
    if (!mac || state.loading) return
    const job = ++imageJob
    state.loading = true
    redraw()
    try {
      const result = await invoke("desktop_wallpaper", {action})
      if (job !== imageJob || result?.cancelled) return
      if (!result?.ok) throw Error()
      if (action === "clear" || (action === "load" && !result.image)) {
        root.style.removeProperty("--wall-photo")
        hasImage = state.savedPhoto = false
        if (state.background === "photo") state.background = "plain"
        if (action === "load") notify("The saved photo is missing. Choose a new background image.")
      } else {
        const data = result.image
        if (typeof data !== "string" || data.length > 5600000 ||
            !/^data:image\/jpeg;base64,[A-Za-z0-9+/]+={0,2}$/.test(data)) throw Error()
        root.style.setProperty("--wall-photo", 'url("' + data + '")')
        state.savedPhoto = hasImage = true
        state.background = "photo"
      }
      persist()
      void apply()
    } catch (error) {
      if (job !== imageJob) return
      if (action === "load" && state.background === "photo") {
        // Recover once. Keep the saved-copy flag so the person can replace or remove it.
        state.background = "plain"
        persist()
        void apply()
      }
      notify(typeof error === "string" ? error : "Unable to read that background image. Choose another photo.")
    } finally {
      if (job === imageJob) {
        state.loading = false
        redraw()
      }
    }
  }

  function adjust(key, value) {
    if (key === "transparency" && mac) {
      state.transparency = bound(Number(value), maxTransparency, state.transparency)
      void syncTransparency()
    } else if (key === "strength" || key === "blur") {
      const number = Number(value)
      if (!Number.isFinite(number)) return
      state[key] = bound(number, key === "strength" ? 100 : 32, state[key])
    } else if (key === "fontSize") {
      state.fontSize = fontBound(value, state.fontSize)
    } else if (key === "tint") state.tint = color(value)
    else return
    surface()
    // A background session refresh can replace the control before WebKit fires change.
    clearTimeout(pendingSave)
    pendingSave = setTimeout(persist, 150)
  }

  function change(key, value, origin) {
    if (key === "zoom") return zoom(value)
    if (key === "reset") void zoom(100)
    if (key === "preview" && ["new", "thread"].includes(value)) {
      state.preview = value
      redraw()
      return
    }
    if (key === "background" && value === "photo" && !hasImage) return photo(state.savedPhoto ? "load" : "pick")
    if (key === "photo" && ["pick", "clear"].includes(value)) return photo(value)
    if (key === "reset" || key === "background") {
      imageJob++
      state.loading = false
    }
    if (key === "reset") Object.assign(state, appearanceValues({savedPhoto:state.savedPhoto}), {preview:"new"})
    else if (key === "homeOnly") state.homeOnly = !state.homeOnly
    else if (key === "system") state.theme = state.theme === "system" ? state.resolved : "system"
    else if (key === "match") state.icon = state.icon === "match" ? state.resolvedIcon : "match"
    else if (key === "fontSize") {
      state.fontSize = fontBound(value, state.fontSize)
    } else if (["theme", "background", "icon", "fit", "position"].includes(key)) {
      const valid = appearanceValues({...state, [key]:value})[key]
      if (valid !== value) return
      state[key] = value
    } else return
    persist()
    return apply(true, origin)
  }

  system.addEventListener("change", () => {
    if (state.theme !== "system") return
    void apply(true)
  })
  void apply()
  if (state.background === "photo" && mac) void photo("load")
  return {state, change, adjust, persist}
}
