// The native picker returns drive, UNC or extended-length paths on Windows.
// Preserve the original selection for Hermes. The adapter validates the directory.
export function isProjectPath(path) {
  if (typeof path !== "string" || path.includes("\0")) return false
  return path.startsWith("/") || /^(?:\\\\\?\\)?[a-z]:[\\/]/i.test(path) ||
    /^\\\\(?:\?\\UNC\\)?[^?./\\][^\\/]*[\\/][^\\/]+/i.test(path)
}

// A fresh draft never inherits a directory from the launching process or a previous chat.
export function projectArgs(c) {
  if (c.info.project === "none") return { project: "none" }
  const cwd = c.info.cwd
  if (c.info.project === "folder" && isProjectPath(cwd))
    return { project: "folder", cwd }
  return null
}

export function chooseProject(c, selection) {
  if (c.id || c.creating || c.pending || c.readOnly)
    throw Error("Start a new conversation to change the project.")
  const target = projectArgs({ info: selection })
  if (!target) throw Error("Choose a project or select No project.")
  if (c.info.project && (target.project !== c.info.project || target.cwd !== c.info.cwd)) c.nextYolo = false
  c.info = { ...c.info, cwd: "", ...target }
}

export function recentProjects(profile, storage, folder = "") {
  const key = "omh.desktop.projects." + profile
  let list = []
  try {
    const saved = JSON.parse(storage.getItem(key) || "[]")
    if (Array.isArray(saved)) list = saved
  } catch {
    // Choosing a folder still works when preference storage is unavailable.
  }
  const paths = [
    ...new Set([folder, ...list].filter(isProjectPath)),
  ].slice(0, 8)
  if (folder) {
    try {
      storage.setItem(key, JSON.stringify(paths))
    } catch {
      /* In-memory recents only. */
    }
  }
  return paths
}

// Snapshot the choices on open so a session refresh cannot change a row's target.
export function projectFolders(s) {
  const folders = new Set()
  const add = path => {
    if (folders.size < 8 && isProjectPath(path)) folders.add(path)
  }
  add(projectArgs(s.c)?.cwd)
  for (const path of s.recents || []) add(path)
  for (const row of s.sessions || []) {
    if (folders.size === 8) break
    // A history import can refer to a private workspace under another home.
    if (row.project === "folder" && row.resumable !== false &&
        !/[\\/]dev\.ohmyhermes\.desktop[\\/]Workspaces[\\/]chat-/i.test(row.cwd)) add(row.cwd)
  }
  return [...folders]
}

// Delay route changes until the first send. Browsing models must not allocate a session.
export function stageRoute(c, choice) {
  if (choice.effort) {
    c.nextEffort = choice
    c.info = { ...c.info, reasoning_effort: choice.effort, reasoning_effort_wire: "" }
  } else {
    c.nextModel = choice
    c.info = { ...c.info, ...choice }
  }
}
