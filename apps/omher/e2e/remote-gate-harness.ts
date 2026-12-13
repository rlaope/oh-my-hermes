import type { Page } from "@playwright/test";

export const PRIMARY_BRIDGE_URL = `ws://127.0.0.1:${Number(process.env.OMHER_MOCK_PORT || 5308)}/?token=e2e`;

type Start = { mode: "local" | "remote"; host?: string; label?: string; update?: string; linkLost?: boolean; checkMs?: number };

export async function stubRemoteGate(page: Page, start: Start, url = PRIMARY_BRIDGE_URL) {
  await page.addInitScript(
    ({ start, url }) => {
      const w = window as unknown as Record<string, unknown>;
      const KEY = "e2e.remoteMode";
      // the first load seeds the "mode file"; a reload reads what the page last made of it
      if (!sessionStorage.getItem("e2e.seeded")) {
        sessionStorage.setItem("e2e.seeded", "1");
        if (start.mode === "remote") localStorage.setItem(KEY, JSON.stringify({ host: start.host, label: start.label, port: null }));
        else localStorage.removeItem(KEY);
      }
      const file = () => JSON.parse(localStorage.getItem(KEY) || "null") as { host: string; label: string; port: number | null } | null;
      const calls: unknown[] = [];
      w.__gateCalls = calls;
      let lost = false;
      w.__loseLink = (v: boolean) => (lost = v);
      w.__OMHER_GATE__ = {
        status: async () => {
          const f = file();
          if (!f) return { state: "failed", error: "Hermes not found: install Hermes Agent first", missing: "hermes", mode: "local" };
          return lost ? { state: "starting", error: "ssh: connect to host vps port 22: Connection refused", mode: "remote", host: f.host } : { state: "ready", mode: "remote", host: f.host };
        },
        retry: async () => {},
        installCommand: async () => "curl -fsSL https://example.invalid/install.sh | sh",
        install: async () => (calls.push(["install_engine"]), 1),
        hosts: async () => ["vps", "build-box"],
        remoteCheck: async (host: string, port?: number) => {
          calls.push(["remote_check", host, port ?? null]);
          await new Promise((r) => setTimeout(r, start.checkMs ?? 80));
          const word = host.split("@").pop();
          if (word === "denied") throw { kind: "auth", line: `${host}: Permission denied (publickey).` };
          if (word === "nowhere") throw { kind: "unreachable", line: "ssh: Could not resolve hostname nowhere" };
          return {
            check: "c1",
            url,
            found: { python: "/home/demo/.hermes/venv/bin/python3", pyver: "3.12.9", command: `ssh -o BatchMode=yes -T -L 127.0.0.1:53005:127.0.0.1:41873 -- ${host} sh -c '<remote script>'`, script: "" },
          };
        },
        remoteCheckClose: async (check: string) => void calls.push(["peers_check_close", check]),
        remoteUse: async (label: string, host: string, port: number | undefined, check: string | undefined) => {
          calls.push(["remote_use", label, host, port ?? null, check ?? null]);
          localStorage.setItem(KEY, JSON.stringify({ host, label, port: port ?? null }));
          return { mode: "remote", host, label, port: port ?? null, state: "connected" };
        },
        remoteLeave: async () => {
          calls.push(["remote_leave"]);
          localStorage.removeItem(KEY);
          return { mode: "local" };
        },
        remoteStatus: async () => {
          const f = file();
          return f ? { mode: "remote", ...f, state: "connected" } : { mode: "local" };
        },
      };
      if (start.update)
        w.__omherUpdateHost = {
          check: async () => ({ version: start.update, download: async () => {}, cancel: async () => {}, install: async () => {}, later: async () => {} }),
          relaunch: async () => {},
          held: async () => null,
          version: async () => "1.0.0",
          mode: async () => "full",
          failed: async () => null,
        };
    },
    { start, url },
  );
}
