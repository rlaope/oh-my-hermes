import test from "node:test"
import assert from "node:assert/strict"
import { commandTitle } from "../ui/commandTitle.js"
import { transcript } from "../ui/render.js"
import { conversation, observe } from "../ui/state.js"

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

test("a live turn names the current step once, and is done when the turn ends", () => {
  const live = [ask, read("/a.py"), run("pwd"), { role: "tool", name: "terminal", args: "{\"command\":\"npm test\"}", text: "" }]
  const html = show(live, { running: true, turnStart: 1, turnStartedAt: Date.now() - 65000 })
  assert.match(html, /workFold live.*Working.*data-todo-start=.*1m 5s.*Running.*npm test/s)
  const idle = show(live.slice(0, 3), { running: true, turnStart: 1, activity: "Thinking" })
  assert.match(idle, /class="sr" role="status">Thinking</)
  assert.doesNotMatch(idle, /row activity/)
  const steered = show([...live, { role: "user", text: "Also do x" }], { running: true, turnStart: 1 })
  assert.match(steered, /workFold live.*Running.*npm test/s)
  const answering = show([...live.slice(0, 3), say("The", { streaming: true })], { running: true, turnStart: 1 })
  assert.match(answering, /class="workFold live"/)
  assert.match(show([...live.slice(0, 3), say("The end.")]), /class="workFold"/)
})

test("a question, a long reply, a picture and the step that stopped the work stay in view", () => {
  const picture = { role: "tool", name: "image_generate", finished: true, text: "{\"success\":true}", images: [{ ref: "t", name: "p.png" }] }
  const html = show([ask, run("pwd"), picture, run("ls"), run("make", 2)])
  const after = html.slice(html.indexOf("</div></details>", html.indexOf("workSteps")))
  assert.match(after, /data-photo="t"/)
  assert.match(after, /Failed.*make/s)
  const reloaded = show([ask, run("pwd"), { ...picture, text: "" }, run("ls"), say("Done.")])
  assert.ok(reloaded.indexOf('data-photo="t"') > reloaded.indexOf("</div></details>", reloaded.indexOf("workSteps")))
  const looked = { role: "tool", name: "vision_analyze", finished: true, args: "{\"image_url\":\"/f.png\"}", text: "{\"success\":true}" }
  const checked = show([ask, looked, run("pwd"), looked, run("ls"), looked, say("Done.")])
  assert.equal((checked.match(/Viewed 3 images/g) || []).length, 1)
  assert.ok(checked.indexOf("Viewed 3 images") > checked.indexOf("</div></details>", checked.indexOf("workSteps")))
  const talk = show([ask, run("pwd"), run("ls"), say("Shall I go on?"), run("pwd"), run("ls"), say("Done.")])
  assert.equal(folds(talk), 2)
  assert.equal(folds(show([ask, run("pwd"), say("Done.")])), 0)
})

test("the line has one moving mark, and a tick only when the work held", () => {
  const mood = html => [...html.matchAll(/workMark" data-mood="(\w+)"/g)].map(m => m[1]).join()
  const live = { running: true, turnStart: 1 }
  const pending = { role: "tool", name: "terminal", args: "{\"command\":\"npm test\"}", text: "" }
  const steps = [ask, read("/a.py"), run("pwd")]
  const working = show([...steps, pending], live)
  assert.equal(mood(working), "work")
  assert.doesNotMatch(working.slice(working.indexOf("<summary>"), working.indexOf("</summary>")), /shimmer|orbit/)
  assert.match(working, /verb sweep">Working</)
  assert.equal(mood(show(steps, { ...live, activity: "Thinking" })), "think")
  assert.equal(mood(show([...steps, pending], { ...live, decisions: [{ request_id: 1, kind: "approval" }] })), "wait")
  assert.equal(mood(show([...steps, say("Done.")])), "done")
  assert.doesNotMatch(show([...steps, say("Done.")]), /sweep/)
  assert.equal(mood(show([...steps, run("ls", 1), run("ls"), say("Done.")])), "done")
  assert.equal(mood(show([...steps, run("make", 2)])), "stopped")
  assert.equal(mood(show(steps)), "unsure")
  assert.equal(mood(show([...steps, { role: "assistant", text: "Turn interrupted.", display_kind: "failed_turn" }])), "stopped")
  assert.equal(mood(show([...steps, say("All done.")], { interruption: { reason: "connection" } })), "done")
  assert.equal(mood(show([...steps, { role: "assistant", text: "", images: ["/a.png"] }])), "done")
  assert.equal(mood(show([...steps, say("Partly"), { role: "notice", text: "The turn failed.", turnFailed: true }])), "stopped")
  assert.equal(mood(show([...steps, pending], { ...live, gap: true })), "unsure")
  const writing = show([...steps, { role: "assistant", text: "Checking", streaming: true }], live)
  assert.equal(mood(writing), "think")
  assert.match(writing, />Working</)
  assert.doesNotMatch(writing, /Worked|workFacts/)
})

test("a live line is only the eyes, Working and the time; the steps say the rest when opened", () => {
  const html = show([ask, read("/a.py"), run("ls", 1), { role: "tool", name: "terminal", args: "{\"command\":\"npm test\"}", text: "" }],
    { running: true, turnStart: 1, turnStartedAt: Date.now() - 65000 })
  const line = html.slice(html.indexOf("<summary>"), html.indexOf("</summary>")).replace(/<[^>]+>/g, "")
  assert.equal(line, "Working1m 5s")
  assert.match(html.slice(html.indexOf("workSteps")), /Running.*npm test/s)
})

test("a long chat keeps every answer, prompt and step in place when only its end is drawn", () => {
  const talk = (turns, commands) => Array.from({ length: turns }, (_, t) => [{ role: "user", text: "ask " + t + "." },
    say("note " + t + "."), ...Array.from({ length: commands }, (_, i) => run("echo t" + t + "c" + i + ".")), say("answer " + t + ".")]).flat()
  const marks = html => [...html.matchAll(/(?:ask|answer) \d+\.|&quot;t\d+c\d+\.|t\d+c\d+\.(?=<\/pre>|<\/code>)/g)].map(m => m[0])
  for (const messages of [talk(5, 20), talk(14, 2), talk(40, 3)]) {
    const html = show(messages), plain = show(messages, {}, false)
    assert.doesNotMatch(html, /undefined/)
    // Steps cut in half by the window's edge are drawn here, and left out of the full view.
    assert.deepEqual(marks(html).slice(-marks(plain).length), marks(plain))
    const steps = html.match(/data-row="(?:tool-)?\d+"/g) || []
    assert.equal(new Set(steps).size, steps.length)
    assert.ok(folds(html) > 2)
  }
})

test("the line never invents a time and reports steps that did not work out", () => {
  const late = show([ask, run("pwd"), run("ls"), { role: "user", text: "Hello?", timestamp: 90000 }])
  assert.doesNotMatch(late, /Worked for/)
  const denied = { role: "tool", name: "terminal", finished: true, args: "{\"command\":\"rm x\"}", text: "{\"status\":\"blocked\"}" }
  assert.match(show([ask, run("pwd"), denied, run("ls"), run("date"), say("Done.")]), /workFailed">1 blocked</)
  const cut = show([ask, run("pwd"), run("ls"), { role: "tool", name: "terminal", args: "{\"command\":\"make\"}", text: "", finished: true, missing: true }])
  assert.match(cut.slice(cut.indexOf("</div></details>", cut.indexOf("workSteps"))), /make.*No result/s)
})

test("a long script is named by its steps, and a short command stays as written", () => {
  const same = (command, title) => assert.equal(commandTitle(command), title, command)
  for (const command of ["npm test", "git status", "rm -rf build"]) same(command, "")
  same("cd \"$HOME/x\" && PY=../.venv/bin/python; $PY -m unittest -v test_v6 > a.log 2>&1; echo \"done; ok\"; cat a.log", "tests, cat")
  same("cd x && rm -f out/*.png && python3 render6.py sunset && python3 render6.py seven", "rm, render6.py sunset, render6.py seven")
  same("python3 - <<'EOF'\nimport os\nEOF\ngit push origin main", "git push, python script")
  same("a=1; ffprobe a.mp4 | head; ffmpeg -i a b; cmp a b; sox a b; echo ok", "ffprobe, ffmpeg, sox a +2")
  same("for i in $(seq 1 20); do [ -f a.py ] && break; sleep 2; done; python3 a.py", "a.py")
  same("cat > look/beat3.py <<'EOF'\nprint(1)\nEOF\n$PY look/beat3.py", "write beat3.py, beat3.py")
  const html = show([ask, run("cd /x && python3 render6.py '<b>' && ls"), say("ok")])
  assert.match(html, />render6\.py, ls<.*python3 render6\.py (?:'|&#39;)&lt;b&gt;/s)
})

test("a title always names what deletes or reaches out, or the script is shown as written", () => {
  const scripts = { "ls # don't worry\nrm -rf build": "rm, ls", "a; b; c; npm publish": "npm publish, a, b, c", "timeout 300 rm -rf build && ls": "rm, ls",
    "git -C /srv/app push --force origin main && ls": "git push --force, ls", "ls && \\rm -rf build": "rm, ls", "ls | xargs rm": "rm, ls",
    "make a; make b; make c; npm run deploy": "npm run deploy, make a, make b, make c", "ls; bash deploy.sh --test": "deploy.sh, ls",
    "grep a <<< input\nrm -rf build\nls": "", "nice -n 10 rm -rf build && ls": "", "env -u FOO rm -rf build && ls": "", "(rm -rf build; ls)": "",
    "echo $(curl -X POST https://x.test -d @secret) && ls": "", "echo hi > /etc/hosts; ls": "write /etc/hosts, ls", "ls; echo \"a > b\" > \"$X y\"": "", "ls; $TOOL -rf build": "", "ls | xargs -0 rm": "", "ls; find . -name '*.py' -delete": "",
    "ls; bash <<EOF\nrm -rf build\nEOF": "", "ls; ssh host 'rm -rf build'": "", "echo `rm -rf build`; ls": "", "ls; echo \"<<EOF\"\nrm -rf build": "rm, ls", "ls; $(./wipe.sh)": "",
    "X=$(cat b.json | gh api -X POST /repos/a/b/issues --input -); ls": "", "ls; echo $(git tag -d v1; gh release upload v2 a.zip)": "", "ls; echo $(cat m.txt | mail -s hi a@b.c)": "",
    "ls; echo \"$(rm -rf x)\"": "", "N=$(ls | wc -l); python3 a.py": "a.py", "a; b; c; sqlite3 prod.db 'DROP TABLE users'": "a, b, c, sqlite3", "a; b; c; cp x ~/.zshrc": "a, b, c, cp x",
    "a; b; c; python3 x.py > ~/.zshrc": "write ~/.zshrc, a, b, c, x.py", "a; b; c; npx vercel --prod": "a, b, c, vercel", "ls; sed -i '' s/a/b/ /etc/hosts": "sed -i, ls",
    "ls; gh pr merge 3 --admin": "gh pr merge, ls", "ls; gh api -X DELETE /repos/a/b": "gh api DELETE, ls", "ls; docker compose down -v": "docker compose down, ls", "ls; git branch -D main": "git branch -D, ls",
    "ls; python3 manage.py flush": "manage.py flush, ls", "ls; rails db:drop": "rails db:drop, ls", ". ./env.sh && ls": "source env.sh, ls", "cat a > x.py > /etc/hosts; ls": "write /etc/hosts, write x.py, ls",
    "a; b; c; d; e; f": "", "ls; awk '{print > \"/etc/x\"}' a": "", "ls; cat <<EOF\n$(rm -rf x)\nEOF": "",
    "pnpm test 2>&1 | tail -20": "tests, tail", "pnpm install && pnpm test": "pnpm install, tests", "pnpm test && git push origin main": "git push, tests", "pnpm run build && ls": "pnpm run build, ls",
    "npx test && ls": "test, ls", "sed -i '' s/a/b/ prod.conf > /tmp/log 2>&1; ls": "write /tmp/log, sed -i, ls", "ls; sed 's/a/b/w out' x": "", "ls; awk -i inplace '{print}' x": "", "ls; sort -uo f f": "",
    "ls; find . -okdir x {} +": "", "ls; uniq a b": "", "ls; tree -o out": "", "ls; gh api /x --method DELETE": "gh api DELETE, ls", "ls; gh api -XDELETE /x": "gh api DELETE, ls", "ls; gh api /x -f body=hi": "gh api POST, ls",
    "[[ a > b && c < d ]] && ls": "ls", "if [[ a > b ]]; then rm x; fi; ls": "rm x, ls",
    "ls; grep -rlF '[[' notes | xargs cp -t out": "cp, ls, grep", "rg -F '[[' notes > ~/links.txt; ls": "write ~/links.txt, ls", "sed -n 1,5p a.py | head": "sed, head" }
  for (const [script, title] of Object.entries(scripts)) assert.equal(commandTitle(script), title, script)
})

test("a title is ready at once, however the quotes fall", () => {
  const began = performance.now()
  for (const part of ["\\[\\d+\\]\\s", "\\\"", "$(", "\"", "'", "<<A ", "> ", "((", "\\"])
    for (const start of ["cd logs && awk -F\\\" '/", "ls; echo \"", "ls; "]) commandTitle(start + part.repeat(3000))
  assert.equal(commandTitle("ls; " + "$(ls ".repeat(3900)), "")
  assert.ok(performance.now() - began < 1500)
})

test("a long turn keeps one key and its whole time while its start is out of view", () => {
  const rows = n => [ask, run("pwd"), say("Checking."), ...Array.from({ length: n }, (_, i) => run("echo " + i))]
  const key = n => show(rows(n), { running: true, turnStart: 1 }).match(/workFold live" data-row="([^"]+)"/)?.[1]
  assert.deepEqual(new Set([20, 84, 85, 110].map(key)), new Set(["work-1"]))
  const done = show([...rows(110), say("Done.", { timestamp: 1250 })])
  assert.match(done, /Worked for.*4m 10s.*111 commands/s)
})

test("an interrupted answer keeps its cross after the next question", () => {
  const c = conversation({}); c.messages = [ask, read("/a.py"), run("ls"), { role: "assistant", text: "Half", streaming: true }]
  c.running = true; c.turnStart = 1; c.streamId = "t1"
  observe(c, "message.complete", { turn_id: "t1", status: "interrupted", partial: true, text: "Half" })
  delete c.interruption
  c.messages.push({ role: "user", text: "Go on" }, { role: "assistant", text: "Sure." })
  assert.match(transcript(c), /data-mood="stopped"/)
})

test("a later automatic round never changes the mark of the turn before it", () => {
  const moods = c => [...transcript(c).matchAll(/workMark" data-mood="(\w+)"/g)].map(m => m[1]).join()
  const c = conversation({}); c.messages = [ask, read("/a.py"), run("ls"), say("Done.")]
  observe(c, "error", { message: "Lost the line." })
  assert.equal(moods(c), "done")
  observe(c, "message.start", { turn_id: "t2" })
  c.messages.push(read("/b.py"), run("pwd"))
  observe(c, "message.complete", { turn_id: "t2", status: "error", error: "Provider error 500" })
  assert.equal(moods(c), "done,stopped")
})

test("steps before a long note get no tick until the turn ends", () => {
  const rows = [ask, read("/a.py"), run("ls"), say("Long note. ".repeat(40)), { role: "tool", name: "terminal", args: "{}", text: "" }]
  assert.match(show(rows, { running: true, turnStart: 1 }), /data-mood="unsure"/)
})

test("a stopped round and the automatic round after it keep their own lines", () => {
  const c = conversation({}); c.messages = [ask, read("/a.py"), run("ls"), run("pwd")]; c.running = true; c.turnStart = 1; c.streamId = "t1"
  observe(c, "message.complete", { turn_id: "t1", status: "interrupted" })
  observe(c, "message.start", { turn_id: "t2" })
  c.messages.push(read("/b.py"), run("ls -l"))
  assert.deepEqual([...transcript(c).matchAll(/workMark" data-mood="(\w+)"/g)].map(m => m[1]), ["stopped", "think"])
})

test("every step is drawn exactly once, wherever turns end and long chats begin", () => {
  let seed = 7
  const chance = n => (seed = seed * 16807 % 2147483647) % n
  for (let chat = 0; chat < 400; chat++) {
    const rows = [ask]
    for (let i = 1, size = 3 + chance(chat % 10 ? 12 : 110); i < size; i++) {
      const row = [() => ask, () => say("Note " + i), () => say("Long. ".repeat(60)), () => run("step-" + i + "-x")][Math.min(3, chance(9))]()
      rows.push({ ...row, ...(chance(5) ? {} : { turnEnd: true }) })
    }
    const c = conversation({}); c.messages = rows; c.showEarlier = true
    if (chance(2)) Object.assign(c, { running: true, turnStart: chance(rows.length) })
    for (const compact of [true, false]) {
      const html = transcript(c, undefined, compact)
      const drawn = [...html.matchAll(/data-row="(\d+)"/g)].map(m => +m[1]).filter(i => rows[i].role === "tool")
      const from = rows.length - (/earlierMsgsBar/.test(html) ? rows.length - +html.match(/Show (\d+) earlier/)[1] : rows.length)
      assert.deepEqual(drawn.sort((a, b) => a - b), rows.flatMap((row, i) => row.role === "tool" && i >= from ? [i] : []), "chat " + chat)
    }
  }
})
