import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ThemeHost } from "../theme-host";
import { readTermSettings, resetTermSettings, TERM_DEFAULTS, writeTermSettings } from "./settings";
import { addThemeFile, editThemeFile, onThemeFiles, readThemeFiles, resetThemeFiles, themeFile, themeFiles, type FileTheme, type ThemeEntry } from "./theme-files";
import { editOwnTheme } from "../../settings/terminal/own-theme";
import { termLook, termTheme, termThemeById, termThemePick, themeBorder, themeForFile, writeTermLook } from "./themes";

const base = (id: string, more: Partial<FileTheme> = {}): FileTheme => ({ version: 1, id, name: "Night harbour", kind: "dark", background: { type: "none" }, ...more });

/** The shell's side: what is on disk by folder, and an edit from outside. */
function shell() {
  const disk = new Map<string, ThemeEntry>();
  let n = 0;
  let tell = () => {};
  const put = (id: string, theme: FileTheme | null, problem = "theme.json") => {
    const e: ThemeEntry = { id, theme, problems: theme ? [] : [{ field: problem, wrong: "refused", accepted: "valid JSON" }], stamp: String(++n), picture: theme?.background.type === "image" ? `pic-${theme.background.file}` : "", spare: null };
    disk.set(id, structuredClone(e));
    return e;
  };
  const host = {
    read: vi.fn(async () => structuredClone([...disk.values()])),
    onChange: (fn: () => void) => void (tell = fn),
    save: vi.fn(async (theme: FileTheme, stamp: string | null) => {
      const had = disk.get(theme.id);
      if (stamp === null && had) throw "exists";
      if (stamp !== null && had?.stamp !== stamp) throw "changed";
      return structuredClone(put(theme.id, JSON.parse(JSON.stringify(theme)) as FileTheme));
    }),
    picture: vi.fn(async () => new ArrayBuffer(0)),
    pickPicture: async () => null,
    putPicture: vi.fn(async (_id: string) => "p.jpg"),
    choice: async () => ({ version: 1, dark: null, light: null, mode: null, undo: [] }),
  } satisfies ThemeHost;
  vi.stubGlobal("window", { __omherThemeHost: host });
  /** As an agent would: the file, then the watcher. */
  const outside = async (id: string, theme: FileTheme | null) => {
    put(id, theme);
    tell();
    await vi.waitFor(() => expect(host.read.mock.settledResults.at(-1)?.type).toBe("fulfilled"));
    await Promise.resolve();
  };
  return { disk, put, host, outside };
}

beforeEach(() => {
  const kept = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) });
  resetTermSettings();
  resetThemeFiles();
});
afterEach(() => vi.unstubAllGlobals());

const loaded = async (id: string) => {
  themeFiles();
  await vi.waitFor(() => expect(themeFile(id)).toBeDefined());
};

describe("a theme kept as a file", () => {
  it("gives the terminals its colours and its look; what it leaves out stays the person's own", async () => {
    const s = shell();
    s.put("a", base("a", { colors: { background: "#101820", red: "#ff0000", border: "#334455" }, fontSize: 16, cursorBlink: false, background: { type: "image", file: "p.jpg", fit: "tile", soften: "light", veil: 0.7 } }));
    const mine = writeTermSettings({ themeDark: "file:a", padding: 20, fontSize: 11 });
    expect(termTheme("dark", mine)).toBe(termThemeById("omher-dark")!.theme); // not read yet
    expect(termLook("dark", mine)).toBe(mine);
    await loaded("a");
    const th = termThemePick("dark", mine);
    expect(th).toMatchObject({ id: "file:a", name: "Night harbour", theme: { background: "#101820", cursorAccent: "#101820", red: "#ff0000", green: termThemeById("omher-dark")!.theme.green } });
    expect(themeBorder(th.theme)).toBe("#334455");
    expect(termLook("dark", mine)).toEqual({ ...mine, fontSize: 16, cursorBlink: false, background: { type: "image", id: "a", picture: "pic-p.jpg", file: "p.jpg", fit: "tile", soften: "light", veil: 0.7 } });
    // the other app theme is not touched, and the settings hold the id only
    expect(termLook("light", mine)).toBe(mine);
    expect(localStorage.getItem("omher.term")).toContain('"themeDark":"file:a"');
    expect(localStorage.getItem("omher.term")).not.toContain("p.jpg");
  });

  it("is read by nobody who picked no file, and is not there without the shell", () => {
    const s = shell();
    expect(termLook("dark", TERM_DEFAULTS)).toBe(TERM_DEFAULTS);
    expect(termThemePick("dark", TERM_DEFAULTS).id).toBe("omher-dark");
    expect(s.host.read).not.toHaveBeenCalled();
    vi.stubGlobal("window", {});
    expect(termThemePick("dark", { ...TERM_DEFAULTS, themeDark: "file:a" }).id).toBe("omher-dark");
    vi.stubGlobal("window", { __OMHER_RELAY__: "ws://x", __TAURI_INTERNALS__: {} }); // a phone
    expect(termThemePick("light", { ...TERM_DEFAULTS, themeLight: "file:a" }).id).toBe("omher-light");
  });

  it("follows an edit from outside; a broken one keeps the last look and says why", async () => {
    const s = shell();
    s.put("a", base("a", { fontSize: 14 }));
    s.put("never", null);
    writeTermSettings({ themeDark: "file:a" });
    await loaded("a");
    const told = vi.fn();
    const off = onThemeFiles(told);
    const before = themeFile("a");
    const theme = termTheme("dark", readTermSettings());
    await s.outside("a", base("a", { fontSize: 14 }));
    expect(themeFile("a")).toBe(before); // the same content: nobody is told
    expect(told).not.toHaveBeenCalled();
    await s.outside("a", null);
    expect(themeFile("a")).toMatchObject({ theme: { fontSize: 14 }, problems: [{ field: "theme.json" }] });
    expect(termLook("dark", readTermSettings()).fontSize).toBe(14);
    expect(await editThemeFile("a", { fontSize: 20 })).toBe(false); // what is being written is left alone
    expect(s.host.save).not.toHaveBeenCalled();
    await s.outside("a", base("a", { fontSize: 18 }));
    expect(termLook("dark", readTermSettings()).fontSize).toBe(18);
    expect(termTheme("dark", readTermSettings())).toBe(theme); // the same colours: the same object
    expect(themeFile("a")!.problems).toEqual([]);
    expect(themeFile("never")).toMatchObject({ theme: null, problems: [{ accepted: "valid JSON" }] });
    off();
  });

  it("shows a change at once, writes a run of them as few, and keeps what an agent changed meanwhile", async () => {
    const s = shell();
    s.put("a", base("a"));
    await loaded("a");
    const veil = (v: number) => ({ background: { type: "gradient", from: "#000000", to: "#ffffff", angle: 0, veil: v } }) as const;
    const all = [0.1, 0.2, 0.3, 0.4, 0.5].map((v) => editThemeFile("a", veil(v)));
    expect(themeFile("a")!.theme!.background).toEqual(veil(0.5).background);
    expect(await Promise.all(all)).toEqual([true, true, true, true, true]);
    expect(s.host.save).toHaveBeenCalledTimes(2);
    expect(s.disk.get("a")!.theme).toEqual(base("a", veil(0.5)));
    // an agent wrote the file, and the watcher has not said so yet
    s.put("a", base("a", { name: "By an agent" }));
    expect(await editThemeFile("a", { fontSize: 15 })).toBe(true);
    expect(s.disk.get("a")!.theme).toEqual(base("a", { name: "By an agent", fontSize: 15 }));
    // a disk that takes nothing: what is shown is the file again
    s.host.save.mockRejectedValueOnce("theme unavailable");
    expect(await editThemeFile("a", { fontSize: 22 })).toBe(false);
    expect(themeFile("a")).toMatchObject({ theme: { fontSize: 15 }, unsaved: true });
    expect(await editThemeFile("a", { fontSize: 16 })).toBe(true);
    expect(themeFile("a")!.unsaved).toBe(false);
  });

  it("takes a look change where the theme decides it, and the person's settings the rest", async () => {
    const s = shell();
    s.put("a", base("a", { fontSize: 14, fontFamily: "Fira Code" }));
    writeTermSettings({ themeDark: "file:a", fontFamily: "Menlo" });
    await loaded("a");
    writeTermLook({ fontSize: 15, padding: 4 }, "dark");
    writeTermLook({ fontFamily: "" }, "dark"); // emptied: the person's own again
    await vi.waitFor(() => expect(s.disk.get("a")!.theme).toEqual(base("a", { fontSize: 15 })));
    expect(readTermSettings()).toMatchObject({ padding: 4, fontSize: TERM_DEFAULTS.fontSize });
    expect(termLook("dark", readTermSettings())).toMatchObject({ fontSize: 15, fontFamily: "Menlo", padding: 4 });
  });

  it("writes only the colour and the part of the background that changed, on what another writer left there", async () => {
    const s = shell();
    const image = { type: "image", file: "p.jpg", fit: "cover", soften: "none", veil: 0.8 } as const;
    s.put("a", base("a", { colors: { red: "#ff0000", blue: "#0000ff" }, background: image }));
    await loaded("a");
    // an agent changes other parts of the same two objects, and the watcher has not said so yet
    s.put("a", base("a", { colors: { red: "#ff0000", blue: "#00aaff", green: "#00ff00" }, background: { ...image, fit: "tile" } }));
    const colour = editThemeFile("a", { colors: { red: "#aa0000" } });
    const veil = editThemeFile("a", { background: { type: "image", veil: 0.7 } });
    expect(themeFile("a")!.theme).toMatchObject({ colors: { red: "#aa0000", blue: "#0000ff" }, background: { ...image, veil: 0.7 } });
    expect([await colour, await veil]).toEqual([true, true]);
    expect(s.disk.get("a")!.theme).toEqual(base("a", { colors: { red: "#aa0000", blue: "#00aaff", green: "#00ff00" }, background: { ...image, fit: "tile", veil: 0.7 } }));
    // it is a gradient by now: how much of the picture shows means nothing there
    const gradient = { type: "gradient", from: "#000000", to: "#ffffff", angle: 0, veil: 0.9 } as const;
    s.put("a", base("a", { background: gradient }));
    expect(await editThemeFile("a", { background: { type: "image", veil: 0.1 } })).toBe(true);
    expect(s.disk.get("a")!.theme!.background).toEqual(gradient);
    // a picture chosen meanwhile is used all the same
    expect(await editThemeFile("a", { background: { type: "image", file: "new.jpg" } })).toBe(true);
    expect(s.disk.get("a")!.theme!.background).toEqual({ ...image, file: "new.jpg" });
  });

  it("joins changes that wait, colour by colour", async () => {
    const s = shell();
    s.put("a", base("a"));
    await loaded("a");
    const all = (["red", "green", "blue"] as const).map((k) => editThemeFile("a", { colors: { [k]: "#123456" } }));
    expect(await Promise.all(all)).toEqual([true, true, true]);
    expect(s.host.save).toHaveBeenCalledTimes(2);
    expect(s.disk.get("a")!.theme!.colors).toEqual({ red: "#123456", green: "#123456", blue: "#123456" });
  });

  it("is not set back by a reading of the folders that began before a change was written", async () => {
    const s = shell();
    s.put("a", base("a", { fontSize: 14 }));
    await loaded("a");
    const old = structuredClone([...s.disk.values()]);
    let answer = (_: ThemeEntry[]) => {};
    s.host.read.mockImplementationOnce(() => new Promise((res) => (answer = res)));
    const slow = s.outside("a", base("a", { fontSize: 14 }));
    s.disk.set("a", old[0]);
    expect(await editThemeFile("a", { fontSize: 18 })).toBe(true);
    answer(old);
    await slow;
    expect(themeFile("a")!.theme!.fontSize).toBe(18);
  });

  it("keeps a size zoomed past the limits at the limit, as the person's own setting does", async () => {
    const s = shell();
    s.put("a", base("a", { fontSize: 24, lineHeight: 1.2, padding: 4 }));
    writeTermSettings({ themeDark: "file:a" });
    await loaded("a");
    writeTermLook({ fontSize: 25, lineHeight: 9, padding: -3 }, "dark");
    await vi.waitFor(() => expect(s.disk.get("a")!.theme).toEqual(base("a", { fontSize: 24, lineHeight: 2, padding: 0 })));
    writeTermLook({ fontSize: 8 }, "dark");
    await vi.waitFor(() => expect(s.disk.get("a")!.theme!.fontSize).toBe(9));
  });

  it("is made from any theme as it is, under a name that is free", async () => {
    const s = shell();
    await vi.waitFor(() => expect(themeFiles()).toEqual([]));
    const st = writeTermSettings({
      custom: { name: "Imported", colors: { background: "#ffffff", red: "#aa0000" } },
      edits: { dark: { base: "omher-dark", colors: { red: "#ff1111", border: "#222222" } }, light: null },
      themeDark: "edited",
      themeLight: "custom",
    });
    expect(themeForFile("dark", termThemeById("omher-dark")!, st)).toEqual({ name: termThemeById("omher-dark")!.name, kind: "dark", colors: {} });
    expect(themeForFile("dark", termThemePick("dark", st), st)).toMatchObject({ kind: "dark", colors: { red: "#ff1111", border: "#222222" } });
    expect(themeForFile("light", termThemePick("light", st), st)).toEqual({ name: "Imported", kind: "light", colors: { background: "#ffffff", red: "#aa0000" } });
    const add = () => addThemeFile("my-custom", { ...themeForFile("light", termThemePick("light", st), st), background: { type: "none" } });
    expect([await add(), await add()]).toEqual(["my-custom", "my-custom-2"]);
    expect(termTheme("light", { ...st, themeLight: "file:my-custom" })).toEqual(termTheme("light", st));
    expect(s.disk.get("my-custom-2")!.theme!.name).toBe("Imported 2");
    s.host.save.mockRejectedValueOnce("theme unavailable");
    await expect(add()).rejects.toBe("theme unavailable");
  });

  it("every catalog theme makes one that draws the same", async () => {
    shell();
    const { TERM_THEMES, fileTermTheme } = await import("./themes");
    for (const t of TERM_THEMES) {
      const file = { ...themeForFile(t.kind, t, TERM_DEFAULTS), version: 1 as const, id: t.id, background: { type: "none" as const } };
      for (const c of Object.values(file.colors)) expect(c, t.id).toMatch(/^#[0-9a-f]{6}$/i);
      const made = fileTermTheme({ id: t.id, theme: file, picture: "", spare: null, problems: [], unsaved: false, bundled: false })!.theme;
      expect({ ...made, selectionInactiveBackground: 0, cursorAccent: 0 }, t.id).toMatchObject({ ...t.theme, selectionInactiveBackground: 0, cursorAccent: 0 });
    }
  });
});

describe("a theme that comes with omher", () => {
  const image = { type: "image", file: "scene.jpg", fit: "cover", soften: "none", veil: 0.3 } as const;
  const ridge = async () => {
    const s = shell();
    s.disk.set("ridge", { ...s.put("ridge", base("ridge", { name: "Ridge", colors: { background: "#0c1522", selectionBackground: "#2c4562", border: "#334455" }, background: image })), bundled: true });
    await loaded("ridge");
    const mine = writeTermSettings({ themeDark: "file:ridge" });
    return { ...s, mine, edit: (veil: number) => editOwnTheme("dark", termThemePick("dark", mine), mine, { background: { type: "image", veil } }) };
  };

  it("is never written", async () => {
    const { host } = await ridge();
    expect(themeFile("ridge")!.bundled).toBe(true);
    expect(await editThemeFile("ridge", { name: "Other" })).toBe(false);
    expect(host.save).not.toHaveBeenCalled();
  });

  it("is changed in one copy with its picture, however many changes come at once, and the copy is picked when it is whole", async () => {
    const { disk, host, edit } = await ridge();
    const changes = [edit(0.4), edit(0.5), edit(0.6)];
    expect(readTermSettings().themeDark).toBe("file:ridge");
    expect(await Promise.all(changes)).toEqual([true, true, true]);
    expect([...disk.keys()]).toEqual(["ridge", "my-ridge"]);
    expect(host.putPicture).toHaveBeenCalledOnce();
    expect(disk.get("my-ridge")!.theme).toMatchObject({ name: "My Ridge", background: { ...image, file: "p.jpg", veil: 0.6 } });
    // no more than its file says: the shell refuses a colour it has no field for
    expect(disk.get("my-ridge")!.theme!.colors).toEqual({ background: "#0c1522", selectionBackground: "#2c4562", border: "#334455" });
    expect(disk.get("ridge")!.theme!.background).toEqual(image);
    expect(readTermSettings().themeDark).toBe("file:my-ridge");
  });

  it("is copied once for each app theme: the end of one copy does not start the other again", async () => {
    const { disk, host, edit, put } = await ridge();
    disk.set("paper", { ...put("paper", base("paper", { name: "Paper", kind: "light", background: image })), bundled: true });
    await readThemeFiles();
    const mine = writeTermSettings({ themeLight: "file:paper" });
    const light = (veil: number) => editOwnTheme("light", termThemePick("light", mine), mine, { background: { type: "image", veil } });
    let go = (_: string) => {};
    host.putPicture.mockImplementation(async (id: string) => (id === "my-paper" ? new Promise<string>((res) => (go = res)) : "p.jpg"));
    const first = light(0.4);
    expect(await edit(0.4)).toBe(true); // dark ends while light is on its way
    const last = light(0.5);
    await vi.waitFor(() => expect(host.putPicture).toHaveBeenCalledTimes(2));
    go("p.jpg");
    expect(await Promise.all([first, last])).toEqual([true, true]);
    expect([...disk.keys()].sort()).toEqual(["my-paper", "my-ridge", "paper", "ridge"]);
    expect(disk.get("my-paper")!.theme!.background).toMatchObject({ veil: 0.5 });
  });

  it("goes on with a copy whose picture could not be written, and makes no second folder", async () => {
    const { disk, host, edit, outside } = await ridge();
    host.putPicture.mockRejectedValue("theme unavailable");
    for (const veil of [0.4, 0.5, 0.6]) expect(await edit(veil)).toBe(false);
    expect([...disk.keys()]).toEqual(["ridge", "my-ridge"]);
    expect(readTermSettings().themeDark).toBe("file:ridge");
    host.putPicture.mockResolvedValue("p.jpg");
    expect(await edit(0.7)).toBe(true);
    expect([...disk.keys()]).toEqual(["ridge", "my-ridge"]);
    expect(disk.get("my-ridge")!.theme!.background).toEqual({ ...image, file: "p.jpg", veil: 0.7 });
    expect(readTermSettings().themeDark).toBe("file:my-ridge");
    // a half-made one that the person picked is theirs, as it is
    writeTermSettings({ themeDark: "file:ridge" });
    host.putPicture.mockRejectedValueOnce("theme unavailable");
    expect(await edit(0.4)).toBe(false);
    writeTermSettings({ themeDark: "file:my-ridge-2" });
    writeTermSettings({ themeDark: "file:ridge" });
    expect(await edit(0.4)).toBe(true);
    expect(disk.get("my-ridge-2")!.theme!.background).toEqual({ type: "none" });
    expect(readTermSettings().themeDark).toBe("file:my-ridge-3");
    // and so is one that got a background from the person
    writeTermSettings({ themeDark: "file:ridge" });
    host.putPicture.mockRejectedValueOnce("theme unavailable");
    expect(await edit(0.4)).toBe(false);
    const theirs = { type: "gradient", from: "#000000", to: "#111111", angle: 90, veil: 0.5 } as const;
    await outside("my-ridge-4", base("my-ridge-4", { background: theirs }));
    expect(await edit(0.4)).toBe(true);
    expect(disk.get("my-ridge-4")!.theme!.background).toEqual(theirs);
    expect(readTermSettings().themeDark).toBe("file:my-ridge-5");
  });

  it("gives up the picture by the name it has in the copy", async () => {
    const { host, mine } = await ridge();
    expect(await editOwnTheme("dark", termThemePick("dark", mine), mine, { background: { type: "none" } }, "scene.jpg")).toBe(true);
    expect(host.save).toHaveBeenLastCalledWith(expect.objectContaining({ id: "my-ridge", background: { type: "none" } }), expect.any(String), "p.jpg");
  });

  it("lends its look to no folder of the person's by its name", async () => {
    const { outside } = await ridge();
    await outside("ridge", null);
    await vi.waitFor(() => expect(themeFile("ridge")!.problems).toHaveLength(1));
    expect(themeFile("ridge")).toMatchObject({ bundled: false, theme: null, picture: "" });
  });

  it("stays picked when no copy can be made, and a theme picked meanwhile stays too", async () => {
    const { host, edit } = await ridge();
    host.save.mockRejectedValueOnce("theme unavailable");
    expect(await edit(0.4)).toBe(false);
    expect(readTermSettings().themeDark).toBe("file:ridge");
    const late = edit(0.4);
    writeTermSettings({ themeDark: "nord" });
    expect(await late).toBe(true);
    expect(readTermSettings().themeDark).toBe("nord");
  });
});
