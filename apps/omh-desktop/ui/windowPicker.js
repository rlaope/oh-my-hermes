import { contextControl, contextDialog, contextOptions, familyFor, rememberVariant, routeOf, sameRoute, compactTokens, parseTokens } from "./modelContext.js"
import { pickedModel } from "./controls.js"
import { $ } from "./art.js"

// Keep a slow metadata lookup out of the catalog and out of prompt submission.
// A read is bound to one highlighted provider, conversation and connection.
export function windowPicker(s, { call, render, modal, notify, switchModel, valid }) {
  let timer
  const ready = (c, epoch) => valid(c) && s.epoch === epoch
  function inspect() {
    clearTimeout(timer)
    const model = pickedModel(s)
    s.windowInfo = null
    s.windowRequest = null
    if (!model?.provider || model.unavailable || model.configured === false) return
    const c = s.c, epoch = s.epoch
    const request = s.windowRequest = routeOf(model)
    const current = () => s.menu === "models" && s.windowRequest === request &&
      ready(c, epoch) && sameRoute(pickedModel(s), request)
    timer = setTimeout(async () => {
      if (!current()) return
      const data = await call(c, "model.context", request)
        .catch(() => ({ reason: "Refresh models to check the context window." }))
      if (!current()) return
      s.windowInfo = { ...data, ...request }
      s.windowRequest = null
      // Update only this row. Do not tear down the list during keyboard navigation.
      const row = $(".contextRow")
      if (row) row.outerHTML = contextControl(s, model)
    }, 90)
  }

  async function choose(index) {
    const c = s.c, model = pickedModel(s)
    if (s.menu !== "models" || !model || c.pending || c.running || s.busy || !valid(c)) return
    const choice = contextOptions(s, model)[index]
    if (!choice || choice.selected || s.windowRequest) return
    const family = familyFor(s, model)
    const route = routeOf(model)
    const details = s.windowInfo
    if (choice.route && !sameRoute(choice.route, model)) {
      // The target may itself carry an earlier override. Max always means
      // unpinning the largest offered route with the user's confirmation.
      if (sameRoute(family, choice.route)) {
        const epoch = s.epoch
        const target = await call(c, "model.context", routeOf(choice.route)).catch(() => null)
        if (!ready(c, epoch) || s.menu !== "models" || pickedModel(s) !== model ||
            s.windowInfo !== details || c.running || c.pending || s.busy) return
        if (!target) throw Error("Refresh the model picker to check this window.")
        if (target.override) return edit(choice.route, target, 0)
      }
      return switchModel(routeOf(choice.route), false, "", applied => rememberVariant(s.profileKey, family, applied))
    }
    if (!details?.editable || !sameRoute(details, route)) return render()
    edit(model, details, choice.custom ? null : choice.tokens || 0)
  }

  function edit(model, details, tokens) {
    if (!details.editable) return notify(details.reason || "Hermes manages this context window.")
    const route = routeOf(model)
    modal("Context window", contextDialog(s, model, details, tokens), {
      windowEdit: { route, details, tokens, epoch: s.epoch, c: s.c, family: familyFor(s, model) },
    })
    $("#customWindow")?.select()
  }

  async function save(edit) {
    const { c, epoch, route, details, family } = edit
    if (!ready(c, epoch) || c.pending || c.running || s.busy) return
    let tokens = edit.tokens
    if (tokens === null) {
      const input = $("#customWindow")
      tokens = parseTokens(input?.value || "")
      if (tokens === null || tokens < details.minimum || tokens > details.maximum) {
        input?.focus()
        return notify("Enter a whole number between " + details.minimum.toLocaleString("en-US") +
          " and " + details.maximum.toLocaleString("en-US") + " tokens.")
      }
      if (tokens === details.maximum) tokens = 0
    }
    s.modal = null
    s.busy = "Saving context window"
    render()
    let saved
    try {
      saved = await call(c, "model.context.set", { ...route, revision: details.revision, tokens, confirmed: true })
      if (saved.override !== tokens) throw Error("Refresh the model to check this profile setting.")
    } finally {
      if (ready(c, epoch)) { s.busy = ""; render() }
    }
    if (!ready(c, epoch)) return
    rememberVariant(s.profileKey, family, route)
    const label = tokens ? compactTokens(tokens) : "Max"
    notify(label + " saved for this model in " + s.profile + ".")
    if (c.running) return
    await switchModel(route, false, "", async () => {
      if (!c.id || !ready(c, epoch)) return
      const usage = await call(c, "session.window").catch(() => null)
      if (!ready(c, epoch) || !sameRoute(c.info, route)) return
      if (usage?.context_max > 0) c.info.usage = usage
      const expected = tokens || saved.maximum
      if (!usage?.context_max || (expected && expected !== usage.context_max)) {
        notify(label + " saved. Hermes will report the live window after the next turn.")
      } else notify("Session context · " + compactTokens(usage.context_max))
    })
  }
  return { inspect, choose, save }
}
