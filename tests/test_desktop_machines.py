"""Machine selector regressions using the real uncompiled plugin and the SDK seam.

No Electron or live network: the host registry/REST boundary is recording data.
The existing desktop suite separately covers both shells and older SDKs.
"""
from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_desktop_half import NODE, PLUGIN_JS, REACT_SHIM, SDK_SHIM, JSX_SHIM, _rewrite_specifiers


HARNESS = r"""
import assert from 'node:assert/strict'
import { pathToFileURL } from 'node:url'
globalThis.__omh = { gateway: 'open', stored: '', query: {}, context: {}, stats: {}, tips: [], dots: [], badges: [], notified: [] }
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem() { return null }, setItem() {} } })
globalThis.document = { head: { append() {} }, getElementById() {}, createElement: () => ({ remove() {} }) }
const mod = await import(pathToFileURL(process.argv[2]).href)
const { host } = await import(pathToFileURL(process.argv[3]).href)
const contributions = []
const disposers = []
const calls = []
let respond = async () => ({ runs: [] })
const ctx = {
  restFeatures: { scope: true },
  rest: async (path, opts) => { calls.push({ path, opts }); return respond(path, opts) },
  registerMany: cs => contributions.push(...cs), register: c => contributions.push(c),
  onDispose: fn => disposers.push(fn), onEvent() {},
}
mod.default.register(ctx)
const page = contributions.find(c => c.id === 'dag')
const walk = x => !x || typeof x !== 'object' ? [] : Array.isArray(x) ? x.flatMap(walk) : [x, ...walk(x.props?.children)]
const tree = page.render()
assert.ok(walk(tree).some(x => x.type === 'select' && x.props['aria-label'] === 'Machine'), 'DAG page must expose a Machine selector')
assert.equal(typeof mod.refreshMachines, 'function', 'selector must enumerate saved machines through the SDK')
await mod.refreshMachines()
const select = walk(page.render()).find(x => x.type === 'select' && x.props['aria-label'] === 'Machine')
assert.deepEqual(walk(select).filter(x => x.type === 'option').map(x => x.props.value), ['local', 'studio', 'cloud', 'ssh'])
assert.match(JSON.stringify(select), /My laptop/)
assert.match(JSON.stringify(select), /Studio/)
assert.match(JSON.stringify(select), /disconnected/)
assert.match(JSON.stringify(select), /on demand/)
assert.equal(select.props.disabled, false)
const flush = () => new Promise(resolve => setImmediate(resolve))
const selection = () => walk(page.render()).find(x => x.type === 'select' && x.props['aria-label'] === 'Machine')
selection().props.onChange({ target: { value: 'studio' } })
globalThis.__omh.active = 'cloud'
await mod.refreshMachines()
assert.equal(selection().props.value, 'studio', 'explicit choice survives ambient changes and refresh')
const leave = mod.subscribeRuns(() => {})
await flush()
assert.deepEqual(calls.at(-1).opts?.scope, { connectionId: 'studio', profile: 'default' }, 'run list must target selected machine')
mod.noteRuns({ runs: [{ key: 'k', run: 'same', title: 'Studio run', state: 'running' }] }, null)
mod.setPagePick({ key: 'k', run: 'same', node: 'n' })
page.render()
const studioQuery = globalThis.__omh.lastQuery
await studioQuery.queryFn()
assert.deepEqual(calls.at(-1).opts.scope, { connectionId: 'studio', profile: 'default' })
assert.match(calls.at(-1).path, /^\/run\?/)
// A saved local machine remains selectable even with a disconnected ambient gateway.
globalThis.__omh.gateway = 'closed'
selection().props.onChange({ target: { value: 'local' } })
await flush()
assert.deepEqual(calls.at(-1).opts.scope, { connectionId: 'local', profile: 'default' })
assert.ok(!JSON.stringify(page.render()).includes('Studio run'), 'switch clears previous list and selection')
mod.noteRuns({ runs: [{ key: 'k', run: 'same', title: 'Local run', state: 'running' }] }, null)
page.render()
const localQuery = globalThis.__omh.lastQuery
assert.equal(localQuery.enabled, true)
assert.notDeepEqual(localQuery.queryKey, studioQuery.queryKey, 'same run ID on different machines needs separate cache')
assert.equal(localQuery.placeholderData({ secret: 'studio' }, { queryKey: studioQuery.queryKey }), undefined)
await assert.rejects(studioQuery.queryFn(), /scope changed/, 'old query must not read on the new machine')
const profile = walk(page.render()).find(x => x.type === 'select' && x.props['aria-label'] === 'Profile')
profile.props.onChange({ target: { value: 'research' } })
await flush()
assert.deepEqual(calls.at(-1).opts.scope, { connectionId: 'local', profile: 'research' })
// Late list success and late list failure cannot cross either switch direction.
let settle
respond = () => new Promise(resolve => { settle = resolve })
mod.selectMachine('studio')
await flush()
const finishOldList = settle
mod.selectMachine('local')
await flush()
settle({ runs: [{ key: 'k', run: 'same', title: 'Current local' }] })
await flush()
finishOldList({ runs: [{ key: 'k', run: 'same', title: 'Late studio secret' }] })
await flush()
assert.ok(!JSON.stringify(page.render()).includes('Late studio secret'))
assert.ok(JSON.stringify(page.render()).includes('Current local'))
let failOldList
respond = () => new Promise((resolve, reject) => { settle = resolve; failOldList = reject })
mod.selectMachine('studio')
await flush()
const rejectStudio = failOldList
mod.selectMachine('local')
await flush()
settle({ runs: [{ key: 'k', run: 'same', title: 'Current local' }] })
await flush()
rejectStudio(new Error('Late studio error'))
await flush()
assert.ok(!JSON.stringify(page.render()).includes('Late studio error'))
// Detail already in flight is rejected on completion, not only before dispatch.
page.render()
const inFlightQuery = globalThis.__omh.lastQuery
const pendingDetail = inFlightQuery.queryFn()
const oldDetail = settle
mod.selectMachine('studio')
oldDetail({ run: { key: 'k', run: 'same', title: 'Late local secret' } })
await assert.rejects(pendingDetail, /scope changed/)
respond = async () => ({ runs: [] })
settle({ runs: [] })
await flush()
// The focused-chat HUD is independently pinned to its owner's machine/profile,
// never to the DAG page selection or to whichever ambient gateway happens to be active.
globalThis.__omh.owner = { connectionId: 'local', profile: 'research' }
globalThis.__omh.gateway = 'open'
contributions.find(c => c.id === 'hud').render()
const hudQuery = globalThis.__omh.lastQuery
await hudQuery.queryFn()
assert.match(calls.at(-1).path, /^\/hud/)
assert.deepEqual(calls.at(-1).opts?.scope, globalThis.__omh.owner, 'HUD must use focused session owner')
assert.equal(typeof mod.hudPickedRun, 'function', 'HUD run selection needs a connection-qualified identity')
assert.equal(mod.hudPickedRun({ session: 'same', run: 'r', scope: ['local', 'research'] }, 'same', ['studio', 'research']), '')
assert.equal(mod.hudPickedRun({ session: 'same', run: 'r', scope: ['local', 'research'] }, 'same', ['local', 'research']), 'r')
globalThis.__omh.owner = { connectionId: 'studio', profile: 'research' }
contributions.find(c => c.id === 'hud').render()
const nextHud = globalThis.__omh.lastQuery
assert.notDeepEqual(nextHud.queryKey, hudQuery.queryKey)
assert.equal(nextHud.placeholderData({ secret: 'local' }, { queryKey: hudQuery.queryKey }), undefined)
await assert.rejects(hudQuery.queryFn(), /scope changed/)
// A refused remote stays selected, shows its own error, and never falls back locally.
respond = async () => { throw new Error('Remote unavailable') }
mod.selectMachine('cloud')
await flush()
assert.equal(selection().props.value, 'cloud')
assert.match(JSON.stringify(page.render()), /Remote unavailable/)
assert.deepEqual(calls.at(-1).opts.scope, { connectionId: 'cloud', profile: 'default' })
respond = async () => ({ runs: [] })
mod.selectMachine('local')
await flush()
assert.ok(!JSON.stringify(page.render()).includes('Remote unavailable'))
assert.match(JSON.stringify(page.render()), /No DAG runs yet/)
const childOpens = []
host.openSession = async (...args) => childOpens.push(args)
const childRun = { key: 'k', run: 'same', title: 'Local child', state: 'running' }
mod.noteRuns({ runs: [childRun] }, null)
mod.setPagePick({ key: 'k', run: 'same', node: 'n' })
globalThis.__omh.query = { data: { run: childRun, nodes: [{ id: 'n', label: 'Child', state: 'running', child_session: 'same-child' }] } }
const childButton = walk(page.render()).find(x => x.type === 'button' && x.props.children === 'Open child session')
assert.ok(childButton, 'child action must remain available')
childButton.props.onClick()
await flush()
assert.equal(childOpens[0][0], 'same-child')
assert.equal(childOpens[0][1]?.route.connectionId, 'local', 'child opens on the run owner, not ambient machine')
assert.equal(childOpens[0][1]?.route.profile, 'default')
mod.openDagPage({ session: 'same-session', run: 'same' })
assert.deepEqual(mod.machineSelection(), { connectionId: 'studio', profile: 'research' }, 'pane link must carry focused owner to the DAG page')
mod.selectMachine('local')
globalThis.__omh.query = {}
// A row decoration with only a session id cannot safely identify a cross-machine owner.
const row = contributions.find(c => c.id === 'dag-row')
mod.noteRuns({ runs: [{ ...childRun, session: 'same-session' }] }, null)
assert.ok(row)
assert.equal(row.data.render({ sessionId: 'same-session' }), null)
// Removed selected connections do not leave their old history displayed.
mod.noteRuns({ runs: [{ key: 'k', run: 'same', title: 'Removed machine history' }] }, null)
const originalConnections = host.connections
host.connections = async () => (await originalConnections()).filter(c => c.id !== 'local')
await mod.refreshMachines()
assert.ok(!JSON.stringify(page.render()).includes('Removed machine history'))
assert.match(JSON.stringify(page.render()), /removed/)
host.connections = originalConnections
leave()
for (const fn of disposers) fn()
// Older SDK: all saved labels remain inventoried, but selection is visibly disabled.
disposers.length = 0
mod.default.register({ ...ctx, restFeatures: undefined })
await mod.refreshMachines()
assert.equal(selection().props.disabled, true)
assert.match(JSON.stringify(page.render()), /cannot target plugin REST/)
assert.equal(mod.machineSelection(), null)
const before = calls.length
mod.selectMachine('studio')
assert.equal(calls.length, before)
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'machine selector rendered' }))
"""


REVIEW_BOOT = HARNESS.split("const tree = page.render()", 1)[0] + r"""
const flush = () => new Promise(resolve => setImmediate(resolve))
const selection = () => walk(page.render()).find(x => x.type === 'select' && x.props['aria-label'] === 'Machine')
"""


@unittest.skipUnless(NODE, "node is required for the Desktop plugin")
class DesktopMachineTests(unittest.TestCase):
    def test_machine_selector_and_routing(self):
        self._run_script(HARNESS)

    def test_supported_unresolved_hud_owner_fails_closed(self):
        self._run_script(REVIEW_BOOT + r"""
globalThis.__omh.stored = 'duplicate-session'
globalThis.__omh.query = { data: { active: true, todo: { status: 'established', title: 'Cached other host',
  items: [{ text: 'Cached other host', state: 'active' }], counts: { total: 1, active: 1 } } } }
host.state.focusedSessionOwner = { get: () => null }
const hud = contributions.find(c => c.id === 'hud')
const unresolved = hud.render()
const query = globalThis.__omh.lastQuery
assert.equal(query.enabled, false, 'a supported but unresolved owner must disable HUD reads')
assert.ok(!JSON.stringify(unresolved).includes('Cached other host'), 'unresolved owner must suppress cached HUD data')
await assert.rejects(query.queryFn(), /owner|scope|unresolved/i)
assert.equal(calls.length, 0, 'unresolved owner must never read ambient /hud')
delete host.state.focusedSessionOwner
hud.render()
const legacy = globalThis.__omh.lastQuery
assert.equal(legacy.enabled, true, 'older SDK without owner API retains its compatibility path')
await legacy.queryFn()
assert.equal(calls.at(-1).opts?.scope, undefined)
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'unresolved HUD owner fails closed; absent API remains compatible' }))
""")

    def test_all_chats_hud_follows_focused_owner_scope(self):
        self._run_script(REVIEW_BOOT + r"""
const store = { 'omh-pane-agents-scope': JSON.stringify({ all: true }) }
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = String(v) } } })
globalThis.__omh.stored = 'same-session'
globalThis.__omh.owner = { connectionId: 'studio', profile: 'research' }
globalThis.__omh.query = { data: { active: true, subagents: { rows: [] } } }
globalThis.__omh.all = { data: undefined, error: null }
const hud = contributions.find(c => c.id === 'hud')
hud.render()
const scoped = globalThis.__omh.allQuery
assert.deepEqual(scoped.queryKey, ['omh', 'hud-all', 'studio', 'research'])
assert.equal(scoped.enabled, true)
await scoped.queryFn()
assert.deepEqual(calls.at(-1).opts?.scope, { connectionId: 'studio', profile: 'research' })
const countBefore = calls.length
host.state.focusedSessionOwner = { get: () => null }
hud.render()
const pending = globalThis.__omh.allQuery
assert.deepEqual(pending.queryKey, ['omh', 'hud-all', 'owner-pending'])
assert.equal(pending.enabled, false, 'unresolved owner must disable all-chats HUD reads')
await assert.rejects(pending.queryFn(), /owner|scope|unresolved/i)
assert.equal(calls.length, countBefore, 'unresolved owner must never read ambient /hud for all-chats')
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'all-chats HUD follows focused owner scope and fails closed when unresolved' }))
""")

    def test_cold_hud_link_retains_exact_owner_and_run(self):
        self._run_script(REVIEW_BOOT + r"""
globalThis.__omh.owner = { connectionId: 'studio', profile: 'research' }
globalThis.__omh.active = 'local'
const originalRoutes = host.profileRoutes
mod.openDagPage({ key: 'owned-key', run: 'owned-run', session: 'duplicate-session' })
assert.deepEqual(mod.machineSelection(), { connectionId: 'studio', profile: 'research' }, 'cold navigation must retain exact owner before discovery')
await mod.refreshMachines()
assert.deepEqual(mod.machineSelection(), { connectionId: 'studio', profile: 'research' })
mod.noteRuns({ runs: [
  { key: 'other-key', run: 'other-run', title: 'Other run', state: 'running' },
  { key: 'owned-key', run: 'owned-run', session: 'duplicate-session', title: 'Owned run', state: 'running' }
] }, null)
page.render()
assert.equal(globalThis.__omh.lastQuery.queryKey[3], 'owned-run', 'discovery must retain the explicit run pick')
await globalThis.__omh.lastQuery.queryFn()
assert.deepEqual(calls.at(-1).opts.scope, { connectionId: 'studio', profile: 'research' })
for (const fn of disposers) fn()
disposers.length = 0
mod.default.register(ctx)
host.profileRoutes = async () => (await originalRoutes()).filter(r => r.profile === 'default')
mod.openDagPage({ session: 'duplicate-session', run: 'owned-run' })
await mod.refreshMachines()
assert.deepEqual(mod.machineSelection(), { connectionId: 'studio', profile: 'research' }, 'unavailable exact profile must never silently become default')
const count = calls.length
page.render()
assert.equal(globalThis.__omh.lastQuery.enabled, false)
const leave = mod.subscribeRuns(() => {})
await flush()
assert.equal(calls.length, count)
assert.match(JSON.stringify(page.render()), /unavailable/)
leave()
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'cold owner and run retained; exact missing profile fails closed' }))
""")

    def test_refresh_removes_missing_profile_route_and_refuses_old_child_action(self):
        self._run_script(REVIEW_BOOT + r"""
await mod.refreshMachines()
mod.selectMachine('studio', 'research')
const opens = []
host.openSession = async (...args) => opens.push(args)
const run = { key: 'k', run: 'same', title: 'Remote research history', state: 'running' }
mod.noteRuns({ runs: [run] }, null)
mod.setPagePick({ key: 'k', run: 'same', node: 'n' })
globalThis.__omh.query = { data: { run, nodes: [{ id: 'n', state: 'running', child_session: 'same-child' }] } }
const child = walk(page.render()).find(x => x.type === 'button' && x.props.children === 'Open child session')
assert.ok(child)
const detailQuery = globalThis.__omh.lastQuery
const routes = host.profileRoutes
host.profileRoutes = async () => (await routes()).filter(r => !(r.connectionId === 'studio' && r.profile === 'research'))
await mod.refreshMachines()
assert.deepEqual(mod.machineSelection(), { connectionId: 'studio', profile: 'research' }, 'missing route remains an explicit unavailable scope')
const after = page.render()
assert.ok(!JSON.stringify(after).includes('Remote research history'), 'missing profile route invalidates history')
assert.equal(globalThis.__omh.lastQuery.enabled, false)
await assert.rejects(detailQuery.queryFn(), /scope|unavailable/i)
child.props.onClick()
await flush()
assert.equal(opens.length, 0, 'stale scoped child action must never call ambient openSession')
assert.match(JSON.stringify(after), /unavailable/)
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'missing exact route invalidates history and child action' }))
""")

    def test_saved_offline_machine_without_routes_has_explicit_unavailable_selection(self):
        self._run_script(REVIEW_BOOT + r"""
const routes = host.profileRoutes
host.profileRoutes = async () => (await routes()).filter(r => ['local', 'ssh'].includes(r.connectionId))
await mod.refreshMachines()
mod.noteRuns({ runs: [{ key: 'k', run: 'same', title: 'Prior local history', state: 'running' }] }, null)
selection().props.onChange({ target: { value: 'cloud' } })
assert.equal(selection().props.value, 'cloud', 'saved offline source without routes must become the explicit selection')
assert.equal(mod.machineSelection().connectionId, 'cloud')
assert.ok(!JSON.stringify(page.render()).includes('Prior local history'), 'unavailable selection must clear the previous machine history')
assert.equal(globalThis.__omh.lastQuery.enabled, false)
assert.match(JSON.stringify(page.render()), /unavailable/)
const before = calls.length
const leave = mod.subscribeRuns(() => {})
await flush()
assert.equal(calls.length, before, 'no guessed or ambient requests for unavailable source')
leave()
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'saved offline source is selected explicitly without prior history or guessed requests' }))
""")

    def test_initial_machine_choice_never_substitutes_another_owner(self):
        self._run_script(REVIEW_BOOT + r"""
globalThis.__omh.owner = { connectionId: 'removed', profile: 'research' }
await mod.refreshMachines()
assert.deepEqual(mod.machineSelection(), globalThis.__omh.owner)
assert.match(JSON.stringify(page.render()), /removed/)
const leave = mod.subscribeRuns(() => {})
await flush()
assert.equal(calls.length, 0)
leave()
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'initial missing machine cannot be replaced by another machine' }))
""")

    def test_a_missing_link_does_not_open_another_run_in_the_same_chat(self):
        self._run_script(REVIEW_BOOT + r"""
await mod.refreshMachines()
const rows = [{ key: 'k', run: 'other', title: 'Other project', state: 'running', session: 'chat' }]
mod.noteRuns({ runs: rows }, null)
mod.openDagPage({ session: 'chat', run: 'missing' })
const missing = page.render()
assert.match(JSON.stringify(missing), /no longer in the list/)
assert.equal(walk(missing).filter(x => x.props?.['aria-current']).length, 0)
assert.equal(walk(missing).filter(x => x.props?.className === 'omh-pane-page-name').length, 0)
mod.noteRuns({ runs: rows, truncated: true }, null)
mod.setPagePick({ key: 'known-key', run: 'older' })
page.render()
const query = globalThis.__omh.lastQuery
assert.deepEqual(query.queryKey.slice(0, 4), ['omh', 'run', 'known-key', 'older'])
assert.equal(query.enabled, true)
await query.queryFn()
assert.equal(calls.at(-1).path, '/run?key=known-key&run=older')
globalThis.__omh.query = { data: { run: { ...rows[0], title: 'Stale detail' }, nodes: [] } }
const stale = JSON.stringify(page.render())
assert.ok(!stale.includes('Stale detail'))
assert.match(stale, /The run changed/)
mod.setPagePick({})
page.render()
assert.equal(globalThis.__omh.lastQuery.queryKey[3], 'other')
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'only exact run keys may reach an unlisted detail' }))
""")

    def test_original_chat_opens_on_the_run_owner_and_preserves_the_selection(self):
        self._run_script(REVIEW_BOOT + r"""
await mod.refreshMachines()
mod.selectMachine('studio', 'research')
const opens = []
host.openSession = async (...args) => opens.push(args)
const run = { key: 'record', run: 'first', title: 'First', session: 'recorded-parent', state: 'running' }
mod.noteRuns({ runs: [run] }, null)
globalThis.__omh.query = { data: { run, nodes: [{ id: 'n', state: 'running', child_session: 'child' }] } }
const original = () => walk(page.render()).find(x => x.type === 'button' && x.props.children === 'Open original session')
const parent = original()
assert.ok(parent)
await parent.props.onClick()
assert.equal(opens[0][0], 'recorded-parent')
assert.equal(opens[0][1].route.connectionId, 'studio')
assert.equal(opens[0][1].route.profile, 'research')
assert.equal(opens[0][1].expectHistory, true)
assert.equal(opens[0][1].awaitHydration, true)
mod.noteRuns({ runs: [{ ...run, key: 'other', run: 'newer' }, run] }, null)
page.render()
assert.equal(globalThis.__omh.lastQuery.queryKey[3], 'first', 'a newer run must not steal selection on return')
const stale = original()
const routes = host.profileRoutes
host.profileRoutes = async () => (await routes()).map(route => ({ ...route, targetProfile: 'changed' }))
await stale.props.onClick()
assert.equal(opens.length, 1)
assert.match(globalThis.__omh.notified.at(-1).message, /unavailable/)
host.profileRoutes = routes
mod.selectMachine('local')
await stale.props.onClick()
assert.equal(opens.length, 1, 'the previous scoped action must not open an ambient chat')
for (const fn of disposers) fn()
console.log(JSON.stringify({ assertions: 'open only a current parent and pin the exact record' }))
""")

    def test_host_routed_rest_invalidates_old_owner_without_explicit_scope_feature(self):
        self._run_script(REVIEW_BOOT + r"""
for (const fn of disposers) fn()
disposers.length = 0
let owner = { connectionId: 'studio', profile: 'research' }
let listener
host.state.focusedSessionOwner = { get: () => owner, subscribe: fn => {
  listener = fn
  fn(owner)
  return () => { listener = null }
} }
const opened = []
host.openSession = async (...args) => opened.push(args)
mod.default.register({ ...ctx, restFeatures: undefined })
await mod.refreshMachines()
const run = { key: 'record', run: 'same', title: 'Prior history', session: 'duplicate', state: 'running' }
mod.noteRuns({ runs: [run] }, null)
globalThis.__omh.query = { data: { run, nodes: [{ id: 'n', state: 'running', child_session: 'child' }] } }
const old = page.render()
const query = globalThis.__omh.lastQuery
assert.deepEqual(query.queryKey.slice(4, 6), ['studio', 'research'])
assert.match(JSON.stringify(old), /Studio · research/)
await query.queryFn()
assert.equal(calls.at(-1).opts, undefined, 'the host, not a scope option, routes these requests')
const parent = walk(old).find(x => x.type === 'button' && x.props.children === 'Open original session')
assert.ok(parent)
await parent.props.onClick()
assert.equal(opened[0][1].route.connectionId, 'studio')
assert.equal(opened[0][1].route.profile, 'research')
owner = { connectionId: 'local', profile: 'research' }
listener(owner)
assert.ok(!JSON.stringify(page.render()).includes('Prior history'))
await assert.rejects(query.queryFn(), /scope changed/)
await parent.props.onClick()
assert.equal(opened.length, 1)
mod.noteRuns({ runs: [run] }, null)
page.render()
assert.notDeepEqual(globalThis.__omh.lastQuery.queryKey, query.queryKey)
owner = null
listener(owner)
assert.match(JSON.stringify(page.render()), /unresolved/)
assert.equal(globalThis.__omh.lastQuery.enabled, false)
for (const fn of disposers) fn()
assert.equal(listener, null)
console.log(JSON.stringify({ assertions: 'implicit REST follows the focused owner without leaking history' }))
""")

    def _run_script(self, script):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / "sdk.mjs"
            sdk.write_text(SDK_SHIM + r"""
export const ROUTES_AREA = 'routes'
export const SIDEBAR_NAV_AREA = 'sidebar.nav'
export const SESSION_ROW_AREAS = { trailing: 'sessionRow.trailing' }
host.navigate = () => {}
host.connections = async () => [
  { id: 'local', label: 'My laptop', kind: 'local' },
  { id: 'studio', label: 'Studio', kind: 'remote', primary: true },
  { id: 'cloud', label: 'Cloud', kind: 'cloud' },
  { id: 'ssh', label: 'Workbench', kind: 'ssh' }
]
host.agents = async () => ({ sources: [
  { connectionId: 'local', reachable: true }, { connectionId: 'studio', reachable: true },
  { connectionId: 'cloud', reachable: false, error: 'unreachable' },
  { connectionId: 'ssh', reachable: false, error: 'connect-on-demand' }
] })
host.profileRoutes = async () => ['local', 'studio', 'cloud', 'ssh'].flatMap(connectionId =>
  ['default', 'research'].map(profile => ({ connectionId, profile, targetProfile: profile, mode: connectionId === 'local' ? 'local' : 'remote' })))
host.activeConnectionId = () => globalThis.__omh.active || 'local'
host.state.profile = { get: () => 'default' }
host.state.focusedSessionOwner = { get: () => globalThis.__omh.owner || { connectionId: 'local', profile: 'default' } }
""", encoding="utf-8")
            react = root / "react.mjs"
            react.write_text(REACT_SHIM, encoding="utf-8")
            jsx = root / "jsx.mjs"
            jsx.write_text(JSX_SHIM, encoding="utf-8")
            plugin = root / "plugin.mjs"
            plugin.write_text(_rewrite_specifiers(PLUGIN_JS.read_text(encoding="utf-8"), {
                "@hermes/plugin-sdk": sdk.as_uri(), "react": react.as_uri(), "react/jsx-runtime": jsx.as_uri(),
            }), encoding="utf-8")
            harness = root / "harness.mjs"
            harness.write_text(script, encoding="utf-8")
            result = subprocess.run([str(NODE), str(harness), str(plugin), str(sdk)], text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("assertions", json.loads(result.stdout))
