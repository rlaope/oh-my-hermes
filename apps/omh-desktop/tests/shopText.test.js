import test from "node:test"
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { category, describe, language, prompts, tables, text } from "../ui/shopText.js"

const speak = (t, value) => {
  const saved = Object.getOwnPropertyDescriptor(globalThis, "navigator")
  t.after(() => saved ? Object.defineProperty(globalThis, "navigator", saved) : delete globalThis.navigator)
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { language: value } })
}

test("every language has every key, with the same blanks to fill", () => {
  const blanks = (line) => [...line.matchAll(/\{\w+\}/g)].map(String).sort()
  for (const [name, table] of Object.entries(tables)) {
    assert.deepEqual(Object.keys(table).sort(), Object.keys(tables.en).sort(), name)
    for (const [key, line] of Object.entries(table)) {
      assert.ok(line.trim(), name + " " + key)
      assert.deepEqual(blanks(line), blanks(tables.en[key]), name + " " + key)
    }
  }
})

test("the screen and the tables name the same keys", () => {
  const source = readFileSync(new URL("../ui/shop.js", import.meta.url), "utf8")
  const keys = [...source.matchAll(/\btext\("([^"]+)"/g), ...source.matchAll(/: "(fail[A-Z]\w+)"/g)].map((found) => found[1])
  assert.ok(keys.length > 20)
  for (const key of keys) assert.ok(Object.hasOwn(tables.en, key), key)
  for (const key of Object.keys(tables.en).filter((name) => !name.includes(":") && name !== "through"))
    assert.ok(source.includes('"' + key + '"') || ["official", "verified"].includes(key), "unused " + key)
})

test("the system language is used and a missing language or key falls back to English", (t) => {
  assert.equal(language("ko-KR"), "ko")
  assert.equal(language("fr-FR"), "en")
  assert.equal(language("constructor"), "en")
  tables.test = { connect: "Go" }
  t.after(() => delete tables.test)
  assert.equal(text("connect", {}, "test"), "Go")
  assert.equal(text("install", {}, "test"), "Install")
  speak(t, "ko")
  assert.equal(category("Developer"), "개발")
  assert.equal(category("Something new"), "Something new")
  assert.equal(describe({ slug: "ramp_mcp", name: "Ramp", description: "Use Ramp through Hermes" }), "Hermes에서 Ramp 기능을 써요")
  assert.equal(describe({ slug: "other", name: "Other", description: "As it came" }), "As it came")
  assert.equal(prompts("gmail").length, 2)
  assert.deepEqual(prompts("other"), [])
})
