// A change to the picked theme's file (theme-files.ts). A theme that is none yet, or one that comes with omher, is not
// changed: the person's own copy is made first and picked, and the change goes there.
import { t } from "../../i18n";
import { themeHost } from "../../sessions/theme-host";
import { onTermSettings, readTermSettings, writeTermSettings, type TermSettings } from "../../sessions/term/settings";
import { addThemeFile, editThemeFile, themeFile, type ThemeFile, type ThemePatch } from "../../sessions/term/theme-files";
import { CUSTOM_THEME_ID, fileThemeId, pickedFile, themeForFile, type TermTheme } from "../../sessions/term/themes";

type Mode = "dark" | "light";
const pickOf = (mode: Mode, s: TermSettings) => (mode === "light" ? s.themeLight : s.themeDark);

/** A name term_themes.rs takes: at most 80 characters (a number may follow), none of them invisible. */
const fileName = (name: string) => [...t("term.fileName", { name: name.replace(/\p{C}/gu, "") })].slice(0, 70).join("").trim();

/** The picture goes along, and then the background that names it. */
async function copyBackground(from: ThemeFile, id: string): Promise<void> {
  const background = from.theme!.background;
  const file = background.type === "image" ? await themeHost()!.putPicture(id, new Uint8Array(await themeHost()!.picture(from.id))) : undefined;
  if (!(await editThemeFile(id, { background: file ? { ...background, type: "image", file } : background }))) throw new Error("no copy");
}

/** The copies on their way, by app theme and the theme they are of: a slider that is dragged asks for one many times.
 *  One that failed half-way keeps its folder, and the next change goes on with it. */
const copies = new Map<string, { id?: string; ready?: Promise<string> }>();
// a half-made one that is picked is the person's from then on
onTermSettings((s) => {
  for (const [of, { id }] of copies) if (id && [s.themeDark, s.themeLight].includes(fileThemeId(id))) copies.delete(of);
});

/** The folder a change to the picked theme goes to. */
export function ownThemeFile(mode: Mode, picked: TermTheme, settings: TermSettings): Promise<string> {
  const file = pickedFile(mode, settings);
  if (file && !file.bundled) return Promise.resolve(file.id);
  const of = `${mode}/${picked.id}`;
  const copy = copies.get(of) ?? {};
  copies.set(of, copy);
  const make = async () => {
    // gone, or the person gave it a background of its own meanwhile: then it is theirs
    if (!copy.id || themeFile(copy.id)?.theme?.background.type !== "none") {
      const made = themeForFile(mode, picked, settings);
      const from = file?.id ?? picked.base?.id ?? picked.id;
      copy.id = await addThemeFile(from === CUSTOM_THEME_ID ? "my-theme" : `my-${from}`, { ...made, name: fileName(made.name), background: { type: "none" } });
    }
    if (file) await copyBackground(file, copy.id);
    // unless another one was picked meanwhile
    if (pickOf(mode, readTermSettings()) === pickOf(mode, settings)) writeTermSettings(mode === "light" ? { themeLight: fileThemeId(copy.id) } : { themeDark: fileThemeId(copy.id) });
    copies.delete(of);
    return copy.id;
  };
  return (copy.ready ??= make().finally(() => {
    copy.ready = undefined;
  }));
}

/** False: it could not be written. `drop`: the picture the person removed. */
export async function editOwnTheme(mode: Mode, picked: TermTheme, settings: TermSettings, patch: ThemePatch, drop?: string): Promise<boolean> {
  try {
    const id = await ownThemeFile(mode, picked, settings);
    const now = themeFile(id)?.theme?.background;
    // a copy has the picture under a name of its own
    const copied = drop && id !== pickedFile(mode, settings)?.id && now?.type === "image" ? now.file : drop;
    return await editThemeFile(id, patch, copied);
  } catch {
    return false;
  }
}
