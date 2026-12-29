import { test } from "node:test"
import assert from "node:assert/strict"
import { expireUsage, loadUsage, providerUsagePage, usagePopup } from "../ui/providerUsage.js"

const windowFor = (used_percent, scope = "account") => ({used_percent, scope, label:"Weekly", resets_at:600})
const accounts = [
  {provider:"openai-codex", index:1, slot:"one", kind:"subscription", state:"limited", windows:[windowFor(100)]},
  {provider:"openai-codex", index:2, slot:"two", state:"ready", plan:"Pro", windows:[windowFor(58)]},
  {provider:"nous", index:1, state:"ready", credits:{topup_remaining_usd:0,total_spendable_usd:11.23}},
  {provider:"anthropic", index:1, state:"ready", kind:"subscription", windows:[windowFor(30)]},
  {provider:"custom:local", index:1, kind:"api", state:"unknown"},
]
const state = () => ({c:{id:"live",info:{provider:"openai-codex"}},connected:true,epoch:1,
  modal:{accountPanel:true},billing:{sid:"live",epoch:1,usage:{available:true,accounts}}})

test("the gauge opens an account picker and remaining bars, with a single details action in the header", () => {
  const s = state()
  const popup = usagePopup(s, 50)
  const [head,body] = popup.split('<div class="usageReadout">')
  assert.match(head,/role="dialog".*id="usageAccount"/)
  assert.match(head,/value="1" selected>OpenAI Codex · Account 2 · Pro/)
  assert.match(head,/value="0">OpenAI Codex · Account 1</)
  assert.match(head,/data-action="providerUsage".*aria-label="Usage details"/)
  assert.doesNotMatch(body,/data-action="providerUsage"|usagePage|View all usage/)
  assert.match(body,/42% left.*<progress .*value="42".*Resets/)
  assert.doesNotMatch(body,/Limit reached|11\.23/)
  s.billing.choice = accounts[0]
  assert.match(usagePopup(s,50),/Limit reached.*0% left/)
  s.billing.choice = accounts[2]
  assert.match(usagePopup(s,50),/Nous Portal.*Top-up credits.*\$0\.00.*Available credit.*\$11\.23/)
  assert.equal(s.c.info.provider,"openai-codex")
  s.billing.choice = accounts[4]
  assert.match(usagePopup(s,50),/No limit reported/)
  assert.doesNotMatch(usagePopup(s,50),/<progress/)
  const page = providerUsagePage(s,50)
  assert.match(page,/2 accounts/)
  assert.match(page,/Claude.*Subscription.*70% left/)
  assert.doesNotMatch(page,/spendTable/)
})

test("exhausted Nous allowances distinguish paid fallback, model scope and hard stops", () => {
  const s = state()
  const a = {...accounts[2],windows:[windowFor(100)],credits_pay:true}
  s.billing.usage.accounts = [a]
  assert.match(usagePopup(s,50),/Paid models now use top-up credits/)
  a.windows[0].scope = "top_tier"
  assert.match(usagePopup(s,50),/Large models now use top-up credits/)
  a.credits_pay = false
  assert.match(usagePopup(s,50),/Large models must wait/)
  a.credits_pay = null
  assert.doesNotMatch(usagePopup(s,50),/must wait|now use/)
  Object.assign(a,{state:"limited",credits_pay:true})
  assert.match(usagePopup(s,50),/Limit reached/)
  assert.doesNotMatch(usagePopup(s,50),/now use/)
})

test("costs stay provider-wide across pooled logins and separate estimates, unknown and included usage", () => {
  const s = state()
  s.billing.spend = {truncated:true,providers:[
    {provider:"openai-codex",actual_usd:10.23,estimated_usd:1,sessions:4,unpriced:2,
      models:[{model:"<bad>",actual_usd:10.23,calls:2},{model:"gpt-6.3-astra",estimated_usd:1,calls:5}]},
    {provider:"openai",actual_usd:2,estimated_usd:null,models:[],sessions:2},
    {provider:"anthropic",included:3,sessions:1,models:[]},
  ]}
  for (const a of accounts.slice(0,2)) {
    s.billing.choice = a
    assert.match(usagePopup(s,50),/Recorded · all accounts.*\$10\.23.*Estimated · all accounts.*\$1\.00/)
  }
  s.usageView = "costs"
  const html = providerUsagePage(s,50)
  assert.match(html,/Recorded cost.*\$12\.23.*Estimated cost.*\$1\.00/)
  assert.match(html,/2 unpriced entries.*Partial records/)
  assert.match(html,/details.*&lt;bad&gt;.*GPT-6.3 Astra.*5 calls.*Included/)
  assert.doesNotMatch(html,/\$13\.23|\$11\.23|<bad>|\$0\.00/)
})

test("cache coalesces requests and preserves a pooled choice across order changes without exposing identity", async () => {
  const s = state()
  let now = 50000
  let current = accounts
  const calls = []
  const actions = {now:()=>now,render(){},async rpc(method,p){
    calls.push([method,p])
    return method === "providers.usage" ? {available:true,accounts:current} : {providers:[]}
  }}
  const first = loadUsage(s,actions)
  await loadUsage(s,actions,true)
  await first
  assert.deepEqual(calls,[["providers.usage",{session_id:"live",refresh:true}],["providers.spend",undefined]])
  s.billing.choice = accounts[0]
  await loadUsage(s,actions)
  assert.equal(calls.length,2)
  current = [{...accounts[1],index:1},{...accounts[0],index:2}]
  await loadUsage(s,actions,true)
  assert.equal(s.billing.choice,current[1])
  assert.match(usagePopup(s,50),/value="1" selected.*Limit reached/)
  assert.doesNotMatch(usagePopup(s,50),/slot=/)
  now += 30001
  current = [{...accounts[1],index:1}]
  await loadUsage(s,actions)
  assert.equal(s.billing.choice,undefined)
  assert.equal(calls.length,6)
  s.c = {id:"stored",readOnly:true}
  await loadUsage(s,actions)
  assert.deepEqual(calls[6],["providers.usage",{refresh:true}])
})

test("refresh boundaries prevent late data from crossing profiles and never render gateway errors", async () => {
  const s = state()
  delete s.billing
  let release
  const slow = new Promise(resolve => {release=resolve})
  const request = loadUsage(s,{rpc:()=>slow, render(){}})
  assert.match(usagePopup(s),/Reading accounts/)
  s.epoch++
  await loadUsage(s,{async rpc(){throw Error("private reply")},render(){}})
  release({available:true,accounts})
  await request
  assert.doesNotMatch(usagePopup(s),/private reply|OpenAI Codex/)
  assert.match(usagePopup(s),/refresh limits/)
  s.usageView = "costs"
  assert.match(providerUsagePage(s),/records are unavailable/)
  s.offline = true
  assert.equal(loadUsage(s,{rpc:assert.fail,render:assert.fail},true),undefined)
})

test("while visible a stale reading expires locally once, independently of other accounts", async () => {
  const s = state()
  let renders = 0
  const list = [{...accounts[1],state:"stale",as_of:40,expires_at:51},accounts[3]]
  await loadUsage(s,{now:()=>50000,render(){},async rpc(){return {available:true,accounts:list}}})
  assert.match(usagePopup(s,50),/Last known.*42% left/)
  expireUsage(s,()=>renders++,51)
  expireUsage(s,()=>renders++,52)
  assert.equal(renders,1)
  assert.match(usagePopup(s,52),/reading expired/)
  assert.doesNotMatch(usagePopup(s,52),/<progress/)
  assert.match(providerUsagePage(s,52),/70% left/)
  assert.doesNotMatch(providerUsagePage(s,601),/<progress/)
})

test("prefer an available meter over a failed read without changing the active Claude route", () => {
  const s = state()
  const provider = "claude-subscription-directsdk-experimental"
  s.c.info.provider = provider
  const current = {provider,active:true,kind:"subscription",state:"no_reading",windows:[]}
  s.billing.usage.accounts = [current,...accounts]
  assert.match(usagePopup(s,50),/42% left/)
  assert.doesNotMatch(usagePopup(s,50),/directsdk|experimental|subscription · Subscription/)
  s.billing.choice = current
  assert.match(usagePopup(s,50),/Claude subscription.*Limit data unavailable/)
  assert.doesNotMatch(usagePopup(s,50),/Account unavailable/)
  assert.equal(s.c.info.provider,provider)
})
