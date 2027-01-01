// Observed Pull Request & code-entity extractor + Antigravity-style PR hover card.
// Zero network requests: strictly projects URLs, tool arguments, and recorded outputs
// already present in the current conversation.
import { esc, icon } from "./art.js"

const PR_URL_RE = /https:\/\/github\.com\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/pull\/([1-9]\d{0,7})(?:[/?#][^\s<>"'`)\],;]*)?/gi
const MERGED_RE = /(?:merged pull request|pr\s*#?(\d+)\s*(?:merged|머지)|"state"\s*:\s*"MERGED"|"merged"\s*:\s*true)/i
const CLOSED_RE = /"state"\s*:\s*"CLOSED"/i
const DRAFT_RE = /"isDraft"\s*:\s*true|"draft"\s*:\s*true/i
const OPEN_RE = /"state"\s*:\s*"OPEN"/i

function cleanTitle(raw) {
  return String(raw || "").replace(/\s+/g, " ").trim().slice(0, 140)
}

function cleanSnippet(raw) {
  return String(raw || "")
    .replace(/\r/g, "")
    .replace(/```[\s\S]*?```/g, "")
    .trim()
    .slice(0, 260)
}

function parseJsonObjects(text) {
  const out = []
  if (typeof text !== "string" || !text.includes("{")) return out
  const trimmed = text.trim()
  if (trimmed.startsWith("{")) {
    try {
      const obj = JSON.parse(trimmed)
      if (obj && typeof obj === "object") out.push(obj)
      return out
    } catch { /* scan embedded json */ }
  }
  for (const m of text.matchAll(/\{[^{}]{10,4000}\}/g)) {
    try {
      const obj = JSON.parse(m[0])
      if (obj && typeof obj === "object") out.push(obj)
    } catch { /* ignore non-json braces */ }
  }
  return out
}

function upsert(map, key, patch) {
  const prev = map.get(key) || {
    key,
    owner: patch.owner || "",
    repo: patch.repo || "",
    number: patch.number || 0,
    url: patch.url || "",
    title: "",
    state: "unknown",
    headBranch: "",
    baseBranch: "",
    author: "",
    summary: "",
  }
  const rank = { unknown: 0, open: 1, draft: 2, closed: 3, merged: 4 }
  const nextState = patch.state && (rank[patch.state] ?? 0) >= (rank[prev.state] ?? 0) ? patch.state : prev.state
  const merged = {
    ...prev,
    owner: patch.owner || prev.owner,
    repo: patch.repo || prev.repo,
    number: patch.number || prev.number,
    url: patch.url || prev.url,
    title: patch.title || prev.title,
    state: nextState,
    headBranch: patch.headBranch || prev.headBranch,
    baseBranch: patch.baseBranch || prev.baseBranch,
    author: patch.author || prev.author,
    summary: patch.summary || prev.summary,
  }
  map.set(key, merged)
}

function stateFromObject(obj) {
  if (obj.merged === true || String(obj.state || "").toUpperCase() === "MERGED") return "merged"
  if (obj.isDraft === true || obj.draft === true) return "draft"
  const st = String(obj.state || "").toUpperCase()
  if (st === "CLOSED") return "closed"
  if (st === "OPEN") return "open"
  return ""
}

function ingestJson(map, obj, fallbackRepo = "") {
  if (!obj || typeof obj !== "object") return
  const urlStr = typeof obj.url === "string" ? obj.url : typeof obj.html_url === "string" ? obj.html_url : ""
  const urlMatch = urlStr && /^https:\/\/github\.com\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/pull\/([1-9]\d{0,7})/.exec(urlStr)
  let owner = urlMatch?.[1] || ""
  let repo = urlMatch?.[2] || ""
  let number = urlMatch ? Number(urlMatch[3]) : Number(obj.number || obj.pull_number || 0)
  if ((!owner || !repo) && fallbackRepo.includes("/")) {
    const [fo, fr] = fallbackRepo.split("/")
    owner = owner || fo
    repo = repo || fr
  }
  if (!number || !owner || !repo) return
  const key = `${owner}/${repo}#${number}`
  const author = typeof obj.author === "string"
    ? obj.author
    : obj.author?.login || obj.user?.login || ""
  upsert(map, key, {
    owner,
    repo,
    number,
    url: `https://github.com/${owner}/${repo}/pull/${number}`,
    title: cleanTitle(obj.title),
    state: stateFromObject(obj),
    headBranch: String(obj.headRefName || obj.head?.ref || "").slice(0, 100),
    baseBranch: String(obj.baseRefName || obj.base?.ref || "").slice(0, 100),
    author: author ? (author.startsWith("@") ? author : "@" + author) : "",
    summary: cleanSnippet(obj.body || obj.summary || ""),
  })
}

export function collectPullRequests(c) {
  if (!c?.messages?.length) return []
  const map = new Map()
  let lastRepo = ""

  const scanText = (text, isToolOutput = false) => {
    if (typeof text !== "string" || !text) return

    // 1. Parse gh CLI merge output: "Merged pull request owner/repo#4443 (title)"
    for (const m of text.matchAll(/Merged pull request ([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)#([1-9]\d{0,7})(?:\s*\(([^)\n]{1,140})\))?/gi)) {
      const [, owner, repo, num, title] = m
      lastRepo = `${owner}/${repo}`
      upsert(map, `${owner}/${repo}#${num}`, {
        owner,
        repo,
        number: Number(num),
        url: `https://github.com/${owner}/${repo}/pull/${num}`,
        title: cleanTitle(title),
        state: "merged",
      })
    }

    // 2. Parse merge commit lines: "Merge pull request #4443 from owner/branch"
    for (const m of text.matchAll(/Merge pull request #([1-9]\d{0,7}) from ([A-Za-z0-9_.-]+)\/([^\s)\n]+)/gi)) {
      const num = Number(m[1])
      const branch = m[3]
      for (const existing of [...map.values()]) {
        if (existing.number === num) {
          upsert(map, existing.key, { state: "merged", headBranch: branch, baseBranch: existing.baseBranch || "main" })
        }
      }
    }

    // 3. Parse explicit GitHub PR URLs and nearby observed state context around each match
    let prevMatchEnd = 0
    for (const m of text.matchAll(PR_URL_RE)) {
      const [full, owner, repo, numStr] = m
      const number = Number(numStr)
      lastRepo = `${owner}/${repo}`
      const key = `${owner}/${repo}#${number}`
      const lineStart = Math.max(0, text.lastIndexOf("\n", m.index))
      const lineEnd = text.indexOf("\n", m.index + full.length)
      const absEnd = lineEnd < 0 ? text.length : lineEnd
      const nearStart = Math.max(lineStart, prevMatchEnd, m.index - 40)
      const nearEnd = Math.min(absEnd, m.index + full.length + 28)
      const near = text.slice(nearStart, nearEnd)
      prevMatchEnd = m.index + full.length
      let state = ""
      if (/(?:\bmerged\b|머지\s*(?:완료|되었|됨|했)|✓\s*Merged)/i.test(near)) state = "merged"
      else if (/\bdraft\b/i.test(near)) state = "draft"
      else if (/\bclosed\b/i.test(near)) state = "closed"
      else if (/(?:\bopen(?:ed)?\b|생성)/i.test(near)) state = "open"
      const line = text.slice(lineStart, absEnd)
      const titleMatch = new RegExp(`#${number}\\)?\\s*[:—–-]\\s*([^|\\n]{4,120})`).exec(line)
      upsert(map, key, {
        owner,
        repo,
        number,
        url: `https://github.com/${owner}/${repo}/pull/${number}`,
        title: titleMatch ? cleanTitle(titleMatch[1]) : "",
        state,
      })
    }

    // 4. Parse structured JSON from gh pr view / GitHub MCP responses
    if (isToolOutput) {
      for (const obj of parseJsonObjects(text)) {
        ingestJson(map, obj, lastRepo)
      }
    }
  }

  for (const row of c.messages) {
    if (row.role === "user" || row.role === "assistant") {
      scanText(row.text, false)
    } else if (row.role === "tool") {
      const argsText = typeof row.args === "string" ? row.args : JSON.stringify(row.args || "")
      const outText = typeof row.result === "string"
        ? row.result
        : [row.result?.stdout, row.result?.output, row.result?.text, row.text].filter(Boolean).join("\n")

      // Capture branch & title from gh pr create arguments
      const createBranch = /--head\s+["']?([^\s"']+)["']?/.exec(argsText)?.[1] || ""
      const createBase = /--base\s+["']?([^\s"']+)["']?/.exec(argsText)?.[1] || ""
      const createTitle = /--title\s+"([^"\n]{2,140})"|--title\s+'([^'\n]{2,140})'/.exec(argsText)
      const parsedTitle = createTitle ? (createTitle[1] || createTitle[2] || "") : ""
      scanText(argsText, false)
      scanText(outText, true)

      if (createBranch || parsedTitle) {
        const createdUrl = PR_URL_RE.exec(outText)
        PR_URL_RE.lastIndex = 0
        if (createdUrl) {
          const [, owner, repo, numStr] = createdUrl
          upsert(map, `${owner}/${repo}#${numStr}`, {
            owner,
            repo,
            number: Number(numStr),
            url: `https://github.com/${owner}/${repo}/pull/${numStr}`,
            title: cleanTitle(parsedTitle),
            headBranch: createBranch,
            baseBranch: createBase || "main",
            state: "open",
          })
        }
      }

      // If `gh pr merge <N>` succeeded cleanly, mark that PR merged
      const mergeCmd = /\bgh\s+pr\s+merge\s+([1-9]\d{0,7})\b/.exec(argsText)
      if (mergeCmd && row.finished && row.status !== "failed" && row.status !== "error" && !/error|failed/i.test(outText.slice(0, 120))) {
        const num = Number(mergeCmd[1])
        for (const existing of [...map.values()]) {
          if (existing.number === num) upsert(map, existing.key, { state: "merged" })
        }
      }

      // Check generic state keywords paired with single known PR in tool output
      if (outText && MERGED_RE.test(outText)) {
        const mNum = /\bgh\s+pr\s+(?:view|merge)\s+([1-9]\d{0,7})\b/.exec(argsText)
        if (mNum) {
          const num = Number(mNum[1])
          for (const existing of [...map.values()]) {
            if (existing.number === num) upsert(map, existing.key, { state: "merged" })
          }
        }
      } else if (outText && (CLOSED_RE.test(outText) || DRAFT_RE.test(outText) || OPEN_RE.test(outText))) {
        const mNum = /\bgh\s+pr\s+view\s+([1-9]\d{0,7})\b/.exec(argsText)
        if (mNum) {
          const num = Number(mNum[1])
          const st = CLOSED_RE.test(outText) ? "closed" : DRAFT_RE.test(outText) ? "draft" : "open"
          for (const existing of [...map.values()]) {
            if (existing.number === num) upsert(map, existing.key, { state: st })
          }
        }
      }
    }
  }

  return [...map.values()].reverse().slice(0, 40)
}

export function prIconName(state) {
  if (state === "merged") return "prMerged"
  if (state === "closed") return "prClosed"
  if (state === "draft") return "prDraft"
  return "prOpen"
}

export function prStateLabel(state) {
  if (state === "merged") return "Merged"
  if (state === "open") return "Open"
  if (state === "closed") return "Closed"
  if (state === "draft") return "Draft"
  return "PR"
}

// Classify rich GitHub/GitLab/Linear/Jira URLs for semantic inline badges & icons.
export function parseRichEntity(url, prsByKey = null) {
  if (!url || url.protocol !== "https:" || url.port) return null
  const host = url.hostname.toLowerCase()
  const p = url.pathname
  if (host === "github.com" || host === "www.github.com") {
    let m = /^\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/pull\/([1-9]\d{0,7})(?:\/|$)/.exec(p)
    if (m) {
      const key = `${m[1]}/${m[2]}#${m[3]}`
      const pr = prsByKey?.get(key) || null
      const state = pr?.state || "unknown"
      return {
        kind: "pr",
        prKey: key,
        state,
        glyph: prIconName(state),
        shortLabel: `#${m[3]}`,
        title: pr?.title || `${key}`,
      }
    }
    m = /^\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/issues\/([1-9]\d{0,7})(?:\/|$)/.exec(p)
    if (m) {
      return { kind: "issue", glyph: "issueOpen", shortLabel: `#${m[3]}`, title: `${m[1]}/${m[2]}#${m[3]}` }
    }
    m = /^\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/commit\/([0-9a-f]{7,40})(?:\/|$)/i.exec(p)
    if (m) {
      return { kind: "commit", glyph: "gitCommit", shortLabel: m[3].slice(0, 7), title: `${m[1]}/${m[2]}@${m[3].slice(0, 7)}` }
    }
    m = /^\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/actions\/runs\/(\d{4,20})(?:\/|$)/.exec(p)
    if (m) {
      return { kind: "run", glyph: "terminal", shortLabel: `Run ${m[3].slice(-6)}`, title: `CI Run ${m[3]}` }
    }
    m = /^\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/releases\/tag\/([^/?#]+)/.exec(p)
    if (m) {
      const tag = decodeURIComponent(m[3]).slice(0, 40)
      return { kind: "release", glyph: "tag", shortLabel: tag, title: `Release ${tag}` }
    }
  }
  if (host === "gitlab.com" || host === "www.gitlab.com") {
    const m = /^\/(.+?)\/-\/merge_requests\/([1-9]\d{0,7})(?:\/|$)/.exec(p)
    if (m) {
      return { kind: "mr", glyph: "prOpen", shortLabel: `!${m[2]}`, title: `${m[1]}!${m[2]}` }
    }
  }
  if (host === "linear.app") {
    const m = /^\/[^/]+\/issue\/([A-Z]{2,10}-[1-9]\d{0,6})(?:\/|$)/.exec(p)
    if (m) {
      return { kind: "linear", glyph: "linear", shortLabel: m[1], title: `Linear ${m[1]}` }
    }
  }
  if (/^[a-z0-9-]+\.atlassian\.net$/.test(host)) {
    const m = /^\/browse\/([A-Z]{2,10}-[1-9]\d{0,6})(?:\/|$)/.exec(p)
    if (m) {
      return { kind: "jira", glyph: "jira", shortLabel: m[1], title: `Jira ${m[1]}` }
    }
  }
  return null
}

export function renderPrCard(pr) {
  if (!pr) return ""
  const st = pr.state || "unknown"
  const badge = prStateLabel(st)
  const branch = pr.headBranch
    ? pr.headBranch + (pr.baseBranch ? " → " + pr.baseBranch : "")
    : ""
  return '<div class="prCardHead row">' +
    icon("github") +
    '<span class="prCardRepo clip space">' + esc(pr.key) + "</span>" +
    '<span class="prStatePill ' + esc(st) + '">' + esc(badge) + "</span>" +
    "</div>" +
    (pr.title ? '<div class="prCardTitle">' + esc(pr.title) + "</div>" : "") +
    (branch || pr.author
      ? '<div class="prCardMeta">' +
        (branch ? '<div class="row"><span>Branch</span><code class="clip">' + esc(branch) + "</code></div>" : "") +
        (pr.author ? '<div class="row"><span>Author</span><span>' + esc(pr.author) + "</span></div>" : "") +
        "</div>"
      : "") +
    (pr.summary ? '<div class="prCardSummary">' + esc(pr.summary) + "</div>" : "")
}
