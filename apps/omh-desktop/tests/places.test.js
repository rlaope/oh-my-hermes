import assert from "node:assert/strict"
import test from "node:test"
import { doctorSection, localModelsSection, proofreadBar, skillBadge } from "../ui/omhTools.js"
import { placesPage } from "../ui/placesView.js"
import { dagInspector, nodeDetails } from "../ui/render.js"
import { dagAction } from "../ui/dag.js"
import { conversation } from "../ui/state.js"

test("omhTools renders Doctor, Local runtimes, Proofread suggestions, and Skill-eval badges safely", () => {
  const docHtml = doctorSection({
    connected: true,
    offline: false,
    doctor: {
      loading: false,
      data: {
        ok: false,
        counts: { ok: 5, warning: 1, error: 0 },
        checks: [{ name: "plugin_sync", ok: false, severity: "warning", message: "Needs sync", next_action: "Run omh setup" }],
      },
    },
  })
  assert.match(docHtml, /data-action="runDoctor"/)
  assert.match(docHtml, /1 warnings · 5 passed/)
  assert.match(docHtml, /Run omh setup/)

  const lmHtml = localModelsSection({
    connected: true,
    offline: false,
    localModels: {
      loading: false,
      data: {
        engines: [{ engine: "ollama", label: "Ollama", endpoint: "http://127.0.0.1:11434/api/tags", status: "ok", model_count: 1 }],
        models: [{ engine: "ollama", engine_label: "Ollama", model: "qwen3:32b", params_b: 32, num_ctx: 65536, recommended_ctx: 32768 }],
        plan: { status: "ready", apply_command: "omh local-setup --apply --preset local-only --model qwen3:32b", warnings: [] },
      },
    },
  })
  assert.match(lmHtml, /Ollama · 1/)
  assert.match(lmHtml, /qwen3:32b/)
  assert.match(lmHtml, /data-action="copyLocalCmd"/)

  const prHtml = proofreadBar({
    c: { id: "s1" },
    proofread: {
      sessionKey: "s1",
      loading: false,
      issues: [{ start: 0, end: 3, original: "teh", message: "Typo", replacements: ["the"] }],
    },
  })
  assert.match(prHtml, /Proofread.*1 suggestion/)
  assert.match(prHtml, /data-action="proofreadApply:0:0"/)

  const badge = skillBadge("/demo-skill", { data: { skills: [{ name: "demo-skill", status: "loads", summary: "" }] } })
  assert.match(badge, /skillFitBadge ok.*OK/)
})

test("placesPage renders Work Board, Signals, Cron Inbox, and Artifacts tabs", () => {
  const base = {
    profile: "default",
    places: {
      tab: "board",
      loading: false,
      data: {
        work_board: { units: [{ id: "u1", title: "Release 0.1.28", status: "running", model: "gpt-5" }] },
        signals: {
          incidents: [{ id: "inc1", job_id: "nightly", state: "open", failure_type: "timeout", error: "Timed out" }],
          watches: [{ id: "w1", job_name: "PR Watch", health: "healthy_quiet", summary: "Idle" }],
          executions: [],
          suggestions: [],
          conduit_events: [],
        },
        inbox: {
          unread_count: 1,
          read_only_fallback: true,
          items: [{ id: "s1", job_name: "Daily brief", preview: "Summary ready", unread: true }],
        },
        artifacts: [{ id: "a1", kind: "kanban_attachment", title: "plan.md", source: "kanban:default", preview_text: "# Plan" }],
      },
    },
  }
  assert.match(placesPage(base), /Release 0\.1\.28/)
  assert.match(placesPage({ ...base, places: { ...base.places, tab: "signals" } }), /Timed out.*PR Watch/s)
  assert.match(placesPage({ ...base, places: { ...base.places, tab: "inbox" } }), /SQLite cron inbox fallback.*Daily brief/s)
  assert.match(placesPage({ ...base, places: { ...base.places, tab: "artifacts" } }), /plan\.md/)
})

test("dagInspector exposes Pause/Resume/Stop controls and dagAction enforces confirmation", async () => {
  const runningDag = {
    run_id: "run-42",
    status: "running",
    paused: false,
    nodes: [
      { id: "n1", title: "Build UI", status: "running", handle: "h1", subagent_id: "sub-1", stoppable: true },
    ],
  }
  const html = dagInspector(runningDag, "n1")
  assert.match(html, /data-action="dagPause"/)
  assert.match(html, /data-action="dagStopNode:h1"/)
  assert.match(nodeDetails(runningDag.nodes[0]), /Stop node/)

  const pausedHtml = dagInspector({ ...runningDag, paused: true }, "n1")
  assert.match(pausedHtml, /data-action="dagResumeRun"/)

  const c = conversation({ session_id: "s1" })
  c.tasks = { dag: runningDag }
  const calls = []
  const notes = []
  let pendingConfirm = null
  const s = { connected: true, offline: false, busy: false, epoch: 1, c, modal: { inspectDag: true, nodeId: "n1" } }
  const helpers = {
    call: async (_c, method, params) => {
      calls.push([method, params])
      return method === "tasks.dag.pause"
        ? { status: "paused", interrupted: ["sub-1"] }
        : method === "tasks.dag.stop_node"
          ? { status: "recorded", interrupted: true }
          : { status: "resumed", redo: ["n1"] }
    },
    modal: () => {},
    render: () => {},
    notify: msg => notes.push(msg),
    confirmAction: (_t, _body, _accept, fn) => { pendingConfirm = fn },
  }

  await dagAction(s, "dagPause", "", helpers)
  assert.equal(calls.length, 0)
  await pendingConfirm()
  assert.deepEqual(calls[0], ["tasks.dag.pause", { confirmed: true }])

  pendingConfirm = null
  await dagAction(s, "dagStopNode", "h1", helpers)
  assert.equal(calls.length, 1)
  await pendingConfirm()
  assert.deepEqual(calls[1], ["tasks.dag.stop_node", { handle: "h1", confirmed: true }])

  await dagAction(s, "dagResumeRun", "", helpers)
  assert.deepEqual(calls[2], ["tasks.dag.resume", {}])
  assert.ok(notes.some(n => /Resumed DAG/.test(n)))
})
