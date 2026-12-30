import { recoveryLabel } from "./turnRecovery.js"

// Only stable Hermes session IDs and activity metadata belong in this index.
// Offline transcript handles are random capabilities reissued on every listing.
const stable = (id) => typeof id === "string" && id && !/^history-[0-9a-f]{32}$/.test(id)

export function createInbox(profile, storage) {
  const key = "omh.desktop.inbox.v1." + profile
  const marks = new Map()
  let revision = 0
  // A live completion can precede the list update for that turn. Only consume
  // this allowance once. A later restart must catch changes on older gateways
  // that return the creation timestamp for every version of a conversation.
  const settling = new Map()
  try {
    storage ??= globalThis.localStorage
    const saved = JSON.parse(storage.getItem(key) || "[]")
    for (const [id, mark] of saved) {
      if (stable(id) && Number.isFinite(mark?.updated) && Number.isFinite(mark?.readAt)) marks.set(id, mark)
    }
  } catch {
    // Storage may be disabled or contain a damaged index. Live events still work.
  }

  function save() {
    revision++
    // Keep recent conversations and prefer unread ones over older read markers.
    if (marks.size > 1000) {
      const ordered = [...marks].sort(
        ([, a], [, b]) => Number(a.unread) - Number(b.unread) || a.updated - b.updated,
      )
      for (const [id] of ordered.slice(0, marks.size - 1000)) marks.delete(id)
    }
    try {
      storage?.setItem(key, JSON.stringify([...marks]))
    } catch {
      // A full storage quota must not interrupt the conversation.
    }
  }

  function complete(id, visible) {
    if (!stable(id)) return
    const prior = marks.get(id) || { updated: 0, readAt: 0 }
    settling.set(id, Date.now() + 5000)
    marks.set(id, { ...prior, manual: false, unread: !visible, readAt: visible ? Date.now() / 1000 : prior.readAt })
    save()
  }

  return {
    complete,
    get revision() {
      return revision
    },
    markUnread(id) {
      if (!stable(id)) return
      const prior = marks.get(id) || { updated: 0, readAt: 0 }
      marks.set(id, { ...prior, manual: true, unread: true })
      save()
    },
    read(id) {
      if (!stable(id)) return
      const prior = marks.get(id) || { updated: 0, readAt: 0 }
      marks.set(id, { ...prior, manual: false, unread: false, readAt: Date.now() / 1000 })
      save()
    },
    unread: (id) => marks.get(id)?.unread === true,
    sync(sessions, visibleId = "") {
      let changed = false
      for (const { id, updated, message_count } of sessions) {
        if (!stable(id)) continue
        const prior = marks.get(id)
        const time = Number(updated) || 0
        const count = Number(message_count) || 0
        // Baseline every newly discovered page. A newer activity timestamp alone
        // can be a rename. Prefer a growing message count when Hermes has one.
        const grew = count > prior?.count && prior.count > 0
        const fixedTime = time === prior?.updated
        const newer = fixedTime
          ? grew && !(settling.get(id) > Date.now())
          : prior?.updated > 0 &&
            time > Math.max(prior.updated, prior.readAt) &&
            (grew || (!count && !prior.count))
        if (grew || settling.get(id) < Date.now()) settling.delete(id)
        // A list refresh must not undo an explicit mark on the focused row.
        const manual = prior?.manual === true
        const unread = manual || (id !== visibleId && !!(prior?.unread || newer))
        // Keep a high-water mark across partial rows and delayed list replies.
        const latest = Math.max(time, prior?.updated || 0)
        const total = Math.max(count, prior?.count || 0)
        if (prior?.updated === latest && prior.count === total && prior.unread === unread) continue
        marks.set(id, { updated: latest, count: total, readAt: prior?.readAt || 0, unread, manual })
        changed = true
      }
      if (changed) save()
    },
  }
}

// A parent turn may return while its workers or a Persistent goal continue.
// A DAG can also remain open with no one running, awaiting a parent verdict.
export function liveWorking(live) {
  if (!live || live.readOnly || live.gap) return false
  if (live.running || live.tasks?.persistent?.status === "running") return true
  const dag = live.tasks?.dag
  return dag?.status === "running" && !!dag.nodes?.some((node) => node.status === "running")
}

export function sessionGroup(session, live, inbox) {
  if (live?.decisions?.length || session.needs_you || session.status === "waiting") return "Needs you"
  if (recoveryLabel(live)) return "Needs you"
  if (liveWorking(live) || session.running || ["working", "starting"].includes(session.status)) return "Working"
  return inbox?.unread(live?.stored || session.id) ? "Unread" : "Idle"
}
