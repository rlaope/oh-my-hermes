// A completion belongs to the observed transition, never a restored checklist.
// A repaint may replace every DOM node, so resume the animation at its real age.
const sparks = new WeakMap()
const paused = (c, tasks) => c.gap || c.readOnly || c.decisions?.length || c.collapsed ||
  tasks.persistent?.status === "paused" || tasks.paused || c.paused || globalThis.document?.hidden
const running = row => row.status === "in_progress"
const duration = 750

export function clearTodoSpark(c) {
  sparks.delete(c)
}

export function settleTodos(c, event, failed) {
  if (failed || event.replay || event.replayed || c.timingLive === false || paused(c, c.tasks))
    return clearTodoSpark(c)
  // A late todo.updated or the next two-second adapter refresh can arrive
  // after message.complete. Only the running list at that instant qualifies.
  if (c.running && c.tasks.todos?.some(running))
    sparks.set(c, { rows: c.tasks.todos, waiting: true, until: performance.now() + 2250 })
}

export function observeTodos(c, next) {
  const before = c.tasks.todos, after = next.todos
  const saved = sparks.get(c)
  sparks.delete(c)
  if (!after?.length || after.length !== before?.length || c.timingLive === false ||
      next.replay || next.replayed || paused(c, c.tasks) || paused(c, next)) return
  const now = performance.now()
  const prior = saved?.rows === before && now < saved.until ? saved : null
  if (!c.running && !prior) return
  const complete = after.every(t => t.status === "completed" || t.status === "cancelled")
  if (!complete && !prior?.waiting) return

  // Hermes can reorder rows, reuse an id, or replace an entire list. A
  // cancellation or deletion is never the last checkmark.
  const remaining = new Map(before.map(t => [t.id, t]))
  let checked = false
  for (const task of after) {
    const old = remaining.get(task.id)
    if (!task.id || !old || !task.content || old.content !== task.content || old.parent !== task.parent) return
    remaining.delete(task.id)
    if (old.status === task.status) continue
    if (task.status !== "completed" || !["pending", "in_progress", "blocked"].includes(old.status)) return
    checked = true
  }
  if (checked && complete && (c.running || prior?.waiting))
    sparks.set(c, { rows: after, waiting: false, until: now + duration })
  else if (prior) sparks.set(c, { ...prior, rows: after })
}

export function todoSpark(c) {
  const todos = c.tasks.todos
  if (!todos?.length || paused(c, c.tasks)) return ""
  const spark = sparks.get(c)
  const now = performance.now()
  const done = spark?.rows === todos && !spark.waiting && now < spark.until
  if (!done && !(c.running && todos.some(running))) return ""
  const delay = done ? duration - (spark.until - now) : now % 2400
  return '<span aria-hidden="true" class="todoSpark' + (done ? ' done' : '') +
    '" style="--todo-delay:-' + Math.floor(delay) + 'ms">' + "<i></i>".repeat(done ? 5 : 3) + "</span>"
}
