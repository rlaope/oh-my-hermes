// Zero-dependency Mermaid (flowchart/sequence), A2UI/chart, and Math renderers.
// All untrusted text is strictly HTML-escaped; unsupported blocks fall back cleanly.
import { esc, ic } from "./art.js"
import { highlightCode } from "./highlight.js"

const GREEK = {
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", zeta: "ζ", eta: "η",
  theta: "θ", iota: "ι", kappa: "κ", lambda: "λ", mu: "μ", nu: "ν", xi: "ξ",
  pi: "π", rho: "ρ", sigma: "σ", tau: "τ", phi: "φ", chi: "χ", psi: "ψ", omega: "ω",
  Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Pi: "Π", Sigma: "Σ", Phi: "Φ", Psi: "Ψ", Omega: "Ω",
}
const SYMBOLS = {
  le: "≤", leq: "≤", ge: "≥", geq: "≥", ne: "≠", neq: "≠", approx: "≈", equiv: "≡",
  times: "×", cdot: "·", pm: "±", mp: "∓", div: "÷", to: "→", rightarrow: "→",
  leftarrow: "←", Rightarrow: "⇒", Leftrightarrow: "⇔", infty: "∞", sum: "∑",
  prod: "∏", int: "∫", partial: "∂", nabla: "∇", forall: "∀", exists: "∃",
  in: "∈", notin: "∉", subset: "⊂", subseteq: "⊆", cup: "∪", cap: "∩",
  ldots: "…", cdots: "⋯", deg: "°",
}

function readBraced(str, start) {
  if (str[start] !== "{") return null
  let depth = 0
  for (let i = start; i < str.length; i++) {
    if (str[i] === "{") depth++
    else if (str[i] === "}") {
      depth--
      if (depth === 0) return { content: str.slice(start + 1, i), end: i + 1 }
    }
  }
  return null
}

function formatMathInner(raw, depth = 0) {
  if (depth > 4) return esc(raw)
  let out = ""
  for (let i = 0; i < raw.length; i++) {
    const ch = raw[i]
    if (ch === "\\") {
      const cmdMatch = raw.slice(i + 1).match(/^([A-Za-z]+)/)
      if (cmdMatch) {
        const cmd = cmdMatch[1]
        const after = i + 1 + cmd.length
        if (cmd === "frac") {
          const a = readBraced(raw, after)
          const b = a && readBraced(raw, a.end)
          if (a && b) {
            out += '<span class="mFrac"><span class="mNum">' + formatMathInner(a.content, depth + 1) +
              '</span><span class="mDen">' + formatMathInner(b.content, depth + 1) + "</span></span>"
            i = b.end - 1
            continue
          }
        }
        if (cmd === "sqrt") {
          const a = readBraced(raw, after)
          if (a) {
            out += '<span class="mSqrt">√<span class="mRad">' + formatMathInner(a.content, depth + 1) + "</span></span>"
            i = a.end - 1
            continue
          }
        }
        if (cmd === "text" || cmd === "mathrm" || cmd === "operatorname") {
          const a = readBraced(raw, after)
          if (a) {
            out += '<span class="mText">' + esc(a.content) + "</span>"
            i = a.end - 1
            continue
          }
        }
        if (Object.hasOwn(GREEK, cmd)) {
          out += GREEK[cmd]
          i = after - 1
          continue
        }
        if (Object.hasOwn(SYMBOLS, cmd)) {
          out += SYMBOLS[cmd]
          i = after - 1
          continue
        }
      }
      if (raw[i + 1] && "{}[]_%$".includes(raw[i + 1])) {
        out += esc(raw[i + 1])
        i++
        continue
      }
    }
    if ((ch === "^" || ch === "_") && i + 1 < raw.length) {
      const tag = ch === "^" ? "sup" : "sub"
      const braced = readBraced(raw, i + 1)
      if (braced) {
        out += "<" + tag + ">" + formatMathInner(braced.content, depth + 1) + "</" + tag + ">"
        i = braced.end - 1
        continue
      }
      const atom = raw[i + 1]
      if (/[\w+-]/.test(atom)) {
        out += "<" + tag + ">" + esc(atom) + "</" + tag + ">"
        i++
        continue
      }
    }
    out += esc(ch)
  }
  return out
}

export function looksLikeMath(expr) {
  const s = String(expr || "").trim()
  if (!s || s.length > 240) return false
  // Never match currency like $100 or $1,200.50
  if (/^\d[\d,.\s]*$/.test(s)) return false
  return /[\\^_=+\-*/<>]|^[a-zA-Z](?:\([a-zA-Z0-9,\s]+\))?$/.test(s)
}

export function renderMath(expr, display = false) {
  const inner = formatMathInner(String(expr || "").trim())
  return display
    ? '<div class="mdMathBlock" role="math" aria-label="' + esc(String(expr || "").trim()) + '">' + inner + "</div>"
    : '<span class="mdMath" role="math">' + inner + "</span>"
}

function parseNodeToken(token) {
  const clean = token.trim()
  const match = clean.match(/^([A-Za-z0-9_.-]+)(?:\[\s*"([^"]+)"\s*\]|\[([^\]]+)\]|\(\s*"([^"]+)"\s*\)|\(([^)]+)\)|\{\s*"([^"]+)"\s*\}|\{([^}]+)\})?$/)
  if (!match) return null
  const id = match[1]
  const shape = clean.includes("{") ? "diamond" : clean.includes("(") ? "round" : "rect"
  const label = (match[2] ?? match[3] ?? match[4] ?? match[5] ?? match[6] ?? match[7] ?? id).trim()
  return { id, label: label.slice(0, 80), shape }
}

function renderFlowchart(lines) {
  const head = lines[0].trim()
  const dirMatch = head.match(/^(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)\b/i)
  const dir = (dirMatch?.[1] || "TD").toUpperCase()
  const horizontal = dir === "LR" || dir === "RL"
  const nodes = new Map()
  const edges = []
  const edgeRe = /^(.+?)\s*(-->|-\.->|==>|---)\s*(?:\|([^|]+)\|\s*)?(.+)$/
  for (const raw of lines.slice(1)) {
    const line = raw.trim().replace(/;$/, "")
    if (!line || line.startsWith("%%") || /^(?:subgraph|end|style|classDef|class|click|linkStyle)\b/i.test(line))
      continue
    const edge = line.match(edgeRe)
    if (edge) {
      const from = parseNodeToken(edge[1])
      const to = parseNodeToken(edge[4])
      if (from && to) {
        if (!nodes.has(from.id) || from.label !== from.id) nodes.set(from.id, from)
        if (!nodes.has(to.id) || to.label !== to.id) nodes.set(to.id, to)
        edges.push({ from: from.id, to: to.id, label: (edge[3] || "").trim().slice(0, 40), dashed: edge[2] === "-.->" })
      }
      continue
    }
    const single = parseNodeToken(line)
    if (single && !nodes.has(single.id)) nodes.set(single.id, single)
  }
  if (!nodes.size || nodes.size > 40) return null

  // Compute topological layers (safe against cycles)
  const depth = new Map([...nodes.keys()].map(id => [id, 0]))
  for (let pass = 0; pass < nodes.size; pass++) {
    let changed = false
    for (const e of edges) {
      if (e.from === e.to) continue
      const next = Math.min(nodes.size - 1, (depth.get(e.from) || 0) + 1)
      if (next > (depth.get(e.to) || 0)) {
        depth.set(e.to, next)
        changed = true
      }
    }
    if (!changed) break
  }
  const cols = new Map()
  for (const node of nodes.values()) {
    const layer = depth.get(node.id) || 0
    if (!cols.has(layer)) cols.set(layer, [])
    cols.get(layer).push(node)
  }
  const layers = [...cols.entries()].sort((a, b) => a[0] - b[0]).map(([, list]) => list)
  if (dir === "RL" || dir === "BT") layers.reverse()

  const boxW = 148, boxH = 40, gapX = horizontal ? 56 : 26, gapY = horizontal ? 24 : 52, pad = 20
  const maxPerLayer = Math.max(...layers.map(l => l.length))
  const width = horizontal
    ? pad * 2 + layers.length * boxW + Math.max(0, layers.length - 1) * gapX
    : pad * 2 + maxPerLayer * boxW + Math.max(0, maxPerLayer - 1) * gapX
  const height = horizontal
    ? pad * 2 + maxPerLayer * boxH + Math.max(0, maxPerLayer - 1) * gapY
    : pad * 2 + layers.length * boxH + Math.max(0, layers.length - 1) * gapY
  const pos = new Map()
  layers.forEach((group, li) => {
    group.forEach((node, ni) => {
      if (horizontal) {
        const totalH = group.length * boxH + (group.length - 1) * gapY
        const startY = (height - totalH) / 2
        pos.set(node.id, { x: pad + li * (boxW + gapX), y: startY + ni * (boxH + gapY), node })
      } else {
        const totalW = group.length * boxW + (group.length - 1) * gapX
        const startX = (width - totalW) / 2
        pos.set(node.id, { x: startX + ni * (boxW + gapX), y: pad + li * (boxH + gapY), node })
      }
    })
  })

  const svgEdges = edges.map(e => {
    const a = pos.get(e.from), b = pos.get(e.to)
    if (!a || !b) return ""
    const x1 = horizontal ? a.x + boxW : a.x + boxW / 2
    const y1 = horizontal ? a.y + boxH / 2 : a.y + boxH
    const x2 = horizontal ? b.x : b.x + boxW / 2
    const y2 = horizontal ? b.y + boxH / 2 : b.y
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2
    const d = horizontal
      ? `M${x1} ${y1} C${mx} ${y1} ${mx} ${y2} ${x2} ${y2}`
      : `M${x1} ${y1} C${x1} ${my} ${x2} ${my} ${x2} ${y2}`
    const dash = e.dashed ? ' stroke-dasharray="4 3"' : ""
    const lbl = e.label
      ? `<text x="${mx}" y="${my - 4}" text-anchor="middle" class="mmdEdgeLabel">${esc(e.label)}</text>`
      : ""
    return `<path class="mmdEdge"${dash} d="${d}" marker-end="url(#mmdArrow)"/>` + lbl
  }).join("")

  const svgNodes = [...pos.values()].map(({ x, y, node }) => {
    const rx = node.shape === "round" ? 18 : node.shape === "diamond" ? 4 : 8
    const short = node.label.length > 20 ? node.label.slice(0, 19) + "…" : node.label
    return `<g class="mmdNode"><rect x="${x}" y="${y}" width="${boxW}" height="${boxH}" rx="${rx}"/>` +
      `<title>${esc(node.label)}</title>` +
      `<text x="${x + boxW / 2}" y="${y + boxH / 2 + 4}" text-anchor="middle">${esc(short)}</text></g>`
  }).join("")

  return `<svg class="mmdSvg" viewBox="0 0 ${width} ${height}" role="img" aria-label="Mermaid flowchart">` +
    `<defs><marker id="mmdArrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">` +
    `<path d="M 0 1 L 10 5 L 0 9 z" class="mmdArrowHead"/></marker></defs>` +
    svgEdges + svgNodes + "</svg>"
}

function renderSequence(lines) {
  const actors = new Map()
  const msgs = []
  const ensure = (id, label = id) => {
    if (!actors.has(id)) actors.set(id, label.slice(0, 30))
  }
  for (const raw of lines.slice(1)) {
    const line = raw.trim()
    if (!line || line.startsWith("%%")) continue
    const part = line.match(/^(?:participant|actor)\s+([A-Za-z0-9_.-]+)(?:\s+as\s+(.+))?$/i)
    if (part) {
      ensure(part[1], (part[2] || part[1]).trim())
      continue
    }
    const msg = line.match(/^([A-Za-z0-9_.-]+)\s*(-->>|->>|-->|->)\s*([A-Za-z0-9_.-]+)\s*:\s*(.*)$/)
    if (msg) {
      ensure(msg[1])
      ensure(msg[3])
      msgs.push({ from: msg[1], to: msg[3], dashed: msg[2].startsWith("--"), text: msg[4].trim().slice(0, 60) })
    }
  }
  if (!actors.size || !msgs.length || actors.size > 12 || msgs.length > 40) return null
  const list = [...actors.entries()]
  const colW = 148, pad = 20, topH = 44, rowH = 38
  const width = pad * 2 + list.length * colW
  const height = topH + msgs.length * rowH + 28
  const xOf = new Map(list.map(([id], i) => [id, pad + i * colW + colW / 2]))
  const headers = list.map(([id, label]) => {
    const x = xOf.get(id)
    return `<line x1="${x}" y1="${topH}" x2="${x}" y2="${height - 12}" class="mmdLifeline"/>` +
      `<g class="mmdNode"><rect x="${x - 58}" y="10" width="116" height="30" rx="7"/>` +
      `<text x="${x}" y="29" text-anchor="middle">${esc(label)}</text></g>`
  }).join("")
  const arrows = msgs.map((m, i) => {
    const y = topH + 24 + i * rowH
    const x1 = xOf.get(m.from), x2 = xOf.get(m.to)
    const dash = m.dashed ? ' stroke-dasharray="4 3"' : ""
    const d = x1 === x2
      ? `M${x1} ${y} C${x1 + 36} ${y} ${x1 + 36} ${y + 18} ${x1} ${y + 18}`
      : `M${x1} ${y} L${x2} ${y}`
    return `<path class="mmdEdge"${dash} d="${d}" marker-end="url(#mmdSeqArrow)"/>` +
      `<text x="${(x1 + x2) / 2}" y="${y - 6}" text-anchor="middle" class="mmdEdgeLabel">${esc(m.text)}</text>`
  }).join("")
  return `<svg class="mmdSvg" viewBox="0 0 ${width} ${height}" role="img" aria-label="Mermaid sequence diagram">` +
    `<defs><marker id="mmdSeqArrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">` +
    `<path d="M 0 1 L 10 5 L 0 9 z" class="mmdArrowHead"/></marker></defs>` +
    headers + arrows + "</svg>"
}

export function renderMermaidBlock(source) {
  const text = String(source || "").trim()
  const lines = text.split(/\r?\n/).filter(l => l.trim())
  if (!lines.length) return null
  const head = lines[0].trim()
  let svg = null
  if (/^(?:flowchart|graph)\b/i.test(head)) svg = renderFlowchart(lines)
  else if (/^sequenceDiagram\b/i.test(head)) svg = renderSequence(lines)
  if (!svg) return null
  return '<div class="richDiagram"><div class="row richHeader"><span>Diagram · Mermaid</span>' +
    ic("copyCode", "stack", "Copy Mermaid source", "end") +
    '</div><div class="diagramCanvas scroll">' + svg + '</div>' +
    '<details class="diagramSource"><summary>Source</summary><pre><code class="lang-mermaid">' +
    esc(text) + "</code></pre></details></div>"
}

export function renderA2uiBlock(source) {
  let spec
  try { spec = JSON.parse(String(source || "")) } catch { return null }
  if (!spec || typeof spec !== "object" || Array.isArray(spec)) return null
  const type = String(spec.type || spec.kind || "").toLowerCase()
  const title = typeof spec.title === "string" ? spec.title.trim().slice(0, 120) : ""
  let body = ""
  if ((type === "bar" || type === "bars") && Array.isArray(spec.items) && spec.items.length) {
    const items = spec.items.slice(0, 24).filter(it => it && typeof it.label === "string" && Number.isFinite(Number(it.value)))
    if (!items.length) return null
    const max = Math.max(...items.map(it => Math.abs(Number(it.value))), 1)
    body = '<div class="a2uiBars">' + items.map(it => {
      const val = Number(it.value)
      const pct = Math.max(2, Math.round((Math.abs(val) / max) * 100))
      const unit = typeof it.unit === "string" ? " " + it.unit.slice(0, 16) : ""
      return '<div class="a2uiBarRow"><span class="clip">' + esc(it.label.slice(0, 60)) + '</span>' +
        '<div class="a2uiTrack"><i style="width:' + pct + '%"></i></div>' +
        '<span class="a2uiVal">' + esc(val.toLocaleString("en-US") + unit) + "</span></div>"
    }).join("") + "</div>"
  } else if ((type === "metrics" || type === "kpi") && Array.isArray(spec.items) && spec.items.length) {
    const items = spec.items.slice(0, 12).filter(it => it && typeof it.label === "string" && it.value != null)
    if (!items.length) return null
    body = '<div class="a2uiMetrics">' + items.map(it => {
      const tone = ["good", "warn", "bad"].includes(it.tone) ? " " + it.tone : ""
      return '<div class="a2uiMetric' + tone + '"><small>' + esc(it.label.slice(0, 48)) + '</small><b>' +
        esc(String(it.value).slice(0, 40)) + '</b>' +
        (it.delta ? '<span>' + esc(String(it.delta).slice(0, 32)) + "</span>" : "") + "</div>"
    }).join("") + "</div>"
  } else if (type === "table" && Array.isArray(spec.columns) && Array.isArray(spec.rows)) {
    const cols = spec.columns.slice(0, 12).map(c => String(c).slice(0, 60))
    const rows = spec.rows.slice(0, 50)
    if (!cols.length || !rows.length) return null
    body = '<div class="table"><table><thead><tr>' + cols.map(c => "<th>" + esc(c) + "</th>").join("") +
      "</tr></thead><tbody>" + rows.map(r => Array.isArray(r)
        ? "<tr>" + cols.map((_, idx) => "<td>" + esc(String(r[idx] ?? "").slice(0, 200)) + "</td>").join("") + "</tr>"
        : "").join("") + "</tbody></table></div>"
  } else {
    return null
  }
  return '<div class="richDiagram a2uiCard"><div class="row richHeader"><span>' +
    esc(title || "Chart") + '</span>' + ic("copyCode", "stack", "Copy JSON", "end") +
    '</div>' + body +
    '<details class="diagramSource"><summary>Data</summary><pre><code class="lang-json">' +
    highlightCode(String(source || "").trim(), "json") + "</code></pre></details></div>"
}
