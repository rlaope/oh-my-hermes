import assert from "node:assert/strict"
import test from "node:test"
import { conversation } from "../ui/state.js"
import { sidebar } from "../ui/sidebar.js"
import { availableUpdates, checkUpdates, updateNotice, versionsPage, requestUpdate, requestRestart,
  toggleRestartGateway, restartBlock, updateProgress } from "../ui/updates.js"

function setup() {
  const c = conversation()
  const s = { c, tabs:[c], open:[], closedTabs:[], sessions:[], connected:true, epoch:1,
    profile:"default", env:{hermes_version:"1.1.2",version:"7.0.0"}, desktopVersion:"0.1.10", page:"versions" }
  const calls = [], notices = [], dialogs = []
  const actions = { render() {}, notify: value => { notices.push(value) },
    invoke: async (name,args) => { calls.push([name,args]); return {ok:true} },
    remember: () => calls.push(["remember"]), recover: async force => calls.push(["recover",force]),
    modal: (title,content,options) => { s.modal={title,content,...options}; dialogs.push(s.modal);return s.modal },
    confirmAction: (title,text,label,accept) => ({title,text,label,accept}),
  }
  return {s,c,calls,notices,actions,dialogs}
}
const release = {hermes:"1.1.3",omh:"7.0.1",desktop:"0.1.11",currentDesktop:"0.1.10",unavailable:[]}

test("sidebar update button appears above profile only for a valid newer version", () => {
  const {s}=setup()
  s.folded=new Set()
  assert.equal(updateNotice(s),"")
  for (const v of ["7.0.0","6.9.0","7.0.0-beta","<new>","",null]) {
    s.updateAvailable={omh:v}
    assert.equal(updateNotice(s),"")
  }
  s.updateAvailable={omh:"7.0.1",hermes:"1.1.3"}
  const html=sidebar(s)
  assert.match(html,/data-action="versions" class="sidebarUpdate"/)
  assert.match(html,/title="Hermes Agent 1.1.3 · OMH 7.0.1"/)
  assert.ok(html.indexOf('class="sidebarUpdate"')<html.indexOf('class="profile row"'))
  s.env.version="7.0.1"
  s.env.hermes_version="1.1.3"
  assert.doesNotMatch(sidebar(s),/sidebarUpdate/)
})

test("release checks are single-flight, bounded on focus, refreshable, and skip offline", async () => {
  const {s,actions,calls}=setup()
  let finish, now=100000
  actions.now=()=>now
  actions.invoke=(...args)=> {calls.push(args);return new Promise(resolve=>{finish=resolve})}
  const first=checkUpdates(s,actions)
  assert.equal(s.updateChecking,true)
  await checkUpdates(s,actions,true)
  assert.equal(calls.length,1)
  finish(release)
  await first
  assert.equal(s.updateChecking,false)
  assert.equal(availableUpdates(s).length,3)
  assert.deepEqual(calls[0],['desktop_check_updates',{refresh:false,versions:{hermes:'1.1.2',omh:'7.0.0'}}])
  now+=3599000
  await checkUpdates(s,actions)
  assert.equal(calls.length,1)
  const second=checkUpdates(s,actions,true)
  finish({...release,unavailable:['desktop']})
  await second
  assert.equal(calls.length,2)
  s.offline=true
  await checkUpdates(s,actions,true)
  assert.equal(calls.length,2)
})

test("stale profile results and failed checks never announce a completed check", async () => {
  const {s,actions}=setup()
  let finish
  actions.invoke=()=>new Promise(resolve=>{finish=resolve})
  const pending=checkUpdates(s,actions)
  s.epoch++
  finish(release)
  await pending
  assert.equal(s.updateAvailable,undefined)
  assert.equal(s.updateChecked,undefined)
  actions.invoke=async()=>{throw Error("offline")}
  await checkUpdates(s,actions,true)
  assert.match(versionsPage(s),/Could not check for updates/)
  assert.doesNotMatch(versionsPage(s),/Up to date|You’re up to date/)
  actions.invoke=async()=>({})
  await checkUpdates(s,actions,true)
  assert.doesNotMatch(versionsPage(s),/Up to date|You’re up to date/)
})

test("restart asks once, defaults gateway off, and leaves Later without an invocation", async () => {
  const {s,actions,calls}=setup()
  const later=requestRestart(s,actions)
  assert.match(later.content,/Later/)
  assert.match(later.content,/data-action="restartGateway"[^>]*aria-pressed="false"/)
  assert.match(later.content,/Busy work blocks its restart/)
  assert.deepEqual(calls,[])
  s.modal=null
  const accepted=requestRestart(s,actions)
  await accepted.confirm()
  await accepted.confirm()
  assert.deepEqual(calls,[['remember'],['desktop_restart',{confirmed:true,scope:'app',profile:'default'}]])
})

test("gateway choice changes only the restart scope and gateway-only preserves drafts", async () => {
  const {s,actions,calls}=setup()
  const dialog=requestRestart(s,actions)
  toggleRestartGateway(s,actions.render)
  assert.match(s.modal.content,/aria-pressed="true"/)
  await dialog.confirm()
  assert.equal(calls[1][1].scope,"both")
  calls.length=0
  s.c.draft="private unsent text"
  const gateway=requestRestart(s,actions,true)
  assert.doesNotMatch(gateway.content,/private unsent text/)
  await gateway.confirm()
  assert.deepEqual(calls,[['desktop_restart',{confirmed:true,scope:'gateway',profile:'default'}],['recover',true]])
})

test("restart never discards drafts, staged files, active tasks, or pending decisions", async () => {
  const changes=[s=>s.c.draft="keep",s=>s.c.files.push("photo"),s=>s.c.running=true,
    s=>s.c.tasks.persistent={status:"running"},s=>s.c.tasks.dag={status:"running"},
    s=>s.c.decisions.push({id:"1"}),s=>s.closedTabs.push({draft:"closed draft"}),s=>s.offline=true,
    s=>s.sessions.push({needs_you:true}),s=>s.restoring=true]
  for (const change of changes) {
    const {s,actions,calls}=setup()
    const dialog=requestRestart(s,actions)
    change(s)
    assert.ok(restartBlock(s))
    await dialog.confirm()
    assert.deepEqual(calls,[])
    const blocked=requestRestart(s,actions)
    assert.match(blocked.content,/data-action="confirm"[^>]*disabled/)
  }
})

test("changed profile or native busy refusal cannot silently restart", async () => {
  const {s,actions,calls,notices}=setup()
  const changed=requestRestart(s,actions)
  s.profile="other"
  await changed.confirm()
  assert.deepEqual(calls,[])
  actions.invoke=async()=>{throw Error("Another profile has running work.")}
  const busy=requestRestart(s,actions,true)
  await busy.confirm()
  assert.equal(s.restarting,false)
  assert.match(s.restartError,/running work/)
  assert.match(versionsPage(s),/role="alert">Another profile/)
  assert.equal(notices.length,2)
})

test("successful update prompts restart after recovery and preserves its results", async () => {
  const {s,actions,calls}=setup()
  actions.invoke=async()=>({steps:[{target:"omh",ok:true,message:"Updated",elapsedSeconds:12}]})
  actions.restartPrompt=()=>calls.push(["restartPrompt",s.updateSteps[0].ok])
  await requestUpdate(s,"omh",actions).accept()
  assert.deepEqual(calls,[['recover',true],['restartPrompt',true]])
  assert.equal(s.restartReady,true)
  assert.equal(s.updateSteps[0].elapsedSeconds,12)
  assert.match(versionsPage(s),/Finished/)
  assert.ok(s.updateFinished>=s.updateStarted)
})

test("incomplete reconnect keeps the restart prompt closed", async () => {
  const {s,actions,calls}=setup()
  actions.invoke=async()=>({steps:[{target:"omh",ok:true}]})
  actions.recover=async()=>{s.restoring=true}
  actions.restartPrompt=()=>calls.push(['restartPrompt'])
  await requestUpdate(s,"omh",actions).accept()
  assert.equal(s.restartReady,false)
  assert.deepEqual(calls,[])
  assert.match(s.updateError,/Reconnect to Hermes/)
})

test("desktop update is separate, advertised only when newer, and stages before restart", async () => {
  const {s,actions,calls}=setup()
  assert.equal(requestUpdate(s,"desktop",actions),undefined)
  s.updateAvailable=release
  actions.invoke=async(name,args)=>{calls.push([name,args]);return {steps:[{target:"desktop",ok:true}]}}
  actions.restartPrompt=()=>calls.push(['restartPrompt'])
  assert.match(versionsPage(s),/data-action="update:desktop"/)
  await requestUpdate(s,"desktop",actions).accept()
  assert.deepEqual(calls,[['desktop_update',{target:'desktop',confirmed:true}],['restartPrompt']])
  assert.equal(s.restartRuntime,false)
})

test("elapsed progress shows the observed phase, safely escapes it, and stops at completion", () => {
  const {s}=setup()
  Object.assign(s,{updating:"hermes",updateStarted:1000,updatePhase:"Preparing <dependencies>"})
  assert.match(updateProgress(s,76000),/Preparing &lt;dependencies&gt;.*1m 15s/)
  assert.match(updateProgress(s,76000),/macOS permission window/)
  Object.assign(s,{updating:"",updateFinished:76000})
  assert.match(updateProgress(s,999999),/Update finished.*1m 15s/)
  assert.doesNotMatch(updateProgress(s,999999),/permission window/)
})

test("a late check from the previous profile cannot clear a new in-flight check", async () => {
  const {s,actions}=setup()
  const pending=[]
  actions.invoke=()=>new Promise(resolve=>pending.push(resolve))
  const old=checkUpdates(s,actions)
  s.epoch++
  s.profile="other"
  s.updateChecking=false
  const current=checkUpdates(s,actions)
  pending[0](release)
  await old
  assert.equal(s.updateChecking,true)
  assert.equal(s.updateAvailable,undefined)
  pending[1]({...release,omh:"7.0.2"})
  await current
  assert.equal(s.updateChecking,false)
  assert.equal(s.updateAvailable.omh,"7.0.2")
})

test("disabled checks never report an unobserved up-to-date result", async () => {
  const {s, actions} = setup()
  actions.invoke = async () => ({disabled:true, hermes:"", omh:"", desktop:"", unavailable:[]})
  await checkUpdates(s, actions, true)
  assert.match(versionsPage(s), /Version checks are off/)
  assert.doesNotMatch(versionsPage(s), /up to date/i)
  assert.equal(updateNotice(s), "")
})
