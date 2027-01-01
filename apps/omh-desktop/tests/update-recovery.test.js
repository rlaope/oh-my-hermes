import assert from "node:assert/strict"
import test from "node:test"
import { conversation } from "../ui/state.js"
import { sidebar } from "../ui/sidebar.js"
import { icon } from "../ui/art.js"
import { availableUpdates, checkUpdates, checkRestartDebt, updateNotice, showUpdatePrompt, versionsPage, requestUpdate, requestRestart,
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

test("the profile row shows a labeled update icon only for valid newer versions", () => {
  const {s}=setup()
  s.folded=new Set()
  assert.equal(updateNotice(s),"")
  for (const v of ["7.0.0","6.9.0","7.0.0-beta","<new>","",null]) {
    s.updateAvailable={omh:v}
    assert.equal(updateNotice(s),"")
  }
  s.updateAvailable={omh:"7.0.1",hermes:"1.1.3"}
  const html=sidebar(s)
  assert.match(html,/class="profile row".*data-action="showUpdatePrompt" class="icon sidebarUpdate".*data-action="settings"/)
  assert.match(html,/aria-label="Update available · Hermes Agent 1.1.3 · OMH 7.0.1"/)
  assert.match(updateNotice(s),/title="Update available · Hermes Agent 1.1.3 · OMH 7.0.1"/)
  assert.ok(updateNotice(s).includes(icon("download")))
  assert.match(updateNotice(s),/stroke="currentColor".*class="updateDot" aria-hidden="true"/)
  assert.doesNotMatch(updateNotice(s),/>Update available</)
  s.env.version="7.0.1"
  s.env.hermes_version="1.1.3"
  assert.doesNotMatch(sidebar(s),/sidebarUpdate/)
})

test("sidebar install and restart are separate choices and Later returns restart to Settings", async () => {
  const {s,calls,actions}=setup()
  s.page=""
  s.updateAvailable=release
  actions.restartPrompt=()=>requestRestart(s,actions)
  actions.invoke=async(name,args)=>{
    calls.push([name,args])
    return {steps:[{target:"desktop",ok:true}]}
  }
  const dialog=showUpdatePrompt(s,actions)
  assert.match(dialog.content,/Desktop.*0\.1\.10.*0\.1\.11/)
  assert.match(dialog.content,/data-action="versions".*All updates/)
  assert.match(dialog.content,/data-action="confirm".*Update Desktop/)
  assert.deepEqual(calls,[])
  s.modal=null
  await dialog.confirm()
  assert.deepEqual(calls,[["desktop_update",{target:"desktop",confirmed:true}]])
  assert.equal(s.modal.title,"Restart Desktop?")
  assert.match(s.modal.content,/Update installed/)
  s.modal=null
  assert.equal(updateNotice(s),"")
  assert.match(versionsPage(s),/data-action="restart"/)
  s.c.draft="unsent"
  const retry=showUpdatePrompt(s,actions)
  assert.match(retry.content,/unsent drafts.*data-action="confirm"[^>]*disabled/)
  assert.equal(calls.length,1)
})

test("sidebar offers only the selected runtime updates and keeps the active session", async () => {
  for (const target of ["omh","hermes","both"]) {
    const {s,calls,actions}=setup()
    s.page=""
    const runtime=target==="both"?["hermes","omh"]:[target]
    s.updateAvailable=Object.fromEntries(runtime.map(key=>[key,release[key]]))
    actions.invoke=async(name,args)=>{
      calls.push([name,args])
      return {steps:runtime.map(key=>({target:key,ok:true}))}
    }
    const dialog=showUpdatePrompt(s,actions)
    for (const key of runtime) assert.ok(dialog.content.includes(key+" update"))
    s.modal=null
    await dialog.confirm()
    await dialog.confirm()
    assert.deepEqual(calls,[["desktop_update",{target,confirmed:true}],["recover",true]])
    assert.equal(s.page,"")
  }
})

test("sidebar updates never install on stale release info, active work or manual-only builds", async () => {
  const {s,actions,calls,notices}=setup()
  s.updateAvailable={...release}
  s.canUpdateDesktop=false
  const manual=showUpdatePrompt(s,actions)
  assert.match(manual.content,/data-action="desktopDownloads"/)
  assert.equal(manual.confirm,undefined)
  s.canUpdateDesktop=true
  s.c.running=true
  const busy=showUpdatePrompt(s,actions)
  assert.match(busy.content,/Finish active work.*data-action="confirm"[^>]*disabled/)
  s.c.running=false
  const changed=showUpdatePrompt(s,actions)
  s.updateAvailable.desktop="0.1.12"
  await changed.confirm()
  assert.match(notices.pop(),/Available updates changed/)
  const active=showUpdatePrompt(s,actions)
  s.c.tasks.dag={status:"running"}
  await active.confirm()
  assert.match(notices.pop(),/Finish active work/)
  assert.deepEqual(calls,[])
})

test("failed sidebar installs stay retryable and never offer a restart", async () => {
  const {s,actions,notices}=setup()
  s.page=""
  s.updateAvailable=release
  actions.invoke=async()=>({steps:[{target:"desktop",ok:false,message:"Could not install."}]})
  actions.restartPrompt=()=>assert.fail("failed installs cannot restart")
  const dialog=showUpdatePrompt(s,actions)
  s.modal=null
  await dialog.confirm()
  assert.deepEqual(notices,["Could not install."])
  assert.match(updateNotice(s),/Update available/)
  assert.equal(s.restartReady,false)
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
  assert.doesNotMatch(updateNotice(s), /Desktop/)
  assert.match(updateNotice(s), /Hermes Agent/)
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
  s.updateAvailable=release
  actions.invoke=async()=>{throw Error("offline")}
  await checkUpdates(s,actions,true)
  assert.equal(updateNotice(s), "")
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
  s.updateAvailable=release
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
  s.updateAvailable=release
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

test("restart debt survives Later and tracks the installed gateway until Hermes clears it", async () => {
  const {s, actions, calls} = setup()
  s.env.gateway_restart_pending = "owed"
  s.restartReady = true
  actions.environment = async () => ({gateway_restart_pending:"owed"})
  assert.match(updateNotice(s), /Shared gateway restart needed/)
  assert.match(requestRestart(s, actions).content, /retry only the gateway/)
  s.modal = null
  await checkRestartDebt(s, actions)
  assert.deepEqual(calls, [])
  assert.match(versionsPage(s), /Shared gateway restart needed/)
  actions.environment = async () => ({gateway_restart_pending:""})
  await checkRestartDebt(s, actions)
  assert.equal(updateNotice(s), "")
  assert.deepEqual(calls, [])
})

test("only a consented live-work refusal waits and retries the gateway, never the app", async () => {
  const {s, actions, calls} = setup()
  s.env.gateway_restart_pending = "owed"
  actions.environment = async () => ({gateway_restart_pending:"owed"})
  actions.invoke = async (_, {scope}) => {
    calls.push(scope)
    return scope === "both" ? {ok:false, busy:true} : {ok:true}
  }
  const dialog = requestRestart(s, actions)
  toggleRestartGateway(s, actions.render)
  s.modal = null
  await dialog.confirm()
  assert.match(versionsPage(s), /Cancel idle restart/)
  s.c.running = true
  await checkRestartDebt(s, actions)
  assert.deepEqual(calls, [["remember"], "both"])
  s.c.running = false
  await checkRestartDebt(s, actions)
  await checkRestartDebt(s, actions)
  assert.deepEqual(calls, [["remember"], "both", "gateway", ["recover", true]])
  assert.match(updateNotice(s), /restart needed/)
})

test("stale, cancelled and ambiguous requests cannot authorize another restart", async () => {
  for (const mode of ["profile", "marker", "cancel", "unknown"]) {
    const {s, actions, calls} = setup()
    s.env.gateway_restart_pending = "owed"
    actions.environment = async () => ({gateway_restart_pending:mode === "marker" ? "new" : "owed"})
    actions.invoke = async () => {
      calls.push("restart")
      if (mode === "unknown") throw Error("Unknown outcome")
      return {ok:false, busy:true}
    }
    await requestRestart(s, actions, true).confirm()
    s.modal = null
    if (mode === "profile") s.epoch++
    if (mode === "cancel") s.restartRetry = null
    await checkRestartDebt(s, actions)
    assert.deepEqual(calls, ["restart"])
    assert.ok(!s.restartRetry)
  }
})
