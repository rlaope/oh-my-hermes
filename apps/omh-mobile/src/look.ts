// The language and the theme of the app's own screens: the ones picked in the chat's Settings (apps/omher/src/state/store.ts
// keeps them under this same origin), else the phone's.
import { pickLang, setLang } from "./texts";

/** What the person picked for this phone; everything else the chat keeps belongs to one computer. */
const PICKED = ["omher.lang", "omher.theme", "omher.look"];

/** Before the first render. The colour set and the first theme are in place already (vite.config.ts, omher's look script). */
export function followLook(): void {
  const lang = pickLang(localStorage.getItem("omher.lang"), navigator.languages);
  setLang(lang);
  document.documentElement.lang = lang === "zh" ? "zh-CN" : lang;
  const system = matchMedia("(prefers-color-scheme: light)");
  const apply = () => {
    const theme = localStorage.getItem("omher.theme");
    const light = theme === "light" || (theme !== "dark" && system.matches);
    document.documentElement.dataset.theme = light ? "light" : "dark";
    // the phone's own bars take the page's colour, with icons that show on it
    const [red, green, blue] = (getComputedStyle(document.body).backgroundColor.match(/\d+/g) ?? []).map(Number);
    if (blue !== undefined) window.omhAndroid?.setPageLook?.(red!, green!, blue, light);
  };
  apply();
  system.addEventListener("change", apply);
}

/** The chat page keeps drafts and places in the lists under this app's origin: they belong to one computer. */
export function dropSavedChat(): void {
  const kept = PICKED.map((key) => [key, localStorage.getItem(key)] as const);
  localStorage.clear();
  sessionStorage.clear();
  for (const [key, value] of kept) if (value !== null) localStorage.setItem(key, value);
}
