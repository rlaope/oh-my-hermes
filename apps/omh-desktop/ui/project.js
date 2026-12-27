// A fresh draft never inherits a directory from the launching process or a previous chat.
export function projectArgs(c) {
  if (c.info.project === "none") return { project: "none" }
  const cwd = c.info.cwd
  if (c.info.project === "folder" && typeof cwd === "string" && cwd.startsWith("/"))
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
    ...new Set([folder, ...list].filter((x) => typeof x === "string" && x.startsWith("/"))),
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
