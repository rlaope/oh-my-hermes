// A short, reversible notice. It waits while the pointer or the focus is on it.
import { icon } from "./art.js"

export const UNDO = 7000

export function undoBar(text, undo, closed, delay = UNDO) {
  const el = document.createElement("div")
  el.id = "toast"
  el.className = "notice undoBar"
  const message = document.createElement("span")
  message.className = "space clip"
  message.setAttribute("role", "status")
  message.textContent = text
  const button = (name, label) => {
    const node = document.createElement("button")
    node.type = "button"
    node.className = name
    node.innerHTML = label
    return node
  }
  const back = button("undo", icon("undo") + "Undo"), close = button("dismiss", "Close")
  el.append(message, back, close)
  let timer, hovered = false, focused = false
  const remove = () => { clearTimeout(timer); el.remove(); closed?.() }
  const wait = () => {
    clearTimeout(timer)
    if (!hovered && !focused) timer = setTimeout(remove, delay)
  }
  back.onclick = event => { remove(); undo(event?.detail === 0) }
  close.onclick = remove
  el.onpointerenter = () => { hovered = true; wait() }
  el.onpointerleave = () => { hovered = false; wait() }
  el.addEventListener("focusin", () => { focused = true; wait() })
  el.addEventListener("focusout", () => { focused = false; wait() })
  // Keep the line clear of the text that is being typed.
  const composer = document.querySelector(".stage .composer")?.getBoundingClientRect?.()
  const stage = document.querySelector(".stage")?.getBoundingClientRect?.()
  if (composer?.height && composer.top > innerHeight / 2) el.style.bottom = innerHeight - composer.top + 12 + "px"
  const column = composer?.width ? composer : stage
  if (column?.width) el.style.left = column.left + column.width / 2 + "px"
  wait()
  return { el, stop: () => clearTimeout(timer) }
}
