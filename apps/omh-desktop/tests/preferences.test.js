import test from "node:test"
import assert from "node:assert/strict"
import { preferences, setPreference, chooseSource, suggestionPreferences, browserSettings } from "../ui/preferences.js"
import { webAddress, visitLink, linkMenu } from "../ui/links.js"
import { agentWork, agentsPage } from "../ui/agentWork.js"
import { markdown, transcript } from "../ui/render.js"
import { conversation } from "../ui/state.js"

test("chat links preserve quotes, punctuation, Unicode and balanced parentheses without fetching", () => {
  const view = markdown("[A <b>](https://example.org/wiki/A_(B)?a=1&b=2) · https://example.org/한글。")
  assert.match(view, /data-url="https:\/\/example.org\/wiki\/A_\(B\)\?a=1&amp;b=2"/)
  assert.match(view, /data-url="https:\/\/example.org\/한글"/)
  assert.match(view, /A &lt;b&gt;/)
  assert.doesNotMatch(view, /href=|src=|<b>/)
  assert.doesNotMatch(markdown("`https://example.org`\n```js\nhttps://example.org\n```"), /data-action="url"/)
  const chat = conversation({ history: [{role:"user",content:"Check http://localhost:3030/app."}] })
  assert.match(transcript(chat), /data-url="http:\/\/localhost:3030\/app"/)
})

test("refuse credentials, control characters, application protocols, ambiguous hosts and malformed addresses", async () => {
  const events = []
  for (const url of ["data:text/html,x", "file:///a", "http://user@example.org", "https://@example.org",
    "javascript:alert(1)", "http://tauri.localhost", "http://2130706433", "http://127.1:4200/",
    "https://x.y/\nquery", "http:///domain", "https://a.b/" + "a".repeat(8200), "ftp://example.org"]) {
    assert.equal(webAddress(url), null, url)
    assert.equal(await visitLink(url, "internal", {
      notify: () => events.push("invalid"), invoke: assert.fail, choose: assert.fail
    }), false)
  }
  assert.ok(events.length)
  assert.ok(webAddress("http://[::1]:4000"))
})

test("opening is explicit, failures return to the chooser, and no external browser is substituted", async () => {
  const url = "https://example.org/project?workspace=a&b=c"
  const calls = [], prompts = []
  const ctx = { invoke: async (name, args) => {calls.push([name, args]); return {ok:true}},
    choose: u => prompts.push(u.href), notify: () => {} }
  for (const target of ["ask","unknown","toString"]) assert.equal(await visitLink(url, target, ctx), false)
  assert.equal(calls.length, 0)
  for (const target of ["internal","system","aside"]) {
    assert.equal(await visitLink(url, target, ctx), true)
    assert.deepEqual(calls.at(-1), ["desktop_open_link",{url,target}])
  }
  assert.equal(await visitLink(url, "internal", {...ctx, invoke: async () => { throw Error("Unavailable") }}), false)
  assert.deepEqual(prompts, [url,url,url,url])
  assert.match(linkMenu(new URL(url),true), /data-action="copyLink"/)
  assert.doesNotMatch(linkMenu(new URL(url),false), /visit:aside/)
})

test("preferences persist only selected choices and safely handle damaged or blocked storage", () => {
  const db = new Map([["omh.desktop.linkTarget","other"]])
  const store = { getItem:key => db.get(key), setItem:(k,v) => db.set(k,v) }
  const s = preferences(store)
  assert.deepEqual(s, {linkTarget:"internal",promptHints:true,snow:true,followAgents:false,compactUpdates:true,showTabBar:true,autoOverview:true,queueFollowups:false})
  setPreference(s, "linkTarget", "system", assert.fail, store)
  setPreference(s, "promptHints", "", assert.fail, store)
  setPreference(s, "followAgents", "", assert.fail, store)
  setPreference(s, "compactUpdates", "", assert.fail, store)
  setPreference(s, "showTabBar", "", assert.fail, store)
  assert.equal(s.compactUpdates, false)
  assert.equal(s.showTabBar, false)
  setPreference(s, "queueFollowups", "", assert.fail, store)
  assert.equal(s.queueFollowups, true)
  assert.deepEqual(preferences(store),s)
  assert.match(browserSettings(s), /linkTarget:system"[^>]*aria-pressed="true"/)
  let warned = false
  setPreference(s, "linkTarget", "ask", () => {warned = true}, {setItem:() => {throw Error("full")}})
  assert.ok(warned)
  assert.equal(s.linkTarget,"ask")
})

test("saving an OMH source is confirmed, bound to the same profile and independent of the display switch", async () => {
  const s = {page:"general", connected:true, promptHints:true, connection:{suggestion_mode:"off"}}
  const writes = []
  let confirm
  const ctx = { rpc:async (name,args) => { writes.push([name,args]);return {mode:args.mode} },
    confirmAction:(_title,_desc,_label,save) => { confirm = save }, render:()=>{}, clear:()=>{}, notify:assert.fail }
  assert.doesNotMatch(suggestionPreferences(s), /data-action="promptHints"/)
  chooseSource(s,"hermes",ctx)
  assert.equal(writes.length,0)
  s.connection={suggestion_mode:"default"}
  await confirm()
  assert.equal(writes.length,0)
  chooseSource(s,"hermes",ctx)
  await confirm()
  assert.deepEqual(writes,[["suggestions.set",{mode:"hermes",previous:"default",confirmed:true}]])
  assert.match(suggestionPreferences(s), /source:hermes"[^>]*aria-pressed="true"/)
  assert.equal(s.promptHints,true)
})

test("agent activity lists a session once, keeps stable links and ignores finished and read-only work", () => {
  const live = conversation({session_id:"live",stored_id:"saved:one",title:"One <work>"})
  live.activeAgents.add("child")
  const s = {open:[live], sessions:[{id:"saved:one",running:true},{id:"old",status:"done"},
    {id:"waiting",needs_you:true},{id:"running",running:true}]}
  assert.equal(agentWork(s).length,3)
  assert.match(agentsPage(s), /1 subagent/)
  assert.match(agentsPage(s), /One &lt;work&gt;/)
  assert.match(agentsPage(s), /workChat:saved%3Aone/)
  s.sessions=[]
  live.activeAgents.clear()
  live.tasks = {persistent:{status:"paused"}}
  assert.equal(agentWork(s)[0].state,"Review")
  live.decisions.push({request_id:"wait"})
  assert.equal(agentWork(s)[0].state,"Needs you")
  live.readOnly=true
  assert.deepEqual(agentWork(s),[])
})
