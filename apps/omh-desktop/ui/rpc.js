// Only the desktop process can start the adapter. No network or browser fallback.
const pending = new Map()
const windowNonce = Math.random().toString(36).slice(2, 10)
let nextId = 0

export function disconnect() {
  for (const { reject } of pending.values())
    reject(new Error("Hermes disconnected. Check the session before resending."))
  pending.clear()
}

export async function listen(onEvent, onDisconnect, onFiles, onDrag) {
  const tauri = window.__TAURI__
  if (!tauri) throw new Error("Open Oh-My-Hermes in the desktop app to connect to your local profile.")
  // Register independent native listeners concurrently. Discovery must
  // still wait for every handler, including disconnect and file drops.
  await Promise.all([
    tauri.event.listen("omh-message", ({ payload }) => {
      if (payload.event) return onEvent(payload.event, payload.params || {})
      const entry = pending.get(payload.id)
      if (!entry) return
      pending.delete(payload.id)
      if (payload.error) {
        const info = payload.error
        const message = typeof info === "object" && "message" in info ? info.message : info
        entry.reject(Object.assign(new Error(String(message)), {
          code: typeof info === "object" && "code" in info ? info.code : undefined,
        }))
      } else entry.resolve(payload.result ?? {})
    }),
    tauri.event.listen("omh-disconnected", () => {
      disconnect()
      onDisconnect()
    }),
    tauri.event.listen("tauri://drag-enter", () => onDrag(true)),
    tauri.event.listen("tauri://drag-leave", () => onDrag(false)),
    tauri.event.listen("tauri://drag-drop", ({ payload }) => {
      onDrag(false)
      onFiles(payload.paths)
    }),
  ])
}

export function rpc(method, params = {}, timeout = 180000) {
  const id = windowNonce + "-" + (++nextId)
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id)
      reject(new Error("No reply from Hermes. Check the session before retrying."))
    }, timeout)
    pending.set(id, {
      resolve: (result) => {
        clearTimeout(timer)
        resolve(result)
      },
      reject: (error) => {
        clearTimeout(timer)
        reject(error)
      },
    })
    function failed(error) {
      if (!pending.delete(id)) return
      clearTimeout(timer)
      reject(error instanceof Error ? error : new Error(String(error)))
    }
    // The native IPC serializer can fail synchronously, before a promise exists.
    try {
      window.__TAURI__.core.invoke("send", { request: { id, method, params } }).catch(failed)
    } catch (error) {
      failed(error)
    }
  })
}

export function pick(folder) {
  return window.__TAURI__.core.invoke("select_paths", { folder })
}
