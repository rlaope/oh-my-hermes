import { webAddress } from "./links.js"

// Keep programs, typed text, key combinations and selectors in Raw details.
// Never try to determine the current page or the script's effect from code.
const actions = new Map([
  ["capture", ["Capturing screen", "Captured screen"]],
  ["click", ["Clicking", "Clicked"]],
  ["right_click", ["Right-clicking", "Right-clicked"]],
  ["middle_click", ["Middle-clicking", "Middle-clicked"]],
  ["double_click", ["Double-clicking", "Double-clicked"]],
  ["drag", ["Dragging", "Dragged"]],
  ["scroll", ["Scrolling", "Scrolled"]],
  ["type", ["Typing", "Typed"]],
  ["key", ["Pressing a key", "Pressed a key"]],
  ["set_value", ["Setting a control", "Set a control"]],
  ["wait", ["Waiting", "Waited"]],
  ["list_apps", ["Listing apps", "Listed apps"]],
  ["list_windows", ["Listing windows", "Listed windows"]],
  ["focus_app", ["Selecting app", "Selected app"]],
  ["program", ["Running computer script", "Ran computer script"]],
  ["run_steps", ["Running computer steps", "Ran computer steps"]],
  ["elements", ["Reading controls", "Read controls"]],
  ["hover", ["Hovering", "Hovered"]],
  ["open", ["Opening page", "Opened page"]],
  ["close", ["Closing page", "Closed page"]],
  ["read", ["Reading page", "Read page"]],
  ["reload", ["Reloading page", "Reloaded page"]],
  ["back", ["Going back", "Went back"]],
  ["forward", ["Going forward", "Went forward"]],
  ["screenshot", ["Capturing page", "Captured page"]],
  ["script", ["Running browser script", "Ran browser script"]],
])

const browserTools = new Map([
  ["browser_exec", "script"], ["browser_navigate", "open"], ["browser_open", "open"],
  ["browser_click", "click"], ["browser_type", "type"], ["browser_scroll", "scroll"],
  ["browser_press", "key"], ["browser_back", "back"], ["browser_snapshot", "read"],
  ["browser_screenshot", "screenshot"], ["browser_vision", "screenshot"],
  ["open_preview", "open"], ["read_preview", "read"], ["close_preview", "close"],
])

export function screenToolTitle(name) {
  if (typeof name !== "string") return ""
  const tool = name.replace(/^functions\./, "")
  if (tool === "computer_use") return "Computer use"
  if (tool === "drive_preview" || tool === "desktop_preview" || tool === "annotate_preview" ||
      (tool.endsWith("_preview") && browserTools.has(tool))) return "Preview"
  return browserTools.has(tool) ? "Browser" : ""
}

export function computerActivity(name, args) {
  const title = screenToolTitle(name)
  if (!title) return null
  const tool = name.replace(/^functions\./, "")
  const computer = title === "Computer use"
  const action = browserTools.get(tool) || (args.action === "press" ? "key" : args.action)
  const [running, done] = actions.get(action) || (computer ?
    ["Using computer", "Used computer"] : ["Using preview", "Used preview"])
  const app = typeof args.app === "string" && /^[\p{L}\p{N} ._+-]{1,64}$/u.test(args.app) ? args.app : ""
  const subject = computer ? app : webAddress(args.url)?.hostname || ""
  return { glyph: computer ? "keyboard" : "globe", group: computer ? "computer" : "browse", running, done, subject }
}

// Match only a previous capture of the same surface and browser session.
// This identity is internal. Session names may contain confidential text.
export function screenInfo(name, args, action) {
  if (action.group !== "browse" && action.group !== "computer") return null
  const title = screenToolTitle(name)
  return { title, label: action.label, subject: action.subject, session: args.session,
    app: args.app, pid: args.pid, window: args.window_id }
}
