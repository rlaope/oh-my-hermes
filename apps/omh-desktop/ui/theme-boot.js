// Apply the saved scheme and chat text size before the first WebKit paint, including cold starts.
// Appearance validates the complete preference record when its module loads.
try {
  const { theme, fontSize } = JSON.parse(localStorage.getItem("omh.desktop.appearance.v1") || "{}")
  document.documentElement.dataset.palette = theme === "system"
    ? matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"
    : theme || "dark"
  const size = Number.isInteger(fontSize) && fontSize >= 12 && fontSize <= 20 ? fontSize : 14
  document.documentElement.style?.setProperty?.("--chat-font-size", size + "px")
} catch {
  document.documentElement.dataset.palette = "dark"
  document.documentElement.style?.setProperty?.("--chat-font-size", "14px")
}
