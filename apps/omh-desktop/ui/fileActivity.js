// Match only known local tools. A connector named e.g. slack_read_file stays
// in the connector renderer, even if its arguments also contain a path.
const tools = new Map([
  ["read_file", ["file", "read", "Reading", "Read", "File read"]],
  ["write_file", ["pencil", "write", "Writing", "Wrote", "File write"]],
  ["edit_file", ["pencil", "edit", "Editing", "Edited", "File edit"]],
  ["patch", ["pencil", "edit", "Editing", "Edited", "File edit"]],
  ["search_files", ["search", "search", "Searching", "Searched", "File search"]],
])

export function fileToolName(name) {
  if (typeof name !== "string") return name
  const bare = name.replace(/^functions\./, "")
  return tools.has(bare) ? bare : name
}

export function fileActivityStatus(text) {
  if (typeof text !== "string") return text
  const tool = tools.get(fileToolName(text.trim()))
  return tool ? tool[2] + (tool[1] === "search" ? " files" : " file") : text
}

const first = (...values) => values.find(s => typeof s === "string" && s.trim()) || ""

function relativePath(file, cwd) {
  const root = typeof cwd === "string" && cwd.replace(/[\\/]+$/, "")
  if (root && (file.startsWith(root + "/") || file.startsWith(root + "\\"))) file = file.slice(root.length + 1)
  return file.replace(/^\.[\\/]/, "")
}

function shortPath(file) {
  if (/^(?:[a-z]:|~)?[\\/]/i.test(file)) file = file.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || file
  if (file.length < 48) return file
  const parts = file.split(/[\\/]/)
  return parts.length > 2 ? "…/" + parts.slice(-2).join("/") : file
}

// A read limit is a maximum. A short page may end at EOF or at Hermes'
// character budget, so prefer a returned page boundary over the request.
function lines(args, result) {
  const start = args.offset ?? args.start_line ?? 1
  if (!Number.isSafeInteger(start) || !start || result.is_binary || result.total_lines === 0) return ""
  if (start < 0) {
    const count = Math.min(-start, Number.isSafeInteger(result.total_lines) ? result.total_lines : -start)
    return count > 1 ? "last " + count + " lines" : count === 1 ? "last line" : ""
  }
  const total = result.total_lines
  if (Number.isSafeInteger(total) && total < start) return ""
  let end = args.end_line
  if (Number.isSafeInteger(args.limit) && args.limit > 0) end = start + args.limit - 1
  if (Number.isSafeInteger(result.next_offset)) end = result.next_offset - 1
  if (Number.isSafeInteger(total) && total > 0) {
    if (Number.isSafeInteger(end)) end = Math.min(end, total)
    else if (result.truncated === false && start !== 1) end = total
  }
  if (Number.isSafeInteger(end) && end >= start)
    return end === start ? "line " + start : "lines " + start + "–" + end
  return start > 1 ? "from line " + start : ""
}

export function fileActivity(name, args, result, phase, cwd) {
  const tool = tools.get(name)
  if (!tool) return null
  const [glyph, family, active, past, noun] = tool
  const live = phase === "live", done = phase === "done"
  const changes = family === "edit" && Array.isArray(result.files_modified)
    ? [...new Set(result.files_modified.filter(p => first(p)))] : []
  const path = first(args.path, args.file_path, args.filename, result.path, result.resolved_path,
    changes.length === 1 && changes[0])
  const key = relativePath(path, cwd)
  const display = shortPath(key)
  const verb = live ? active : past
  if (family === "search") {
    const query = first(args.pattern, args.query, args.file_glob)
    const label = !live && !done ? "Search" : verb + (query ? " for" : " files")
    return { glyph, family, label, subject: query || display, path, noun }
  }
  if (family === "read" && result.is_directory === true)
    return { glyph: "folder", label: done ? "Listed" : "Folder listing", subject: display || "folder", path, noun: "Folder listing" }
  if (family === "edit" && done && result.no_change === true)
    return { glyph, label: "No changes", subject: display, path, noun }
  const subject = changes.length > 1 ? changes.length + " files" : display
  const label = !live && !done ? noun : subject ? verb : verb + " a file"
  const range = family === "read" ? lines(args, result) : ""
  return { glyph, family, label, subject, range, path, key, noun }
}
