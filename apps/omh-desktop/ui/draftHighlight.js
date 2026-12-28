// The native textarea owns editing, selection, undo and accessibility. Only the
// escaped markup from the invocation formatter goes into its inert sibling.
function followScroll() {
  const mirror = this.previousElementSibling
  mirror.scrollTop = this.scrollTop
  mirror.scrollLeft = this.scrollLeft
}

export function syncDraftHighlight(el, html) {
  const mirror = el?.previousElementSibling
  if (!mirror?.classList.contains("draftHighlight")) return
  if (!html) {
    // Plain drafts and in-progress IME composition use the native text directly.
    if (mirror.firstChild) {
      el.removeEventListener("scroll", followScroll)
      mirror.replaceChildren()
    }
    return
  }
  if (!mirror.firstChild) el.addEventListener("scroll", followScroll, { passive: true })
  // A textarea keeps an editable last line even when the draft ends in a newline.
  mirror.innerHTML = html + (el.value.endsWith("\n") ? "\u200b" : "")
  followScroll.call(el)
}
