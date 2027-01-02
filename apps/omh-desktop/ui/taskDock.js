// The task view above the composer belongs to unfinished work. Once everything
// is done it folds, rests for a moment, then leaves by itself. The next prompt
// dismisses it at once. Nothing is deleted: the tasks button brings it back.
//
// c.dock: undefined = not looked at yet, null = on show, "gone" = dismissed,
// { rest } / { leave } = timestamps of the pending step.
export const REST = 4000
export const LEAVE = 220

const ended = row => row.status === "completed" || row.status === "cancelled"

export function tasksFinished({ todos, dag } = {}) {
  if (!todos?.length && !dag) return false
  // The adapter keeps sending the session's latest DAG, so a stopped one must
  // not pin later lists. "blocked" is the state that still accepts a repair.
  return (todos || []).every(ended) && (!dag || ["completed", "cancelled", "failed"].includes(dag.status))
}

export const dockOpen = c => !c.collapsed && c.dock !== "gone"

export function dismissTasks(c, now = Date.now()) {
  if (!tasksFinished(c.tasks)) return
  // A list folded away by hand must not hide the next one.
  if (c.collapsed) c.dock = "gone"
  else if (c.dock !== "gone" && !c.dock?.leave) c.dock = { leave: now + LEAVE }
  c.collapsed = false
}

export function toggleTasks(c) {
  if (!dockOpen(c)) showTasks(c)
  else if (tasksFinished(c.tasks)) c.dock = "gone"
  else c.collapsed = true
}

export function showTasks(c) {
  c.collapsed = false
  c.dock = null
  if (tasksFinished(c.tasks)) c.todoOpen = true
}

// Advance to the current step and return the delay until the next one, or 0.
export function syncDock(c, held = false, now = Date.now()) {
  // While disconnected the tasks can be missing. Keep the last decision.
  if (c.gap) return 0
  if (!tasksFinished(c.tasks)) {
    c.dock = null
    return 0
  }
  // A conversation opened with finished work starts without the panel. During
  // a turn, the list may have been finished by that turn, so let it settle.
  if (c.dock === undefined) c.dock = c.running ? null : "gone"
  if (c.dock === "gone") return 0
  if (c.dock?.leave) {
    if (now < c.dock.leave) return c.dock.leave - now
    c.dock = "gone"
    c.todoOpen = undefined
    return 0
  }
  // An opened list, a DAG on view and a failed DAG wait for the next prompt.
  const { todos, dag } = c.tasks
  const reading = c.todoOpen === true || !todos?.length || (dag && (c.tab !== "todos" || dag.status === "failed"))
  if (c.running || c.pending || c.decisions?.length || c.collapsed || reading) {
    c.dock = null
    return 0
  }
  if (!c.dock || held) c.dock = { rest: now + REST }
  if (now < c.dock.rest) return c.dock.rest - now
  c.dock = { leave: now + LEAVE }
  return LEAVE
}
