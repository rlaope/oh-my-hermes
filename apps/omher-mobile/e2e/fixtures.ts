import { expect, test as base, type Page } from "@playwright/test";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdir } from "node:fs/promises";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

type Params = Record<string, unknown>;
type BridgeCall = { op: string; params: Params };
export type Bridge = {
  port: number;
  token: string;
  call<T = unknown>(op: string, params?: Params): Promise<T>;
  calls(op: string): Promise<Params[]>;
  stop(): Promise<void>;
};

const bridgeScript = fileURLToPath(new URL("../../omher/e2e/mock-bridge.mjs", import.meta.url));

async function startBridge(): Promise<Bridge> {
  const token = randomBytes(16).toString("hex");
  const child = spawn(process.execPath, [bridgeScript, "--port", "0", "--token", token], {
    stdio: ["ignore", "pipe", "inherit"],
  });
  const closed = new Promise<void>((resolve) => child.once("close", () => resolve()));
  const lines = createInterface({ input: child.stdout });
  const stop = async () => {
    if (child.exitCode === null && child.signalCode === null) child.kill("SIGTERM");
    await closed;
  };
  let startupTimer: ReturnType<typeof setTimeout> | undefined;
  let port: number;
  try {
    port = await new Promise<number>((resolve, reject) => {
      startupTimer = setTimeout(() => reject(new Error("Mock bridge did not announce its port")), 5_000);
      child.once("error", reject);
      child.once("close", () => reject(new Error(`Mock bridge exited during startup (${child.exitCode ?? child.signalCode})`)));
      lines.on("line", (line) => {
        const match = /^MOCK_READY (\d+)$/.exec(line);
        if (match) resolve(Number(match[1]));
      });
    });
  } catch (err) {
    await stop();
    throw err;
  } finally {
    clearTimeout(startupTimer);
    lines.close();
  }

  async function call<T>(op: string, params: Params = {}): Promise<T> {
    const socket = new WebSocket(`ws://127.0.0.1:${port}/?token=${token}`);
    try {
      return await new Promise<T>((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error(`Mock bridge timed out during ${op}`)), 5_000);
        const fail = () => reject(new Error(`Mock bridge disconnected during ${op}`));
        socket.onopen = () => socket.send(JSON.stringify({ ...params, id: "mobile-e2e", op }));
        socket.onerror = fail;
        socket.onclose = () => { clearTimeout(timer); fail(); };
        socket.onmessage = ({ data }) => {
          const response = JSON.parse(String(data));
          if (response.id !== "mobile-e2e") return;
          clearTimeout(timer);
          if (response.ok) resolve(response.result as T);
          else reject(new Error(`${op}: ${JSON.stringify(response.error)}`));
        };
      });
    } finally {
      socket.close();
    }
  }

  return {
    port, token, call, stop,
    calls: async (op) => (await call<{ calls: BridgeCall[] }>("mock.calls")).calls
      .filter((entry) => entry.op === op).map((entry) => entry.params),
  };
}

export const test = base.extend<{ bridges: { north: Bridge; south: Bridge } }>({
  bridges: async ({}, use) => {
    const north = await startBridge();
    try {
      const south = await startBridge();
      try {
        await use({ north, south });
      } finally {
        await south.stop();
      }
    } finally {
      await north.stop();
    }
  },
});

export { expect };

export async function capture(page: Page, name: string) {
  await expect.poll(() => page.evaluate(() => {
    const root = document.documentElement;
    return Math.max(document.body.scrollWidth, root.scrollWidth) - root.clientWidth;
  })).toBeLessThanOrEqual(1);
  expect(await page.evaluate(() => document.documentElement.clientWidth)).toBe(page.viewportSize()?.width);
  const dir = process.env.OMHER_MOBILE_SHOTS;
  if (dir) {
    await mkdir(dir, { recursive: true });
    await page.screenshot({ path: join(dir, `${name}.png`), animations: "disabled", scale: "css" });
  }
}
