import { btn, esc, icon } from "./art.js"
import { categoryMark } from "./dag-visuals.js"
import { dagBusy, mark } from "./render.js"
import { showTasks } from "./taskDock.js"

const back = () => btn("dagPick:back", icon("left") + "Back to DAG", "soft")

function commands(node, rows) {
  const details = [...rows].reverse().map((row, index) => {
    const code = Number.isInteger(row.exit) ? "Exit " + row.exit : "Exit unknown"
    const failed = row.receipt === "failed" || row.passed === false || (Number.isInteger(row.exit) && row.exit !== 0)
    const passed = !failed && (row.receipt === "passed" || row.passed === true)
    const result = row.receipt ? "Receipt · " + row.receipt + " · " + code :
      row.passed === false ? "Check failed · " + code : row.passed ? "Passed · " + code : code
    return '<details class="dagCommand" data-row="dagcmd-' + index + '"' + (failed ? " data-default-open open" : "") + '><summary><span class="' +
      (failed ? "dagError" : passed ? "green" : "dim") + '">' +
      icon(failed ? "x" : passed ? "verified" : "term") + esc(result) + '</span><code>' + esc(row.command) +
      '</code></summary><small class="dim">' + esc(row.tool) + '</small><pre>' +
      esc(row.output || "No output recorded.") + '</pre></details>'
  }).join("")
  return '<p class="dim">Attempt ' + esc(node.attempt) + ' · Recent commands and verification receipts</p>' +
    (details || '<p>No matching command results are available for this attempt.</p>') + back()
}

function routeLabel(choice) {
  const name = choice.model ? mark(choice.model, choice.provider) : icon("route")
  const label = choice.model || "Keep the original route"
  const meta = [choice.provider, choice.effort, choice.option].filter(Boolean).join(" · ")
  return name + '<span>' + esc(label) + '<small class="dim">' + esc(meta) + '</small></span>' +
    categoryMark(choice.category, true)
}

function routes(picker) {
  const explanation = picker.choices.length === 1 ? "This lane must use its existing route." :
    picker.backend === "default" ? "Choose a model for this repair only." :
      "Choose a category and its configured model for this repair only."
  return '<p class="dim">' + explanation + '</p><div class="retryChoices scroll">' +
    picker.choices.map((choice, index) => btn("dagPick:" + index,
      routeLabel(choice) + icon("right", "end"), "retryChoice")).join("") + '</div>' + back()
}

function confirmRoute(choice) {
  return '<div class="retryChoice selected">' + routeLabel(choice) + '</div>' +
    '<p>Hermes will request one repair node and any required verification. The failed attempt stays in the DAG. ' +
    'Normal approvals and run limits still apply.</p><div class="row">' +
    btn("dagPick:change", "Change route", "soft") +
    btn("dagConfirm", "Request retry", "primary end") + '</div>'
}

async function continueDag(s, key, idx, { call, modal, render, notify }) {
  const c = s.c, m = s.modal, epoch = s.epoch
  const submit = key === "dagResume"
  const handle = submit ? m?.dagStep?.handle : idx
  if (!handle || handle !== c.tasks.dag?.continue_handle || handle === c.continuedDag || dagBusy(c))
    return notify("Check the latest DAG state and finish pending work before continuing.")
  const request = submit ? { handle, confirmed: true, confirmation: m.dagStep.confirmation } : { handle }
  const entry = { role: "user", text: "Continue DAG " + c.tasks.dag.run_id, history: false }
  if (submit) c.messages.push(entry)
  c.pending = true
  try {
    const result = await call(c, "tasks.dag.continue", request)
    if (submit) {
      if (!result?.submitted) throw Error("Continuation unconfirmed. Check the conversation.")
      c.continuedDag = handle
    }
    if (s.c !== c || s.epoch !== epoch || s.modal !== m) return
    if (!submit) {
      if (!result.preview || !result.confirmation) throw Error("No next step is available.")
      return modal("Continue DAG · " + c.tasks.dag.run_id,
        '<p class="dim">Send this next step to Hermes in the current conversation?</p><pre class="dagPreview">' +
        esc(result.preview) + '</pre><div class="row">' + btn("close", "Cancel", "soft end") +
        btn("dagResume", "Continue DAG", "primary") + '</div>',
        { dagStep: { handle, confirmation: result.confirmation } })
    }
    s.modal = null
    notify("Next step sent to Hermes.")
  } catch (error) {
    if (submit) c.messages = c.messages.filter(row => row !== entry)
    throw error
  } finally {
    c.pending = false
    if (submit || s.modal === m) render()
  }
}

export async function dagAction(s, key, idx, { call, modal, render, notify, confirmAction }) {
  const c = s.c, m = s.modal, epoch = s.epoch
  if ((!m && key !== "dagContinue") || c.pending || s.busy) return
  if (key === "dagPick" && idx === "back")
    return modal("DAG", "", { inspectDag: true, nodeId: m.nodeId })
  if (!s.connected || s.offline || c.readOnly || !c.id || c.gap)
    return notify("Reconnect to this conversation first.")
  if (key === "dagPause") {
    const run = c.tasks.dag?.run_id || "this DAG"
    const runPause = async () => {
      const result = await call(c, "tasks.dag.pause", { confirmed: true })
      if (s.c !== c || s.epoch !== epoch) return
      const stopped = result?.interrupted?.length || 0
      notify(result?.already ? "DAG is already paused." :
        stopped ? `Paused ${run} and interrupted ${stopped} worker${stopped === 1 ? "" : "s"}.` : `Paused ${run}.`)
      modal("DAG", "", { inspectDag: true, nodeId: m?.nodeId })
      render()
    }
    return confirmAction
      ? confirmAction("Pause DAG?", `Hold ${run} and request interruption of its running workers?`, "Pause DAG", runPause)
      : runPause()
  }
  if (key === "dagResumeRun") {
    const result = await call(c, "tasks.dag.resume", {})
    if (s.c !== c || s.epoch !== epoch) return
    const redo = result?.redo?.length || 0
    notify(redo ? `Resumed DAG · ${redo} node${redo === 1 ? "" : "s"} reopened.` : "DAG pause lifted.")
    modal("DAG", "", { inspectDag: true, nodeId: m?.nodeId })
    render()
    return
  }
  if (key === "dagStopNode") {
    const node = c.tasks.dag?.nodes?.find(n => idx && n.handle === idx)
    if (!node || !node.stoppable) return notify("This node is no longer running.")
    const runStop = async () => {
      const result = await call(c, "tasks.dag.stop_node", { handle: idx, confirmed: true })
      if (s.c !== c || s.epoch !== epoch) return
      notify(result?.interrupted ? `Stop recorded and worker interrupted for ${node.id}.` :
        `Stop recorded for ${node.id}; waiting for worker to exit.`)
      modal("DAG", "", { inspectDag: true, nodeId: node.id })
      render()
    }
    return confirmAction
      ? confirmAction("Stop DAG node?", `Record stop and interrupt running worker for ${node.title || node.id}?`, "Stop node", runStop)
      : runStop()
  }
  if (key === "dagContinue" || key === "dagResume")
    return continueDag(s, key, idx, { call, modal, render, notify })
  const picker = m.dagPicker
  const handle = key === "dagPick" || key === "dagConfirm" ? picker?.handle : idx
  const node = c.tasks.dag?.nodes?.find(n => handle && n.handle === handle)
  if (!node) return notify("The DAG changed. Reopen the node to see its latest attempt.")
  const title = node.title || node.id
  const inspect = key === "dagCommands"
  if (!inspect && (!node.repairable || dagBusy(c)))
    return notify("Finish pending work and clear the composer before retrying.")
  if (key === "dagPick") {
    if (idx === "change") return modal("Retry · " + title, routes(picker), { dagPicker: picker, nodeId: node.id })
    const index = Number(idx)
    if (!Number.isInteger(index) || !picker.choices[index]) return
    return modal("Retry · " + title, confirmRoute(picker.choices[index]),
      { dagPicker: picker, nodeId: node.id, choice: index })
  }
  const submit = key === "dagConfirm"
  if (submit && !picker?.choices[m.choice]) return
  const request = submit ? { handle, confirmed: true, confirmation: picker.confirmation, choice: m.choice } : { handle }
  const method = inspect ? "tasks.dag.commands" : submit ? "tasks.dag.retry" : "tasks.dag.options"
  const entry = { role: "user", text: "", history: false }
  if (submit) {
    const model = picker.choices[m.choice].model
    entry.text = "Retry " + node.id + " in " + c.tasks.dag.run_id + (model ? " with " + model : "")
    c.messages.push(entry)
  }
  c.pending = true
  try {
    const result = await call(c, method, request)
    if (submit) {
      if (!result?.submitted) throw Error("Admission unconfirmed. Check the thread before retrying.")
      entry.text = result.request || entry.text
    }
    if (s.c !== c || s.epoch !== epoch || s.modal !== m) return
    if (inspect) return modal("Commands · " + title, commands(node, result.commands), { wide: true, nodeId: node.id })
    if (!submit) {
      const next = { handle, choices: result.choices, confirmation: result.confirmation, backend: result.backend }
      return modal("Retry · " + title, routes(next), { dagPicker: next, nodeId: node.id })
    }
    c.tab = "dag"
    showTasks(c)
    s.modal = null
    notify("Retry requested. The new node will show the observed model and outcome.")
  } catch (error) {
    if (submit) c.messages = c.messages.filter(row => row !== entry)
    throw error
  } finally {
    c.pending = false
    if (submit || s.modal === m) render()
  }
}
