import assert from "node:assert/strict"
import test from "node:test"
import { readFileSync } from "node:fs"
import { desktopRelease, releaseNotice, showRelease } from "../ui/whatsNew.js"

function device(version) {
  const map = new Map()
  if (version) map.set("omh.desktop.lastRelease", version)
  return {
    get length() { return map.size },
    key: i => [...map.keys()][i],
    getItem: key => map.get(key) ?? null,
    setItem: (key, value) => map.set(key, value),
  }
}
const ready = { connected: true, tabs: [], sessions: [] }

test("release notes match every packaged version and work without an update check", () => {
  const read = name => readFileSync(new URL("../" + name, import.meta.url), "utf8")
  assert.equal(JSON.parse(read("package.json")).version, desktopRelease)
  assert.equal(JSON.parse(read("src-tauri/tauri.conf.json")).version, desktopRelease)
  assert.equal(read("src-tauri/Cargo.toml").match(/^version = "([^"]+)"/m)[1], desktopRelease)
  assert.equal(read("src-tauri/Cargo.lock").match(/^name = "omh-desktop"\r?\nversion = "([^"]+)"/m)?.[1], desktopRelease)
  const storage = device()
  assert.equal(releaseNotice(storage), false)
  storage.setItem("omh.desktop.reopen.v1.new", "{}")
  assert.equal(releaseNotice(storage), false)
  for (const mac of [true, false]) {
    let html
    showRelease({ ...ready, setupAvailable: mac }, storage, (_, content) => { html = content })
    assert.ok(html.includes(desktopRelease))
    assert.doesNotMatch(html, /<path d="(?:undefined|null)?"/)
    const current = html.split("<details")[0]
    assert.match(current, /<ul><li>/)
    assert.match(current, /GitHub.*\.sha256/)
    assert.equal(current.includes("macOS may block"), mac)
    assert.equal(current.includes("through 0.1.28 use ad hoc signing without Apple notarization"), mac)
    assert.doesNotMatch(html, /<details[^>]* open/)
    assert.match(html, /interrupted prompt.*Gateway.*browser actions.*Got it/)
    assert.equal(html.includes("transparency"), mac)
  }
})

test("migrate older Desktop installs and announce upgrades once per device, never downgrades", () => {
  for (const [version, expanded] of [
    [null, ["027", "026", "025", "024", "023", "022", "021", "020"]],
    ["0.1.9", ["027", "026", "025", "024", "023", "022", "021", "020"]],
    ["0.1.19", ["027", "026", "025", "024", "023", "022", "021", "020"]],
    ["0.1.20", ["027", "026", "025", "024", "023", "022", "021"]],
    ["0.1.21", ["027", "026", "025", "024", "023", "022"]],
    ["0.1.22", ["027", "026", "025", "024", "023"]],
    ["0.1.23", ["027", "026", "025", "024"]],
    ["0.1.24", ["027", "026", "025"]],
    ["0.1.25", ["027", "026"]],
    ["0.1.26", ["027"]],
    ["0.1.27", []],
  ]) {
    const storage = device(version)
    storage.setItem("omh.desktop.reopen.v1.another-profile", "unrelated private content")
    assert.equal(releaseNotice(storage), true)
    let opened = 0
    assert.equal(showRelease(ready, storage, (_, html) => {
      assert.doesNotMatch(html, /unrelated private content/)
      assert.match(html, /Review file edits.*Track work/)
      assert.deepEqual([...html.matchAll(/data-row="release-(\d+)" open/g)].map(match => match[1]), expanded)
      assert.deepEqual([...html.matchAll(/data-row="release-(\d+)"/g)].map(match => match[1]),
        ["027", "026", "025", "024", "023", "022", "021", "020"])
      assert.match(html, /Focus on one conversation.*reasoning level.*bot’s recent work/s)
      opened++
    }, true), true)
    assert.equal(opened, 1)
    assert.equal(releaseNotice(storage), false)
  }
  for (const version of [desktopRelease, "12.0.0", "broken"]) {
    const storage = device(version)
    assert.equal(releaseNotice(storage), false)
    showRelease(ready, storage, () => {})
    assert.equal(storage.getItem("omh.desktop.lastRelease"), version)
  }
})

test("startup never covers recovery, pending approvals or another dialog", () => {
  const storage = device("0.1.19")
  const tab = { decisions: [] }
  for (const patch of [{ connected: false }, { restoring: true }, { modal: {} }, { busy: true },
    { tabs: [{ ...tab, gap: true }] }, { tabs: [{ ...tab, interruption: {} }] },
    { tabs: [{ ...tab, running: true }] }, { tabs: [{ decisions: [{}] }] }, { sessions: [{ needs_you: true }] }]) {
    assert.equal(showRelease({ ...ready, ...patch }, storage, () => assert.fail("covered work"), true), false)
    assert.equal(releaseNotice(storage), true)
  }
  const unavailable = { getItem: () => { throw Error("storage disabled") } }
  assert.equal(releaseNotice(unavailable), false)
  assert.equal(showRelease(ready, unavailable, () => {}), true)
})
