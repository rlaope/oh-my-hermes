// A long shell script names its steps in the summary. The script itself stays
// in the step's details. Short, single commands are already readable.
const quiet = new Set("cd echo printf export unset set source . true false : test [ [[ sleep wait exit return read shift local declare trap pwd date clear then do else fi done esac if elif while until for case in { } ( ) !".split(" "))
const readers = new Set("cat head tail sed awk cut sort uniq wc tr tee xargs grep rg jq column nl less".split(" "))
const risky = /^(?:rm|sudo|dd|mv|kill|pkill|killall|chmod|chown|shutdown|git (?:push|reset|clean|rebase)|gh .*|curl|ssh|scp)$/
const wrappers = new Set("sudo env time nohup exec command caffeinate nice timeout uv pnpm npx poetry".split(" "))
const interpreters = /^(?:python[\d.]*|node|bun|deno|ruby|perl|bash|sh|zsh)$/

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
      if (ch === '"' || ch === "'") { quote = ch; word += ch; continue }
      if (ch === "#" && !depth && /^\s*$/.test(word)) break
      if (ch === "$" && line[i + 1] === "(") { depth++; i++; word += "$("; continue }
      if (depth) { if (ch === "(") depth++; if (ch === ")") depth--; word += ch; continue }
      if (ch === "&" && (line[i + 1] === ">" || line[i - 1] === ">")) { word += ch; continue }
      if (";|&".includes(ch)) { out.push(word); word = ""; continue }
      word += ch
    }
    if (quote || depth || line.endsWith("\\")) { word += " "; continue }
    out.push(word)
    word = ""
    if (doc) while (++l < lines.length && lines[l].trim() !== doc[2]);
  }
  out.push(word)
  return out
}

const base = path => path.replace(/^["']+|["']+$/g, "").replace(/^.*\//, "")

function step(piece) {
  let words = piece.trim().replace(/^(?:(?:then|do|else|if|while|until|\(|\{|!)\s+)+/, "").match(/(?:[^\s"']+|"[^"]*"|'[^']*')+/g) || []
  while (words.length && (/^[A-Za-z_]\w*\+?=/.test(words[0]) || wrappers.has(base(words[0])) && words.length > 1)) {
    if (base(words[0]) === "sudo") return "sudo"
    words = words.slice(1)
    if (words[0] === "run" || words[0] === "exec") words = words.slice(1)
  }
  if (!words.length) return ""
  const program = base(words[0])
  const args = words.slice(1).filter(w => !/^\d?[<>]/.test(w))
  if (quiet.has(program)) return ""
  const plain = args.filter(w => !w.startsWith("-"))
  if (interpreters.test(program) || program.startsWith("$")) {
    const module = args[0] === "-m" || args[1] === "-m" ? args[args.indexOf("-m") + 1] : ""
    if (/^(?:unittest|pytest)$/.test(module) || args.includes("--test")) return "tests"
    if (module) return module
    const file = plain.find(w => /\.\w{1,4}["']?$/.test(w))
    if (file && !args.includes("-c") && !args.includes("-e")) return base(file)
    return program.startsWith("$") ? "script" : program.replace(/[\d.]+$/, "") + " script"
  }
  if (/^(?:pytest|vitest|jest)$/.test(program) || /^(?:cargo|go|npm|bun|make|swift)$/.test(program) && /^tests?$/.test(plain[0] === "run" ? plain[1] : plain[0])) return "tests"
  if (/^(?:git|gh|cargo|npm|docker|kubectl|brew|pip|go|make)$/.test(program) && /^[\w:-]+$/.test(plain[0] || ""))
    return program + " " + plain[0]
  return /^[\w.+:-]{1,40}$/.test(program) ? program : ""
}

// "" keeps the command as written.
export function commandTitle(command) {
  const text = command.trim()
  if (text.length <= 72 && !/[\n;|]|&&/.test(text)) return ""
  if (text.length > 20000) return "script"
  const names = [...new Set(pieces(text).map(step).filter(Boolean))]
  // What changes or reaches outside the folder comes first, plumbing last.
  const rank = name => risky.test(name) ? 0 : readers.has(name) ? 2 : 1
  names.sort((a, b) => rank(a) - rank(b))
  if (!names.length) return "script"
  const shown = names.slice(0, 3).join(", ")
  return names.length > 3 ? shown + " +" + (names.length - 3) : shown
}
