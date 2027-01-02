import { btn, ic, icon } from "./art.js"

let viewer
export const viewing = () => !!viewer?.open
export function closeViewer() {
  viewer?.close()
}

function copyImage(image) {
  const png = new Promise((resolve, reject) => {
    const canvas = document.createElement("canvas")
    canvas.width = image.naturalWidth
    canvas.height = image.naturalHeight
    const ctx = canvas.getContext("2d")
    ctx.drawImage(image, 0, 0)
    canvas.toBlob(blob => blob ? resolve(blob) : reject(Error("Image too large")), "image/png")
  })
  return navigator.clipboard.write([new ClipboardItem({ "image/png": png })])
}

// The native dialog lives outside the repainted transcript. Keep keyboard
// focus, position and zoom when new tool activity arrives behind the viewer.
export function viewImages(group, items, index, read) {
  if (viewing() || !items[index]) return
  const dialog = document.createElement("dialog")
  viewer = dialog
  dialog.className = "imageViewer"
  dialog.setAttribute("aria-label", "Image viewer")
  const multiple = items.length > 1
  const canCopy = typeof ClipboardItem !== "undefined" && navigator.clipboard?.write
  dialog.innerHTML = '<header class="row"><span class="galleryCount"></span><strong class="clip space"></strong>' +
    '<span class="photoDimensions"></span>' +
    (canCopy ? ic("copyPhoto", "stack", "Copy image") : "") + ic("dismiss", "x", "Close · Esc") + '</header>' +
    '<div class="viewArea"><div class="viewStage"><img draggable="false" alt="" hidden></div>' +
    '<div class="viewMessage" role="status"></div>' +
    (multiple ? ic("prev", "left", "Previous image · ←") + ic("next", "right", "Next image · →") : "") + '</div>' +
    '<footer class="row">' + btn("minus", "−", "icon", "Zoom out · −") +
    '<button data-action="fit" title="Fit to window · 0" aria-label="Fit to window">Fit</button>' +
    ic("plus", "plus", "Zoom in · +") + ic("actual", "expand", "Actual size · 1") +
    '</footer>'
  document.body.append(dialog)
  const find = selector => dialog.querySelector(selector)
  const stage = find(".viewStage")
  const image = find("img")
  const status = find(".viewMessage")
  const meta = find(".photoDimensions")
  const fitButton = find('[data-action="fit"]')
  const copyButton = find('[data-action="copyPhoto"]')
  let scale = 1, fit = true, generation = 0, drag, feedback

  function zoom(value = 0) {
    if (image.hidden) return
    const x = (stage.scrollLeft + stage.clientWidth / 2) / stage.scrollWidth
    const y = (stage.scrollTop + stage.clientHeight / 2) / stage.scrollHeight
    const natural = Math.min(1, stage.clientWidth / image.naturalWidth, stage.clientHeight / image.naturalHeight)
    fit = value === 0
    scale = fit ? natural : Math.max(Math.min(natural, .1), Math.min(6, value))
    image.style.width = image.naturalWidth * scale + "px"
    image.style.height = image.naturalHeight * scale + "px"
    stage.classList.toggle("pannable", scale > natural)
    stage.scrollLeft = x * stage.scrollWidth - stage.clientWidth / 2
    stage.scrollTop = y * stage.scrollHeight - stage.clientHeight / 2
    fitButton.textContent = Math.round(scale * 100) + "%"
    fitButton.classList.toggle("isFit", fit)
  }
  const resize = new ResizeObserver(() => { if (fit) zoom() })
  resize.observe(stage)

  async function show(i) {
    const token = ++generation
    index = (i + items.length) % items.length
    const item = items[index]
    clearTimeout(feedback)
    fit = true
    image.hidden = true
    image.removeAttribute("src")
    image.alt = item.name
    meta.textContent = ""
    find("strong").textContent = item.name
    find(".galleryCount").textContent = (index + 1) + " / " + items.length
    fitButton.textContent = "Fit"
    if (copyButton) copyButton.disabled = true
    status.textContent = "Opening image…"
    try {
      const src = await read(item)
      if (generation !== token) return
      image.src = src
      await image.decode()
      if (generation !== token) return
      status.textContent = ""
      meta.textContent = image.naturalWidth + " × " + image.naturalHeight
      image.hidden = false
      if (copyButton) copyButton.disabled = false
      zoom()
    } catch {
      if (generation !== token) return
      status.innerHTML = icon("photo") + "This image is no longer available or cannot be opened." +
        btn("retry", "Try again", "soft")
    }
  }
  function handle(action) {
    switch (action) {
      case "dismiss": return dialog.close()
      case "prev": return show(index - 1)
      case "next": return show(index + 1)
      case "retry": return show(index)
      case "plus": return zoom(scale * 1.4)
      case "minus": return zoom(scale / 1.4)
      case "fit": return zoom()
      case "actual": return zoom(1)
      case "copyPhoto": {
        const token = generation
        const original = meta.textContent
        copyButton.disabled = true
        copyImage(image).then(() => "Copied", () => "Could not copy").then(label => {
          if (token !== generation) return
          meta.textContent = label
          feedback = setTimeout(() => { meta.textContent = original; copyButton.disabled = false }, 1300)
        })
      }
    }
  }
  dialog.addEventListener("click", event => {
    const target = event.target
    if (!(target instanceof HTMLElement || target instanceof SVGElement)) return
    if (target === stage || target === dialog) return dialog.close()
    handle(target.closest("button")?.dataset.action)
  })
  dialog.addEventListener("keydown", event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return
    const action = { ArrowLeft: "prev", ArrowRight: "next", "+": "plus", "=": "plus", "-": "minus",
      "0": "fit", "1": "actual", Escape: "dismiss" }[event.key] ||
      { Equal: "plus", Minus: "minus", Digit1: "actual", Digit0: "fit" }[event.code]
    if (!action) return
    event.preventDefault()
    event.stopPropagation()
    if (!multiple && ["prev", "next"].includes(action)) return
    handle(action)
  })
  image.ondblclick = () => zoom(fit ? Math.max(1, scale * 2) : 0)
  stage.onwheel = event => {
    if (event.ctrlKey || event.metaKey) {
      event.preventDefault()
      zoom(scale * Math.exp(-event.deltaY * .012))
    }
  }
  image.onpointerdown = event => {
    if (event.button !== 0 || !stage.classList.contains("pannable")) return
    image.setPointerCapture(event.pointerId)
    drag = { x: stage.scrollLeft + event.clientX, y: stage.scrollTop + event.clientY }
  }
  image.onpointermove = event => {
    if (!drag) return
    stage.scrollLeft = drag.x - event.clientX
    stage.scrollTop = drag.y - event.clientY
  }
  image.onlostpointercapture = () => { drag = null }
  dialog.onclose = () => {
    generation++
    clearTimeout(feedback)
    resize.disconnect()
    dialog.remove()
    if (viewer !== dialog) return
    viewer = null
    const origin = Array.from(document.querySelectorAll("[data-gallery]")).find(el => el.getAttribute("data-gallery") === group)
    const target = origin?.querySelectorAll(".photoTile")[index]
    if (target instanceof HTMLElement) {
      target.focus({ preventScroll: true })
      target.scrollIntoView({ block: "nearest", inline: "nearest" })
    }
  }
  dialog.showModal()
  find('[data-action="dismiss"]').focus({ preventScroll: true })
  show(index)
}
