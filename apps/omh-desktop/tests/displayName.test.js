import test from "node:test"
import assert from "node:assert/strict"
import { editName, nameSetting, readName, saveName } from "../ui/displayName.js"
import { snapshot } from "../ui/share.js"
import { conversation } from "../ui/state.js"

test("names are opt-in per profile, removable, and a skip survives reopening", () => {
  const data = new Map()
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) }
  assert.equal(readName("/home/a", storage), null)
  assert.equal(saveName("/home/a", "  김희망 ", storage), "김희망")
  assert.equal(readName("/home/a", storage), "김희망")
  assert.equal(readName("/home/b", storage), null)
  assert.equal(saveName("/home/b", "Ari   D’Angelo", storage), "Ari D’Angelo")
  assert.equal(saveName("/home/a", "", storage), "")
  assert.equal(readName("/home/a", storage), "")
  assert.equal(readName("/home/b", storage), "Ari D’Angelo")
  for (const value of ["<i>", "x\n/dag", "a".repeat(33), "a\u202e", "]-", "/skill", "a[role]"])
    assert.throws(() => saveName("/home/b", value, storage))
  assert.equal(readName("/home/b", storage), "Ari D’Angelo")
  assert.equal(readName("bad", {getItem(){throw Error()}}), "")
  assert.throws(() => saveName("bad", "Lee", {}), /save your name/)
})

test("the name editor explains what is sent and snapshot text excludes the profile note", () => {
  const s = {displayName: "A & B"}
  assert.match(nameSetting(s), /A &amp; B/)
  editName(s, (title, content, options) => {
    assert.match(title, /Hermes call you/)
    assert.match(content, /sent to your model/)
    assert.match(content, /data-action="clearName"/)
    assert.match(content, /value="A &amp; B"/)
    assert.ok(options.naming)
  })
  const c = conversation({history:[{role:"user",content:"Hi",omh_context:"Preferred name: Taylor"}]})
  assert.equal(c.messages[0].context, "Preferred name: Taylor")
  assert.deepEqual(snapshot("", c.messages).messages, [{role:"user",text:"Hi"}])
})
