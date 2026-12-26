# omher terminal themes: the file, and what makes one good

## The file

A theme is a folder `~/.omher/term-themes/<id>/` with `theme.json` (at most 16 KB) and, for a picture, one still PNG or
JPEG beside it (at most 12 MB and 40 megapixels). `<id>`: a-z, 0-9 and `-`, at most 64 characters, equal to `id` in the
file.

```json
{
  "version": 1,
  "id": "harbour-dusk",
  "name": "Harbour Dusk",
  "kind": "dark",
  "author": "generated with <tool> for this theme",
  "license": "CC0-1.0",
  "colors": {
    "foreground": "#dbe4ee", "background": "#0c141d",
    "cursor": "#ffb27a", "cursorAccent": "#0c141d",
    "selectionBackground": "#2b4257", "selectionForeground": "#f2f6fa",
    "black": "#1b2733", "red": "#f0837a", "green": "#7fca9f", "yellow": "#e8c071",
    "blue": "#7fb2e5", "magenta": "#cf9ddb", "cyan": "#74c7cf", "white": "#c5d0dc",
    "brightBlack": "#7d8ea0", "brightRed": "#ffa59c", "brightGreen": "#a2e2bd", "brightYellow": "#f6d797",
    "brightBlue": "#a6cdf5", "brightMagenta": "#e3bdec", "brightCyan": "#9fe0e6", "brightWhite": "#f2f6fa"
  },
  "background": { "type": "gradient", "from": "#16324a", "to": "#5a3040", "angle": 170, "veil": 0.55 }
}
```

- Needed: `version` (1), `id`, `name` (1 to 80 characters), `kind` (`dark` or `light`). Any field not named on this page
  is refused. A colour is `#rrggbb`, nothing else. `border` (the line between split panes) is one more colour.
- `background` is one of:
  - `{"type": "none"}`
  - `{"type": "gradient", "from", "to", "angle": 0 to 360, "veil"}`
  - `{"type": "image", "file": "scene.jpg", "fit": "cover" | "contain" | "tile", "soften": "none" | "light" | "strong", "veil"}`
    where `file` is a bare name in the folder: no path, no address, no link.
- `veil`: 0 to 0.95, how much of `colors.background` lies over the picture or gradient. 0.7 shows 30% of it. omher raises
  it by itself until text reads at 4.5:1. In `check`, `visible.most` is the percent that may show before it does, and
  `visible.every_colour` the percent up to which all sixteen colours pass too: aim just under that one.
- Only when the person asked: `fontFamily`, `fontSize` (9 to 24), `lineHeight` (1 to 2), `cursorStyle` (`block`, `bar`,
  `underline`), `cursorBlink`, `padding` (0 to 24).

## What `check` holds you to

What a person sees, on the background's worst spot: text 4.5:1, dim text 1.8:1, each of the sixteen colours 3:1. On a dark
theme `black` is free, on a light one `white` and `brightWhite` are. The cursor needs 3:1, and the letter under it
(`cursorAccent`) 3:1 on the cursor.

omher moves text that reads below 4.5:1 toward white or black until it does, selected text too, and `check` counts that.
It has two limits. It knows only the mean colour of a picture or gradient, and it never moves the cursor. It is on while
Settings › Terminal › Minimum contrast is High, the default. `check` cannot see that setting, so tell a person who
changed it. A moved colour is a paler one than you chose: give colours that need no lift. Exit 0 passes, 3 has findings, 4 did not measure the picture. `apply`
exits 5 on either and changes nothing.

## What makes it good

- **Name the light first.** Rain at night is wet asphalt with one sign reflected in it, not blue plus pink. Take the
  background from the darkest part of the scene and tint it: neither `#000000` nor a default purple.
- **One accent.** The cursor carries it, and at most one end of the gradient. When everything glows, nothing does.
- **The sixteen are one family.** Give the six hues about the same lightness and tint them toward the scene. Keep red and
  magenta apart, and yellow and green. Each bright colour is its hue, lighter. `brightBlack` is for comments: the
  quietest colour that still passes.
- **`black` is a surface** on a dark theme, a step lighter than the background; so is `white` on a light one, a step
  darker.
- **Text is not pure white.** Tint it a little toward the scene and keep it above 9:1; people read it all day.
- **Selection** is seen at a glance, and the text on it still reads.
- **Gradient:** two neighbouring darks. Opposite hues, such as green to orange, turn to mud where they meet. A veil of 0.4 to 0.7 is usual. Prefer 160 to 200 degrees, with the lighter end at
  the bottom: most text starts at the top left.
- **Light themes** need darker, stronger colours: yellow and cyan fail first.
- **"Transparent"** ("투명하게", "투명도"): omher's window is never see-through, so say that plainly and do not report that it
  became transparent. What there is: a picture or a gradient behind the text, how much of it shows (`veil`; in Settings >
  Terminal, "Picture visibility" or "Gradient visibility") and a blur (`soften`; "Soften"). With a background set,
  "투명도 조정해줘" most likely means how much of it shows. A plain theme has no veil: give it a gradient or a picture
  first, their desktop picture for example.

## Pictures

- **Whose:** the person's own (copy it in, `author` "own photo"); one you generate (`author` names the tool, `license` as
  its terms say); or one with an open license (`author`, and `license` with the page it came from). No film stills, game
  art, logos or strangers' faces, and none whose license you do not know. Put no name of the person in the file unless
  they gave it for that.
- **What works behind text:** landscape, 1600 to 2560 pixels wide, dark for a dark theme, large calm areas, detail low and
  to the right, no lettering in it. Ask a generator for exactly that: "wide, dark, out of focus, empty upper left, no
  text, no people".
- **`soften`:** `light` for a busy picture, `strong` when only its colour and light should stay. A softened picture may
  show more, as single bright points no longer decide.
- When single bright spots hold `visible` down, calm or darken the picture itself; a heavier veil greys all of it.
- Start at `veil` 0.6 to 0.75 and lower it only while `check` passes and the preview stays calm.
- PNG or JPEG in sRGB. Exit 4 on macOS: `sips -s format jpeg -m "/System/Library/ColorSync/Profiles/sRGB Profile.icc" in --out scene.jpg`.
- Exit 4 elsewhere: `magick in -auto-orient -profile "SRGB" -strip scene.jpg`, where SRGB is the system's own sRGB file.
  Windows: `C:\Windows\System32\spool\drivers\color\sRGB Color Space Profile.icm`. Linux: look for `sRGB.icc` or `srgb.icc`
  under `/usr/share/color/icc`. `-profile` has to come before `-strip`: stripped first, the colours stay wrong and
  nothing says so.
