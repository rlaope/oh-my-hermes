import { esc } from "./art.js"

const MAX_HIGHLIGHT = 65536

const LANG_ALIASES = {
  js: "js", javascript: "js", jsx: "js", mjs: "js", cjs: "js",
  ts: "js", typescript: "js", tsx: "js",
  py: "py", python: "py", pyi: "py",
  rs: "rs", rust: "rs",
  go: "go", golang: "go",
  sh: "sh", bash: "sh", zsh: "sh", shell: "sh", fish: "sh",
  json: "json", jsonc: "json",
  yaml: "yaml", yml: "yaml", toml: "yaml",
  sql: "sql",
  html: "html", xml: "html", svg: "html",
  css: "css", scss: "css", less: "css",
  diff: "diff", patch: "diff",
  c: "clike", cpp: "clike", cc: "clike", h: "clike", hpp: "clike",
  java: "clike", kt: "clike", kotlin: "clike", swift: "clike", cs: "clike",
}

const KEYWORDS = {
  js: new Set("async await break case catch class const continue debugger default delete do else enum export extends false finally for from function if import in instanceof interface let new null of package private protected public readonly return static super switch this throw true try type typeof undefined var void while with yield".split(" ")),
  py: new Set("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case".split(" ")),
  rs: new Set("as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while".split(" ")),
  go: new Set("break case chan const continue default defer else fallthrough false for func go goto if import interface map nil package range return select struct switch true type var".split(" ")),
  sh: new Set("if then else elif fi for while until do done case esac in function select local export readonly unset return exit true false shift set".split(" ")),
  sql: new Set("SELECT FROM WHERE JOIN LEFT RIGHT INNER OUTER FULL CROSS ON AS AND OR NOT IN IS NULL TRUE FALSE INSERT INTO VALUES UPDATE SET DELETE CREATE ALTER DROP TABLE INDEX VIEW GROUP BY ORDER ASC DESC LIMIT OFFSET HAVING DISTINCT UNION ALL CASE WHEN THEN ELSE END WITH PRIMARY KEY FOREIGN REFERENCES CONSTRAINT".split(" ")),
  clike: new Set("auto bool break case catch char class const continue default delete do double else enum explicit export extern false final float for goto if import inline int interface let long namespace new nil null override private protected public readonly return self short signed sizeof static struct super switch template this throw true try typedef typename unsigned using var virtual void volatile while".split(" ")),
}

const span = (cls, text) => '<span class="tok-' + cls + '">' + esc(text) + "</span>"

export function normalizeLanguage(raw = "") {
  const token = String(raw || "").trim().toLowerCase().split(/[\s,{]/)[0]
  return LANG_ALIASES[token] || ""
}

function highlightDiff(code) {
  return code.split("\n").map(line => {
    if (line.startsWith("+++") || line.startsWith("---")) return span("hdr", line)
    if (line.startsWith("@@")) return span("kw", line)
    if (line.startsWith("+")) return span("add", line)
    if (line.startsWith("-")) return span("del", line)
    return esc(line)
  }).join("\n")
}

function highlightJson(code) {
  const n = code.length
  let i = 0, out = ""
  while (i < n) {
    const ch = code[i]
    if (ch === "/" && code[i + 1] === "/") {
      const end = code.indexOf("\n", i)
      const to = end < 0 ? n : end
      out += span("cmt", code.slice(i, to))
      i = to
    } else if (ch === '"') {
      let j = i + 1
      while (j < n && code[j] !== '"') j += code[j] === "\\" ? 2 : 1
      if (j < n) j++
      let k = j
      while (k < n && (code[k] === " " || code[k] === "\t")) k++
      out += span(code[k] === ":" ? "key" : "str", code.slice(i, j))
      i = j
    } else if (ch === "-" || (ch >= "0" && ch <= "9")) {
      const m = code.slice(i).match(/^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/)
      if (m) {
        out += span("num", m[0])
        i += m[0].length
      } else {
        out += esc(ch)
        i++
      }
    } else if (ch === "t" || ch === "f" || ch === "n") {
      const m = code.slice(i).match(/^(?:true|false|null)\b/)
      if (m) {
        out += span("kw", m[0])
        i += m[0].length
      } else {
        out += esc(ch)
        i++
      }
    } else {
      out += esc(ch)
      i++
    }
  }
  return out
}

function highlightYaml(code) {
  return code.split("\n").map(line => {
    const trimmed = line.trimStart()
    if (trimmed.startsWith("#")) return span("cmt", line)
    if (/^\s*\[[^\]]+\]\s*$/.test(line)) return span("kw", line)
    const m = line.match(/^(\s*(?:-\s+)?)([A-Za-z0-9_.-]+)(\s*[:=]\s*)(.*)$/)
    if (!m) return esc(line)
    const [, indent, key, sep, rest] = m
    let val = rest, comment = ""
    const hash = rest.indexOf(" #")
    if (hash >= 0 && !/^["']/.test(rest)) {
      val = rest.slice(0, hash)
      comment = rest.slice(hash)
    }
    let valHtml = esc(val)
    if (/^(?:"[^"]*"|'[^']*')$/.test(val.trim())) valHtml = span("str", val)
    else if (/^(?:true|false|null|yes|no|~)$/i.test(val.trim())) valHtml = span("kw", val)
    else if (/^-?\d+(?:\.\d+)?$/.test(val.trim())) valHtml = span("num", val)
    return esc(indent) + span("key", key) + esc(sep) + valHtml + (comment ? span("cmt", comment) : "")
  }).join("\n")
}

function highlightHtml(code) {
  const n = code.length
  let i = 0, out = ""
  while (i < n) {
    if (code.startsWith("<!--", i)) {
      const end = code.indexOf("-->", i + 4)
      const to = end < 0 ? n : end + 3
      out += span("cmt", code.slice(i, to))
      i = to
    } else if (code[i] === "<") {
      const end = code.indexOf(">", i + 1)
      if (end < 0) {
        out += esc(code.slice(i))
        break
      }
      const tag = code.slice(i, end + 1)
      const head = tag.match(/^(<\/?)([A-Za-z][A-Za-z0-9:_-]*)/)
      if (!head) {
        out += esc(tag)
      } else {
        out += esc(head[1]) + span("kw", head[2])
        const rest = tag.slice(head[0].length, -1)
        let k = 0
        while (k < rest.length) {
          const attr = rest.slice(k).match(/^(\s+)([A-Za-z_:][A-Za-z0-9_.:-]*)(=)("[^"]*"|'[^']*')/)
          if (attr) {
            out += esc(attr[1]) + span("key", attr[2]) + esc(attr[3]) + span("str", attr[4])
            k += attr[0].length
          } else {
            out += esc(rest[k])
            k++
          }
        }
        out += esc(">")
      }
      i = end + 1
    } else {
      const next = code.indexOf("<", i)
      const to = next < 0 ? n : next
      out += esc(code.slice(i, to))
      i = to
    }
  }
  return out
}

function highlightCss(code) {
  const n = code.length
  let i = 0, out = ""
  while (i < n) {
    const ch = code[i]
    if (ch === "/" && code[i + 1] === "*") {
      const end = code.indexOf("*/", i + 2)
      const to = end < 0 ? n : end + 2
      out += span("cmt", code.slice(i, to))
      i = to
    } else if (ch === '"' || ch === "'") {
      let j = i + 1
      while (j < n && code[j] !== ch && code[j] !== "\n") j += code[j] === "\\" ? 2 : 1
      if (j < n && code[j] === ch) j++
      out += span("str", code.slice(i, j))
      i = j
    } else if (ch === "@") {
      const m = code.slice(i).match(/^@[A-Za-z-]+/)
      if (m) {
        out += span("kw", m[0])
        i += m[0].length
      } else {
        out += esc(ch)
        i++
      }
    } else if (ch === "#") {
      const m = code.slice(i).match(/^#[0-9A-Fa-f]{3,8}\b/)
      if (m) {
        out += span("num", m[0])
        i += m[0].length
      } else {
        out += esc(ch)
        i++
      }
    } else if (ch >= "0" && ch <= "9") {
      const m = code.slice(i).match(/^\d+(?:\.\d+)?(?:px|rem|em|vh|vw|dvh|%|ms|s|deg|fr)?/)
      out += span("num", m[0])
      i += m[0].length
    } else if (ch === "-" && code[i + 1] === "-") {
      const m = code.slice(i).match(/^--[A-Za-z0-9_-]+/)
      if (m) {
        out += span("key", m[0])
        i += m[0].length
      } else {
        out += esc(ch)
        i++
      }
    } else if (/[A-Za-z]/.test(ch)) {
      const m = code.slice(i).match(/^[A-Za-z-]+(?=\s*:)/)
      if (m) {
        out += span("key", m[0])
        i += m[0].length
      } else {
        const w = code.slice(i).match(/^[A-Za-z0-9_-]+/)
        out += esc(w[0])
        i += w[0].length
      }
    } else {
      out += esc(ch)
      i++
    }
  }
  return out
}

function highlightCodeLike(code, lang) {
  const kw = KEYWORDS[lang] || KEYWORDS.clike
  const hashComments = lang === "py" || lang === "sh"
  const dashComments = lang === "sql"
  const slashComments = !hashComments && !dashComments
  const caseInsensitive = lang === "sql"
  const n = code.length
  let i = 0, out = ""
  while (i < n) {
    const ch = code[i]
    const next = code[i + 1]
    if (slashComments && ch === "/" && next === "/") {
      const end = code.indexOf("\n", i)
      const to = end < 0 ? n : end
      out += span("cmt", code.slice(i, to))
      i = to
    } else if (slashComments && ch === "/" && next === "*") {
      const end = code.indexOf("*/", i + 2)
      const to = end < 0 ? n : end + 2
      out += span("cmt", code.slice(i, to))
      i = to
    } else if (hashComments && ch === "#") {
      const end = code.indexOf("\n", i)
      const to = end < 0 ? n : end
      out += span("cmt", code.slice(i, to))
      i = to
    } else if (dashComments && ch === "-" && next === "-") {
      const end = code.indexOf("\n", i)
      const to = end < 0 ? n : end
      out += span("cmt", code.slice(i, to))
      i = to
    } else if (lang === "py" && (code.startsWith('"""', i) || code.startsWith("'''", i))) {
      const quote = code.slice(i, i + 3)
      const end = code.indexOf(quote, i + 3)
      const to = end < 0 ? n : end + 3
      out += span("str", code.slice(i, to))
      i = to
    } else if (ch === '"' || ch === "'" || (ch === "`" && (lang === "js" || lang === "go" || lang === "sh"))) {
      // Rust lifetimes like 'a should not open a string literal.
      if (lang === "rs" && ch === "'" && next && /[A-Za-z_]/.test(next) && code[i + 2] !== "'") {
        const life = code.slice(i).match(/^'[A-Za-z_][A-Za-z0-9_]*/)
        if (life) {
          out += span("type", life[0])
          i += life[0].length
          continue
        }
      }
      let j = i + 1
      const multiline = ch === "`"
      while (j < n && code[j] !== ch && (multiline || code[j] !== "\n")) {
        j += code[j] === "\\" ? 2 : 1
      }
      if (j < n && code[j] === ch) j++
      out += span("str", code.slice(i, j))
      i = j
    } else if (lang === "sh" && ch === "$" && next && /[A-Za-z_{]/.test(next)) {
      const m = code.slice(i).match(/^\$(?:\{[^}\n]+\}|[A-Za-z_][A-Za-z0-9_]*)/)
      if (m) {
        out += span("key", m[0])
        i += m[0].length
      } else {
        out += esc(ch)
        i++
      }
    } else if (ch >= "0" && ch <= "9") {
      const m = code.slice(i).match(/^(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*(?:\.[\d_]+)?(?:[eE][+-]?\d+)?(?:[uif](?:8|16|32|64|128|size)|n)?)/)
      out += span("num", m[0])
      i += m[0].length
    } else if ((ch >= "A" && ch <= "Z") || (ch >= "a" && ch <= "z") || ch === "_") {
      let j = i + 1
      while (j < n && /[A-Za-z0-9_]/.test(code[j])) j++
      const word = code.slice(i, j)
      const lookup = caseInsensitive ? word.toUpperCase() : word
      if (kw.has(lookup)) out += span("kw", word)
      else if (code[j] === "(") out += span("fn", word)
      else if (lang !== "sh" && lang !== "sql" && /^[A-Z][A-Za-z0-9_]*$/.test(word) && /[a-z]/.test(word))
        out += span("type", word)
      else out += esc(word)
      i = j
    } else {
      out += esc(ch)
      i++
    }
  }
  return out
}

export function highlightCode(code, lang = "") {
  const source = String(code ?? "")
  if (!source || source.length > MAX_HIGHLIGHT) return esc(source)
  const kind = normalizeLanguage(lang)
  if (!kind) return esc(source)
  if (kind === "diff") return highlightDiff(source)
  if (kind === "json") return highlightJson(source)
  if (kind === "yaml") return highlightYaml(source)
  if (kind === "html") return highlightHtml(source)
  if (kind === "css") return highlightCss(source)
  return highlightCodeLike(source, kind)
}
