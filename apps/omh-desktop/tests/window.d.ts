// Only the Tauri APIs used by this renderer.
interface Window {
  __TAURI__: {
    core: {
      invoke(name: "send", params: { request: { id: number, method: string, params: object } }): Promise<void>
      invoke(name: "select_paths", params: { folder: boolean }): Promise<string[]>
    }
    event: {
      listen(name: string, callback: (data: {payload: Record<string, unknown>}) => void): Promise<() => void>
    }
  }
}
