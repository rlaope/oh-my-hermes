import { expect, it } from "vitest";
import rows from "./themes.vectors.json";
import { TERM_DEFAULTS } from "./settings";
import { TERM_THEMES, themeForFile } from "./themes";

// `omher theme check` is tested over these rows (theme_check.rs), so a new or changed theme has to be in them
it("themes.vectors.json has every theme omher ships, with its colours", () => {
  const shipped = TERM_THEMES.map((t) => ({ id: t.id, kind: t.kind, colors: themeForFile(t.kind, t, TERM_DEFAULTS).colors ?? {} }));
  expect(rows.slice(0, shipped.length).map(({ id, kind, colors }) => ({ id, kind, colors }))).toEqual(shipped);
});
