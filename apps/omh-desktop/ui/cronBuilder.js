// Zero-dependency visual cron presets and upcoming-run preview for Automations.
import { btn, esc } from "./art.js"

export const CRON_PRESETS = [
  { label: "Every 15m", expr: "*/15 * * * *" },
  { label: "Hourly", expr: "0 * * * *" },
  { label: "Daily 09:00", expr: "0 9 * * *" },
  { label: "Weekdays 09:00", expr: "0 9 * * 1-5" },
  { label: "Weekly Mon", expr: "0 9 * * 1" },
]

const MACROS = {
  "@hourly": "0 * * * *",
  "@daily": "0 0 * * *",
  "@midnight": "0 0 * * *",
  "@weekly": "0 0 * * 0",
  "@monthly": "0 0 1 * *",
}

function parseField(part, min, max) {
  const allowed = new Set()
  for (const piece of part.split(",")) {
    const trimmed = piece.trim()
    if (!trimmed) return null
    const [rangePart, stepPart] = trimmed.split("/")
    const step = stepPart === undefined ? 1 : Number(stepPart)
    if (!Number.isInteger(step) || step < 1) return null
    let start = min, end = max
    if (rangePart !== "*") {
      if (rangePart.includes("-")) {
        const [a, b] = rangePart.split("-").map(Number)
        if (!Number.isInteger(a) || !Number.isInteger(b) || a < min || b > max || a > b) return null
        start = a
        end = b
      } else {
        const val = Number(rangePart)
        if (!Number.isInteger(val) || val < min || val > max) return null
        start = val
        end = stepPart === undefined ? val : max
      }
    }
    for (let v = start; v <= end; v += step) allowed.add(v)
  }
  return allowed.size ? allowed : null
}

export function nextCronRuns(expression, count = 5, from = new Date()) {
  const raw = String(expression || "").trim().toLowerCase()
  if (!raw) return { valid: false, runs: [], hint: "Choose a preset or enter a 5-field cron expression." }
  const normalized = MACROS[raw] || raw
  const parts = normalized.split(/\s+/)
  if (parts.length !== 5) return { valid: false, runs: [], hint: "Use 5 cron fields: minute hour day month weekday." }
  const minutes = parseField(parts[0], 0, 59)
  const hours = parseField(parts[1], 0, 23)
  const days = parseField(parts[2], 1, 31)
  const months = parseField(parts[3], 1, 12)
  const rawDow = parseField(parts[4], 0, 7)
  if (!minutes || !hours || !days || !months || !rawDow)
    return { valid: false, runs: [], hint: "Check field ranges (min 0-59, hr 0-23, day 1-31, mon 1-12, dow 0-7)." }
  const dows = new Set([...rawDow].map(v => v % 7))
  const domAny = parts[2] === "*"
  const dowAny = parts[4] === "*"

  const runs = []
  const cursor = new Date(from.getTime())
  cursor.setSeconds(0, 0)
  cursor.setMinutes(cursor.getMinutes() + 1)
  const limit = new Date(cursor.getTime() + 366 * 24 * 60 * 60 * 1000)

  while (runs.length < count && cursor <= limit) {
    if (!months.has(cursor.getMonth() + 1)) {
      cursor.setMonth(cursor.getMonth() + 1, 1)
      cursor.setHours(0, 0, 0, 0)
      continue
    }
    const domMatch = days.has(cursor.getDate())
    const dowMatch = dows.has(cursor.getDay())
    const dayOk = (domAny && dowAny) ? true : domAny ? dowMatch : dowAny ? domMatch : (domMatch || dowMatch)
    if (!dayOk) {
      cursor.setDate(cursor.getDate() + 1)
      cursor.setHours(0, 0, 0, 0)
      continue
    }
    if (!hours.has(cursor.getHours())) {
      cursor.setHours(cursor.getHours() + 1, 0, 0, 0)
      continue
    }
    if (minutes.has(cursor.getMinutes())) {
      runs.push(new Date(cursor.getTime()))
    }
    cursor.setMinutes(cursor.getMinutes() + 1)
  }
  return { valid: runs.length > 0, runs, hint: runs.length ? "" : "No matching run within the next year." }
}

function formatRun(date) {
  const pad = n => String(n).padStart(2, "0")
  const days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
  return days[date.getDay()] + " " + date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate()) +
    " " + pad(date.getHours()) + ":" + pad(date.getMinutes())
}

export function cronPreviewHtml(expr, now = new Date()) {
  const result = nextCronRuns(expr, 5, now)
  if (!result.valid) return '<div class="cronPreview dim">' + esc(result.hint) + "</div>"
  return '<div class="cronPreview"><small class="dim">Next 5 runs (local time)</small><ul>' +
    result.runs.map(d => "<li>" + esc(formatRun(d)) + "</li>").join("") + "</ul></div>"
}

export function automationFormHtml(initialSchedule = "0 9 * * 1-5") {
  const presets = '<div class="cronPresets row">' +
    CRON_PRESETS.map((p, i) => btn("cronPreset:" + i, esc(p.label), "soft cronPreset")).join("") + "</div>"
  return '<label>Name<input id="jobName" type="text" maxlength="120" placeholder="Daily triage"></label>' +
    '<label>Schedule<input id="schedule" type="text" placeholder="0 9 * * 1-5" maxlength="200" value="' + esc(initialSchedule) + '"></label>' +
    presets +
    '<div id="cronPreview">' + cronPreviewHtml(initialSchedule) + "</div>" +
    '<label>Prompt<textarea id="jobPrompt" maxlength="8000" placeholder="What should Hermes run on this schedule?"></textarea></label>' +
    btn("createJob", "Review automation", "primary")
}
