import { esc, ic, icon, spin } from "./art.js"
import { conversationShelf } from "./conversationMenu.js"
import { liveWorking } from "./inbox.js"
import { recoveryLabel } from "./turnRecovery.js"
import { title } from "./sidebar.js"

export function tabStrip(s) {
  if (!s.connected || s.page || s.showTabBar === false || !Array.isArray(s.tabs) || s.tabs.length <= 1) return ""
  const shelf = conversationShelf(s)
  const tabs = s.tabs
    .map((chat, i) => {
      const selected = chat === s.c
      const stored = chat.stored || chat.id
      const alias = stored ? shelf.get(stored).alias : ""
      const label = alias || title(chat)
      const working = liveWorking(chat)
      const waiting = !!(chat.decisions?.length || recoveryLabel(chat))
      const unread = !selected && stored && s.inbox?.unread(stored)
      const badge = waiting
        ? '<i class="status amber" aria-hidden="true"></i>'
        : working
          ? spin
          : unread
            ? '<i class="status cyan" aria-hidden="true"></i>'
            : ""
      return (
        '<div class="tabItem' + (selected ? " active" : "") + '" role="presentation">' +
        '<button type="button" role="tab" aria-selected="' + selected + '" data-action="tab:' + i +
        '" class="tabButton" title="' + esc(label) + '">' +
        badge +
        '<span class="clip">' + esc(label) + "</span>" +
        "</button>" +
        '<button type="button" class="tabClose" data-action="closeTab:' + i +
        '" aria-label="Close ' + esc(label) + '" title="Close tab">' + icon("x") + "</button>" +
        "</div>"
      )
    })
    .join("")
  return (
    '<div class="tabStrip scroll" role="tablist" aria-label="Open conversations">' +
    tabs +
    (s.offline ? "" : ic("newTab", "plus", "New conversation tab", "tabNew")) +
    "</div>"
  )
}
