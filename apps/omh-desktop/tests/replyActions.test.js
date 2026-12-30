import assert from "node:assert/strict"
import test from "node:test"
import { replyActions, reactToReply } from "../ui/replyActions.js"
import { transcript } from "../ui/render.js"
import { conversation, observe } from "../ui/state.js"

const reply = { role: "assistant", text: "Done" }
const local = () => ({ id: "abc", messages: [{ ...reply, row_id: 9 }, { ...reply }] })
const noop = () => {}
const confirmed = (row_id, emoji) => ({ row_id, reactions: emoji ? [{ author: "user", emoji }] : [] })

test("only the latest idle local reply forks, older addressed replies still accept feedback", () => {
  const c = local()
  assert.equal(transcript(c).match(/data-action="fork"/g).length, 1)
  assert.match(replyActions(c, 0), /data-action="upvote:0"/)
  assert.doesNotMatch(replyActions(c, 0), /data-action="fork"/)
  assert.match(replyActions(c, 1), /Copy reply.*Fork this conversation.*React with thumbs up.*React with thumbs down/)
  for (const flag of ["running", "pending"])
    assert.doesNotMatch(replyActions({ ...c, [flag]: true }, 1), /fork|upvote|downvote/)
  for (const patch of [{ readOnly: true }, { gap: true }, { id: "" }]) {
    const rendered = transcript({ ...c, ...patch })
    assert.match(rendered, /Copy reply/)
    assert.doesNotMatch(rendered, /data-action="(?:fork|upvote|downvote)/)
  }
  for (const patch of [{ streaming: true }, { text: "" }, { role: "user" }])
    assert.equal(replyActions({ ...c, messages: [{ ...reply, ...patch }] }, 0), "")
})

test("a confirmed reaction binds to one row, switches, then clears without resending the reply", async () => {
  const c = local()
  const writes = []
  const call = async (target, method, params) => {
    assert.equal(target, c)
    assert.equal(method, "message.react")
    writes.push(params)
    return confirmed(10, params.emoji)
  }
  await reactToReply(c, 1, "upvote", call, noop)
  assert.match(replyActions(c, 1), /aria-pressed="true" aria-label="Remove thumbs up"/)
  await reactToReply(c, 1, "downvote", call, noop)
  assert.match(replyActions(c, 1), /aria-pressed="true" aria-label="Remove thumbs down"/)
  await reactToReply(c, 1, "downvote", call, noop)
  assert.doesNotMatch(replyActions(c, 1), /aria-pressed="true"/)
  assert.deepEqual(writes, [{ latest_text: "Done", emoji: "👍" }, { row_id: 10, emoji: "👎" }, { row_id: 10, emoji: null }])
  assert.equal(c.messages[0].reactions, undefined)
})

test("ignore duplicate clicks and release both controls after a missing or mismatched confirmation", async () => {
  const c = local()
  const row = c.messages[0]
  row.reactions = [{ author: "agent", emoji: "👍" }]
  const wait = reactToReply(c, 0, "upvote", async (_, method, params) => {
    assert.deepEqual(params, { row_id: 9, emoji: "👍" })
    return confirmed(8, "👍")
  }, noop)
  assert.equal(replyActions(c, 0).match(/disabled /g).length, 2)
  await reactToReply(c, 0, "downvote", assert.fail, noop)
  await assert.rejects(wait, /did not confirm/)
  await assert.rejects(reactToReply(c, 0, "downvote", async () => { throw Error("Offline") }, noop), /Offline/)
  assert.deepEqual(row.reactions, [{ author: "agent", emoji: "👍" }])
  assert.doesNotMatch(replyActions(c, 0), /disabled |aria-pressed="true"/)
})

test("never send an ambiguous reaction or apply a response across a session or history change", async () => {
  for (const patch of [{ id: "" }, { gap: true }, { readOnly: true }, { running: true }, { pending: true }])
    await reactToReply({ ...local(), ...patch }, 1, "upvote", assert.fail, noop)
  const c = local()
  await reactToReply(c, 0, "constructor", assert.fail, noop)
  await reactToReply(c, 9, "upvote", assert.fail, noop)
  for (const patch of [{ row_id: undefined }, { streaming: true }, { role: "user" }, { text: "" }])
    await reactToReply({ ...c, messages: [{ ...c.messages[0], ...patch }, reply] }, 0, "upvote", assert.fail, noop)
  for (const change of [target => { target.id = "other" }, target => { target.messages = local().messages }]) {
    const target = local()
    const row = target.messages[0]
    const wait = reactToReply(target, 0, "upvote", async () => confirmed(9, "👍"), noop)
    change(target)
    await wait
    assert.equal(row.reactions, undefined)
    assert.equal(target.messages[0].reactions, undefined)
  }
})

test("a foreground timer remains visible between two command batches", t => {
  let now = 1_800_000_000_000
  t.mock.method(Date, "now", () => now)
  const c = conversation()
  observe(c, "message.start", { turn_id: "t" })
  for (const [i, command] of ["ls", "pwd", "sleep 600", "ls", "pwd"].entries())
    observe(c, "tool.start", { name: "terminal", tool_id: String(i), args: { command } })
  now += 360000
  assert.match(transcript(c), /Running 2 commands.*Waiting for 10m timer · 4m left.*Running 2 commands/s)
})
