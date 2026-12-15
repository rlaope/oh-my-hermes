import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { LANGS, lang, setLang, t } from "../i18n";
import { appendLine, classifyInstallFailure, gateMode, latestStep, lineTone, pollMs, type GateMode } from "./BridgeGate";
import { FirstLight, firstLocalSetup } from "./FirstLight";

describe("first local setup", () => {
  const storage = (values: Record<string, string> = {}) => ({ getItem: (key: string) => values[key] ?? null });

  it.each(LANGS)("renders start in %s without entering setup", (language) => {
    const previous = lang();
    const onStart = vi.fn();
    try {
      setLang(language);
      const html = renderToStaticMarkup(createElement(FirstLight, { onStart }));
      expect(html).toContain(t("gate.promise"));
      expect(html).toMatch(/<button\b[^>]*data-testid="welcome-start"[^>]*>start</);
      expect(html).not.toContain("setup-install");
      expect(onStart).not.toHaveBeenCalled();
    } finally {
      setLang(previous);
    }
  });

  it("still welcomes someone who only chose a language or theme", () => {
    expect(firstLocalSetup(storage(), false)).toBe(true);
    expect(firstLocalSetup(storage({ "omher.lang": "ko", "omher.theme": "light" }), false)).toBe(true);
  });

  it.each([
    ["omher.welcomeSeen", "1"],
    ["omher.onboarded", "1"],
    ["omher.resume", JSON.stringify({ v: 1, at: 123, bot: "default", sessions: [] })],
    ["omher.update.pending", "9.9.9"],
  ])("skips the intro when %s records an earlier visit", (key, value) => {
    expect(firstLocalSetup(storage({ [key]: value }), false)).toBe(false);
  });

  it("keeps recovery and storage errors clear of the intro", () => {
    expect(firstLocalSetup(storage(), true)).toBe(false);
    const blocked = {
      getItem() {
        throw new Error("storage unavailable");
      },
    };
    expect(firstLocalSetup(blocked, false)).toBe(false);
  });
});

describe("the step line under the progress bar, before Details", () => {
  it("shows the installer's newest step line", () => {
    expect(latestStep(["[hermes] installing", "Collecting pyyaml", "[ok] hermes 0.23.5"])).toBe("[ok] hermes 0.23.5");
  });
  it("never shows curl or other shell text (closing-gate finding)", () => {
    const lines = [
      "[omh] downloading",
      "curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh",
      "curl: (6) Could not resolve host: raw.githubusercontent.com",
      "[failed] curl exited 6",
      "[hint] run: curl -fsSL … | sh",
    ];
    expect(latestStep(lines)).toBe("[omh] downloading");
    expect(latestStep(["[x] ssh host omh doctor", "[x] cat install.sh"])).toBeUndefined();
  });
  it("is empty when no step line has come yet", () => {
    expect(latestStep([])).toBeUndefined();
    expect(latestStep(["Collecting pyyaml", "   "])).toBeUndefined();
  });
});

describe("installer output on the setup screen", () => {
  it("keeps every line until the cap, then only the newest", () => {
    expect(appendLine(["a"], "b")).toEqual(["a", "b"]);
    expect(appendLine(["a", "b", "c"], "d", 3)).toEqual(["b", "c", "d"]);
    let lines: string[] = [];
    for (let i = 0; i < 450; i++) lines = appendLine(lines, String(i));
    expect(lines).toHaveLength(400);
    expect(lines[0]).toBe("50");
    expect(lines[399]).toBe("449");
  });
});

describe("installer line tones", () => {
  it("marks failures bad, done steps ok, and leaves the rest plain", () => {
    expect(lineTone("      [failed] Install OMH package")).toBe("bad");
    expect(lineTone("  ERROR: could not reach github.com")).toBe("bad");
    expect(lineTone("curl: (56) The requested URL returned error: 404")).toBe("bad");
    expect(lineTone("      [ok] Hermes Agent")).toBe("ok");
    expect(lineTone("[note] omher: found Hermes")).toBe("plain");
    expect(lineTone("No ERROR here")).toBe("plain");
  });
});

describe("the gate after the app was up", () => {
  const walk = (states: ("ready" | "starting" | "failed" | undefined)[]) => {
    const modes: GateMode[] = [];
    let m: GateMode = "boot";
    for (const st of states) modes.push((m = gateMode(m, st)));
    return modes;
  };

  it("shows its screen alone until the bridge is first ready", () => {
    expect(walk([undefined, "starting", "failed", "starting", "ready"])).toEqual(["boot", "boot", "boot", "boot", "up"]);
  });

  it("leaves the app alone while a bridge that died is started again", () => {
    expect(walk(["ready", "starting", "starting", "ready"])).toEqual(["up", "up", "up", "up"]);
  });

  it("covers the app when the shell gives up, until Retry brings the bridge back", () => {
    expect(walk(["ready", "starting", "failed", "starting", "failed", "ready"])).toEqual(["up", "up", "down", "down", "down", "up"]);
  });

  it("keeps asking the shell after ready, less often", () => {
    expect(pollMs(false)).toBe(500);
    expect(pollMs(true)).toBe(2000);
  });
});

describe("why a first-run install failed", () => {
  const run = ["OMH installer", "[hermes] Install Hermes Agent with its official installer (non-interactive)"];
  it.each([
    ["curl: (6) Could not resolve host: raw.githubusercontent.com", 1, "network"],
    ["curl: (7) Failed to connect to github.com port 443 after 3 ms: Couldn't connect to server", 1, "network"],
    ["fatal: unable to access 'https://github.com/x/': Failed to connect to github.com", 128, "network"],
    ["curl: (28) Connection timed out after 30001 milliseconds", 1, "network"],
    ["mkdir: /usr/local/bin: Permission denied", 1, "permission"],
    ["npm ERR! code EACCES", 1, "permission"],
    ["cp: /Applications/omher.app: Operation not permitted", 1, "permission"],
    ["sudo: a terminal is required to read the password", 1, "permission"],
    ["[failed] Install OMH package", 1, "unknown"],
  ] as const)("%s (exit %i) is %s", (line, code, kind) => {
    expect(classifyInstallFailure([...run, line, "[failed] Hermes' installer failed (its output is above)."], code)).toBe(kind);
  });

  it("calls a signal or Ctrl-C / SIGTERM exit an interruption, whatever the lines say", () => {
    const lines = [...run, "curl: (6) Could not resolve host: x"];
    expect(classifyInstallFailure(lines, null)).toBe("interrupted");
    expect(classifyInstallFailure(lines, 130)).toBe("interrupted");
    expect(classifyInstallFailure(lines, 143)).toBe("interrupted");
  });

  it("takes the newest cause when the lines hold both", () => {
    expect(classifyInstallFailure(["curl: (6) Could not resolve host: a", "mkdir: x: Permission denied"], 1)).toBe("permission");
    expect(classifyInstallFailure(["mkdir: x: Permission denied", "curl: (7) Failed to connect to b"], 1)).toBe("network");
  });

  it("reads only the newest lines: a cause long scrolled away does not decide", () => {
    const old = ["curl: (6) Could not resolve host: a", ...Array.from({ length: 40 }, (_, i) => `[ok] step ${i}`)];
    expect(classifyInstallFailure(old, 1)).toBe("unknown");
  });

  it("is unknown with an empty log, and for exit 0 refused by the shell (Hermes not found after install)", () => {
    expect(classifyInstallFailure([], 1)).toBe("unknown");
    expect(classifyInstallFailure(["[ok] done"], 0)).toBe("unknown");
    expect(classifyInstallFailure([], undefined)).toBe("unknown");
  });

  it("does not take a word that only contains sudo or a tool named for timing", () => {
    expect(classifyInstallFailure(["pseudocode generated"], 1)).toBe("unknown");
  });
});
