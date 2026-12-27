const $ = (x) => document.querySelector(x)
const paths = {
  todo: "M3 6l1.7 1.7L8 4.4M3 13l1.7 1.7L8 11.4M4 20h1M11 6h10M11 13h10M11 20h10",
  plus: "M12 5v14M5 12h14",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2",
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 17.5h7M17.5 14v7",
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0ZM16 16l5 5",
  left: "M15 6l-6 6 6 6",
  right: "M9 6l6 6-6 6",
  down: "M6 9l6 6 6-6",
  side: "M3 4h18v16H3zM10 4v16",
  panel: "M3 4h18v16H3zM14 4v16",
  switch: "M4 7h12M19 7h1M4 17h3M10 17h10M16 4v6M8 14v6",
  folder: "M2 18V5a1 1 0 0 1 1-1h6l3 3h9a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2Z",
  branch: "M6 3v12m1-1c7 0 11-2 11-6M9 18a3 3 0 1 1-6 0 3 3 0 1 1 6 0ZM21 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  arrow: "M12 20V4m-7 7 7-7 7 7",
  mic: "M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0zM5 11a7 7 0 0 0 14 0M12 18v4",
  shield: "M12 2l8 3v6c0 5-4 9-8 11-4-2-8-6-8-11V5zM12 7v5m0 3v.2",
  dag: "M9 2h6v6H9zM2 16h6v6H2zM16 16h6v6h-6zM12 8v4m-7 4v-4h14v4",
  agents:
    "M14 8a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM3 20v-1a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v1M17 5q5 3 0 6m1 3q4 1 4 6",
  loop: "M12 12C4 1 0 10 3 15s7 0 9-3c8-11 12-2 9 3s-7 0-9-3Z",
  term: "M2 4h20v16H2zM6 9l3 3-3 3m6 0h5",
  file: "M5 2h9l5 5v15H5zM13 2v6h6",
  review: "M9 2h8l4 4v12H9zM5 6H3v16h13v-1M12 11h6m-3-3v6",
  globe: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM2 12h20M12 2q-8 10 0 20 8-10 0-20Z",
  puzzle: "M3 3h6a3 3 0 1 1 6 0h5v6a3 3 0 1 1 0 6v5h-6a3 3 0 1 0-6 0H3v-6a3 3 0 1 0 0-6Z",
  chat: "M3 4h18v12H9l-6 5zM8 9h8m-8 3h5",
  tick: "M4 12l5 5L20 6",
  done: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM7 12l3 3 7-7",
  x: "M6 6l12 12M6 18 18 6",
  refresh: "M20 9a8 8 0 1 0-1 8M20 4v6h-6",
  usage: "M4 19a10 10 0 1 1 16 0zM12 15l4-6",
  gear: "M10 3h4l1 2 2 1 2-1 2 4-2 2v2l2 2-2 4-2-1-2 1-1 2h-4l-1-2-2-1-2 1-2-4 2-2v-2L3 9l2-4 2 1 2-1zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  spark: "M12 2c1 6 4 9 10 10-6 1-9 4-10 10-1-6-4-9-10-10 6-1 9-4 10-10Z",
  stack: "M12 3l10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  pause: "M8 5v14M16 5v14",
  close: "M6 6h12v12H6z",
  view: "M2 12q10-16 20 0-10 16-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  dots: "M5 12h.3M12 12h.3M19 12h.3",
  box: "M3 6l9-4 9 4v12l-9 4-9-4zM3 6l9 4 9-4M12 10v12",
}
const icon = (n, c = "") =>
  '<svg aria-hidden="true" class="i ' +
  c +
  '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="' +
  (n === "dots" ? 3 : 1.65) +
  '" stroke-linejoin="round" stroke-linecap="round"><path d="' +
  paths[n] +
  '"/></svg>'
const btn = (a, t, c = "", label = "", disabled = false) =>
    '<button type="button" data-action="' +
    a +
    '" class="' +
    c +
    '" ' +
    (disabled ? "disabled " : "") +
    (label ? 'aria-label="' + esc(label) + '" title="' + esc(label) + '"' : "") +
    ">" +
    t +
    "</button>",
  ic = (a, n, label, c = "") => btn(a, icon(n), "icon " + c, label),
  mini = (n = "down") => '<span class="mini">' + icon(n) + "</span>",
  esc = (s) =>
    String(s)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;")
const eyes = (small = false) =>
  '<span class="eyes ' + (small ? "smallEyes" : "") + '" aria-hidden="true"><i></i><i></i></span>'
const wing =
  '<svg viewBox="0 0 58 38" aria-hidden="true"><path fill="currentColor" d="M1 1C13 9 25 7 39 13Q52 18 56 35C44 18 31 19 17 15Q6 12 1 1Zm10 15Q18 18 32 21C43 23 49 29 51 33Q43 27 29 27C23 27 16 24 11 16Zm13 13C33 31 40 28 48 35Q32 39 24 29Z"/></svg>'
function brand() {
  return (
    '<div class="art" aria-hidden="true"><canvas width="1640" height="420"></canvas>' +
    eyes() +
    '</div><div class="logo">' +
    wing +
    "<span>Oh-My-Hermes</span>" +
    wing +
    "</div>"
  )
}
let raf
function aura() {
  cancelAnimationFrame(raf)
  let cv = $(".art canvas")
  if (!cv) return
  let g = cv.getContext("2d"),
    seed = 62
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647
  let pts = Array.from({ length: 1710 }, (_, j) => [
    rnd() * 2 - 1,
    rnd(),
    rnd() * Math.PI * 2,
    rnd(),
    rnd(),
    j % 5,
  ])
  let last = -100,
    reduce = matchMedia("(prefers-reduced-motion:reduce)").matches
  function animate(t) {
    if (!reduce) raf = requestAnimationFrame(animate)
    if (t - last < 48 || document.hidden) return
    last = t
    t /= 1350
    g.setTransform(2, 0, 0, 2, 820, 210)
    g.clearRect(-410, -105, 820, 210)
    let gr = g.createRadialGradient(0, 0, 7, 0, 0, 100)
    gr.addColorStop(0, "#c165ff24")
    gr.addColorStop(1, "#9b38f000")
    g.fillStyle = gr
    g.fillRect(-100, -100, 200, 200)
    for (const [u, v, p, a, b, k] of pts) {
      let x, y, o, size
      if (k < 3) {
        x = u * 394
        let z = Math.abs(u)
        y =
          (Math.sin(z * 8 + t * 0.38 + v * 1.5) * 19 + Math.sin(z * 12 - t * 0.5) * 15 - 9) * (0.35 + z) +
          (a - 0.5) * (18 + z * 64) +
          Math.sin(p + t) * 4
        o = (1 - z * z) * Math.min(1, z * 7) * (0.08 + 0.52 * b) * (0.56 + 0.4 * Math.cos(t * 0.9 + p))
        size = 0.72 + 1.1 * v
      } else if (k === 3) {
        let r = (31 + v * 24 + 8 * Math.cos(3 * p + t)) * (1 + 0.06 * Math.cos(t * 2))
        x = Math.cos(p + 0.09 * t) * r
        y = Math.sin(p + 0.09 * t) * r * 0.95 - 1.3
        o = (0.25 + b * 0.56) * (0.76 + 0.23 * Math.sin(t * 1.8 + p * 7))
        size = 0.8 + 1.25 * a
      } else {
        x = u * 350 + Math.sin(p + t) * 5
        y = (v - 0.5) * 182 + 5 * Math.sin(p + t * 0.6)
        o = (1 - u * u) * Math.sin(Math.PI * v) * (0.1 + 0.65 * a) * (0.62 + 0.33 * Math.sin(p + t))
        size = 0.9 + b * 1.32
      }
      g.globalAlpha = o
      g.fillStyle = b > 0.84 ? "#ffe2f3" : x > 0 ? "#fa86c5" : "#c392ff"
      if (k === 4 && a > 0.73) {
        g.font = "10px monospace"
        g.fillText("·+*:⠄⠂"[Math.floor(6 * b)], x, y)
      } else {
        g.fillRect(x, y, size, size)
      }
    }
    g.globalAlpha = 1
  }
  animate(0)
}
const spin = '<span class="orbit" aria-hidden="true"><i></i><i></i><i></i><i></i></span>'
export { $, icon, btn, ic, mini, esc, eyes, brand, aura, spin }
