import { esc, icon } from "./art.js"
import { sessionGroup } from "./inbox.js"
import { zoomShortcut } from "./shortcuts.js"

// Only explicit sidebar choices are stored. Never snapshot previews, chat
// content, live handles or the temporary IDs issued for offline transcripts.
const shelves = new WeakMap()
const stable = id => typeof id === "string" && !!id && !/^history-[0-9a-f]{32}$/.test(id)
// A section name also becomes an encoded disclosure key. Trimming to the
// storage limit must not leave a lone surrogate for encodeURIComponent.
const clean = (v, max) => typeof v === "string" ? v.trim().slice(0, max).replace(/[\uD800-\uDFFF]/gu, "�") : ""
function preferences(value) {
  const result = {}
  if (value?.archived === true) result.archived = true
  if (value?.pinned === true) result.pinned = true
  if (clean(value?.section, 48)) result.section = clean(value.section, 48)
  if (clean(value?.alias, 160)) result.alias = clean(value.alias, 160)
  return result
}

export function conversationShelf(s, storage) {
  const key = "omh.desktop.sidebar.v1." + (s.profileKey || s.profile)
  const last = shelves.get(s)
  if (last?.key === key) return last
  const rows = new Map()
  try {
    storage ??= globalThis.localStorage
    const saved = JSON.parse(storage?.getItem(key) || "[]")
    if (Array.isArray(saved)) for (const pair of saved) {
      if (Array.isArray(pair) && stable(pair[0])) rows.set(pair[0], preferences(pair[1]))
    }
  } catch {
    // A damaged index never prevents access to the actual sessions.
  }
  const shelf = {
    key, revision: 0,
    get: id => rows.get(id) || {},
    sections: () => [...new Set([...rows.values()].map(row => row.section).filter(Boolean))].sort(),
    set(id, patch) {
      if (!stable(id)) return false
      const item = preferences({ ...rows.get(id), ...patch })
      if (Object.keys(item).length) rows.set(id, item)
      else rows.delete(id)
      shelf.revision++
      try {
        storage.setItem(key, JSON.stringify([...rows]))
        return true
      } catch {
        return false
      }
    },
  }
  shelves.set(s, shelf)
  return shelf
}

// Capture the selected conversation before a background list refresh can
// reorder the sidebar. Never fall back to the current chat or a reused index.
export function conversationTarget(s, session) {
  const id = session?.id
  if (!id || !s.sessions.some(row => row.id === id)) return () => undefined
  const { epoch, profileKey, profile } = s
  return () => {
    if (s.epoch !== epoch || s.profileKey !== profileKey || s.profile !== profile) return
    return s.sessions.find(row => row.id === id)
  }
}

const symbols = {
  pin: "M14 3l7 7-3 1-4 5-1 4-9-9 4-1 5-4zM8.5 15.5 3 21",
  archive: "M3 4h18v4H3zM5 8v12h14V8M10 12h4",
  trash: "M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 10v6M14 10v6",
  unread: "M12 5H3v14h18v-8M3 6l9 7 4-3M21 5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Z",
  id: "M10 3 6 21M18 3l-4 18M4 9h17M3 15h17",
}
export const menuIcon = name => symbols[name]
  ? `<svg class="i" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.65" stroke-linejoin="round" stroke-linecap="round"><path d="${symbols[name]}"/></svg>`
  : icon(name)

const item = (key, glyph, text, more = false) =>
  `<button type="button" role="menuitem" tabindex="-1" data-item="${key}">${menuIcon(glyph)}
    <span class="clip">${esc(text)}</span>${more ? icon("right", "end") : ""}</button>`
const line = '<hr role="separator">'
const back = name => item("back", "left", name) + line

export function archiveBlocked(live) {
  return !!(live?.pending || live?.creating || live?.pasting)
}

function availability(s, row, live, status = sessionGroup(row, live, s.inbox)) {
  const local = stable(row.id) && !s.offline
  const busy = ["Working", "Needs you"].includes(status) || archiveBlocked(live)
  const fork = local && !busy && row.resumable !== false && !live?.readOnly && !live?.gap && !s.c?.pending
  return { local, busy, fork }
}

export function archiveAction(s, row, live, status) {
  const { local, busy } = availability(s, row, live, status)
  if (!local || busy) return ""
  return conversationShelf(s).get(row.id).archived ? "restore" : "archive"
}

export function menuOptions(s, row, live) {
  const { local, busy, fork } = availability(s, row, live)
  const unread = s.inbox?.unread(live?.stored || row.id)
  const { pinned, archived } = conversationShelf(s).get(row.id)
  return {
    fork,
    main: (local ?
      (archived ? item("restore", "refresh", "Restore to sidebar") : item(pinned ? "unpin" : "pin", "pin", pinned ? "Unpin" : "Pin")) +
      item("rename", "pencil", "Rename in sidebar…") +
      item(unread ? "read" : "unread", unread ? "done" : "unread", unread ? "Mark as read" : "Mark as unread") +
      (archived ? "" : item("move", "stack", "Move to section", true)) + line : "") +
      (fork ? item("fork", "branch", "Fork conversation…") : "") +
      item("copy", "copy", "Copy", true) +
      item("share", "share", "Share…") +
      (local && !archived && !busy ? line + item("archive", "archive", "Archive") : "") +
      (local && !busy ? item("delete", "trash", "Delete conversation…") : ""),
    copy: back("Copy") + item("transcript", "chat", "Copy conversation") +
      item("title", "pencil", "Copy title") + (local ? item("id", "id", "Copy session ID") : ""),
  }
}

// The confirmation is shared with the focused chat. A canceled request never
// resumes an unopened conversation, and only a verified live handle is sent.
export function requestFork(s, session, { title, ref, confirmAction, activate, call, laterRefresh, notify, blocked }, source) {
  const resolve = conversationTarget(s, session)
  const epoch = s.epoch
  function check() {
    const row = resolve() || (source && s.c === source && s.epoch === epoch ? session : null)
    const live = row && ref(s, row)
    if (!row || blocked() || !availability(s, row, live).fork ||
        (source && (source !== live || source !== s.c))) {
      throw Error("Choose an idle, connected conversation to fork.")
    }
    return { row, live }
  }
  const { row, live } = check()
  const label = live?.title || title(row)
  return confirmAction("Fork this conversation?", label, "Fork", async () => {
    const selected = check()
    if (!selected.live) await activate(selected.row)
    const chat = check().live
    if (!chat?.id) throw Error("Could not open the selected conversation.")
    const result = await call(chat, "session.fork")
    if (s.epoch !== epoch) return
    if (result.branched_session_id)
      await activate({ id:result.branched_session_id, title:"Fork · " + label })
    else notify(result.output || "Check your sessions for the new branch.")
    laterRefresh()
  })
}

export function conversationMenu(s, { title, ref, render, notify, undoable, action, share, fork, renameSession, deleteSession, blocked }) {
  let dialog, dismiss, sync

  function changeArchive(row, key) {
    const archived = key === "archive"
    // Keep this shelf: Undo must reach the same profile after a switch.
    const shelf = conversationShelf(s), id = row.id
    const saved = shelf.set(id, { archived })
    render()
    if (saved && archived && undoable) return undoable("Conversation archived", keyboard => {
      shelf.set(id, { archived: false })
      render()
      // The pressed button is gone. Put a keyboard user back on the restored row.
      const index = s.sessions.findIndex(t => t.id === id)
      if (keyboard) document.querySelector('[data-action="session:' + index + '"]')?.focus()
    })
    notify(!saved ? "This sidebar change will last until you close the app." :
      archived ? "Conversation archived" : "Conversation restored to sidebar")
  }

  function quickArchive({ index, conversation, operation }, keyboard) {
    if (dialog || s.modal || blocked()) return
    // The list may have refreshed between painting this button and the click.
    const row = s.sessions[index]
    if (!row?.id || row.id !== conversation || !operation ||
        operation !== archiveAction(s, row, ref(s, row))) return
    s.menu = ""
    changeArchive(row, operation)
    if (keyboard) {
      const next = document.querySelector('[data-action="session:' + index + '"]') ||
        document.querySelector('[data-action="fold:%40archive"]') ||
        document.querySelector('[data-action="grouping"]')
      next?.focus()
    }
  }

  function open(event, index, pointer = false) {
    const row = s.sessions[index]
    if (!row?.id || blocked() || s.modal || dialog) return
    if (s.menu) { s.menu = ""; render() }
    const current = conversationTarget(s, row)
    const page = s.page, chat = s.c
    const shelf = conversationShelf(s)
    const name = () => shelf.get(row.id).alias || ref(s, row)?.title || title(row)
    const button = () => document.querySelector('[data-action="threadMenu:' + s.sessions.findIndex(t => t.id === row.id) + '"]')
    const trigger = button()
    if (!trigger) return
    const rect = trigger.getBoundingClientRect()
    const x = pointer && event.clientX ? event.clientX : rect.right + 4
    const y = pointer && event.clientY ? event.clientY : rect.top
    const el = document.createElement("dialog")
    dialog = el
    el.className = "conversationMenu"
    el.setAttribute("aria-label", "Actions for " + name())
    trigger.setAttribute("aria-expanded", "true")
    document.body.append(el)
    let panel = "main", sections = []
    dismiss = close
    // Webview zoom resizes the viewport. Keep unfinished names and focus.
    function position() {
      el.style.left = Math.max(8, Math.min(x, window.innerWidth - el.offsetWidth - 8)) + "px"
      el.style.top = Math.max(8, Math.min(y, window.innerHeight - el.offsetHeight - 8)) + "px"
    }
    window.addEventListener("resize", position)
    sync = () => {
      if (s.page !== page || s.c !== chat || s.modal || s.collapsed || blocked() || !current() || !button()) close()
      else button()?.setAttribute("aria-expanded", "true")
    }
    function close() {
      if (dialog !== el) return
      dialog = dismiss = sync = null
      window.removeEventListener("resize", position)
      el.close()
      el.remove()
      trigger.setAttribute("aria-expanded", "false")
      const origin = button()
      origin?.setAttribute("aria-expanded", "false")
      origin?.focus({ preventScroll: true })
    }
    function display(next, focus) {
      panel = next
      const prefs = shelf.get(row.id)
      const options = menuOptions(s, row, ref(s, row))
      if (next === "rename" || next === "section") {
        const rename = next === "rename"
        el.innerHTML = `<form><label>${rename ? (renameSession ? "Conversation title" : "Sidebar name") : "New section"}
          <input type="text" autocomplete="off" maxlength="${rename ? 160 : 48}" required></label>
          <small>${rename ? (renameSession ? "Updates the title in Hermes when supported, or keeps a local sidebar label." : "Only on this device. Hermes keeps the original title.") : "Organize chats without changing their working folders."}</small>
          <div class="row">${rename && prefs.alias ? '<button type="button" data-item="reset">Reset</button>' : ""}
          <button type="button" class="end" data-item="back">Cancel</button>
          <button type="submit" class="primary">${rename ? "Save" : "Move"}</button></div></form>`
        if (rename) el.querySelector("input").value = name().slice(0, 160)
      } else {
        let html = options[next]
        if (next === "move") {
          sections = shelf.sections()
          html = back("Move to section") + item("section", "plus", "New section…") +
            (prefs.section ? item("remove", "left", "Remove from section") : "") +
            sections.map((section, i) => item("move:" + i, section === prefs.section ? "tick" : "stack", section)).join("")
        }
        el.innerHTML = `<div role="menu" aria-label="Conversation actions">${html}</div>`
      }
      if (!el.open) el.showModal()
      position()
      el.scrollTop = 0
      const target = (focus && el.querySelector('[data-item="' + focus + '"]')) || el.querySelector("input,button")
      target?.focus()
      target?.select?.()
    }
    function update(patch) {
      if (!shelf.set(row.id, patch)) notify("This sidebar change will last until you close the app.")
      render()
    }
    function choose(key, value = "") {
      if (key === "back") return display("main", { rename:"rename", section:"move" }[panel] || panel)
      const selected = current()
      if (!selected || blocked()) {
        close()
        return notify("Conversation changed. Open its menu again.")
      }
      if (["move", "copy", "rename", "section"].includes(key)) return display(key)
      const live = ref(s, selected)
      const { local, busy, fork: canFork } = availability(s, selected, live)
      close()
      if (key === "share" || key === "transcript") return action(() => share(selected, key === "transcript"))
      if (key === "title" || (key === "id" && local)) return action(async () => {
        await navigator.clipboard.writeText(key === "id" ? selected.id : name())
        notify(key === "id" ? "Session ID copied" : "Title copied")
      })
      if (!local) return
      if (key === "fork") return canFork ? action(() => fork(selected)) : notify("Wait for this conversation to finish.")
      if (key === "delete") {
        if (busy) return notify("Finish the active work before deleting.")
        return deleteSession ? action(() => deleteSession(selected)) : undefined
      }
      if (key === "archive" && busy) return notify("Finish the active work before archiving.")
      if (key === "read" || key === "unread") {
        const id = live?.stored || selected.id
        if (key === "read") s.inbox.read(id)
        else s.inbox.markUnread(id)
        render()
      } else if (key === "pin" || key === "unpin") update({ pinned:key === "pin" })
      else if (key === "restore" || key === "archive") changeArchive(selected, key)
      else if (key === "alias" || key === "reset") {
        if (key === "alias" && renameSession) return action(() => renameSession(selected, value))
        const original = live?.title || title(selected)
        update({ alias:value === clean(original, 160) ? "" : value })
      } else if (key === "newSection" || key === "remove" || key.startsWith("move:")) {
        const section = key.startsWith("move:") ? sections[Number(key.slice(5))] : value
        update({ section, pinned:false })
      }
      const focus = button() || document.querySelector('[data-action="fold:%40archive"]')
      focus?.focus({preventScroll:true})
    }
    el.oncancel = e => { e.preventDefault(); close() }
    el.oncontextmenu = e => e.preventDefault()
    el.onsubmit = e => {
      e.preventDefault()
      const input = el.querySelector("input")
      if (!input.value.trim()) return input.focus()
      choose(panel === "rename" ? "alias" : "newSection", input.value.trim())
    }
    el.onclick = e => {
      if (e.target === el) return close()
      const key = e.target.closest("[data-item]")?.dataset.item
      if (key) choose(key)
    }
    el.onkeydown = e => {
      if (zoomShortcut(e)) return
      e.stopPropagation()
      if (e.isComposing || e.keyCode === 229) return
      const key = e.key
      if (key === "Escape") {
        e.preventDefault()
        return panel === "main" ? close() : choose("back")
      }
      if (el.querySelector("form")) return
      const items = [...el.querySelectorAll("button")]
      const index = items.indexOf(document.activeElement)
      if (key === "Tab") { e.preventDefault(); return close() }
      if (key === "ArrowLeft" && panel !== "main") return choose("back")
      const focused = items[index]?.dataset.item
      if (key === "ArrowRight" && ["move", "copy"].includes(focused)) return choose(focused)
      if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(key)) return
      e.preventDefault()
      const to = key === "Home" ? 0 : key === "End" ? items.length - 1 : index + (key === "ArrowUp" ? -1 : 1)
      items[(to + items.length) % items.length]?.focus()
    }
    display("main")
  }
  function context(e) {
    const target = e.target?.closest?.("nav .conversationRow")
    if (!target) return false
    e.preventDefault()
    open(e, target.dataset.index, e.type === "contextmenu")
    return true
  }
  return { open, context, quickArchive, dismiss: () => dismiss?.(), sync: () => sync?.(), active: () => !!dialog }
}
