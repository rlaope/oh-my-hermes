import assert from "node:assert/strict"
import test from "node:test"
import { restartAndVerify, restartTarget, restartReview } from "../ui/gateway-restart.js"
import { botMark } from "../ui/gateway-mark.js"
import { sourceAddress, matching, rail, transcript, documentText, botHeader, filters } from "../ui/gateway-view.js"
import { setImmediate as settle } from "node:timers/promises"
import { mergePage, openGateway } from "../ui/gateway.js"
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

test("the directory identifies same-named bots and filters by status, host, model, file and platform", () => {
  const [main, atlas] = bots()
  const roster = [
    {...atlas, name:"atlas-west", display:"Atlas", files:["SOUL.md"], model:"gemini-3.8-flash"},
    {...atlas, name:"atlas-east", display:"Atlas", files:["USER.md"], model:"claude-sonnet-5-6"},
    {...main, agents:3, files:[]},
    {...main, name:"down", host:"", pid:null, state:"offline", files:[]},
  ]
  const g = {bots:roster, tab:"bots", query:"", limit:60, bot:"atlas-east", threads:[]}
  assert.deepEqual(matching(g).map(b => b.name), ["main", "atlas-east", "atlas-west", "down"])
  const html = rail(g, matching(g))
  assert.match(html, /@atlas-east/)
  assert.match(html, /@atlas-west/)
  assert.match(html, /claude-color.svg/)
  assert.match(html, /Slack · connected/)
  assert.ok(html.includes(botMark("atlas-east")))
  assert.notEqual(botMark("atlas-east"), botMark("atlas-west"))
  assert.doesNotMatch(botMark('<img src="x">'), /<img/)
  const shared = {...g, botState:"shared"}
  assert.match(filters(shared), /Shared<span>2<\/span>/)
  for (const query of ["MAIN", "slack", "atlas"]) assert.equal(matching({...shared, query}).length, 2)
  assert.equal(matching({...shared, query:"User.md"})[0].name, "atlas-east")
  assert.equal(matching({...shared, query:"gemini"})[0].name, "atlas-west")
  assert.equal(matching({...shared, query:"down"}).length, 0)
  assert.match(rail(shared, []), /No matches/)
  const details = botHeader(shared, roster[1])
  assert.match(details, /Shared gateway/)
  assert.match(details, /main · PID 10 · 3 active/)
  assert.match(details, /View usage for this bot/)
  assert.match(details, /data-profile="atlas-east"/)
  assert.match(botHeader(g, roster[3]), /No verified process/)
})

test("the bot overview separates connected platforms from archived conversations and links only its own data", () => {
  const [main, atlas] = bots()
  atlas.files = ["SOUL.md", "USER.md"]
  atlas.platforms.push({name:"telegram", state:"reconnecting"})
  const threads = [
    {id:"m", profile:"main", platform:"discord", title:"Other bot"},
    ...Array.from({length:5}, (_, i) => ({
      id:"s" + i, profile:"atlas", platform:i ? "slack" : "discord", title:"<thread " + i + ">",
    })),
  ]
  const g = {bots:[main,atlas],threads}
  const overview = documentText(g, atlas)
  assert.match(overview, /data-gw="filter" data-key="slack" data-profile="atlas"[^]*?Connected[^]*?<small>4<\/small>/)
  assert.match(overview, /data-key="telegram" data-profile="atlas" disabled/)
  assert.match(overview, /data-key="discord" data-profile="atlas"[^]*?History only/)
  assert.equal(overview.match(/data-gw="thread"/g).length, 4)
  assert.match(overview, /&lt;thread 0&gt;/)
  assert.doesNotMatch(overview, /Other bot|data-key="s4"|<thread /)
  assert.match(botHeader(g, atlas), /data-gw="routes"[^>]+data-key="atlas"/)
  assert.match(documentText({threads:[]}, {...main, files:[]}), /No platforms reported.*No profile documents found/s)
})

test("bot filters reflect the search and avoid a redundant status filter for a single state", () => {
  const g = {bots:bots(), tab:"bots", query:"atlas"}
  assert.equal(filters(g), "")
  assert.match(filters({...g, botState:"online"}), /Online<span>0<\/span>/)
  assert.match(filters({...g, botState:"shared"}), /All<span>1<\/span>/)
  assert.equal(filters({...g, query:"", bots:[g.bots[0]]}), "")
})

test("the conversation reader groups days, labels authors safely and tolerates missing or invalid message times", () => {
  const at = new Date(2026, 5, 16, 12).getTime() / 1000
  const history = {profile:"atlas", before:"page", messages:[
    {id:"a", role:"assistant", at, text:"Hello"},
    {id:"b", author:"<guest>", at:at+1, text:"Good afternoon"},
    {id:"c", role:"assistant", at:at+86400, text:"Next day"},
    {id:"d", at:1e20, text:"No date"},
  ]}
  const html = transcript({history})
  assert.equal(html.match(/class="gw-day"/g).length, 2)
  assert.ok(html.includes(botMark("atlas")))
  assert.match(html, /Load earlier messages/)
  assert.match(html, /&lt;guest&gt;/)
  assert.doesNotMatch(html, /<guest>/)
  assert.match(html, /Unknown time/)
})

test("the profile library lists only available files and preserves Hermes separators in raw mode", () => {
  const doc = {text:"First note\n§\nSecond § note\n```\n§\n```"}
  const library = documentText({file:"", doc}, {files:["USER.md", "MEMORY.md"]})
  assert.match(library, /USER.md/)
  assert.match(library, /MEMORY.md/)
  assert.doesNotMatch(library, /First note|SOUL.md/)
  const preview = documentText({file:"MEMORY.md", doc})
  assert.match(preview, /First note<\/div><hr><div>Second § note/)
  assert.match(preview, /<pre>§<\/pre>/)
  assert.ok(documentText({file:"MEMORY.md", doc, raw:true}).includes(doc.text))
})

test("Gateway starts on Bots and discards a document that finishes loading after returning to the overview", async t => {
  const previous = {document:globalThis.document, window:globalThis.window}
  const nodes = new Map()
  const panel = key => {
    if (!nodes.has(key)) nodes.set(key, {scrollTop:0, contains:() => false, scrollIntoView(){}, focus(){}})
    return nodes.get(key)
  }
  const root = {querySelector:panel, querySelectorAll:() => [], setAttribute(){}, showModal(){this.open = true},
    close(){this.open = false; this.onclose()}, remove(){}}
  globalThis.document = Object.assign(new EventTarget(), {
    createElement:() => root, body:{append(){}}, hasFocus:() => true,
  })
  globalThis.window = new EventTarget()
  t.after(() => { root.close(); Object.assign(globalThis, previous) })
  const calls = []
  let resolveFile
  openGateway({}, {done(){}, async rpc(key, args) {
    calls.push([key, args])
    if (key === "gateway.document") return new Promise(resolve => { resolveFile = resolve })
    return {revision:"1", bots:bots().map(b => ({...b, files:["USER.md"]})),
      threads:[{id:"private", profile:"main", platform:"slack", title:"Private conversation"}]}
  }})
  const click = (gw, key) => root.onclick({target:{closest:() => ({dataset:{gw, key}, closest:() => null})}})
  await settle()
  assert.deepEqual(calls.map(([key]) => key), ["gateway.snapshot"])
  assert.match(panel(".gw-reading").innerHTML, /USER.md/)
  assert.doesNotMatch(panel(".gw-list").innerHTML, /Private conversation/)
  await click("state", "shared")
  assert.match(panel(".gw-heading").innerHTML, /Shared gateway/)
  const selected = panel('.gw-list [aria-pressed="true"]')
  selected.scrollIntoView = () => { panel(".gw-list").scrollTop = 320 }
  await click("state", "")
  assert.equal(panel(".gw-list").scrollTop, 320)
  assert.match(panel(".gw-heading").innerHTML, /Shared gateway/)
  const pending = click("file", "USER.md")
  assert.deepEqual(calls.at(-1), ["gateway.document", {profile:"atlas", name:"USER.md"}])
  await click("files")
  resolveFile({text:"Private user preference"})
  await pending
  assert.doesNotMatch(panel(".gw-reading").innerHTML, /Private user preference/)
  await click("routes", "atlas")
  assert.match(panel(".gw-panel").innerHTML, /value="atlas" selected/)
  assert.doesNotMatch(panel(".gw-panel").innerHTML, /Private conversation/)
  await click("tab", "conversations")
  assert.equal(calls.at(-1)[0], "gateway.history")
})
