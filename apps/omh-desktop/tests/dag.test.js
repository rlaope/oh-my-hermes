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

test("DAG labels omit the context suffix but preserve the route for inspection", () => {
  const nodes = [node("review", "claude-opus-5-6[1m]")]
  for (const html of [view(nodes), dagInspector({status:"completed", nodes}, "review")]) {
    assert.match(html, /claude-opus-5-6\[1m\]/)
    const visible = html.replace(/<[^>]+>/g, "")
    assert.match(visible, /Opus 5\.6/)
    assert.doesNotMatch(visible, /\[1m\]/)
  }
})

test("Graph, inspector and Layers show the recorded effort and a single escaped task summary", () => {
  const task = { ...node("Audit", "openai/gpt-6.3-astra"), summary: "Check <guide> & routes", effort: "xhigh" }
  const unknown = { ...node("Wait", "", ["Audit"], "pending"), effort: "high" }
  const dag = { nodes: [task, unknown], status: "running" }
  for (const html of [view(dag.nodes), dagInspector(dag, "Audit"), taskView({ tab: "layers", tasks: { dag } })]) {
    assert.equal((html.match(/class="dagBrief clip"/g) || []).length, 1)
    assert.match(html, /class="dagBrief clip">Check &lt;guide&gt; &amp; routes<\/span>/)
    assert.match(html, /GPT-6\.3 Astra<\/span><span class="dagEffort clip">Extra high</)
    assert.match(html, /aria-label="Audit · openai\/gpt-6\.3-astra · Reasoning Extra high · completed · Check &lt;guide&gt;/)
    assert.doesNotMatch(html, /<guide>|Reasoning High|>Default</)
  }
  assert.match(dagInspector(dag, "Audit"), /class="dagDescription">Check &lt;guide&gt;/)
  assert.match(view([{ ...task, effort: "none" }]), /dagEffort clip">Off</)
  assert.doesNotMatch(view([{ ...task, effort: "?" }]), /dagEffort/)
  assert.doesNotMatch(view([{ ...task, effort: '"><img src=x>' }]), /<img src=x>/)
})

test("Longer task cards keep their incoming and outgoing edges on the vertical center", () => {
  const tasks = [{ ...node("A", "model"), summary: "Review the documentation" }, node("B", "model", ["A"])]
  for (const html of [view(tasks), dagInspector({ nodes: tasks }, "B"), view(tasks.map(n => ({ ...n, summary: "" })))]) {
    const height = Number(html.match(/--node-height:(\d+)px/)[1])
    assert.equal(height, html.includes("dagBrief") ? 82 : 68)
    const tops = [...html.matchAll(/;top:(\d+)px;/g)].map(m => +m[1])
    const [, start, end] = html.match(/class="traceLink" d="M\d+ (\d+)C[^"]* (\d+)"/)
    assert.deepEqual(tops.map(y => y + height / 2), [+start, +end])
  }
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

test("An eight-node inspector fits three layers with aligned card and port coordinates", () => {
  const nodes = [
    node("a", "google/gemini"), node("b", "google/gemini"),
    node("c", "deepseek/flash"), node("d", "deepseek/flash"),
    node("e", "claude", ["a", "b"]), node("f", "claude", ["b", "c"]),
    node("g", "openai/gpt", ["d"]), node("h", "openai/gpt", ["e", "f", "g"]),
  ]
  const html = dagInspector({ nodes, status: "completed" }, "h")
  const [, canvas, height] = html.match(/viewBox="0 0 (\d+) (\d+)" preserveAspectRatio="none"/)
  assert.ok(Number(height) > 4 * 68)
  const [, span, minimum, card] = html.match(/width:min\(100%, (\d+)px\);min-width:(\d+)px;.*?--node-width:([.\d]+)%/)
  assert.equal(span, canvas)
  assert.ok(+minimum <= 640, "the smallest split view leaves 640px for the graph")
  const starts = [...html.matchAll(/left:([.\d]+)%;top:/g)].map(match => Number(match[1]))
  assert.equal(starts.length, 8)
  assert.equal(new Set(starts).size, 3)
  assert.ok(starts.every(x => x > 0 && x + Number(card) < 100))
  const ports = [...html.matchAll(/<circle cx="([.\d]+)"/g)].map(match => Number(match[1]))
  assert.equal(ports.length, 8)
  assert.ok(ports.every(port => starts.some(x => Math.abs(x * span / 100 - port - 3) < 0.001)))
})

test("Category marks, execution, acceptance and goal verification remain independent", () => {
  const writing = { ...node("Write", "anthropic/claude"), category: "writing", outcome: "accepted" }
  const review = { ...node("Review", "openai/gpt", ["Write"], "failed"), category: "review-deep", outcome: "blocked" }
  const dag = { status: "blocked", verdict: "unverified", nodes: [writing, review] }
  const html = dagInspector(dag, "Write")
  assert.match(html, /Write · writing · anthropic\/claude · completed/)
  assert.match(html, /Planned category · writing/)
  assert.match(html, /Planned category · review-deep/)
  assert.match(html, /Goal <\/span>unverified/)
  assert.match(html, /Outcome <\/span>accepted/)
  assert.match(dagInspector(dag, "Review"), /Outcome <\/span>blocked/)
  assert.doesNotMatch(dagInspector(dag, "Review"), /Outcome <\/span>accepted/)
  const custom = dagInspector({ nodes: [{ ...review, category: '"><img src=x>', outcome: '<script>' }] })
  assert.match(custom, /&lt;img src=x&gt;/)
  assert.doesNotMatch(custom, /<img src=x>|<script>|undefined|NaN/)
})
