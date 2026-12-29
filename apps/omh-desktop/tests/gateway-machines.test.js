import assert from "node:assert/strict"
import test from "node:test"
import { setImmediate as settle } from "node:timers/promises"
import { openGateway } from "../ui/gateway.js"
import { gatewayGraph } from "../ui/gateway-insights.js"
import { savedMachines, saveMachines, validMachine } from "../ui/gateway-machines.js"

function snapshot(name) {
  return {revision:"1", bots:[{name, state:"online", pid:5, host:name, files:["USER.md"], platforms:[]}],
    threads:[{profile:name, platform:"slack", title:"Channel", id:"conversation"}]}
}

test("the graph switches between saved machines, scoped by profile and without automatic connections", t => {
  const storage = globalThis.localStorage
  t.after(() => { globalThis.localStorage = storage })
  const map = new Map()
  globalThis.localStorage = {getItem:k => map.get(k), setItem:(k,v) => map.set(k,v)}
  for (const bad of [undefined, {}, "ssh host", "-oProxyCommand", "name@host", "bad;host", "bad\n", "a".repeat(129)])
    assert.equal(validMachine(bad), false)
  assert.equal(saveMachines("alpha", ["studio", "-unsafe", "studio", "office-2"]), true)
  assert.deepEqual(savedMachines("alpha"), ["studio", "office-2"])
  assert.deepEqual(savedMachines("beta"), [])
  const view = gatewayGraph({...snapshot("writer"), alias:"studio", machines:savedMachines("alpha")})
  assert.match(view, /Add machine/)
  assert.match(view, /This computer/)
  assert.match(view, /SSH · Read only/)
  assert.match(view, /data-key="studio" aria-pressed="true"/)
  assert.doesNotMatch(view, /-unsafe/)
})

function gateway(t, respond) {
  const previous = {document:globalThis.document, window:globalThis.window, localStorage:globalThis.localStorage}
  const nodes = new Map()
  function get(key) {
    if (!nodes.has(key)) nodes.set(key, {scrollTop:0, contains:() => false, focus(){}, scrollIntoView(){}})
    return nodes.get(key)
  }
  const root = {querySelector:get, querySelectorAll:() => [], setAttribute(){}, showModal(){this.open=true},
    close(){this.open=false; this.onclose()}, remove(){}}
  globalThis.document = Object.assign(new EventTarget(), {
    createElement:() => root, body:{append(){}}, hasFocus:() => true,
  })
  globalThis.window = new EventTarget()
  globalThis.localStorage = {getItem:() => '["lab","studio"]'}
  const calls = []
  t.after(() => { if (root.open) root.close(); Object.assign(globalThis, previous) })
  openGateway({profile:"work"}, {done(){}, async rpc(method, args = {}) {
    calls.push([method, args])
    return respond(method, args)
  }})
  const click = (gw, key = "") => root.onclick({target:{closest:() => ({dataset:{gw, key}, closest:() => null})}})
  return {get, calls, click}
}

test("machine switches invalidate pending files and snapshots, scope reads, and hide local restart", async t => {
  let release, respond
  const {click, get, calls} = gateway(t, (method, args) => {
    if (method === "gateway.document") return new Promise(resolve => { release = resolve })
    if (method === "gateway.machine.open") {
      if (args.alias === "lab") return new Promise(resolve => { respond = resolve })
      return {machine:"token", snapshot:{...snapshot("remote"), busy:true, alias:"", machine:"other"}}
    }
    if (method === "gateway.history") return {messages:[]}
    return snapshot("local")
  })
  await settle()
  assert.deepEqual(calls.map(([key]) => key), ["gateway.snapshot"])
  const reading = click("file", "USER.md")
  const connecting = click("switchMachine", "lab")
  await click("switchMachine", "studio")
  respond({machine:"late", snapshot:snapshot("stale")})
  release({text:"old private document"})
  await Promise.all([reading, connecting])
  assert.match(get(".gw-heading").innerHTML, /remote/)
  assert.doesNotMatch(get(".gw-heading").innerHTML, /restart|stale/)
  assert.doesNotMatch(get(".gw-reading").innerHTML, /old private/)
  await click("restart", "remote")
  await click("tab", "conversations")
  assert.deepEqual(calls.at(-1), ["gateway.history", {id:"conversation", before:null, machine:"token"}])
  await click("switchMachine")
  assert.equal(calls.at(-1)[1].machine, undefined)
  await click("tab", "bots")
  assert.match(get(".gw-heading").innerHTML, /Restart gateway/)
})

test("a lost SSH connection waits for explicit reconnect and never falls back to a local snapshot", async t => {
  const {click, calls, get} = gateway(t, (method, args) => {
    if (method === "gateway.machine.open") return {machine:"token", snapshot:snapshot("remote")}
    if (args.machine) throw Error("SSH offline")
    return snapshot("local")
  })
  await settle()
  await click("switchMachine", "studio")
  await click("refresh")
  assert.match(get(".gw-panel").innerHTML, /Reconnect/)
  assert.match(get(".gw-panel").innerHTML, /SSH offline/)
  assert.equal(calls.filter(([key]) => key === "gateway.machine.open").length, 1)
  assert.equal(calls.filter(([key,args]) => key === "gateway.snapshot" && !args.machine).length, 1)
  await click("refresh")
  assert.equal(calls.filter(([key]) => key === "gateway.machine.open").length, 2)
  assert.match(get(".gw-heading").innerHTML, /remote/)
})
