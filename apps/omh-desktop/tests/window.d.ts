// Only the Tauri APIs used by this renderer.
interface Window {
  __TAURI__: {
    core: {
      invoke(name: "send", params: { request: { id: number, method: string, params: object } }): Promise<void>
      invoke(name: "desktop_close_window"): Promise<void>
      invoke(name: "desktop_update", params: {target: "hermes" | "omh" | "both", confirmed: boolean}): Promise<{steps: Array<{target: "hermes" | "omh", ok: boolean, activated: boolean, message: string}>}>
      invoke(name: "desktop_reconnect" | "desktop_marketplace"): Promise<void>
      invoke(name: "desktop_setup", params: {mode: string, profile: string}): Promise<void>
      invoke(name: "release_selection", params: {paths: string[]}): Promise<void>
      invoke(name: "selection_preview", params: {path: string}): Promise<ArrayBuffer>
      invoke(name: "paste_png", data: Uint8Array): Promise<string>
      invoke(name: "select_paths", params: { folder: boolean }): Promise<string[]>
      Channel: new () => DictationChannel
      invoke(name: "start_dictation", params: { id: number, events: DictationChannel }): Promise<void>
      invoke(name: "end_dictation", params: { id: number, cancel: boolean }): Promise<void>
    }
    event: {
      listen(name: "desktop-shortcut", callback: (data: {payload: string}) => void): Promise<() => void>
      listen(name: "desktop-update", callback: (data: {payload: {target: "hermes" | "omh", state: "running" | "done" | "failed"}}) => void): Promise<() => void>
      listen(name: string, callback: (data: {payload: Record<string, unknown>}) => void): Promise<() => void>
    }
  }
}

interface DictationChannel {
  onmessage: (event: { state: string, text: string }) => void
}
