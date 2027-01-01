// Read only file data delivered by an explicit paste on the draft.
export const filePrompt = "Please review the attached files."
export const imagePath = path => /\.(png|jpe?g|webp|gif)$/i.test(path)
export const videoPath = path => /\.(mp4|mov|webm|m4v)$/i.test(path)

export function releaseFiles(s, paths) {
  const kept = new Set([s.c, ...(s.tabs || []), ...(s.closedTabs || []), ...s.open].flatMap(c => c?.files || []))
  const unused = paths.filter(path => !kept.has(path))
  if (unused.length) window.__TAURI__.core.invoke("release_selection", { paths: unused }).catch(() => {})
}

function checkSize(file) {
  if (file.size > 20 * 1024 * 1024) throw Error("A pasted image exceeds 20 MiB.")
}

async function asPng(file) {
  checkSize(file)
  if (file.type === "image/png") return file
  const bitmap = await createImageBitmap(file)
  let canvas
  try {
    if (bitmap.width * bitmap.height > 24000000) throw Error("Choose the image file instead of pasting it.")
    canvas = document.createElement("canvas")
    canvas.width = bitmap.width
    canvas.height = bitmap.height
    canvas.getContext("2d").drawImage(bitmap, 0, 0)
    const png = await new Promise(resolve => canvas.toBlob(resolve, "image/png"))
    if (!png) throw Error("Choose the image file instead of pasting it.")
    checkSize(png)
    return png
  } finally {
    if (canvas) canvas.width = canvas.height = 0
    bitmap.close()
  }
}

export async function pastedImages(s, files) {
  const paths = []
  try {
    for (const file of files) {
      const png = await asPng(file)
      const bytes = new Uint8Array(await png.arrayBuffer())
      paths.push(await window.__TAURI__.core.invoke("paste_png", bytes))
    }
    return paths
  } catch (error) {
    releaseFiles(s, paths)
    throw error
  }
}
