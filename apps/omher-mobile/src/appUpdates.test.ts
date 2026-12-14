import { describe, expect, it } from "vitest";
import {
  DISMISSED_UPDATE_KEY,
  appUpdates,
  dismissUpdateVersion,
  formatCheckedTime,
  formatUpdateSize,
  isAndroidShell,
  isUpdateDismissed,
  readDismissedUpdate,
  type AppUpdates,
} from "./appUpdates";

const mockBridge: AppUpdates = {
  state: async () => ({ kind: "idle", current: "0.1.0" }),
  check: async () => ({ kind: "idle", current: "0.1.0" }),
  install: async () => {},
  openInstallSettings: async () => {},
};

describe("appUpdates bridge selection", () => {
  it("selects test mock when test mode is enabled", () => {
    const win = { __OMHER_MOBILE_UPDATES__: mockBridge };
    expect(appUpdates(true, win, "Mozilla/5.0")).toBe(mockBridge);
    expect(appUpdates(false, win, "Mozilla/5.0")).toBeUndefined();
  });

  it("selects native bridge only inside an Android Tauri shell", () => {
    const androidUa = "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36";
    const iosUa = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)";
    const desktopUa = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36";
    const tauriWin = { __TAURI_INTERNALS__: {} };

    expect(isAndroidShell(tauriWin, androidUa)).toBe(true);
    expect(appUpdates(false, tauriWin, androidUa)).toBeDefined();
    expect(appUpdates(true, tauriWin, androidUa)).toBeDefined();

    expect(isAndroidShell(tauriWin, iosUa)).toBe(false);
    expect(appUpdates(false, tauriWin, iosUa)).toBeUndefined();

    expect(isAndroidShell(tauriWin, desktopUa)).toBe(false);
    expect(appUpdates(false, tauriWin, desktopUa)).toBeUndefined();

    expect(isAndroidShell({}, androidUa)).toBe(false);
    expect(appUpdates(false, {}, androidUa)).toBeUndefined();
  });
});

describe("version-scoped notice dismissal", () => {
  it("hides only the dismissed version and reveals newer versions", () => {
    const data = new Map<string, string>();
    const storage: Storage = {
      get length() {
        return data.size;
      },
      clear: () => data.clear(),
      getItem: (key) => data.get(key) ?? null,
      key: (index) => [...data.keys()][index] ?? null,
      removeItem: (key) => {
        data.delete(key);
      },
      setItem: (key, value) => {
        data.set(key, value);
      },
    };

    expect(readDismissedUpdate(storage)).toBeNull();
    dismissUpdateVersion("0.1.0-u000012", storage);
    expect(data.get(DISMISSED_UPDATE_KEY)).toBe("0.1.0-u000012");
    const dismissed = readDismissedUpdate(storage);
    expect(isUpdateDismissed("0.1.0-u000012", dismissed)).toBe(true);
    expect(isUpdateDismissed("0.1.0-u000013", dismissed)).toBe(false);
    expect(isUpdateDismissed("0.1.0-u000012", null)).toBe(false);
  });

  it("handles failing storage without throwing", () => {
    const broken = {
      getItem: () => {
        throw new Error("storage blocked");
      },
      setItem: () => {
        throw new Error("storage full");
      },
    };
    expect(readDismissedUpdate(broken)).toBeNull();
    expect(() => dismissUpdateVersion("0.1.0-u000012", broken)).not.toThrow();
  });
});

describe("update formatting helpers", () => {
  it("formats MB size with one decimal place and time non-empty", () => {
    expect(formatUpdateSize(15_700_000, "en")).toBe("15.7 MB");
    expect(formatCheckedTime(Date.UTC(2026, 11, 14, 3, 5, 0), "en").length).toBeGreaterThan(0);
  });
});
