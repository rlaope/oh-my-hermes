import test from "node:test"
import assert from "node:assert/strict"
import { chatLink } from "../ui/links.js"
import { rememberCopiedId } from "../ui/serviceLinks.js"
import { commandCatalog, highlight } from "../ui/invocations.js"
import { markdown, transcript } from "../ui/render.js"
import { conversation } from "../ui/state.js"
import { matching, threadCopyValue, threadHeader } from "../ui/gateway-view.js"

const slack = "https://app.slack.com/client/T1234/C1234/thread/C1234-1791234567.000001"
const discord = "https://discord.com/channels/321/4321"
const github = "https://github.com/org/repo/issues/31?x=1&y=2#issue"
const services = html => [...html.matchAll(/data-service="([^"]+)"/g)].map(match => match[1])

test("service marks accompany both sent and received links, preserving the original target", () => {
  const text = slack + " [Build](" + discord + ") (" + github + "). <https://t.me/c/12345/24|Topic>"
  for (const role of ["user", "assistant"]) {
    const chat = conversation({ history: [{ role, content: text }] })
    const html = transcript(chat)
    assert.deepEqual(services(html), ["slack", "discord", "github", "telegram"])
    assert.ok(html.includes('data-url="' + github.replace("&", "&amp;") + '"'))
    assert.match(html, /aria-label="Discord · Build"/)
    assert.match(html, /aria-label="Telegram · Topic"/)
    assert.doesNotMatch(html, /<img |<a |href=|src=|d="undefined"/)
    assert.equal(chat.messages[0].text, text)
  }
})

test("skill and workflow highlights coexist with links without affecting the composer or code", () => {
  const catalog = commandCatalog({ commands: [{name: "check", skill: true}] })
  const text = "/dag $check " + slack + " `" + github + "`\n```js\n`id` " + discord + "\n```\n" + github
  const chat = conversation({history: [{role: "user", content: text}]})
  const html = transcript(chat, catalog)
  assert.match(html, /class="commandToken">\/dag/)
  assert.match(html, /class="skillToken">\$check/)
  assert.deepEqual(services(html), ["slack", "github"])
  assert.deepEqual(services(markdown(text)), ["slack", "github"])
  assert.doesNotMatch(highlight(text, catalog), /data-action|<button/)
  assert.deepEqual(services(markdown("1791234567.000001 · 4321 · C1234")), [])
})

test("service identity follows the exact destination and never a label, suffix trick or redirect parameter", () => {
  assert.deepEqual(services(markdown("[GitHub](https://team.slack.com/archives/C1234)")), ["slack"])
  for (const raw of ["https://github.com.invalid/issue", "https://github%2Ecom/org", "https://github。com",
    "https://evilslack.com", "https://slack.com@evil.test", "https://api.discord.com.evil.test",
    "https://example.org/?next=https://t.me/c/11", "http://github.com", "https://github.com:8443",
    "https://disсord.com", "https://github.com\\@example.com", "javascript:alert(1)"]) {
    const html = chatLink(raw, 'Slack "><b>link</b>')
    assert.deepEqual(services(html), [], raw)
    assert.doesNotMatch(html, /<b>/)
  }
})

test("additional supported service hosts use existing monochrome marks", () => {
  const hosts = ["gist.github.com", "discord.gg", "web.telegram.org", "gitlab.com", "mail.google.com",
    "drive.google.com", "docs.google.com/document/1", "docs.google.com/spreadsheets/1",
    "docs.google.com/presentation/1", "calendar.google.com", "www.figma.com", "youtu.be", "team.notion.site",
    "linear.app", "app.asana.com", "todoist.com", "sentry.io", "team.atlassian.net/wiki", "team.atlassian.net/browse"]
  const html = hosts.map(host => chatLink("https://" + host, "")).join("")
  assert.deepEqual(services(html), ["github", "discord", "telegram", "gitlab", "gmail", "gdrive", "gdocs",
    "gsheets", "gslides", "gcalendar", "figma", "youtube", "notion", "linear", "asana", "todoist",
    "sentry", "confluence", "jira"])
  assert.equal(html.match(/fill="currentColor"/g).length, hosts.length)
  assert.doesNotMatch(html, /d="undefined"|src=|<img /)
})

test("Gateway exposes separate searchable IDs and a verified permalink, never a route key", () => {
  const row = {id:"opaque", platform:"slack", profile:"main", thread:true, thread_id:"1791234567.000001",
    chat_id:"C1234", url:slack}
  const header = threadHeader(row)
  for (const [action, expected] of Object.entries({copyChatId:row.chat_id, copyThreadId:row.thread_id, copySourceLink:slack})) {
    assert.equal(threadCopyValue(row, action), expected)
    assert.ok(header.includes('data-gw="' + action + '" data-key="opaque"'))
  }
  for (const query of [row.chat_id, row.thread_id])
    assert.deepEqual(matching({threads:[row], bots:[], query}), [row])
  const missing = {...row, thread_id:null, chat_id:"bad\nid", url:discord}
  for (const key of ["copyChatId", "copyThreadId", "copySourceLink"]) {
    assert.equal(threadCopyValue(missing, key), "")
    assert.match(threadHeader(missing), new RegExp('data-gw="' + key + '"[^>]*disabled'))
    assert.equal(threadCopyValue(null, key), "")
  }
  const thread = {...row, platform:"discord", chat_id:"4321", thread_id:"4321", url:discord}
  assert.doesNotMatch(threadHeader(thread), /copyChatId/)
  assert.match(threadHeader(thread), /copyThreadId/)
})

test("copied source IDs become passive marks in sent text and subsequent streaming replies in one chat", () => {
  const chat = conversation()
  const values = ["1791234567.000001", "C0123ABC45", "123456789012345678", "-100987654321"]
  const kinds = ["slack", "slack", "discord", "telegram"]
  const text = values.join(" · ") + "."
  chat.messages.push({role:"user", text})
  values.forEach((id,i) => rememberCopiedId(chat, kinds[i], id))
  chat.messages.push({role:"assistant", text})
  assert.deepEqual(services(transcript(chat)), [])
  chat.messages.push({role:"user", text:"/dag " + text}, {role:"assistant", text, streaming:true})
  const before = JSON.stringify(chat)
  assert.deepEqual(services(transcript(chat)), [...kinds, ...kinds])
  const stream = markdown(text, "", [], chat)
  assert.deepEqual(services(stream), kinds)
  assert.doesNotMatch(stream, /button|data-action|data-url|href=|<img /)
  assert.equal(stream.replace(/<[^>]+>/g, ""), text)
  assert.equal(JSON.stringify(chat), before)
  assert.deepEqual(services(transcript({...chat})), [])
  assert.deepEqual(services(markdown(text)), [])
})

test("no glyphs for short, guessed, ambiguous or embedded identifiers, code or URL paths", () => {
  const chat = conversation()
  const number = "123456789012345678"
  rememberCopiedId(chat, "discord", number)
  rememberCopiedId(chat, "telegram", "123")
  rememberCopiedId(chat, "unknown", "C123456789")
  const text = "123 987654321098765432 C123456789 x" + number + " " + number + "0 `" + number +
    "` [link](https://example.org/" + number + ") https://example.org/" + number + "\n```\n" + number + "\n```"
  chat.messages.push({role:"user", text}, {role:"assistant", text:number})
  assert.deepEqual(services(transcript(chat)), [])
  chat.messages.push({role:"user", text:"(" + number + ")"})
  assert.deepEqual(services(transcript(chat)), ["discord"])
  rememberCopiedId(chat, "telegram", number)
  assert.deepEqual(services(transcript(chat)), [])
})

test("ID retention is bounded and old copies never leak into a re-opened session", () => {
  const chat = conversation({session_id:"first"})
  const ids = Array.from({length:25}, (_, i) => "C0123456" + i)
  for (const id of ids) rememberCopiedId(chat, "slack", id)
  const text = ids[0] + " " + ids.at(-1)
  chat.messages.push({role:"user", text})
  assert.deepEqual(services(transcript(chat)), ["slack"])
  assert.deepEqual(services(transcript(conversation({session_id:"first", history:[{role:"user", content:text}]}))), [])
})

test("a short Telegram topic requires an entire sent message and an entire completed reply", () => {
  const chat = conversation()
  rememberCopiedId(chat, "telegram", "24")
  chat.messages.push({role:"user", text:"24 files"}, {role:"assistant", text:"24"})
  assert.deepEqual(services(transcript(chat)), [])
  chat.messages.push({role:"user", text:"\n 24 "}, {role:"assistant", text:"24", streaming:true})
  assert.deepEqual(services(transcript(chat)), ["telegram"])
  chat.messages.at(-1).text = "24 files"
  chat.messages.at(-1).streaming = false
  chat.messages.push({role:"assistant", text:"\n24\n"})
  assert.deepEqual(services(transcript(chat)), ["telegram","telegram"])
  chat.messages[2] = {role:"user", text:"Count the files"}
  assert.deepEqual(services(transcript(chat)), [])
})
