import assert from "node:assert/strict"
import test from "node:test"
import { restartAndVerify, restartTarget, restartReview } from "../ui/gateway-restart.js"
import { sourceAddress, matching, rail, transcript, documentText } from "../ui/gateway-view.js"
import { mergePage } from "../ui/gateway.js"
import { shortcutFor, shortcutAllowed } from "../ui/shortcuts.js"

const bots = (pid = 10, state = "connected") => [
  {name:"main", host:"main", state:"online", agents:0, pid, started:100, platforms:[]},
  {name:"atlas", host:"main", state:"shared", platforms:[{name:"slack",state}]},
]
const target = restartTarget(bots(), "atlas")

function scenario(samples, result = {ok:true}) {
  let time = 0
  const calls = [], messages = []
  return {
    calls, messages, block:() => "", now:() => time, wait: async ms => {time += ms},
    read:async () => {
      const value = samples.shift()
      if (value instanceof Error) throw value
      return {bots:value || bots()}
    },
    invoke:async (...args) => {calls.push(args); return result},
    progress: text => messages.push(text),
  }
}

test("shared restart targets the verified host once and waits for all members and connected listeners", async () => {
  assert.match(restartReview(target,""),/2 profiles.*0 active agents/)
  const ctx = scenario([bots(), bots(), new Error("offline"), [], bots(11).slice(0,1), bots(11,"reconnecting"), bots(12)])
  const data = await restartAndVerify(target, ctx)
  assert.equal(data.bots[0].pid, 12)
  assert.deepEqual(ctx.calls, [["desktop_restart",{scope:"gateway",profile:"main",confirmed:true}]])
  assert.match(ctx.messages.at(-1),/Waiting/)
})

test("changed, busy, already restarting, or unattached gateways cannot dispatch", async () => {
  assert.equal(restartTarget(bots(),"unknown"), null)
  const busy = bots(), pending = bots()
  busy[0].agents = 1
  pending[0].running = true
  for (const list of [busy, pending, [], bots(33), bots().slice(0,1), [...bots(),{...bots()[1],name:"other"}]]) {
    const ctx = scenario([list])
    await assert.rejects(restartAndVerify(target,ctx))
    assert.equal(ctx.calls.length,0)
  }
  const ctx = scenario([bots()])
  ctx.block = () => "pending approval"
  await assert.rejects(restartAndVerify(target,ctx), /pending approval/)
  assert.equal(ctx.calls.length,0)
})

test("declined and accepted-but-not-observed restarts are separate failures, never retried", async () => {
  const refused = scenario([bots()],{ok:false})
  await assert.rejects(restartAndVerify(target,refused), /declined/)
  const stalled = scenario([bots()])
  await assert.rejects(restartAndVerify(target,stalled), /unconfirmed/)
  assert.equal(stalled.calls.length,1)
  assert.equal(refused.calls.length,1)
})

test("source icons use only matching secure platform origins and archive text stays inert", () => {
  for (const [platform,host] of [["telegram","t.me"],["discord","discord.com"],["slack","app.slack.com"]]) {
    const url = "https://" + host + "/1234"
    assert.equal(sourceAddress({platform,url}),url)
    for (const bad of ["https://example.com/", "http://"+host+"/", "https://"+host+"@example.com/", "", "file:///"]) {
      assert.equal(sourceAddress({platform,url:bad}),"")
    }
  }
  const thread = {id:"im",profile:"atlas",platform:"discord",title:"<script>",channel:"Build",preview:"<img>",updated:10}
  const g = {threads:[thread],bots:bots(),query:"build",profile:"atlas",limit:60}
  assert.equal(matching(g).length,1)
  assert.doesNotMatch(rail(g, matching(g)),/<script>|<img>/)
  assert.equal(matching({...g,platform:"slack"}).length,0)
  const text = '<img src="https://example.com">'
  assert.doesNotMatch(transcript({history:{messages:[{id:"m",text,at:3}]}}), /<img /)
  assert.doesNotMatch(documentText({file:"USER.md",doc:{text}}), /<img /)
  const doc = {file:"SOUL.md",doc:{text:"# Style\n- Keep **posts** short."}}
  assert.match(documentText(doc), /<h3>Style<\/h3>.*<b>posts<\/b>/)
  assert.match(documentText({...doc,raw:true}), /# Style/)
})

test("paging and live append do not duplicate overlaps or lose older messages", () => {
  const page = (ids,before) => ({messages:ids.map(id=>({id})), before})
  const older = mergePage(page([3,4],"old"),page([1,2,3],null),true)
  assert.deepEqual(older,page([1,2,3,4],null))
  assert.deepEqual(mergePage(older,page([4,5],"next"),false),page([1,2,3,4,5],null))
  assert.deepEqual(mergePage(older,page([99],"gap"),false),page([99],"gap"))
})

test("the standalone view is reachable in connected and offline history", () => {
  assert.equal(shortcutFor({key:"G",metaKey:true,shiftKey:true},true),"gateway")
  assert.ok(shortcutAllowed({connected:true,offline:true},"gateway"))
})
