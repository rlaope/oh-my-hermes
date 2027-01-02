import { test } from "node:test"
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { conversation } from "../ui/state.js"
import { body } from "../ui/views.js"
import { sidebar } from "../ui/sidebar.js"
import { gatewayFrame } from "../ui/gateway-view.js"

test("a double-click on a header may resize the window", () => {
  const { permissions } = JSON.parse(readFileSync(new URL("../src-tauri/capabilities/main.json", import.meta.url), "utf8"))
  // Tauri's drag region sends these two. Without the second, macOS ignores a double-click.
  for (const key of ["start-dragging", "internal-toggle-maximize"])
    assert.ok(permissions.includes("core:window:allow-" + key), key)
})

test("the title, the free space and the sidebar top all belong to the header", () => {
  const c = conversation({ session_id: "s1", history: [{ role: "user", content: "hi" }] })
  const s = { c, id: "s1", connected: true, page: "", tabs: [c], open: [], sessions: [], drawer: false, catalog: [], recents: [] }
  const html = body(Object.assign(s, { page: "automations", jobs: [], items: [] }), false)
  for (const part of [/<div class="top [^"]*" data-tauri-drag-region>/, /<span class="subject clip" data-tauri-drag-region/, /<div class="space" data-tauri-drag-region>/])
    assert.match(html, part)
  assert.match(sidebar(s), /<div class="row navtop" data-tauri-drag-region><span class="space" data-tauri-drag-region>/)
  assert.match(gatewayFrame(), /<nav data-tauri-drag-region[^]*<div class="gw-tools" data-tauri-drag-region>/)
})
