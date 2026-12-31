// Only the Tauri APIs used by this renderer.
interface Window {
  __TAURI__: {
    core: {
      invoke(name: "send", params: { request: { id: number, method: string, params: object } }): Promise<void>
      invoke(name: "desktop_open_link", params: {url: string, target: string}): Promise<{ok: boolean}>
      invoke(name: "desktop_preview_start", params: {url: string}): Promise<{ok: boolean, proxyOrigin: string, proxyUrl: string, targetOrigin: string, targetUrl: string, token: string, sessionId: number}>
      invoke(name: "desktop_preview_stop"): Promise<{ok: boolean}>
      invoke(name: "desktop_preview_status"): Promise<{active: boolean, proxyOrigin?: string, proxyUrl?: string, targetOrigin?: string, targetUrl?: string, sessionId?: number}>
      invoke(name: "desktop_close_window"): Promise<void>
      invoke(name: "desktop_update", params: {target: "hermes" | "omh" | "both" | "desktop", confirmed: boolean}): Promise<{steps: Array<{target: "hermes" | "omh" | "desktop", ok: boolean, activated: boolean, message: string, elapsedSeconds?: number}>}>
      invoke(name: "desktop_check_updates", params: {refresh: boolean, versions: {hermes: string, omh: string}}): Promise<{hermes: string, omh: string, desktop: string, unavailable: string[], currentDesktop: string, disabled?: boolean}>
      invoke(name: "desktop_restart", params: {confirmed: boolean, scope: "app" | "gateway" | "both", profile: string}): Promise<{ok: boolean, message: string}>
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
      listen(name: "desktop-update", callback: (data: {payload: {target: "hermes" | "omh" | "desktop", state: "running" | "done" | "failed", phase?: string}}) => void): Promise<() => void>
      listen(name: string, callback: (data: {payload: Record<string, unknown>}) => void): Promise<() => void>
    }
  }
}

interface DictationChannel {
  onmessage: (event: { state: string, text: string }) => void
}
