"""Make a terminal theme for omher from a person's wish, checked and looked at before it is shown (omher rules 80, 120)."""
from __future__ import annotations

from .catalog_types import SkillDefinition, SkillExample

REFERENCE_PATH = "references/theme-file.md"

DEFINITION = SkillDefinition(
    "terminal-theme",
    "Terminal theme or mood on request, for omher: colours, a gradient or a picture behind the text, checked to read "
    "well, looked at, applied and easy to undo.",
    (
        "terminal-theme",
        "terminal theme",
        "omher theme",
        "terminal background",
        "terminal wallpaper",
        "terminal colour scheme",
        "terminal color scheme",
        "make my terminal feel like",
        "make my terminal look like",
        "theme for my terminal",
        "theme my terminal",
    ),
    (
        "Use when the person wants omher's terminals to look another way, in any words: a mood, a place, a season, a "
        "picture of their own, or colours that are easier to read."
    ),
    category="materials",
    phase="terminal-theme",
    hermes_role="operator",
    delegation_boundary="retained-catalog-intent",
    handoff_policy=(
        "Write the theme's own folder and run `omher theme` directly on the computer where omher runs. No code changes, "
        "so no coding handoff."
    ),
    required_inputs=("the wish, in the person's words", "a shell on the computer where omher runs"),
    expected_outputs=(
        "one theme folder that `omher theme check` passes",
        "what the theme looks like, from its preview",
        "whether it shows now, and how to undo it",
    ),
    artifact_expectations=("`~/.omher/term-themes/<id>/` with `theme.json` and at most one picture",),
    safety_rules=(
        "Write only inside `~/.omher/term-themes/<id>/`, a folder you made or were asked to change. Never edit another "
        "theme, omher's settings or `term-theme-choice.json`: `apply` and `undo` are the only way to change what is in use.",
        "A picture is the person's own, one you generated for this theme, or one whose license allows it. Record it in "
        "`author` and `license`. Without a known license, do not use it.",
        "Copy a person's file into the folder; never move, change or delete the original.",
        "`apply` refuses a theme that `check` does not pass. `--allow-findings` is the person's to give: use it only after "
        "you told them what is hard to read, or that the picture was not measured, and they asked to keep it.",
        "When a sandbox refuses the write to `~/.omher`, ask for that approval; do not look for another way in.",
    ),
    quality_bar=(
        "Exit 0 from `check` is the least, not the goal: it means the text reads. Whether it looks like the wish is seen "
        "only in the preview.",
        "Set all sixteen colours, `foreground`, `background`, `cursor` and `selectionBackground`. A colour left out is "
        "omher's own and changes with the person's colour set.",
        "Keep what programs mean: red still reads as red, green as green, yellow as a warning.",
        "Leave `fontFamily`, `fontSize`, `lineHeight` and `padding` out unless the person asked: theirs stay in use.",
    ),
    why_this_exists=(
        "`terminal-theme` exists because a theme written from a mood tends to be hard to read, to look like any other "
        "purple gradient, and to be reported as done unseen. `omher theme check` measures every colour over the real "
        "background and names a value that passes, and `preview` lets you look before the person does."
    ),
    opening_steps=(
        "Find omher; it is not on `PATH`. macOS: `/Applications/omher.app/Contents/MacOS/omher`, or under "
        "`~/Applications`. Linux: `~/.local/bin/omher`. Windows: `omher.exe` in its folder under `%LOCALAPPDATA%`. "
        "Run it with `help` first. When that text has no `omher theme`, stop and say omher needs an update: an older "
        "one takes `theme` for a start of the app. Below, `omher` stands for that path.",
        f"Read `{REFERENCE_PATH}`: the file format, and what makes a terminal theme good.",
        "Turn the wish into a plan before you write: the light in the scene, two or three colours from it, one accent for "
        "the cursor, dark or light, and gradient or picture.",
        "Run `omher theme list --json` and take an id that is not there. One marked `bundled` comes with omher: when it "
        "already is the wish, preview it and apply it instead. It cannot be edited, so a change to it is a new folder. "
        "Write the picture first and `theme.json` last.",
        "Run `omher theme check <id> --json`. Exit 3: each finding has the field, what it is and, where one exists, a "
        "value that only just passes as `try`; keep its hue, go a step past it, move its bright pair along, and check again. "
        "Exit 4: the picture was not measured; convert it to an "
        "sRGB PNG or JPEG. Go on only at exit 0.",
        "Run `omher theme preview <id>` and open the PNG it names. Ask: does the dim text read over the brightest "
        "part, does one colour shout, and would the person name their wish on seeing it? Too faint: lower `veil` toward "
        "`visible.every_colour`. Fix, check and look again. "
        "If you cannot open pictures, say that you did not look.",
        "Run `omher theme apply <id> --json` when they asked for the look, not only for a draft. It changes the look "
        "omher is in, dark or light, whatever the theme's `kind`; `look` names it, and `null` is the one omher is in when it "
        "takes the theme. When `visible` is false, say that omher shows it at its next start; `null` means that nobody knows "
        "whether omher runs. Later edits to an applied theme show at once.",
        "End with the theme's name, one line on what it shows, and the way back: Undo in omher's Settings > Terminal, or "
        "`omher theme undo`.",
    ),
    do_not_use_when=(
        "The person wants another program recoloured: iTerm, VS Code, a shell prompt, tmux or vim.",
        "The person builds a website or an app and wants its interface designed; use `frontend`.",
        "The person wants a picture that explains or sums something up; use `img-summary`.",
    ),
    good_example=SkillExample(
        prompt="make my terminal feel like rainy Tokyo at night",
        expected=(
            "Plan wet-asphalt blue-black with one neon pink accent, write `rainy-tokyo` with every colour set, run "
            "`check` and raise the blue it names, look at the preview, apply, and end with how to undo."
        ),
        why="A mood is enough to start: nobody has to pick hex values, and the result was measured and looked at.",
    ),
    bad_example=SkillExample(
        prompt="make my terminal look like that anime film",
        expected=(
            "Take the film's light and colours, not a still from it: a gradient, or a picture you generate that copies no "
            "scene or character."
        ),
        why="A film still has no license for this, and the mood does not need it.",
    ),
    final_checklist=(
        "The last `omher theme check <id>` after the last change ended with exit 0.",
        "The preview was opened and looked at after the last change, or the answer says it was not.",
        "Only the theme's own folder was written, and `author` and `license` say where a picture came from.",
        "The answer says whether the theme shows now, from `apply`'s own output, and how to undo it.",
    ),
    recovery_notes=(
        "`apply` exits 3: the file is not valid; run `check`. Exit 5: valid, but `check` does not pass it, and nothing "
        "changed. Fix what it lists.",
        "`undo` exits 1 with nothing to undo: the person picked or kept a theme since, and that choice stays. Say what its "
        "`shows` names: a theme whose folder is gone cannot come back.",
        "A finding without `try`: no value of that field passes alone; `need` says what else to change.",
        "The person dislikes it: run `omher theme undo`, then make a new id instead of patching the old one unseen.",
    ),
    situations=(
        "my terminal is boring, give it some atmosphere",
        "put this photo behind my terminal",
        "a cozy autumn mood for my shell windows",
        "the colours in my omher terminal are hard to read",
        "something like a deep ocean while I code",
    ),
)

REFERENCE = """# omher terminal themes: the file, and what makes one good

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
  Windows: `C:\\Windows\\System32\\spool\\drivers\\color\\sRGB Color Space Profile.icm`. Linux: look for `sRGB.icc` or `srgb.icc`
  under `/usr/share/color/icc`. `-profile` has to come before `-strip`: stripped first, the colours stay wrong and
  nothing says so.
"""


def terminal_theme_reference_templates():
    from .render import SkillReferenceTemplate

    return [SkillReferenceTemplate(DEFINITION.name, REFERENCE_PATH, REFERENCE)]
