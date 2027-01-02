import test from "node:test"
import assert from "node:assert/strict"
import { commandTitle } from "../ui/commandTitle.js"
import { transcript } from "../ui/render.js"
import { conversation } from "../ui/state.js"

const ask = { role: "user", text: "Check the video", timestamp: 1000 }
const say = (text, more) => ({ role: "assistant", text, ...more })
const run = (command, code = 0) => ({ role: "tool", name: "terminal", finished: true, args: JSON.stringify({ command }),
  text: JSON.stringify({ exit_code: code, output: "out" }) })
const read = path => ({ role: "tool", name: "read_file", finished: true, args: JSON.stringify({ path }), text: "{\"content\":\"x\"}" })
const show = (messages, more = {}, compact = true) => transcript(Object.assign(conversation({}), { id: "a", messages }, more), undefined, compact)
const folds = html => (html.match(/class="workFold/g) || []).length

test("mixed steps and short notes of one turn share a line, and the answer stays outside", () => {
  const messages = [ask, read("/a.py"), run("pwd"), say("Now checking the frames."), read("/b.py"), run("ls"), run("pwd", 1), read("/a.py"),
    say("The video matches.", { timestamp: 1250 })]
  const html = show(messages)
  assert.equal(folds(html), 1)
  const [line, rest] = html.split("</summary>", 2)
  assert.match(line, /Worked for.*4m 10s.*2 files read · 3 commands.*1 failed/s)
  assert.doesNotMatch(line, /<details[^>]* open/)
  assert.ok(rest)
  const inside = html.slice(html.indexOf("workSteps"), html.lastIndexOf("</div></details>"))
  assert.match(inside, /a\.py.*pwd.*Now checking the frames.*b\.py/s)
  assert.doesNotMatch(inside, /The video matches/)
  assert.equal(folds(show(messages, {}, false)), 0)
})

test("a live turn names the current step once, and is done when the answer starts", () => {
  const live = [ask, read("/a.py"), run("pwd"), { role: "tool", name: "terminal", args: "{\"command\":\"npm test\"}", text: "" }]
  const html = show(live, { running: true, turnStart: 1, turnStartedAt: Date.now() - 65000 })
  assert.match(html, /workFold live.*Working.*data-todo-start=.*1m 5s.*Running npm test/s)
  const idle = show(live.slice(0, 3), { running: true, turnStart: 1, activity: "Thinking" })
  assert.equal((idle.match(/Thinking/g) || []).length, 1)
  const answering = show([...live.slice(0, 3), say("The", { streaming: true })], { running: true, turnStart: 1 })
  assert.match(answering, /class="workFold"/)
})

test("a question, a long reply, a picture and the step that stopped the work stay in view", () => {
  const picture = { role: "tool", name: "image_generate", finished: true, text: "{\"success\":true}", images: [{ ref: "t", name: "p.png" }] }
  const html = show([ask, run("pwd"), picture, run("ls"), run("make", 2)])
  const after = html.slice(html.indexOf("</div></details>", html.indexOf("workSteps")))
  assert.match(after, /data-photo="t"/)
  assert.match(after, /make.*Failed/s)
  const looked = { role: "tool", name: "vision_analyze", finished: true, args: "{\"image_url\":\"/f.png\"}", text: "{\"success\":true}" }
  const checked = show([ask, looked, run("pwd"), looked, say("Done.")])
  assert.match(checked, /1 command · 2 images viewed/)
  assert.ok(checked.lastIndexOf("Viewed 1 image") < checked.indexOf("</div></details>", checked.lastIndexOf("workSteps")))
  const talk = show([ask, run("pwd"), run("ls"), say("Shall I go on?"), run("pwd"), run("ls"), say("Done.")])
  assert.equal(folds(talk), 2)
  assert.equal(folds(show([ask, run("pwd"), say("Done.")])), 0)
})

test("a long script is named by its steps, and a short command stays as written", () => {
  for (const command of ["npm test", "git status", "rm -rf build"]) assert.equal(commandTitle(command), "")
  assert.equal(commandTitle("cd \"$HOME/x\" && PY=../.venv/bin/python; $PY -m unittest -v test_v6 > a.log 2>&1; echo \"done; rm -rf /\"; cat a.log"), "tests, cat")
  assert.equal(commandTitle("cd x && rm -f out/*.png && python3 render6.py sunset && python3 render6.py seven"), "rm, render6.py")
  assert.equal(commandTitle("python3 - <<'EOF'\nimport os; os.remove('a')\nEOF\ngit push origin main"), "git push, python script")
  assert.equal(commandTitle("a=1; ffprobe a.mp4 | head; ffmpeg -i a b; cmp a b; sox a b; echo ok"), "ffprobe, ffmpeg, cmp +2")
  assert.equal(commandTitle("for f in *.py; do\n  echo $f\ndone"), "script")
  const html = show([ask, run("cd /x && python3 render6.py <b> && ls"), say("ok")])
  assert.match(html, />render6\.py, ls<.*python3 render6\.py &lt;b&gt;/s)
})
