"""Run Review derives its words and the return comparison from observed desktop data."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from test_desktop_half import JSX_SHIM, NODE, PLUGIN_JS, SDK_SHIM, _rewrite_specifiers

# Just enough of React's state/effect lifecycle to drive the return row through
# visibility changes and navigation, including effect cleanup and remount.
_HOOKS = r"""
let cursor = 0, slots = [], pending = []
export function useState(init) {
  const i = cursor++
  if (!(i in slots)) slots[i] = typeof init === 'function' ? init() : init
  return [slots[i], next => { slots[i] = typeof next === 'function' ? next(slots[i]) : next }]
}
export function useEffect(effect, deps) {
  const i = cursor++
  if (slots[i] && deps.every((x, j) => slots[i].deps[j] === x)) return
  pending.push(() => { slots[i]?.clean?.(); slots[i] = {deps, clean: effect()} })
}
export function render(body) {
  cursor = 0
  const result = body()
  pending.splice(0).forEach(run => run())
  return result
}
export function unmount() { slots.forEach(slot => slot?.clean?.()); slots = [] }
"""

_SETUP = r"""
import assert from 'node:assert/strict'
import { RunChanges, runReview, delegationView, default as plugin, selectMachine } from './plugin.mjs'
import { render, unmount } from './react.mjs'
const listeners = new Set(), disposers = []
globalThis.document = {
  visibilityState: 'visible',
  head: {append() {}}, getElementById() {}, createElement: () => ({remove() {}}),
  addEventListener(type, callback) { assert.equal(type, 'visibilitychange'); listeners.add(callback) },
  removeEventListener(type, callback) { listeners.delete(callback) }
}
const install = () => plugin.register({
  restFeatures: {scope: true},
  rest() { assert.fail('review cannot read the network') },
  registerMany() {}, onDispose(fn) { disposers.push(fn) }
})
install()
selectMachine('studio', 'default')
const entry = {key: 'sess', run: 'export'}
const step = (id, state, extra) => ({id, label: id.toUpperCase(), state, ...extra})
const detail = (nodes, fields) => ({
  run: {...entry, state: 'running', verdict: 'unverified', updated: 11,
        counts: {total: nodes.filter(n => n.state !== 'superseded').length}, ...fields},
  nodes
})
const first = detail([step('a', 'running'), step('b', 'waiting'), step('c', 'ready')])
const next = detail([step('a', 'accepted'), step('b', 'running'), step('c', 'failed')], {updated: 12})
const picked = []
const draw = (d, receivedAt, extra) => render(() =>
  RunChanges({detail:d, receivedAt, entry, onPick:id => picked.push(id), ...extra}))
const show = state => { document.visibilityState = state; listeners.forEach(fn => fn()) }
const text = x => !x ? '' : Array.isArray(x) ? x.map(text).join('|') :
  typeof x === 'object' ? text(x.props.children) : x
"""


@unittest.skipUnless(NODE, "the uncompiled desktop renderer requires node")
class DesktopReviewTests(unittest.TestCase):
    def _drive(self, script: str) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp)
            urls = {}
            for specifier, filename, source in [
                ("@hermes/plugin-sdk", "sdk.mjs", SDK_SHIM),
                ("react", "react.mjs", _HOOKS),
                ("react/jsx-runtime", "jsx.mjs", JSX_SHIM),
            ]:
                (path / filename).write_text(source, encoding="utf-8")
                urls[specifier] = (path / filename).as_uri()
            source = _rewrite_specifiers(PLUGIN_JS.read_text(encoding="utf-8"), urls)
            (path / "plugin.mjs").write_text(source, encoding="utf-8")
            (path / "review.mjs").write_text(_SETUP + script, encoding="utf-8")
            result = subprocess.run(
                [str(NODE), "review.mjs"], cwd=temp, capture_output=True, text=True,
                env={**os.environ, "TZ": "UTC"}, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_focus_names_only_current_failures_and_direct_dependents(self) -> None:
        self._drive(r"""
globalThis.document.documentElement = {getAttribute: key => key === 'data-shell' ? 'portal' : ''}
const graph = {status:'active', name:'CSV', dag_run:'export', nodes:[
  {kind:'lane', state:'failed', status:'failed'}, {kind:'lane', state:'interrupted', status:'held'},
  {kind:'lane', state:'waiting', status:'ready'}, {kind:'lane', state:'waiting', status:'parked'}
]}
const summary = delegationView({delegation_graph:graph}).summary
for (const label of ['1 failed','1 held','1 ready','1 parked']) assert.ok(summary.includes(label), summary)
assert.doesNotMatch(summary, /interrupted|waiting/)
assert.match(delegationView({delegation_graph:{...graph, dag_run:''}}).summary, /1 interrupted/)
const d = detail([step('old', 'superseded'), step('fixed', 'repaired'),
  step('ci', 'parked', {parked:{wake_at:4600}}), step('test', 'failed'),
  step('package', 'held', {deps:['test','ci']})])
assert.deepEqual(runReview(d), {node:'test', text:'TEST failed. PACKAGE depends on it.', tone:'error'})
assert.doesNotMatch(runReview({...d, truncated:true}).text, /PACKAGE/)
d.nodes[4].deps = ['ci']
assert.doesNotMatch(runReview(d).text, /PACKAGE/)
d.nodes[3].state = 'blocked'
assert.match(runReview(d).text, /blocked/)
d.nodes[3].state = 'repaired'
assert.deepEqual(runReview(d), {node:'ci', text:'CI is parked. Wake time: 1/1 01:16:40.', tone:'warn'})
d.nodes[2].parked.wake_at = null
assert.equal(runReview(d).text, 'CI · parked')
d.nodes[2].state = 'interrupted'
assert.equal(runReview(d).text, 'CI · interrupted')
assert.equal(runReview(first).node, 'a')
for (const state of ['paused','cancelled','unavailable']) {
  const result = runReview(detail(next.nodes, {state}))
  assert.equal(result.node, '')
  assert.doesNotMatch(result.text, /failed|approval/)
}
""")

    def test_work_completion_and_verification_are_independent(self) -> None:
        self._drive(r"""
const complete = detail([step('form','accepted')], {state:'done',
  criteria:[{text:'Keyboard access', verdict:'unobserved'}]})
assert.deepEqual(runReview(complete), {
  node:'', text:'Work complete. No verification recorded for Keyboard access.', tone:'warn'})
complete.run.criteria.push({text:'Screen reader',verdict:'unmet'})
assert.equal(runReview(complete).text, 'Work complete. Unmet criterion: Screen reader')
complete.run.verdict = 'verify_failed'
assert.equal(runReview(complete).tone, 'error')
complete.run.verdict = 'verified'
assert.equal(runReview(complete).tone, 'ok')
complete.run.verdict = 'reported'
assert.deepEqual(runReview(complete), {
  node:'', text:'Work complete. OMH did not see every criterion pass itself.', tone:'muted'})
delete complete.run.verdict
assert.equal(runReview(complete).text, '')
assert.equal(runReview({...complete,error:'offline'}).text, '')
""")

    def test_visibility_and_return_use_only_the_last_visible_good_observation(self) -> None:
        self._drive(r"""
assert.equal(draw(first, 10000), null)
assert.equal(draw(first, 20000), null)
assert.equal(listeners.size, 1)
show('hidden')
assert.equal(draw(next, 30000), null)
show('visible')
assert.equal(draw(first, 20000), null, 'a cached answer is not a fresh observation')
assert.equal(draw(next, 40000, {stale:true}), null)
const result = draw(next, 50000)
assert.equal(text(result), 'Since 1/1 00:00:20|A · done|B · running|+1 more')
const buttons = result.props.children.filter(x => x.type === 'button')
assert.equal(buttons.length, 2)
buttons[1].props.onClick()
assert.deepEqual(picked, ['b'])
assert.equal(draw(first, 60000), null, 'a late older payload cannot replace the good point')
unmount()
assert.equal(listeners.size, 0)
const retried = detail([step('a','accepted'),step('b','running',{attempts:[{n:2}]}),step('c','failed')], {updated:13})
assert.equal(text(draw(retried, 70000)), 'Since 1/1 00:00:50|B · running · attempt 2')
unmount()
assert.equal(listeners.size, 0)
""")

    def test_no_cross_scope_or_incomplete_comparisons(self) -> None:
        self._drive(r"""
draw(first, 10000)
unmount()
assert.equal(draw(next, 0), null)
assert.equal(draw({...next, truncated:true}, 20000), null)
assert.equal(draw({...next, nodes:next.nodes.slice(1)}, 20000), null)
assert.equal(draw({...next, run:{...next.run, key:'other'}}, 20000), null)
assert.equal(draw({...next, run:{...next.run, run:'other'}}, 20000), null)
assert.equal(draw({...next, run:{...next.run, updated:null}}, 20000), null)
assert.equal(draw(detail([step('new','accepted'), ...next.nodes.slice(1)]), 20000), null)
unmount()
selectMachine('studio','research')
assert.equal(draw(next, 30000), null)
unmount()
selectMachine('studio','default')
assert.equal(draw(first, 40000), null)
unmount()
selectMachine('other','default')
assert.equal(draw(next, 50000), null)
unmount()
disposers.forEach(fn => fn())
install()
selectMachine('other','default')
assert.equal(draw(detail(first.nodes, {updated:14}), 60000), null)
""")

    def test_bounded_history_and_verdict_only_change(self) -> None:
        self._drive(r"""
draw(first, 10000)
unmount()
const judged = detail(first.nodes, {updated:12, verdict:'verify_failed'})
assert.equal(text(draw(judged, 20000)), 'Since 1/1 00:00:10|verify failed')
unmount()
for (let i=0; i<24; i++) {
  const run = 'r'+i
  assert.equal(draw(detail(first.nodes, {run}), 30000, {entry:{...entry, run}}), null)
  unmount()
}
assert.equal(draw(next, 40000), null, 'the least recently displayed run was evicted')
""")
