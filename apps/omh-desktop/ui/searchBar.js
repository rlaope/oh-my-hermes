import { esc, ic, icon } from "./art.js"

const SKIP_TAGS = new Set(["BUTTON", "SCRIPT", "STYLE", "TEXTAREA", "INPUT", "SELECT", "MARK"])

export function chatSearchBar(search) {
  if (!search?.open) return ""
  const total = search.total || 0
  const index = total ? (search.index || 0) + 1 : 0
  const status = search.query ? (total ? index + " / " + total : "0 / 0") : ""
  return (
    '<div class="chatSearchBar row" role="search" aria-label="Find in conversation">' +
    icon("search") +
    '<input id="chatSearchInput" type="search" autocomplete="off" spellcheck="false" ' +
    'aria-label="Find in conversation" placeholder="Find in conversation…" value="' + esc(search.query || "") + '">' +
    '<span class="chatSearchCount mono" role="status">' + esc(status) + "</span>" +
    ic("chatSearchPrev", "left", "Previous match") +
    ic("chatSearchNext", "right", "Next match") +
    ic("chatSearchClose", "x", "Close search") +
    "</div>"
  )
}

export function clearChatHighlights(container) {
  if (!container) return
  const marks = container.querySelectorAll?.("mark.chatMatch") || []
  for (const mark of marks) {
    const parent = mark.parentNode
    if (!parent) continue
    parent.replaceChild(document.createTextNode(mark.textContent || ""), mark)
    parent.normalize?.()
  }
}

export function applyChatHighlights(container, query, activeIndex = 0) {
  clearChatHighlights(container)
  const term = String(query || "").trim()
  if (!container || !term || typeof document === "undefined" || !document.createTreeWalker) {
    return { total: 0, index: 0 }
  }
  const needle = term.toLowerCase()
  const walker = document.createTreeWalker(container, 4 /* NodeFilter.SHOW_TEXT */)
  const nodes = []
  let node
  while ((node = walker.nextNode())) {
    const parent = node.parentElement
    if (!parent || SKIP_TAGS.has(parent.tagName) || parent.closest?.("button, .copyrow, .userActions")) continue
    if (node.nodeValue && node.nodeValue.toLowerCase().includes(needle)) nodes.push(node)
  }
  const marks = []
  for (const textNode of nodes) {
    const raw = textNode.nodeValue || ""
    const lower = raw.toLowerCase()
    let pos = 0
    let idx = lower.indexOf(needle, pos)
    if (idx < 0) continue
    const frag = document.createDocumentFragment()
    while (idx >= 0) {
      if (idx > pos) frag.appendChild(document.createTextNode(raw.slice(pos, idx)))
      const mark = document.createElement("mark")
      mark.className = "chatMatch"
      mark.textContent = raw.slice(idx, idx + term.length)
      frag.appendChild(mark)
      marks.push(mark)
      pos = idx + term.length
      idx = lower.indexOf(needle, pos)
    }
    if (pos < raw.length) frag.appendChild(document.createTextNode(raw.slice(pos)))
    textNode.parentNode?.replaceChild(frag, textNode)
  }
  const total = marks.length
  const index = total ? ((activeIndex % total) + total) % total : 0
  if (total) {
    marks[index].classList.add("current")
    marks[index].scrollIntoView?.({ block: "center" })
  }
  return { total, index }
}
