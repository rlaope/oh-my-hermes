// A long shell script names its steps in the summary. The script itself stays
// in the step's details. A title may leave out detail but never mislead: when
// the script cannot be read with certainty it is shown as written.
const list = words => new Set(words.split(" "))
const quiet = list("cd echo printf export unset set true false : test [ [[ sleep wait exit return break continue read shift local declare trap pwd date clear then do else fi done esac if elif while until for case")
const readers = list("cat head tail sed awk cut sort uniq wc tr grep rg jq column nl less ls stat file which du df tree diff cmp")
const inner = list("seq date pwd cat head tail sed awk cut sort wc tr grep jq ls basename dirname realpath mktemp uname whoami which nproc git")
const wrappers = list("env time nohup exec command caffeinate nice timeout uv pnpm npx poetry xargs")
const interpreters = /^(?:python[\d.]*|node|bun|deno|ruby|perl|bash|sh|zsh)$/
const tools = /^(?:git|gh|cargo|npm|yarn|bun|docker|podman|kubectl|helm|terraform|aws|gcloud|brew|pip3?|go|make|swift)$/
// Words that change or reach something a reader would want to know about.
const words = "rm rmdir unlink dd mv kill pkill killall chmod chown shutdown reboot sudo doas truncate shred mkfs eval " +
  "launchctl crontab osascript curl wget ssh scp rsync sftp nc push publish unpublish deploy delete -delete -exec -execdir -ok " +
  "destroy apply reset clean rebase restore checkout stash uninstall prune"
const risky = list(words + " gh docker podman kubectl helm terraform aws gcloud")
const risk = new RegExp("(?<![\\w./-])(?:/(?:usr/)?(?:local/)?s?bin/)?(" + words.replaceAll(" ", "|") + ")(?![\\w./=-])", "g")
const unsure = Symbol("unsure")

// Split at the top level only: quotes, substitutions and heredoc bodies stay whole.
function pieces(script) {
  const out = []
  let word = "", quote = "", depth = 0
  const lines = script.split("\n")
  for (let l = 0; l < lines.length; l++) {
    const line = lines[l]
    const doc = !quote && /<<-?\s*(["']?)([A-Za-z_]\w*)\1/.exec(line)
    for (let i = 0; i < line.length; i++) {
      const ch = line[i]
      if (ch === "\\" && quote !== "'") { word += ch + (line[++i] ?? ""); continue }
      if (quote) { if (ch === quote) quote = ""; word += ch; continue }
      if (ch === "#" && (!i || /[\s;]/.test(line[i - 1]))) break
      if (ch === '"' || ch === "'") { quote = ch; word += ch; continue }
      if (ch === "$" && line[i + 1] === "(") { depth++; i++; word += "$("; continue }
      if (depth) { if (ch === "(") depth++; if (ch === ")") depth--; word += ch; continue }
      if (ch === "(" || ch === ")") return unsure
      if (ch === "&" && (line[i + 1] === ">" || line[i - 1] === ">")) { word += ch; continue }
      if (";|&".includes(ch)) { out.push(word); word = ""; continue }
      word += ch
    }
    if (quote || depth || /\\$/.test(line)) { word += " "; continue }
    out.push(word)
    word = ""
    if (doc) {
      while (++l < lines.length && lines[l].trim() !== doc[2]);
      if (l >= lines.length) return unsure
    }
  }
  return quote || depth ? unsure : [...out, word]
}

const base = path => path.replace(/^\\/, "").replace(/^["']+|["']+$/g, "").replace(/^.*\//, "")

function step(piece) {
  let words = piece.trim().replace(/^(?:(?:then|do|else|if|elif|while|until|!)\s+)+/, "").match(/(?:\\.|[^\s"']|"(?:\\.|[^"])*"|'[^']*')+/g) || []
  for (;;) {
    if (/^[A-Za-z_]\w*\+?=/.test(words[0] || "")) { words = words.slice(1); continue }
    const wrapper = base(words[0] || "")
    if (!wrappers.has(wrapper) || words.length < 2) break
    words = words.slice(1)
    if (wrapper === "timeout" && /^\d+[smh]?$/.test(words[0])) words = words.slice(1)
    if (words[0] === "run" || words[0] === "exec") words = words.slice(1)
    if (!words.length || words[0].startsWith("-")) return unsure
  }
  if (!words.length) return ""
  const program = base(words[0])
  const writes = /(?:^|[^-=\d&])\d?>>?\|?\s*(?!&|\s|\/dev\/null)/.test(piece.replace(/"(?:\\.|[^"])*"|'[^']*'/g, "q"))
  if ((quiet.has(program) || readers.has(program)) && writes) {
    const [, target = ""] = /^[^"']*?\d?>>?\s*("[^"]*"|'[^']*'|[^\s"'<>]+)/.exec(piece.trim()) || []
    const path = target.replace(/^["']|["']$/g, "")
    // Inside the folder the name is enough. Anywhere else the place matters.
    return !/^[\w.@/~$-]+$/.test(path) ? unsure : "write " + (/^[/~$]|\.\./.test(path) ? path : base(path))
  }
  if (quiet.has(program)) return ""
  let args = words.slice(1).filter(w => !/^\d?[<>]/.test(w))
  const variable = program.startsWith("$")
  if (interpreters.test(program) || variable) {
    const at = args.indexOf("-m")
    const module = at >= 0 && at < 3 ? args[at + 1] || "" : ""
    if (/^(?:unittest|pytest)$/.test(module) || program === "node" && args[0] === "--test") return "tests"
    if (/^[\w.]+$/.test(module)) return module
    if (program === "bun" && /^[\w:-]+$/.test(args[0] || "")) return "bun " + args[0] + (args[0] === "run" && args[1] ? " " + base(args[1]) : "")
    const file = args.find(w => !w.startsWith("-"))
    if (file && !args.includes("-c") && !args.includes("-e") && /^[^$`]+\.\w{1,4}$/.test(base(file))) return base(file)
    if (variable) return /^-c?$/.test(args[0] || "") ? "script" : unsure
    return program.replace(/[\d.]+$/, "") + " script"
  }
  if (/^(?:pytest|vitest|jest)$/.test(program)) return "tests"
  if (tools.test(program)) {
    while (program === "git" && /^-[Cc]$/.test(args[0] || "")) args = args.slice(2)
    const [verb, target] = args
    if (!/^[\w:-]+$/.test(verb || "") || verb.startsWith("-")) return unsure
    if (/^(?:cargo|go|npm|yarn|make|swift)$/.test(program) && /^tests?$/.test(verb === "run" ? target : verb)) return "tests"
    return program + " " + verb + (verb === "run" && /^[\w:-]+$/.test(target || "") ? " " + target : "")
  }
  return /^[\w.+:-]{1,40}$/.test(program) ? program : unsure
}

const grave = name => name.split(/[\s:]/).some(word => risky.has(word)) || /deploy|publish|release|delete|^write [/~$.]/i.test(name)

// "" keeps the command as written.
export function commandTitle(command) {
  const text = command.trim()
  if (text.length <= 72 && !/[\n;|]|&&/.test(text) || text.length > 20000) return ""
  if (/`|<<<|[<>]\(/.test(text)) return ""
  for (const [, word] of text.matchAll(/\$\(\s*([^\s)]+)/g)) if (!word.startsWith("(") && !inner.has(base(word))) return ""
  const parts = pieces(text)
  if (parts === unsure) return ""
  const steps = parts.map(step)
  if (steps.includes(unsure)) return ""
  const names = [...new Set(steps.filter(Boolean))]
  const named = new Set(names.flatMap(name => name.split(/[\s:]/)))
  for (const [, word] of text.matchAll(risk)) if (!named.has(word)) return ""
  const rank = name => grave(name) ? 0 : readers.has(name) ? 2 : 1
  names.sort((a, b) => rank(a) - rank(b))
  const room = Math.max(3, names.filter(grave).length)
  const shown = names.slice(0, room).join(", ")
  return names.length > room ? shown + " +" + (names.length - room) : shown
}
