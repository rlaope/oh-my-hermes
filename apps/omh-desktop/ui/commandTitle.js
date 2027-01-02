// A long shell script names its steps in the summary. The script itself stays
// in the step's details. A title may leave out detail but never mislead: what
// is not known to be harmless is always named, and a script that cannot be
// read with certainty is shown as written.
const list = words => new Set(words.split(" "))
const quiet = list("cd echo printf export unset set true false : test [ [[ sleep wait exit return break continue read shift local declare pwd date clear then do else fi done esac if elif while until for")
const leads = list("then do else if elif while until !")
const readers = list("cat head tail sed awk cut sort uniq wc tr grep rg jq column nl less ls stat file which du df tree diff cmp find seq basename dirname realpath uname whoami nproc mktemp")
const wrappers = list("env time nohup exec command caffeinate nice timeout uv npx poetry xargs")
const interpreters = /^(?:python[\d.]*|node|bun|deno|ruby|perl|bash|sh|zsh)$/
const suites = /^(?:cargo|npm|pnpm|yarn|bun|brew|pip3?|go|make|swift)$/
const remote = /^(?:git|gh|docker|podman|kubectl|helm|terraform|aws|gcloud)$/
const gitReads = /^(?:rev-parse|describe|log|ls-files|status|diff|show|merge-base|rev-list)$/
// Found anywhere in the script, even inside quotes, these must show in its title.
const words = "rm rmdir unlink dd mv kill pkill killall chmod chown shutdown reboot sudo doas truncate shred mkfs eval " +
  "launchctl crontab osascript curl wget ssh scp rsync sftp nc push publish unpublish deploy delete -delete -exec -execdir -ok " +
  "destroy apply reset clean rebase restore checkout stash uninstall prune"
const risks = list(words)
const risk = new RegExp("(?<![\\w./-])(?:/(?:usr/)?(?:local/)?s?bin/)?(" + words.replaceAll(" ", "|") + ")(?![\\w./=-])", "g")

const unsure = () => { throw new Error("unsure") }

// Reads a script once, left to right, into commands with their words and output files.
function parse(text) {
  const commands = []
  let at = 0, command = { words: [], outs: [] }, word = null, redirect = false
  const docs = []
  const endWord = () => {
    if (word === null) return
    if (redirect) command.outs.push(word)
    else command.words.push(word)
    word = null
    redirect = false
  }
  const endCommand = () => {
    endWord()
    if (redirect) unsure()
    if (command.words.length || command.outs.length) commands.push(command)
    command = { words: [], outs: [] }
  }
  // A value taken from another command is harmless only when every part of it just reads.
  const substitution = () => {
    const from = at += 2
    for (let depth = 1, quote = ""; ; at++) {
      const ch = text[at]
      if (ch === undefined) unsure()
      if (ch === "\\" && quote !== "'") { at++; continue }
      if (quote) { if (ch === quote) quote = ""; continue }
      if (ch === '"' || ch === "'") quote = ch
      else if (ch === "(") depth++
      else if (ch === ")" && !--depth) break
    }
    const body = text.slice(from, at++)
    if (body.startsWith("(") && body.endsWith(")") && !/[`$]\(|`/.test(body)) return "$"
    for (const { words: [name = "", verb = "", ...rest], outs } of parse(body)) {
      const reads = name === "git" ? gitReads.test(verb) : readers.has(name) || name === "date" || name === "pwd" || name === "echo"
      if (!reads || outs.length || writesItself(name, [verb, ...rest])) unsure()
    }
    return "$"
  }
  while (at < text.length) {
    const ch = text[at], next = text[at + 1]
    // Inside [[ ]] these compare and combine; they start and write nothing.
    if ("<>|&()".includes(ch) && command.words.find(w => !leads.has(w)) === "[[" && !command.words.includes("]]")) { endWord(); at++; continue }
    if (ch === "\\") { if (next !== "\n") word = (word ?? "") + (next ?? ""); at += 2; continue }
    if (ch === "'") {
      const end = text.indexOf("'", at + 1)
      if (end < 0) unsure()
      word = (word ?? "") + text.slice(at + 1, end)
      at = end + 1
      continue
    }
    if (ch === '"') {
      word ??= ""
      for (at++; text[at] !== '"';) {
        if (at >= text.length || text[at] === "`") unsure()
        if (text[at] === "$" && text[at + 1] === "(") word += substitution()
        else if (text[at] === "\\") { word += text[at + 1] ?? ""; at += 2 }
        else word += text[at++]
      }
      at++
      continue
    }
    if (ch === "$" && next === "(") { word = (word ?? "") + substitution(); continue }
    if ("`()".includes(ch)) unsure()
    if (ch === "#" && word === null) { while (at < text.length && text[at] !== "\n") at++; continue }
    if (ch === " " || ch === "\t" || ch === "\r") { endWord(); at++; continue }
    if (ch === "\n") {
      endCommand()
      at++
      for (const { end, plain } of docs.splice(0)) for (;;) {
        if (at >= text.length) unsure()
        const stop = text.indexOf("\n", at)
        const line = text.slice(at, stop < 0 ? text.length : stop)
        at = stop < 0 ? text.length : stop + 1
        if (line.trim() === end) break
        if (plain && /\$\(|`/.test(line)) unsure()
      }
      continue
    }
    if (ch === "&" && next === ">" || ch === ">") {
      if (word !== null && /^\d$/.test(word)) word = null
      endWord()
      at += ch === "&" ? 2 : 1
      if (text[at] === ">" || text[at] === "|") at++
      if (text[at] === "(") unsure()
      if (text[at] === "&") { at++; while (/[\d-]/.test(text[at] || "")) at++; continue }
      redirect = true
      continue
    }
    if (ch === "<") {
      if (text.startsWith("<<<", at) || next === "(" || next === ">") unsure()
      if (word !== null && /^\d$/.test(word)) word = null
      endWord()
      if (next !== "<") { at++; command.words.push("<"); continue }
      const mark = /^<<-?[ \t]*(["']?)([A-Za-z_]\w*)\1/.exec(text.slice(at, at + 80))
      if (!mark) unsure()
      docs.push({ end: mark[2], plain: !mark[1] })
      at += mark[0].length
      continue
    }
    if (";|&".includes(ch)) { endCommand(); at++; continue }
    word = (word ?? "") + ch
    at++
  }
  endCommand()
  if (docs.length) unsure()
  return commands
}

const base = path => path.replace(/^.*\//, "")
const plain = word => /^[\w:][\w:-]*$/.test(word || "")
// Tools that read, unless told to write.
const writesItself = (program, args) => args.some(arg =>
  program === "awk" ? /system\s*\(|print[^;}]*>|\||^inplace$|^--include/.test(arg.replaceAll("||", "")) :
  program === "sed" ? /^(?:-[a-zA-Z]*i|--in-place)|(?:^|[;{}\s\/|,#\dgpI$])[wW]\s+\S/.test(arg) :
  program === "sort" || program === "tree" ? /^(?:-[a-zA-Z]*o|--output)/.test(arg) :
  program === "find" && /^-(?:f(?:print|ls)|ok|exec|delete)/.test(arg)) ||
  program === "uniq" && args.filter(arg => !arg.startsWith("-")).length > 1

function steps({ words: all, outs }) {
  const names = []
  let args = all, wrapped = false
  for (;;) {
    if (!wrapped && leads.has(args[0]) || /^[A-Za-z_]\w*\+?=/.test(args[0] || "")) { args = args.slice(1); continue }
    const wrapper = base(args[0] || "")
    if (!wrappers.has(wrapper) || args.length < 2) break
    wrapped = true
    args = args.slice(1)
    if (wrapper === "timeout" && /^\d+[smh]?$/.test(args[0])) args = args.slice(1)
    if (args[0] === "run" || args[0] === "exec") args = args.slice(1)
    if (!args.length || args[0].startsWith("-")) unsure()
  }
  const program = base(args[0] || "")
  args = args.slice(1)
  const input = args.indexOf("<")
  if (input >= 0) args = [...args.slice(0, input), ...args.slice(input + 2)]
  const silent = !program || !wrapped && quiet.has(program)
  const reads = silent || readers.has(program)
  for (const out of outs) {
    if (/^\/dev\/(?:null|stdout|stderr)$/.test(out)) continue
    // Inside the folder the name is enough, and a command's own log is not worth a word. Anywhere else the place matters.
    const away = /^[/~$]|\.\./.test(out)
    if (!/^[^\s`]+$/.test(out) || out === "$") unsure()
    if (away || reads) names.push("write " + (away ? out : base(out)))
  }
  if (silent) return names
  if (readers.has(program)) {
    if (!writesItself(program, args)) return names.length ? names : [program]
    return program === "sed" && args.some(arg => /^(?:-[a-zA-Z]*i|--in-place)/.test(arg)) ? ["sed -i", ...names] : unsure()
  }
  if (program === "." || program === "source") return ["source " + base(args[0] || ""), ...names]
  return [name(program, args), ...names]
}

// gh sends a POST as soon as it is given fields, whatever the address looks like.
function method(args) {
  const at = args.findIndex(arg => /^(?:-X|--method)/.test(arg))
  if (at >= 0) return args[at].replace(/^(?:-X|--method)=?/, "") || args[at + 1]
  return args[0] === "api" && args.some(arg => /^(?:-[fF]|--(?:raw-)?field|--input)/.test(arg)) && "POST"
}

function name(program, args) {
  const variable = program.startsWith("$")
  const word = (title, next) => title + (plain(next) ? " " + next : "")
  if (interpreters.test(program) || variable) {
    const at = args.indexOf("-m")
    const module = at >= 0 && at < 3 ? args[at + 1] || "" : ""
    if (/^(?:unittest|pytest)$/.test(module) || program === "node" && args[0] === "--test") return "tests"
    if (/^[\w.]+$/.test(module)) return word(module, args[at + 2])
    if (program !== "bun") {
      const index = args.findIndex(a => !a.startsWith("-"))
      if (index >= 0 && !args.slice(0, index).some(a => /^-[a-z]*[ce]$/.test(a)) && /^[^$\s]+\.\w{1,4}$/.test(base(args[index])))
        return word(base(args[index]), args[index + 1])
      if (variable) return /^-c?$/.test(args[0] || "") ? "script" : unsure()
      return program.replace(/[\d.]+$/, "") + " script"
    }
  }
  if (/^(?:pytest|vitest|jest)$/.test(program)) return "tests"
  if (suites.test(program)) {
    if (!plain(args[0])) unsure()
    if (/^tests?$/.test(args[0] === "run" ? args[1] : args[0])) return "tests"
    return word(program + " " + args[0], /^(?:run|exec|dlx)$/.test(args[0]) && args[1])
  }
  if (remote.test(program)) {
    while (program === "git" && /^-[Cc]$/.test(args[0] || "")) args = args.slice(2)
    if (!plain(args[0])) unsure()
    const force = program === "git" ? args.find(a => /^(?:-[dDf]|--(?:delete|force|hard|mirror).*)$/.test(a)) : program === "gh" && method(args)
    return word(program + " " + args[0], program !== "git" && args[1]) + (force ? " " + force : "")
  }
  return /^[\w.+:-]{1,40}$/.test(program) ? word(program, args[0]) : unsure()
}

// "" keeps the command as written.
export function commandTitle(command) {
  const text = command.trim()
  if (text.length <= 72 && !/[\n;|]|&&/.test(text) || text.length > 20000) return ""
  try {
    const names = [...new Set(parse(text).flatMap(steps))]
    const said = new Set(names.flatMap(title => title.split(/[\s:]/)))
    for (const [, word] of text.matchAll(risk)) if (!said.has(word)) return ""
    const told = names.filter(title => !readers.has(title)), rest = names.filter(title => readers.has(title))
    if (told.length > 5) return ""
    // A narrow window cuts the end, so what matters most comes first.
    const later = title => /^write [/~$.]|deploy|publish|release/i.test(title) || title.split(/[\s:]/).some(word => risks.has(word)) ? 0 : 1
    told.sort((a, b) => later(a) - later(b))
    const shown = [...told, ...rest].slice(0, Math.max(3, told.length))
    const more = names.length - shown.length
    return shown.join(", ") + (more ? " +" + more : "")
  } catch {
    return ""
  }
}
