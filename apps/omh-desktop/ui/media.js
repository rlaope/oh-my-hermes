import { btn, esc, ic, icon } from "./art.js"
import { imagePath, videoPath } from "./uploads.js"

export const fileName = path => String(path).split(/[\\/]/).pop() || "Image"

// References are inert. Only the native selection controls may request a
// selected file. Chat content always goes through the session media reader.
export function imageList(images) {
  return Array.isArray(images) ? images.filter(image => typeof image?.ref === "string" &&
    image.ref.length > 0 && image.ref.length <= 4096 &&
    !/^(?:https?|data|file|blob|javascript):|^[/\\]{2}|[\0-\x1f]/i.test(image.ref))
    .map(({ ref, name }) => ({ ref, name: typeof name === "string" && name.trim() ? name : fileName(ref) })) : []
}

export function videoList(videos) {
  return Array.isArray(videos) ? videos.filter(video => typeof video?.ref === "string" &&
    video.ref.length > 0 && video.ref.length <= 4096 &&
    !/^(?:https?|data|file|blob|javascript):|^[/\\]{2}|[\0-\x1f]/i.test(video.ref))
    .map(({ ref, name }) => ({ ref, name: typeof name === "string" && name.trim() ? name : fileName(ref) })) : []
}

function videoCard({ ref, name }, index) {
  return '<div class="videoCard" data-video="' + esc(ref) + '" data-name="' + esc(name) +
    '" data-index="' + index + '">' +
    '<div class="videoStage">' +
    '<video class="chatVideo" controls playsinline preload="metadata" hidden></video>' +
    '<div class="videoWait">' + icon("video") +
    '<span class="videoStatus clip">Loading ' + esc(name) + '…</span>' +
    btn("videoRetry", "Retry", "soft videoRetry", "Retry loading " + name) +
    '</div></div>' +
    '<div class="videoBar row">' + icon("video") +
    '<span class="videoName clip space" title="' + esc(name) + '">' + esc(name) + '</span>' +
    '<span class="videoSize"></span>' +
    ic("videoExpand", "expand", "Open video viewer") +
    '</div></div>'
}

export function videoGallery(videos, key) {
  const items = videoList(videos)
  if (!items.length) return ""
  return '<section class="videoGroup" data-video-gallery="' + esc(key) + '" aria-label="Videos">' +
    items.map((item, i) => videoCard(item, i)).join("") + '</section>'
}

function tile({ ref, name }, index, selected = false) {
  return '<button type="button" class="photoTile" data-action="photo" data-photo="' + esc(ref) +
    '" data-name="' + esc(name) + '" data-index="' + index + '"' + (selected ? ' data-selection="true"' : "") +
    ' aria-label="Preview ' + esc(name) + '" title="' + esc(name) + '">' +
    '<img alt="" decoding="async" draggable="false" hidden><span class="photoWait">' + icon("photo") +
    '<span class="clip" hidden>' + esc(name) + '</span></span></button>'
}

export function gallery(images, key, label = "", detailsHtml = "") {
  const items = imageList(images)
  if (!items.length) return detailsHtml
  const group = label ? "details" : "section"
  const caption = label ? '<summary>' + icon("photo") + esc(label) + icon("right", "disclose") + '</summary>' : ""
  const controls = items.length < 2 ? "" :
    ic("photosBack", "left", "Previous images", "railBack") + ic("photosNext", "right", "More images", "railNext")
  return '<' + group + ' class="photoGroup' + (items.length === 1 ? " single" : "") +
    '" data-gallery="' + esc(key) + '"' + (label ? ' open data-row="photos-' + esc(key) + '"' : "") + '>' +
    caption + '<div class="photoFrame"><div class="photoRail">' +
    items.map((item, i) => tile(item, i)).join("") + '</div>' + controls + '</div>' + detailsHtml + '</' + group + '>'
}

export function draftFiles(c) {
  if (!c.files.length) return ""
  let imageIndex = 0
  return '<div class="attachments" data-gallery="draft" aria-label="Attachments">' +
    c.files.map((file, index) => {
      const name = fileName(file)
      const remove = btn("remove:" + index, icon("x"), "removeFile", "Remove " + name, c.pending)
      return imagePath(file)
        ? '<span class="draftPhoto">' + tile({ ref: file, name }, imageIndex++, true) + remove + '</span>'
        : '<span class="draftFile" title="' + esc(name) + '">' + icon("file") +
          '<span class="clip">' + esc(name) + '</span>' + remove + '</span>'
    }).join("") + '</div>'
}

export function sentFiles(row, index) {
  const photos = gallery(row.images, "sent-" + index)
  const files = (row.documents || []).map(name =>
    '<span class="draftFile" title="' + esc(name) + '">' + icon("file") +
    '<span class="clip">' + esc(name) + '</span></span>').join("")
  return photos || files ? '<div class="sentFiles">' + photos + files + '</div>' : ""
}

export function videoMarkdown(block) {
  const videos = []
  const seen = new Set()
  const text = block.replace(/`[^`\n]*`|!\[([^\]\n]*)\]\((<[^>\n]+>|(?:[^()\n]|\([^()\n]*\))*)\)/g, (token, alt, raw) => {
    if (!raw) return token
    let ref = raw.trim().replace(/^<(.+)>$/, "$1")
    if (/^https?:\/\//i.test(ref)) return "[" + (alt || "Open video") + "](" + ref + ")"
    if (/^data:/i.test(ref)) return token
    try { ref = decodeURIComponent(ref) } catch { return token }
    if (!videoPath(ref) || !videoList([{ ref }]).length) return token
    if (!seen.has(ref)) videos.push({ ref, name: alt.trim() || fileName(ref) })
    seen.add(ref)
    return ""
  })
  return { text, videos }
}

// Consume only real Markdown image tokens outside code. Do not turn random
// filenames in prose into reads. Remote URLs use the usual link confirmation.
export function imageMarkdown(block) {
  const images = []
  const seen = new Set()
  const text = block.replace(/`[^`\n]*`|!\[([^\]\n]*)\]\((<[^>\n]+>|(?:[^()\n]|\([^()\n]*\))*)\)/g, (token, alt, raw) => {
    if (!raw) return token
    let ref = raw.trim().replace(/^<(.+)>$/, "$1")
    if (/^https?:\/\//i.test(ref)) return "[" + (alt || "Open image") + "](" + ref + ")"
    if (/^data:/i.test(ref)) return "[Embedded image unavailable]"
    try { ref = decodeURIComponent(ref) } catch { return token }
    if (!imagePath(ref) || !imageList([{ ref }]).length) return token
    if (!seen.has(ref)) images.push({ ref, name: alt.trim() || fileName(ref) })
    seen.add(ref)
    return ""
  })
  return { text, images }
}
