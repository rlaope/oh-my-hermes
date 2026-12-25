import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createUpdates, PENDING_KEY } from "./updateFlow";
import type { UpdateHost } from "./updater";
import {
  BUNDLED_VERSION,
  dismissWhatsNew,
  evaluateWhatsNewLaunch,
  getWhatsNew,
  noteLaunchVersion,
  openWhatsNew,
  readShownVersion,
  resetWhatsNewForTests,
  WHATS_NEW,
  WHATS_NEW_SHOWN_KEY,
  whatsNewItems,
  writeShownVersion,
} from "./whatsNew";

function makeStorage(initial: Record<string, string> = {}) {
  const map = new Map<string, string>(Object.entries(initial));
  const storage = {
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => void map.set(k, v),
    removeItem: (k: string) => void map.delete(k),
  } as unknown as Storage;
  return { map, storage };
}

describe("WHATS_NEW release parity and CHANGELOG guard", () => {
  const omherRoot = join(__dirname, "../..");
  const repoRoot = join(omherRoot, "../..");

  it("matches package.json, tauri.conf.json, and Cargo.toml versions and provides 3-5 clean items", () => {
    const pkg = JSON.parse(readFileSync(join(omherRoot, "package.json"), "utf8")) as { version: string };
    const tauri = JSON.parse(readFileSync(join(omherRoot, "src-tauri/tauri.conf.json"), "utf8")) as { version: string };
    const cargo = readFileSync(join(omherRoot, "src-tauri/Cargo.toml"), "utf8");
    const cargoMatch = /^version\s*=\s*"([^"]+)"/m.exec(cargo);
    expect(cargoMatch?.[1]).toBe(pkg.version);
    expect(tauri.version).toBe(pkg.version);
    expect(BUNDLED_VERSION).toBe(pkg.version);

    const currentItems = whatsNewItems(pkg.version);
    expect(currentItems.length, `WHATS_NEW["${pkg.version}"] must list 3-5 items`).toBeGreaterThanOrEqual(3);
    expect(currentItems.length).toBeLessThanOrEqual(5);
  });

  it("keeps every WHATS_NEW entry concise, single-line, and backed by CHANGELOG.md", () => {
    const changelog = readFileSync(join(repoRoot, "CHANGELOG.md"), "utf8");
    for (const [version, items] of Object.entries(WHATS_NEW)) {
      expect(items.length, version).toBeGreaterThanOrEqual(3);
      expect(items.length, version).toBeLessThanOrEqual(5);
      expect(new Set(items).size, `${version} duplicate item`).toBe(items.length);
      for (const item of items) {
        expect(item).toBe(item.trim());
        expect(item).not.toContain("\n");
        expect(item.length, `${version}: ${item}`).toBeGreaterThan(10);
        expect(item.length, `${version}: ${item}`).toBeLessThanOrEqual(120);
      }
      expect(changelog, `CHANGELOG.md missing **omher ${version}.**`).toContain(`**omher ${version}.**`);
    }
  });
});

describe("What's new launch and persistence policy", () => {
  beforeEach(() => resetWhatsNewForTests());
  afterEach(() => resetWhatsNewForTests());

  it("records the running version quietly on a fresh install and shows nothing", () => {
    const { map, storage } = makeStorage();
    expect(evaluateWhatsNewLaunch("1.3.10", { updated: false, storage })).toEqual({ show: false, recordNow: true });
    noteLaunchVersion("1.3.10", { updated: false, storage });
    expect(getWhatsNew()).toEqual({ pendingAuto: null, manual: null });
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.10");
  });

  it("stays quiet on a normal restart with the same version", () => {
    const { map, storage } = makeStorage({ [WHATS_NEW_SHOWN_KEY]: "1.3.10" });
    noteLaunchVersion("1.3.10", { updated: false, storage });
    expect(getWhatsNew().pendingAuto).toBeNull();
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.10");
  });

  it("shows once after upgrading from a recorded older version, then records on dismiss", () => {
    const { map, storage } = makeStorage({ [WHATS_NEW_SHOWN_KEY]: "1.3.9" });
    noteLaunchVersion("1.3.10", { updated: false, storage });
    expect(getWhatsNew().pendingAuto).toBe("1.3.10");
    // Still records only upon dismiss so an interrupted startup never swallows the dialog.
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.9");

    dismissWhatsNew(storage);
    expect(getWhatsNew().pendingAuto).toBeNull();
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.10");

    // Next launch on the same version stays quiet.
    resetWhatsNewForTests();
    noteLaunchVersion("1.3.10", { updated: false, storage });
    expect(getWhatsNew().pendingAuto).toBeNull();
  });

  it("shows only the latest version's notes when versions are skipped (not cumulative)", () => {
    const { storage } = makeStorage({ [WHATS_NEW_SHOWN_KEY]: "1.3.7" });
    noteLaunchVersion("1.3.10", { updated: false, storage });
    expect(getWhatsNew().pendingAuto).toBe("1.3.10");
    expect(whatsNewItems("1.3.10")).toEqual(WHATS_NEW["1.3.10"]);
    expect(whatsNewItems("1.3.10")).not.toEqual([...WHATS_NEW["1.3.9"], ...WHATS_NEW["1.3.10"]]);
  });

  it("shows again after a second version change instead of repeating the old one", () => {
    const { map, storage } = makeStorage({ [WHATS_NEW_SHOWN_KEY]: "1.3.9" });
    noteLaunchVersion("1.3.10", { updated: false, storage });
    expect(getWhatsNew().pendingAuto).toBe("1.3.10");
    dismissWhatsNew(storage);
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.10");

    // Simulating a subsequent version change shows the new running version's notes once.
    resetWhatsNewForTests();
    noteLaunchVersion("1.3.9", { updated: false, storage });
    expect(getWhatsNew().pendingAuto).toBe("1.3.9");
    expect(whatsNewItems("1.3.9")).toEqual(WHATS_NEW["1.3.9"]);
    dismissWhatsNew(storage);
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.9");
  });

  it("records unknown/dev versions quietly and never opens an empty auto dialog", () => {
    const { map, storage } = makeStorage({ [WHATS_NEW_SHOWN_KEY]: "0.1.1" });
    noteLaunchVersion("0.1.2", { updated: true, storage });
    expect(getWhatsNew().pendingAuto).toBeNull();
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("0.1.2");
  });

  it("stays queued across a BridgeGate -> App remount that boots twice", () => {
    const { map, storage } = makeStorage();
    // First boot (on BridgeGate): pre-feature install just finished a pending update.
    noteLaunchVersion("1.3.10", { updated: true, storage });
    expect(getWhatsNew().pendingAuto).toBe("1.3.10");
    expect(map.has(WHATS_NEW_SHOWN_KEY)).toBe(false);

    // Second boot (after App mounts): PENDING_KEY was already cleared, so updated is false.
    noteLaunchVersion("1.3.10", { updated: false, storage });
    expect(getWhatsNew().pendingAuto).toBe("1.3.10");
    expect(map.has(WHATS_NEW_SHOWN_KEY)).toBe(false);

    dismissWhatsNew(storage);
    expect(getWhatsNew().pendingAuto).toBeNull();
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.10");
  });

  it("re-opens on demand from Settings without disturbing stored shown version", () => {
    const { map, storage } = makeStorage({ [WHATS_NEW_SHOWN_KEY]: "1.3.10" });
    openWhatsNew("1.3.10");
    expect(getWhatsNew()).toEqual({ pendingAuto: null, manual: "1.3.10" });
    dismissWhatsNew(storage);
    expect(getWhatsNew()).toEqual({ pendingAuto: null, manual: null });
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.10");

    // Defaulting with no version uses the bundled app version.
    openWhatsNew();
    expect(getWhatsNew().manual).toBe(BUNDLED_VERSION);
    dismissWhatsNew(storage);
    expect(getWhatsNew().manual).toBeNull();
  });

  it("handles unreadable or unwritable storage safely", () => {
    const broken = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
    } as unknown as Storage;
    expect(readShownVersion(broken)).toBeNull();
    expect(writeShownVersion(broken, "1.3.10")).toBe(false);
    noteLaunchVersion("1.3.10", { updated: true, storage: broken });
    expect(getWhatsNew().pendingAuto).toBe("1.3.10");
    dismissWhatsNew(broken);
    expect(getWhatsNew().pendingAuto).toBeNull();
  });
});

describe("integration with updateFlow boot", () => {
  beforeEach(() => {
    resetWhatsNewForTests();
    vi.useFakeTimers();
    vi.stubGlobal("window", Object.assign(new EventTarget(), {}));
    vi.stubGlobal("document", Object.assign(new EventTarget(), { visibilityState: "visible" }));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    resetWhatsNewForTests();
  });

  async function bootWith(current: string, initial: Record<string, string>) {
    const { map, storage } = makeStorage(initial);
    const host: UpdateHost = {
      check: async () => null,
      relaunch: async () => {},
      held: async () => null,
      version: async () => current,
      mode: async () => "full",
      failed: async () => null,
    };
    const ctl = createUpdates({
      host: () => host,
      save: () => {},
      storage: () => storage,
      onLaunchVersion: (version, { updated }) => noteLaunchVersion(version, { updated, storage }),
    });
    const stop = ctl.start();
    await vi.advanceTimersByTimeAsync(0);
    return { ctl, stop, map, storage };
  }

  it("counts a Later (quit-and-install) pending marker as an update even with no prior shown key", async () => {
    const { stop, map, storage } = await bootWith("1.3.10", {
      [PENDING_KEY]: JSON.stringify({ to: "1.3.10", how: "quit" }),
    });
    expect(getWhatsNew().pendingAuto).toBe("1.3.10");
    expect(map.has(PENDING_KEY)).toBe(false);
    dismissWhatsNew(storage);
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.10");
    stop();
  });

  it("counts a Restart to update pending marker as an update even with no prior shown key", async () => {
    const { stop, map, storage } = await bootWith("1.3.10", {
      [PENDING_KEY]: JSON.stringify({ to: "1.3.10", how: "restart" }),
    });
    expect(getWhatsNew().pendingAuto).toBe("1.3.10");
    expect(map.has(PENDING_KEY)).toBe(false);
    dismissWhatsNew(storage);
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.10");
    stop();
  });

  it("does not show on a failed quit-time update that stayed on the old version", async () => {
    const { stop, map } = await bootWith("1.3.9", {
      [PENDING_KEY]: JSON.stringify({ to: "1.3.10", how: "quit" }),
      [WHATS_NEW_SHOWN_KEY]: "1.3.9",
    });
    expect(getWhatsNew().pendingAuto).toBeNull();
    expect(map.get(WHATS_NEW_SHOWN_KEY)).toBe("1.3.9");
    stop();
  });
});
