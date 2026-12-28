const $ = (x) => document.querySelector(x)
const paths = {
  pencil: "M4 15 16 3a2 2 0 0 1 3 0l2 2a2 2 0 0 1 0 3L9 20l-6 1zM14 5l5 5M4 15l5 5",
  bolt: "M14 2 4 14h7l-1 8 10-12h-7z",
  verified: "M12 2 3 6v5c0 5 4 9 9 11 5-2 9-6 9-11V6zM8 12l3 3 5-6",
  gateway: "M9 6a3 3 0 1 1 6 0 3 3 0 1 1-6 0ZM2 18a3 3 0 1 1 6 0 3 3 0 1 1-6 0Zm14 0a3 3 0 1 1 6 0 3 3 0 1 1-6 0ZM10.5 9l-4 6m7-6 4 6M8 18h8",
  inbox: "M3 13l3-9h12l3 9v7H3zM3 13h5l2 3h4l2-3h5",
  keyboard: "M3 5h18v14H3zM6 9h.5M10 9h.5M14 9h.5M18 9h.5M6 12h.5M10 12h.5M14 12h.5M18 12h.5M9 15h6",
  todo: "M3 6l1.7 1.7L8 4.4M3 13l1.7 1.7L8 11.4M4 20h1M11 6h10M11 13h10M11 20h10",
  plus: "M12 5v14M5 12h14",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2",
  palette: "M12 2a10 10 0 1 0 0 20c2.7 0 3.2-2.3 2-4-1.3-1.9.3-4 2.5-4H19c2 0 3-1 3-3 0-4.8-4.5-9-10-9ZM7 10h.2m2.8-4h.2m5 0h.2m2.7 4h.2",
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 17.5h7M17.5 14v7",
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0ZM16 16l5 5",
  left: "M15 6l-6 6 6 6",
  right: "M9 6l6 6-6 6",
  down: "M6 9l6 6 6-6",
  side: "M3 4h18v16H3zM10 4v16",
  panel: "M3 4h18v16H3zM14 4v16",
  switch: "M4 7h12M19 7h1M4 17h3M10 17h10M16 4v6M8 14v6",
  folder: "M2 18V5a1 1 0 0 1 1-1h6l3 3h9a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2Z",
  // GitHub mark from omher/src/ui/brandIcons.tsx (Simple Icons, CC0-1.0).
  github: "M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12",
  git: "M10.8 1.2q1.2-1.2 2.4 0l9.6 9.6q1.2 1.2 0 2.4l-9.6 9.6q-1.2 1.2-2.4 0l-9.6-9.6q-1.2-1.2 0-2.4l6-6 2.9 2.9a2 2 0 0 0 1 2.1v5.5a2 2 0 1 0 1.8 0v-5.1l2 2a2 2 0 1 0 1.3-1.3l-2.3-2.3a2 2 0 0 0-2.5-2.2L8.5 3.5z",
  branch: "M6 3v12m1-1c7 0 11-2 11-6M9 18a3 3 0 1 1-6 0 3 3 0 1 1 6 0ZM21 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  arrow: "M12 20V4m-7 7 7-7 7 7",
  paperclip: "M20 11 11 20a6 6 0 0 1-8.5-8.5l9-9a4 4 0 0 1 5.7 5.7l-8.8 8.7a2 2 0 0 1-2.8-2.8L14 5.7",
  photo: "M3 4h18v16H3zM3 17l6-6 5 5 3-3 4 4M16 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0",
  mic: "M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0zM5 11a7 7 0 0 0 14 0M12 18v4",
  shield: "M12 2l8 3v6c0 5-4 9-8 11-4-2-8-6-8-11V5zM12 7v5m0 3v.2",
  expand: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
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
  route: "M3 5h4a5 5 0 0 1 5 5v4a5 5 0 0 0 5 5h4m-3-3 3 3-3 3M3 19h4a5 5 0 0 0 5-5v-4a5 5 0 0 1 5-5h4m-3-3 3 3-3 3",
  memory: "M4 3h16v18H4zM8 3v18M12 8h5M12 12h3",
  gear: "M10 3h4l1 2 2 1 2-1 2 4-2 2v2l2 2-2 4-2-1-2 1-1 2h-4l-1-2-2-1-2 1-2-4 2-2v-2L3 9l2-4 2 1 2-1zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  spark: "M12 2c1 6 4 9 10 10-6 1-9 4-10 10-1-6-4-9-10-10 6-1 9-4 10-10Z",
  stack: "M12 3l10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  pause: "M8 5v14M16 5v14",
  close: "M6 6h12v12H6z",
  view: "M2 12q10-16 20 0-10 16-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  dots: "M5 12h.3M12 12h.3M19 12h.3",
  box: "M3 6l9-4 9 4v12l-9 4-9-4zM3 6l9 4 9-4M12 10v12",
}
const icon = (n, c = "") => {
  const paint = n === "github" || n === "git"
    ? 'fill="currentColor" stroke="none"'
    : 'fill="none" stroke="currentColor" stroke-width="' + (n === "dots" ? 3 : 1.65) +
      '" stroke-linejoin="round" stroke-linecap="round"'
  return '<svg aria-hidden="true" class="i ' + c + '" viewBox="0 0 24 24" ' + paint +
    '><path d="' + paths[n] + '"/></svg>'
}
const btn = (a, t, c = "", label = "", disabled = false, pressed = null) =>
    '<button type="button" data-action="' +
    a +
    '" class="' +
    c +
    '" ' +
    (disabled ? "disabled " : "") +
    (pressed == null ? "" : 'aria-pressed="' + !!pressed + '" ') +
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
const spin = '<span class="orbit" aria-hidden="true"><i></i><i></i><i></i><i></i></span>'
export { $, icon, btn, ic, mini, esc, eyes, wing, brand, spin }
