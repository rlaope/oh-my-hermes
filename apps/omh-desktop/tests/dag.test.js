import assert from "node:assert/strict"
import test from "node:test"
import { taskView, dagInspector } from "../ui/render.js"

const view = nodes => taskView({ tab: "dag", tasks: { dag: { status: "running", nodes } } })
const node = (id, model, depends_on = [], status = "completed") => ({ id, title: id, model, depends_on, status })
const tints = html => [...html.matchAll(/--trace:(hsl\(\d+ 78% 76%\))/g)].map(m => m[1])

test("Two models from one provider have distinct rails and matching outgoing paths", () => {
  const nodes = [
    node("read", "claude-haiku-5-5"),
    node("write", "claude-sonnet-5-6", [], "running"),
    node("review", undefined, ["read", "write"], "pending"),
  ]
  const html = view(nodes)
  const colors = tints(html)
  assert.equal(colors.length, 4)
  assert.notEqual(colors[0], colors[1])
  assert.deepEqual(colors.slice(0, 2), colors.slice(2))
  assert.equal((html.match(/claude-color.svg/g) || []).length, 2)
  assert.equal((html.match(/class="tracePulse"/g) || []).length, 1)
  assert.equal(new Set([...html.matchAll(/<circle cx="[^"]+" cy="([^"]+)"/g)].map(m => m[1])).size, 2)
  assert.deepEqual(tints(view(nodes.map(n => ({ ...n, status: "completed" })))), colors)
})

test("Unassigned work stays neutral and repeated custom model IDs stay consistent", () => {
  const html = view([node("gather"), node("first", "private/my-engine", ["gather"]), node("second", "private/my-engine")])
  assert.equal(tints(html).length, 2)
  assert.equal(new Set(tints(html)).size, 1)
  assert.doesNotMatch(html, /tracePulse|undefined|NaN/)
  assert.match(html, /data-action="node:0"/)
  assert.match(html, /data-action="node:2"/)
})

test("Only declared dependencies connect nodes, with long links routed above intermediate columns", () => {
  const html = view([node("A", "A"), node("B", "B", ["A"]), node("C", "C", ["A", "B", "missing"])])
  assert.equal((html.match(/<circle /g) || []).length, 3)
  assert.equal((html.match(/<path class="traceLink"/g) || []).length, 3)
  assert.match(html, /H[0-9]+/)
  assert.doesNotMatch(view([node("loop", "", ["loop"])]), /traceLink/)
})

test("Model, status and node text cannot inject markup or style declarations", () => {
  const value = '"><img src=x onerror="bad()">'
  const html = view([node(value, "custom;display:none" + value, [], value)])
  assert.doesNotMatch(html, /<img src=x|style="[^"]*display:none|class="[^"]*onerror/)
  assert.match(html, /&lt;img src=x/)
})

test("The expanded DAG follows node identity, has a model key and bounds live durations", () => {
  const read = { ...node("read", "model A", [], "running"), elapsed_seconds: 62.252894116, reason: "live read" }
  const write = { ...node("write", "model <B>", ["read"]), reason: "saved result" }
  const review = node("review", "model A", ["write"])
  const html = view([read, write, review])
  assert.match(html, /Expand DAG/)
  assert.match(html, />62\.25s</)
  assert.doesNotMatch(html, /252894/)
  const live = dagInspector({ status: "running", nodes: [write, read, review] }, null)
  assert.match(live, /live read/)
  assert.doesNotMatch(live, /saved result|model <B>/)
  assert.match(live, /model &lt;B&gt;/)
  assert.match(live, /opacity="0.36"/)
  for (const nodes of [[write, review, read], [read, write, review]]) {
    const details = dagInspector({ status: "running", nodes }, "write")
    assert.match(details, /saved result/)
    assert.match(details, /inspected" aria-pressed="true"/)
    assert.equal((details.match(/aria-pressed="false"/g) || []).length, 2)
    assert.doesNotMatch(details, /live read/)
    assert.equal((details.split("dagSplit")[0].match(/model A/g) || []).length, 1)
  }
  assert.match(dagInspector(null, "read"), /No nodes/)
})
