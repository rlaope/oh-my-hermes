import { $ } from "./art.js"

// The waveform under the draft while the microphone is open. The newest sound enters
// at the right and moves left. dictation.m measures this many bars a second.
const RATE = 20
const PITCH = 4
const WIDTH = 2
const LOW = 3
// Sound arrives in bursts of about a tenth of a second. Stay this many bars behind it.
const LAG = 3
const KEEP = 1200

let bars = []
let heard = 0
let head = 0
let started = 0
let stopped = 0
let frame = null
let last = 0

export function waveTime(now = performance.now()) {
  const seconds = started ? Math.floor(((stopped || now) - started) / 1000) : 0
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0")
}

// Moves at an even pace and leans gently toward the newest bar, so a late or an
// early burst never shows as a jump.
export function advance(at, newest, elapsed) {
  const behind = newest - LAG - at
  if (behind > RATE || behind < -RATE) return newest - LAG
  return at + elapsed * RATE * (1 + Math.max(-0.5, Math.min(0.5, behind * 0.12)))
}

function draw(now) {
  frame = requestAnimationFrame(draw)
  const canvas = $(".micWave")
  const width = canvas?.clientWidth
  const height = canvas?.clientHeight
  if (!width || !height) return
  const time = $(".micTime")
  const shown = waveTime(now)
  if (time && time.textContent !== shown) time.textContent = shown

  const scale = Math.min(3, window.devicePixelRatio || 1)
  const pixels = [Math.round(width * scale), Math.round(height * scale)]
  if (canvas.width !== pixels[0] || canvas.height !== pixels[1]) [canvas.width, canvas.height] = pixels
  const elapsed = Math.min(0.1, (now - last) / 1000)
  last = now
  if (started && !stopped) head = advance(head, heard, elapsed)

  const ctx = canvas.getContext("2d")
  ctx.setTransform(scale, 0, 0, scale, 0, 0)
  ctx.clearRect(0, 0, width, height)
  ctx.strokeStyle = getComputedStyle(canvas).color
  ctx.lineWidth = WIDTH
  ctx.lineCap = "round"
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches
  const first = Math.floor(head)
  const shift = still ? 0 : (head - first) * PITCH
  ctx.beginPath()
  for (let i = 0; i * PITCH < width + PITCH; i++) {
    // With reduced motion the bars keep their place and only follow the loudness.
    const level = still ? (bars.at(-1) || 0) * (0.55 + 0.45 * Math.sin(i * 1.7)) : bars[first - i - heard + bars.length] || 0
    // The curve keeps ordinary speech from filling the whole height.
    const reach = (LOW + level ** 1.6 * (height - LOW) - WIDTH) / 2
    const x = width - WIDTH / 2 - i * PITCH - shift
    ctx.moveTo(x, height / 2 - reach)
    ctx.lineTo(x, height / 2 + reach)
  }
  ctx.stroke()
}

export function attachWave() {
  if (frame !== null) return
  last = performance.now()
  frame = requestAnimationFrame(draw)
}

export function startWave() {
  started = performance.now()
  attachWave()
}

// The microphone is closed, and only the last words are missing.
export function haltWave() {
  if (started && !stopped) stopped = performance.now()
}

export function hearWave(levels) {
  bars.push(...levels)
  heard += levels.length
  if (bars.length > KEEP) bars = bars.slice(-KEEP / 2)
}

export function stopWave() {
  if (frame !== null) cancelAnimationFrame(frame)
  frame = null
  bars = []
  heard = head = started = stopped = 0
}
