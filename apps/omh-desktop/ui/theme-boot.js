// Apply the saved scheme before the first WebKit paint, including cold starts.
// Appearance validates the complete preference record when its module loads.
try {
  const { theme } = JSON.parse(localStorage.getItem("omh.desktop.appearance.v1") || "{}")
  document.documentElement.dataset.palette = theme === "system"
    ? matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"
    : theme || "dark"
} catch {
  document.documentElement.dataset.palette = "dark"
}
