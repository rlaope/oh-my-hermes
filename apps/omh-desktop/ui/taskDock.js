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
  // A failed or blocked DAG can still need a repair, so it stays.
  return (todos || []).every(ended) && (!dag || dag.status === "completed")
}

export const dockOpen = c => !c.collapsed && c.dock !== "gone"

export function dismissTasks(c, now = Date.now()) {
  if (!tasksFinished(c.tasks) || c.dock === "gone" || c.dock?.leave) return
  // A list folded away by hand must not hide the next one.
  c.dock = c.collapsed ? "gone" : { leave: now + LEAVE }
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
  const reading = c.todoOpen === true || !c.tasks.todos?.length || (c.tasks.dag && c.tab !== "todos")
  if (c.running || c.pending || c.gap || c.decisions?.length || c.collapsed || reading) {
    c.dock = null
    return 0
  }
  if (!c.dock || held) c.dock = { rest: now + REST }
  if (now < c.dock.rest) return c.dock.rest - now
  c.dock = { leave: now + LEAVE }
  return LEAVE
}
