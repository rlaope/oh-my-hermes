import assert from "node:assert/strict"
import test from "node:test"
import { taskView } from "../ui/render.js"
import { conversation, observe } from "../ui/state.js"

const draft = { id: "draft", title: "Draft changes", status: "running", model: "claude-sonnet" }
const read = { id: "read", title: "Read sources", status: "completed", worker: "researcher" }
const check = { id: "check", title: "Check output", status: "pending", depends_on: ["read", "draft"] }
const nodes = [{ id: "publish", status: "blocked", depends_on: ["check"] }, check, draft, read]
const dag = { nodes, status: "running" }
const todos = [{ content: "Review the brief", status: "completed" }]
const groups = html => [...html.matchAll(/<section class="dagLayer"[^>]*>(.*?)<\/section>/gs)].map(m => m[1])

test("Layers is scoped to nonempty DAGs and preserves the default Todo and graph views", () => {
  const c = conversation({ tasks: { todos, dag } })
  assert.match(taskView(c), /data-action="todos" class="tasktab selected" aria-pressed="true"/)
  assert.match(taskView(c), /todoCompact/)
  c.todoOpen = true
  assert.match(taskView(c), /Review the brief/)
  assert.doesNotMatch(taskView(c), /layerList|dagNetwork/)
  observe(c, "tasks.updated", { dag })
  assert.match(taskView(c), /dagNetwork/)
  c.tab = "layers"
  assert.match(taskView(c), /data-action="layers" class="tasktab selected" aria-pressed="true"/)
  assert.doesNotMatch(taskView(c), /dagNetwork/)
  c.tab = "dag"
  assert.match(taskView(c), /dagNetwork/)
  c.tab = "layers"
  observe(c, "tasks.updated", { todos })
  assert.match(taskView(c), /todoCompact/)
  c.todoOpen = true
  assert.match(taskView(c), /Review the brief/)
  assert.doesNotMatch(taskView(c), /data-action="layers"/)
  observe(c, "tasks.updated", { dag: { status: "starting", nodes: [] } })
  assert.doesNotMatch(taskView(c), /data-action="layers"|layerList|expandDag/)
  c.collapsed = true
  assert.equal(taskView(c), "")
})

test("dependency layers keep parallel workers together and preserve original detail actions after reordering", () => {
  const c = conversation()
  c.tab = "layers"
  for (const order of [nodes, [...nodes].reverse()]) {
    observe(c, "tasks.updated", { dag: { ...dag, nodes: order, continue_handle: "review" }, todos })
    const html = taskView(c)
    const list = groups(html)
    assert.equal(list.length, 3)
    assert.match(list[0], />Layer 1</)
    assert.match(list[0], /claude-color\.svg/)
    assert.match(list[0], /Draft changes · claude-sonnet · running/)
    assert.match(list[0], /Read sources · researcher · completed/)
    assert.match(list[1], />Layer 2<.*Check output · pending/s)
    assert.match(list[2], />Layer 3<.*publish · blocked/s)
    assert.match(html, /data-action="expandDag"/)
    assert.match(html, /data-action="dagContinue:review"/)
    assert.equal((html.match(/class="layerState clip"/g) || []).length, nodes.length)
    const actions = [...html.matchAll(/data-action="node:(\d+)"[^>]+aria-label="([^"]+)"/g)]
    assert.equal(actions.length, nodes.length)
    for (const [, index, label] of actions) {
      const node = order[Number(index)]
      assert.equal(label.split(" · ")[0], node.title || node.id)
    }
    c.running = true
    assert.doesNotMatch(taskView(c), /data-action="dagContinue:/)
    c.running = false
  }
})

test("repair references do not invent dependencies and node data stays inert", () => {
  const unsafe = '"><img src=x onerror="bad()">'
  const retry = { id: "retry", title: unsafe, status: "in_progress", model: "custom;display:none" + unsafe,
    repair_from: "draft", depends_on: [] }
  const html = taskView({ tab: "layers", tasks: { dag: { status: "running", nodes: [draft, retry] } } })
  assert.equal(groups(html).length, 1)
  assert.deepEqual(retry.depends_on, [])
  assert.match(html, /&lt;img src=x/)
  assert.match(html, />in progress</)
  assert.doesNotMatch(html, /<img src=x|style="[^"]*display:none|undefined/)
})
