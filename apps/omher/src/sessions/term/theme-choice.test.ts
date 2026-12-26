import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ThemeAct, ThemeChoice } from "../theme-host";
import { onTermSettings, readTermSettings, resetTermSettings, writeTermSettings } from "./settings";
import { keepTheme, resetThemeChoice, startThemeChoice, themeChoice, undoTheme } from "./theme-choice";
import { resetThemeFiles, themeFile } from "./theme-files";
import { termThemePick } from "./themes";

/** The shell's side (term_choice.rs): the file, and `omher theme apply` changing it. */
function shell(at: Partial<ThemeChoice> = {}) {
  let file: ThemeChoice = { version: 1, dark: null, light: null, mode: null, undo: [], ...at };
  // there is no file until something is picked
  let there = Object.keys(at).length > 0;
  const changed: (() => void)[] = [];
  const tell = () => changed.forEach((fn) => fn());
  const acts: ThemeAct[] = [];
  const back = () => {
    const step = file.undo.pop();
    if (step) file[step.slot] = step.was;
  };
  const host = {
    read: vi.fn(async () => [{ id: "rain", theme: { version: 1 as const, id: "rain", name: "Rain", kind: "dark" as const, background: { type: "none" as const } }, problems: [], stamp: "1", picture: "", spare: null }]),
    onChange: (fn: () => void) => void changed.push(fn),
    choice: vi.fn(async (act: ThemeAct) => {
      acts.push(act);
      if (act.act === "read") {
        if (!there) return structuredClone(file);
        file.mode = act.mode;
        for (const s of file.undo) s.was ??= act[s.slot];
        file.dark ??= act.dark;
        file.light ??= act.light;
      } else if (act.act === "pick") {
        there = true;
        file.mode = act.mode;
        file.undo = file.undo.filter((s) => s.slot !== act.slot);
        file[act.slot] = act.id;
      } else if (act.act === "keep") file.undo = [];
      else back();
      return structuredClone(file);
    }),
  };
  vi.stubGlobal("window", { __omherThemeHost: host });
  const settled = async () => {
    for (let i = 0; i < 20; i++) await Promise.resolve();
  };
  return {
    acts,
    host,
    settled,
    file: () => (there ? file : null),
    apply: async (slot: "dark" | "light", id: string) => {
      file.undo.push({ slot, id, was: file[slot] });
      file[slot] = id;
      there = true;
      tell();
      await settled();
    },
  };
}

beforeEach(() => {
  const kept = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) });
  resetTermSettings();
  resetThemeFiles();
  resetThemeChoice();
});
afterEach(() => vi.unstubAllGlobals());

describe("the theme in use, shared with the command line", () => {
  it("leaves a person who picked nothing since as they are, with no file made", async () => {
    writeTermSettings({ themeDark: "nord" });
    const s = shell();
    startThemeChoice();
    await s.settled();
    expect(readTermSettings().themeDark).toBe("nord");
    writeTermSettings({ fontSize: 15 });
    await s.settled();
    expect(s.file()).toBeNull();
    writeTermSettings({ themeDark: "dracula" });
    await s.settled();
    expect(s.file()).toMatchObject({ dark: "dracula", mode: "dark" });
  });

  it("takes what the file says over its own record at the start", async () => {
    writeTermSettings({ themeDark: "nord", themeLight: "github-light" });
    const s = shell({ dark: "dracula", light: null });
    startThemeChoice();
    await s.settled();
    expect([readTermSettings().themeDark, readTermSettings().themeLight]).toEqual(["dracula", "github-light"]);
    expect(JSON.parse(localStorage.getItem("omher.term")!)).toMatchObject({ themeDark: "dracula" });
    expect(s.acts).toHaveLength(1);
  });

  it("draws omher's own theme for an id that is no longer there, and can still be changed", async () => {
    const s = shell({ dark: "file:gone", light: "no-such-theme" });
    startThemeChoice();
    await s.settled();
    expect(termThemePick("dark", readTermSettings()).id).toBe("omher-dark");
    expect(termThemePick("light", readTermSettings()).id).toBe("omher-light");
    writeTermSettings({ themeDark: "nord" });
    await s.settled();
    expect(s.file()?.dark).toBe("nord");
  });

  it("tells the shell what is picked, and changes nothing by that", async () => {
    const s = shell();
    startThemeChoice();
    await s.settled();
    expect(s.acts).toEqual([{ act: "read", dark: "omher-dark", light: "omher-light", mode: "dark" }]);
    // a person who never changed a terminal setting still has none stored
    expect(localStorage.getItem("omher.term")).toBeNull();
    expect(themeChoice()?.undo).toEqual([]);
  });

  it("takes a theme applied from outside while omher runs, with its file already read", async () => {
    const s = shell();
    startThemeChoice();
    await s.settled();
    const seen: (string | undefined)[] = [];
    onTermSettings((t) => seen.push(`${t.themeDark} ${themeFile("rain")?.theme?.name}`));
    await s.apply("dark", "file:rain");
    expect(seen).toEqual(["file:rain Rain"]);
    expect(readTermSettings().themeLight).toBe("omher-light");
    expect(themeChoice()?.undo).toHaveLength(1);
    // and it is not told back as the person's own pick
    expect(s.acts.filter((a) => a.act === "pick")).toEqual([]);
  });

  it("takes one applied while omher was closed at its next start", async () => {
    writeTermSettings({ themeDark: "nord" });
    const s = shell({ dark: "file:rain", undo: [{ slot: "dark", id: "file:rain", was: null }] });
    startThemeChoice();
    await s.settled();
    expect(readTermSettings().themeDark).toBe("file:rain");
    undoTheme();
    await s.settled();
    expect(readTermSettings().themeDark).toBe("nord");
    expect(themeChoice()?.undo).toEqual([]);
  });

  it("tells the shell a pick by the person, only when it is another one, and Keep", async () => {
    const s = shell();
    startThemeChoice();
    await s.settled();
    await s.apply("dark", "file:rain");
    writeTermSettings({ fontSize: 15 });
    await s.settled();
    expect(themeChoice()?.undo).toHaveLength(1);
    keepTheme();
    await s.settled();
    expect([themeChoice()?.undo, readTermSettings().themeDark]).toEqual([[], "file:rain"]);
    writeTermSettings({ themeLight: "github-light" });
    await s.settled();
    expect(s.acts.at(-1)).toEqual({ act: "pick", slot: "light", id: "github-light", mode: "dark" });
  });

  it("keeps the person's pick when an answer from before it comes later", async () => {
    const s = shell();
    startThemeChoice();
    await s.settled();
    let go = () => {};
    s.host.choice.mockImplementationOnce(async () => {
      await new Promise<void>((res) => (go = res));
      return { version: 1, dark: "file:rain", light: "omher-light", mode: "dark", undo: [] };
    });
    void s.apply("dark", "file:rain");
    await s.settled();
    writeTermSettings({ themeDark: "dracula" });
    go();
    await s.settled();
    await s.settled();
    expect(readTermSettings().themeDark).toBe("dracula");
    expect(s.file()?.dark).toBe("dracula");
  });

  it("does nothing where there is no shell, and goes on when the shell cannot write", async () => {
    vi.stubGlobal("window", {});
    startThemeChoice();
    expect(themeChoice()).toBeNull();
    const s = shell();
    s.host.choice.mockRejectedValueOnce("cannot be written");
    startThemeChoice();
    await s.settled();
    writeTermSettings({ themeDark: "nord" });
    await s.settled();
    expect(s.file()?.dark).toBe("nord");
  });
});
