// A change to the picked theme's file (theme-files.ts). A theme that is none yet, or one that comes with omher, is not
// changed: the person's own copy is made first and picked, and the change goes there.
import { t } from "../../i18n";
import { themeHost } from "../../sessions/theme-host";
import { readTermSettings, writeTermSettings, type TermSettings } from "../../sessions/term/settings";
import { addThemeFile, editThemeFile, type ThemeFile, type ThemePatch } from "../../sessions/term/theme-files";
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

/** The copy on its way: a slider that is dragged asks for it many times. */
let making: { of: string; id: Promise<string> } | null = null;

/** The folder a change to the picked theme goes to. */
export async function ownThemeFile(mode: Mode, picked: TermTheme, settings: TermSettings): Promise<string> {
  const file = pickedFile(mode, settings);
  if (file && !file.bundled) return file.id;
  const of = `${mode}/${picked.id}`;
  if (making?.of === of) return making.id;
  const make = async () => {
    const made = themeForFile(mode, picked, settings);
    const from = file?.id ?? picked.base?.id ?? picked.id;
    const id = await addThemeFile(from === CUSTOM_THEME_ID ? "my-theme" : `my-${from}`, { ...made, name: fileName(made.name), background: { type: "none" } });
    if (file) await copyBackground(file, id);
    // unless another one was picked meanwhile
    if (pickOf(mode, readTermSettings()) === pickOf(mode, settings)) writeTermSettings(mode === "light" ? { themeLight: fileThemeId(id) } : { themeDark: fileThemeId(id) });
    return id;
  };
  const id = make().finally(() => {
    making = null;
  });
  making = { of, id };
  return id;
}

/** False: it could not be written. */
export async function editOwnTheme(mode: Mode, picked: TermTheme, settings: TermSettings, patch: ThemePatch, drop?: string): Promise<boolean> {
  try {
    return await editThemeFile(await ownThemeFile(mode, picked, settings), patch, drop);
  } catch {
    return false;
  }
}
