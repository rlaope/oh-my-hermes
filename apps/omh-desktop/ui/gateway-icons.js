import { icon } from "./art.js"

export function platformIcon(name) {
  let body
  switch (name) {
    case "slack":
      body = ["#36c5f0", "#2eb67d", "#ecb22e", "#e01e5a"].map((color, i) =>
        '<g transform="rotate(' + (90 * i) + ' 12 12)" fill="' + color + '">' +
        '<rect x="1" y="7" width="10" height="4.5" rx="2.25"/><path d="M11 5.8H8.75A2.25 2.25 0 1 1 11 3.55Z"/></g>').join("")
      break
    case "discord":
      body = '<path fill="#8996ff" d="M5 4q2-1 4-1.3l.7 1.5q2.3-.4 4.6 0l.7-1.5q2 .3 4 1.3c2.8 4 4 8.8 3.6 13.5q-2.2 1.9-5.5 2.8l-1.3-2.1 2.5-1.2-.7-.5q-5.6 2.3-11.2 0l-.7.5 2.5 1.2-1.3 2.1q-3.3-.9-5.5-2.8C1 12.8 2.2 8 5 4Z"/>' +
        '<g fill="#131418"><ellipse cx="8.3" cy="12" rx="1.9" ry="2.3"/><ellipse cx="15.7" cy="12" rx="1.9" ry="2.3"/></g>'
      break
    case "telegram":
      body = '<circle cx="12" cy="12" r="11" fill="#299bd7"/><path fill="white" d="M5 11.5 18 6.3q1-.3.8.8L16.6 18q-.2.9-1.1.4l-5.2-3.8 5.2-5q.3-.6-.4-.2l-6.4 4.1-3.6-1.1q-.9-.4-.1-.9Z"/>'
      break
    default: return icon("chat")
  }
  return '<svg class="gw-logo" viewBox="0 0 24 24" aria-hidden="true">' + body + '</svg>'
}
