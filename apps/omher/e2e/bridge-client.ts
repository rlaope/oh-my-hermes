// Node-side clients for mock-bridge.mjs. Every call has its own socket, even
// when a spec reuses the same request ID for several operations.
import { expect, type Page, type WebSocketRoute } from "@playwright/test";

export function openBridge(port: number) {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/?token=e2e`);
  const opened = new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  return { ws, opened };
}

type ReplyMode = "checked-result" | "result" | "envelope" | "first-result" | "checked-ack";
type Request<Result> = (op: string, params?: Record<string, unknown>) => Promise<Result>;

/** Wait for the matching reply, preserving the spec's choice of validation and return value. */
export function mockReply(port: number, requestId: string, mode: "checked-ack"): Request<void>;
export function mockReply<Result = any>(
  port: number,
  requestId: string,
  mode: Exclude<ReplyMode, "checked-ack">,
): Request<Result>;
export function mockReply(port: number, requestId: string, mode: ReplyMode) {
  return async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
    const { ws, opened } = openBridge(port);
    await opened;
    const reply = await new Promise<any>((res) => {
      ws.onmessage = (m) => {
        const msg = JSON.parse(String(m.data));
        // The first-result specs deliberately take the first frame, even if it is a broadcast.
        if (mode === "first-result" || msg.id === requestId) res(msg);
      };
      ws.send(JSON.stringify({ id: requestId, op, ...params }));
    });
    ws.close();
    if (mode === "checked-result" || mode === "checked-ack") expect(reply.ok, JSON.stringify(reply)).toBe(true);
    if (mode === "checked-ack") return;
    return mode === "envelope" ? reply : reply.result;
  };
}

/** Fire a command and wait for the first frame, without reading or parsing it. */
export function mockAck(port: number, requestId: string, mode: "op-only"): (op: string) => Promise<void>;
export function mockAck(port: number, requestId: string, mode: "with-params"): (op: string, params?: Record<string, unknown>) => Promise<void>;
export function mockAck(port: number, requestId: string, mode: "op-only" | "with-params") {
  return async function mock(op: string, params: Record<string, unknown> = {}): Promise<void> {
    const { ws, opened } = openBridge(port);
    await opened;
    await new Promise<void>((res) => {
      ws.onmessage = () => res();
      ws.send(JSON.stringify(mode === "op-only" ? { id: requestId, op } : { id: requestId, op, ...params }));
    });
    ws.close();
  };
}

/** Read the port when each spec creates its client, including parallel DAG runs. */
export function mockPort() {
  return Number(process.env.OMHER_MOCK_PORT || 5308);
}

/** Keep the hook on the spec's own client, with its request ID and reply checks. */
export function mockResetHook(mock: (op: string) => Promise<unknown>) {
  return async () => {
    await mock("mock.reset");
  };
}

/** Forward requests unchanged. Each route can inspect replies by the original operation. */
export function trackRequests(ws: WebSocketRoute) {
  const server = ws.connectToServer();
  const ops = new Map<string, string>();
  ws.onMessage((raw) => {
    const msg = JSON.parse(String(raw));
    ops.set(msg.id, msg.op);
    server.send(raw);
  });
  return { server, ops };
}

/** Rewrites what the page hears from the bridge: `fix(op, result)` may change a reply's result in place. */
export async function rewriteReply(page: Page, fix: (op: string, result: any) => void) {
  await page.routeWebSocket(/127\.0\.0\.1/, (ws) => {
    const { server, ops } = trackRequests(ws);
    server.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      const op = ops.get(msg.id);
      if (msg.ok && op) fix(op, msg.result);
      ws.send(JSON.stringify(msg));
    });
  });
}

/** Start each test with a reset bridge and manual control of Kami's next turn. */
export function manualKamiHook(mock: Request<unknown>) {
  return async () => {
    await mock("mock.reset");
    await mock("mock.manual", { bot: "kami" });
  };
}

export function restoreKamiHook(mock: Request<unknown>) {
  return async () => {
    await mock("mock.manual", { bot: "kami", on: false });
  };
}
