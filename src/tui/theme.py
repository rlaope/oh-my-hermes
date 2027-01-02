"""The OMH TUI's colours, by role, from the same palettes `omh theme` ships.

Every renderer asks for a role (`theme.muted`, `theme.tool`, `theme.diff_add`,
`theme.syntax_keyword`) instead of a colour, so a palette change is one lookup
and no renderer knows a hex value. The palettes are the shipped skin files
read through `skin_pack.skin_colors`; a key a palette lacks falls back to the
default palette's value, so a partial skin still paints every role. Keywords
are bold and comments italic as well as coloured, so the `mono` palette, whose
keyword and text colours nearly match, still tells them apart.

The terminal's background decides the rest. Body text (`text`, `user`, the
reply) and a tool call's name (`tool`, bold) have no colour of their own: they
are the terminal's default foreground, which is readable on whatever
background the person chose. Every other role is measured against that background
(`build_theme(skin, background)`: the colour the terminal reported, or the
palette's status-bar background, the dark stand-in, when it reported none).
While the living wallpaper shows (`wallpaper`), the background is the launch look's own
(`LogoPalette.ground`, `look_ground`), set on the terminal with OSC 11, and the roles are measured against that.
A role a person reads as text reaches WCAG's 4.5:1 (`TEXT_ROLES`); a role
drawn only as a glyph or an edge (`dim`, the composer rule and prompt mark)
reaches the 3:1 a graphical mark needs. Each starts from the palette's own
colour and only moves toward the ink (the palette's `banner_text` on a dark
background, black on a light one) as far as that takes, so a palette that
already clears the background keeps its colour. On a light background the
diff bands are tints of the palette's word colours over the background, so
the default foreground stays readable on them; a dark diff band names its own
text colour (`banner_text`), since the dark it assumes may be a guess. `dim` is
for decoration glyphs; words go on `muted` or `hint`.

Hue is kept for what it says (owner's pick of 2026-10-22, the rail with kind
colours), so the transcript's words are neutral grey: a call's arguments on
`muted`, the dimmer duration and what it printed on `faint` (and `hint`), its
glyphs on `dim`, each lifted from a fixed neutral grey (`NEUTRAL_GREYS`) toward
white or black only as far as its floor takes. The chrome around them is the
launch look's (owner's pick of 2026-10-29, `with_launch_look`, the roles in
`LOOK_ROLES`): the composer's rules and every frame drawn in `rule` take the
look's card-edge colour, and a tool call's rail and the working row's spinner
(`accent`) its label colour, each lifted to 3:1. State is hue: `running`, a running call and everything that says a
turn or an agent is running, is the owner's approved blue (`RUNNING_BLUE`,
lifted to 4.5:1), `ok` green and `error` red; nothing else is drawn in it. What only needs to stand out without a
state (a key, a question's mark, a list bullet, a diff hunk) is bold in the
terminal's foreground (`user`) or grey (`muted`). The palette's own accent
is the banner title's alone (`brand`). A call's name is
drawn in its tool family's hue (`kinds`, in `KIND_FAMILIES` order, from
`KIND_HUES`), kept clear of every state hue, and a `/name` that resolves to a
command or skill takes the skill hue, bold (`slash`). A finished subagent's
`@handle` takes a hue of its own (`agents`, from `AGENT_HUES`, `agent_style`),
also clear of every state hue.

Outcomes sit on bands (`ok_band` behind what the person allowed,
`error_band` behind a denial or a failure): light tints of the palette's diff
colours on a light background, its dark diff colours on a dark one (on a
dark scene look's ground, its word colours held to their hue and moved onto
the ground, `DARK_SCENE_BAND_SHARE`), and none when no background was
reported. What is drawn on a band takes
`on_band(theme, band)`, the roles measured against that band, so its words
reach 4.5:1 and its marks 3:1 on it.

The delegation view's edges step through a gradient (`dag_edges`, from the
top of the drawing to the bottom): the palette's `dag_edge_start`,
`dag_edge_mid` and `dag_edge_end` when it names them, else the violet, indigo
and blue of `DAG_EDGE_STOPS`. Each step is a graphical mark, so it is lifted to
3:1 like `dim`: toward black on a light background, toward the palette's light
ink on a dark one, never the other way. `dag_words` are the same steps lifted
to 4.5:1, for the words a box draws in its state's hue (its title and status).

The pager's footer sits on a bar of its own (`status`): the palette's
status-bar background on a dark terminal or one that reported none, the
prompt band's colour on a dark scene look's ground (`with_launch_look`), and
on a light one a light tint of that colour (`LIGHT_STATUS_SHARE`), so the bar
belongs to a light screen instead of being a dark band across it. Its words
are measured against that bar instead of the terminal's background. The
menus (`menu`, `menu_current`: the completion menu, the pickers, choice
prompts, the agent list, the delegation view and the bot board) have no bar
and no fill (owner's pick of 2026-10-27, Claude Code's look): a row ends where
its words do on every background, so a highlight is a pointer (`❯`) and the
highlighted row's name bold in the skill hue (`menu_current`, the `slash`
colour, so a command reads the same in the menu and in the composer), with
every other row in the terminal's foreground (`menu`) and its details on
`muted`. An
approval's choices are the exception: the highlighted one is bold in its tone
on a band of that tone (`pick_error`, `pick_ok`, `pick_warn`, `pick_muted`),
since allowing and denying must not look alike at a glance. The
info line under the composer has
no bar: their words and marks are measured against the terminal's background
like any transcript row.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from functools import lru_cache
import hashlib

from ..skin_pack import (
    SkinTheme,
    default_theme,
    hex_to_rgb,
    logo_from_text,
    skin_colors,
    skin_logo,
    skin_payload,
    theme_for_name,
    theme_for_skin_name,
)
from .escapes import strip_escapes
from .style import COLOR_256, NO_COLOR, TRUECOLOR, Line, Span, Style

TEXT_CONTRAST = 4.5  # WCAG 2 body text
EDGE_CONTRAST = 3.0  # WCAG 2 non-text: a rule, an edge, a secondary mark
_LIFT_STEPS = 20
BLACK = "#000000"
WHITE = "#FFFFFF"
# The background a forced light theme is measured against when the terminal reported none that is light.
LIGHT_STAND_IN = WHITE
# How far a light background's diff tint moves from the word colour toward the background: the line band and the
# word band inside it.
LIGHT_BAND_SHARE = 0.82
LIGHT_WORD_BAND_SHARE = 0.62
# A light background's status bar: the palette's status-bar colour moved this far toward the background.
LIGHT_STATUS_SHARE = 0.85
# On a dark scene look's ground (`with_launch_look`, `scene`): how far each diff and outcome band moves from the
# palette's word colour toward the ground, in OKLCH lightness and chroma with the word's hue held. A plain RGB mix
# greys a red out on aurora's teal and a green on violet's plum. At 0.8 every band clears 1.25:1 against every
# scene ground (about the default look's own bands), and the palette's light ink 7:1 on it.
DARK_SCENE_BAND_SHARE = 0.8
# The OKLCH chroma under which a colour counts as grey for `_hue_held`: an exact grey such as #808080 comes out of
# OKLab at about 1e-8, not 0, and scaling that noise would give it a random hue.
ACHROMATIC_CHROMA = 1e-4
# An approval's highlighted choice: its tone moved this far toward the background for the band behind it (on a dark
# background, on a light one), so the band is the tone's tint and the tone itself, lifted, still reads on it. On a
# light background 0.85 left an amber band at 1.08:1, too close to the background to see.
PICK_BAND_SHARE = (0.72, 0.78)
# The delegation view's edge gradient, top to bottom, for a palette that names none of these tokens.
DAG_EDGE_STOPS = {"dag_edge_start": "#8B5CF6", "dag_edge_mid": "#6366F1", "dag_edge_end": "#3B82F6"}
DAG_EDGE_STEPS = 9  # an odd count, so the middle stop is a step of its own
# The roles a person reads as text: each reaches TEXT_CONTRAST against the background. `text`, `user` and `tool`
# are not here because they are the terminal's own foreground.
TEXT_ROLES = (
    "running", "label", "ok", "warn", "error", "thinking", "heading", "code", "link", "quote",
    "syntax_keyword", "syntax_string", "syntax_number", "syntax_comment", "hint", "muted", "faint", "mode_accept",
    "mode_plan", "brand", "slash", "background_word",
)
# The roles drawn only as a glyph or an edge: each reaches EDGE_CONTRAST.
GLYPH_ROLES = ("dim", "rule", "prompt", "accent")
# The transcript's neutral greys, (on a dark background, on a light one): a call's arguments (`muted`), the dimmer
# words under and beside it (`faint`, `hint`, thinking), and its glyphs and the composer's rules (`dim`, `rule`).
NEUTRAL_GREYS = {"muted": ("#9198A1", "#59636E"), "faint": ("#7D8590", "#6E7781"), "glyph": ("#545D68", "#8C959F")}
# The running state's blue (on a dark background, on a light one), the owner's approved shade of 2026-10-22: its own
# colour, apart from the delegation view's edge gradient, which keeps its stops.
RUNNING_BLUE = ("#58A6FF", "#2374C9")
# The tool families a call's name is coloured by, and each family's hue (on a dark background, on a light one).
# Each keeps 23 degrees of OKLCH hue or more from the state hues (running blue, failed red, done green), the
# banner's turquoise and the delegation view's selected violet; tests/test_tui_rail_kinds.py holds each to 4.5:1.
KIND_FAMILIES = ("skill", "shell", "file", "web", "dag")
KIND_HUES = {
    "skill": ("#D58CF0", "#9E58B8"), "shell": ("#E3B341", "#996C00"), "file": ("#F8A87E", "#AB6239"),
    "web": ("#C5DE70", "#687C00"), "dag": ("#F778BA", "#BF4588"),
}
# A subagent's handle (`@<node id>`) in its briefing (`transcript.AgentDoneBlock`), after Claude Code's coloured
# `@teammate`: one of these hues (on a dark background, on a light one), picked by the node's place in its run's
# definition order (`agent_style`), so the first seven nodes of a run differ and an agent keeps its colour on every
# row, every redraw, in `/history` and after a resume; a handle with no such place by a stable hash. At OKLCH 60,
# 95, 175, 210, 285, 315 and 345 degrees, each keeps 23 degrees or more from every skin's state hues (failed red 10.4
# to 25.2, done green 128 to 147, running blue 253) and 29.5 or more from the next; built at one lightness and chroma
# per side, so none stands out, and lifted to 4.5:1 as the kinds are.
AGENT_HUES = (
    ("#F6AB6B", "#9A5505"), ("#D6BD5C", "#7F6700"), ("#59D7B9", "#007E65"), ("#47D2E8", "#007A8F"),
    ("#B6B3FF", "#635DAB"), ("#DBA6F3", "#835198"), ("#F59ECF", "#984979"),
)
# The aura a `dag-ulw` in the composer takes (`aura`, `aura_glint`): violet, magenta, pink and lavender (on a dark
# background, on a light one), stepped over `AURA_STEPS` across the word and across each rule, and the same steps
# mixed `AURA_GLINT_SHARE` of the way toward a near-white lavender (a deep violet on a light background) for the
# band that sweeps through them.
AURA_STOPS = (("#A77BFF", "#6F3FD6"), ("#D95FE8", "#A3249E"), ("#FF7AB6", "#C2366F"), ("#CDB8FF", "#7354C2"))
AURA_STEPS = 8
AURA_GLINT = ("#F6F0FF", "#2E1470")
# Agents moves from cyan through electric blue. Persistent loops from emerald through mint.
AGENTS_AURA_STOPS = (("#2ED8FA", "#007590"), ("#3BAEFF", "#006CAB"), ("#5389FF", "#264DD0"), ("#84DDFF", "#006582"))
AGENTS_AURA_GLINT = ("#E2F8FF", "#06204E")
PERSISTENT_AURA_STOPS = (("#09BC81", "#006347"), ("#22DF8A", "#00814B"), ("#82F1BF", "#00735B"), ("#10C69A", "#005747"))
PERSISTENT_AURA_GLINT = ("#E1FFF3", "#002919")
AURA_GLINT_SHARE = 0.7
# The least contrast between a step and its band colour, once both are lifted, at which the band still shows. On a
# mid-grey background the lift pulls both to the same ink: the aura is then the still look `NO_COLOR` gets, a bold
# token and heavy rules in the rule colour, and nothing ticks for it (`aura_moves`).
AURA_GLINT_MIN_CONTRAST = 1.15
# The tool families a call's name is coloured by (`Theme.kinds`, in `KIND_FAMILIES` order); a name in none
# keeps the terminal's foreground, bold. Hermes' browser tools all start `browser_`.
TOOL_FAMILIES = {
    "skill": frozenset({"skill_view", "skills_list", "skill_manage", "tool_describe", "tool_search", "tool_call",
                        "todo_list", "memory", "clarify", "session_search"}),
    "shell": frozenset({"terminal", "process", "execute_code"}),
    "file": frozenset({"read_file", "write_file", "patch", "search_files"}),
    "web": frozenset({"web_search", "web_extract"}),
    "dag": frozenset({"delegate_task", "omh_dag"}),
}


# The launch looks (`launch_card`), in the order the /theme picker lists them; the first is the default. Each is the
# block logo's colouring and the card's three colours, on a dark background and on a light one (the same hues at a
# lower OKLCH lightness, rather than the dark set mixed toward black, which greys a tint out). They are OMH's own:
# the skin's `banner_*` keys, which Hermes' own banner reads, stay as the skin file has them.
LAUNCH_PRESETS = ("spectrum", "violet", "gold", "graphite", "sakura", "moonlit", "aurora", "ember", "kanagawa-wave",
                  "desktop-navy")
DEFAULT_LAUNCH = LAUNCH_PRESETS[0]
# The roles a launch look owns beyond the logo and the card (`with_launch_look`): the composer's rules and every frame
# in `rule` (its card-edge colour), a tool call's rail and the working row's spinner (`accent`, its label colour), a
# sent prompt's band (`with_prompt_band`) and a catch row (`with_catch_colours`). Body text, the
# neutral greys, the state colours (`running`, `ok`, `warn`, `error`), the kind hues and the skin's own roles
# (`brand`, `heading`, syntax, diff) keep the skin's hues, so a look never changes what a colour says. Only where a
# band is drawn moves: on a dark scene look's ground the diff and outcome bands are the skin's diff hues set onto the
# look (`DARK_SCENE_BAND_SHARE`), and the pager's footer bar (`status`) takes the prompt band's colour.
LOOK_ROLES = ("rule", "accent", "prompt_band", "catch_mark", "catch_words")


@dataclass(frozen=True)
class LogoPalette:
    """One launch look's colours: the logo's (a ramp per row, a sweep across the columns, or graphite's grey OH-MY-,
    white HERMES and coloured hyphens), then the card's title (`brand`), labels and edges."""

    brand: str
    label: str
    edge: str
    faces: tuple[str, ...] = ()  # one colour per logo row, top first
    sweep: tuple[str, ...] = ()  # stops across the logo's columns, left first
    greys: tuple[str, ...] = ()  # graphite: OH-MY-, per row
    whites: tuple[str, ...] = ()  # graphite: HERMES, per row
    spark: str = ""  # graphite: the two hyphens
    ground: str = ""  # the terminal's background while the living wallpaper shows (`wallpaper`, set with OSC 11)


LAUNCH_PALETTES: dict[str, tuple[LogoPalette, LogoPalette]] = {
    "spectrum": (
        # Its edge, the composer's rules and the card's frames: a muted violet (owner, 2026-11-02), not grey. Its label,
        # a tool call's rail and the working row's spinner: a soft violet (owner, 2026-11-21), no longer the orange.
        LogoPalette("#F778BA", "#B79CFF", "#6E5A9E",
                    sweep=tuple(KIND_HUES[kind][0] for kind in ("skill", "dag", "file", "shell", "web")),
                    ground="#18162B"),
        # The kind hues' light column ends in an olive lime (#687C00); the sweep's own light stops keep each hue's
        # chroma instead, the lime at OKLCH 132 degrees.
        LogoPalette("#B53C80", "#6B3FD0", "#9A8BC4", sweep=("#974BB2", "#B53C80", "#BF4306", "#986600", "#4E8302"),
                    ground="#F4F1FB"),
    ),
    "violet": (
        LogoPalette("#CAB6FF", "#D7A3FF", "#766194",
                    faces=("#EDE9FF", "#D9CBFF", "#C6ABFF", "#BB91FB", "#C676E7", "#DE68C4"), ground="#191329"),
        LogoPalette("#7447C8", "#8A3FD1", "#9A8AB4",
                    faces=("#7447C8", "#8843C0", "#9940B6", "#A93CA8", "#B73A98", "#C33887"), ground="#F7F4FF"),
    ),
    "gold": (
        LogoPalette("#FFD780", "#EBC16D", "#856C43",
                    faces=("#FFF3C7", "#FFE5A3", "#FFD47D", "#EBC16D", "#DFA442", "#CE8628"), ground="#18140F"),
        LogoPalette("#9A6700", "#925D00", "#A08A5C",
                    faces=("#A77601", "#A06E05", "#996502", "#925D00", "#8B5505", "#844E04"), ground="#FDF8EC"),
    ),
    "graphite": (
        LogoPalette("#F0F6FC", "#C2C8CE", "#4C5965",
                    greys=("#9198A1", "#878E97", "#7D8590", "#737B86", "#6A717C", "#636A74"),
                    whites=("#F0F6FC", "#E3E9EF", "#D3D9DF", "#C2C8CE", "#B1B8BF", "#A2A9B0"), spark="#4EDBD1",
                    ground="#101419"),
        LogoPalette("#1F2328", "#464B50", "#8C959F",
                    greys=("#7C8186", "#767B80", "#70757A", "#6A6F74", "#65696F", "#5F6469"),
                    whites=("#202429", "#2D3135", "#393E42", "#464B50", "#54595E", "#62676C"), spark="#008A8D",
                    ground="#F5F7F9"),
    ),
    # Anime pastel: soft pink into sky blue and cream, at a high OKLCH lightness; the rails sky blue.
    "sakura": (
        LogoPalette("#FFB1CD", "#91D4FF", "#855C72", sweep=("#FF96B9", "#FFC4DB", "#ADD5FF", "#9FE6F1", "#FFE7B8"),
                    ground="#211622"),
        LogoPalette("#C1587D", "#087AAF", "#C69EAC", sweep=("#C85E83", "#9F69A7", "#297AB6", "#2286A7", "#A38951"),
                    ground="#FFF2F5"),
    ),
    # A moonlit night: pale moonlight yellow over silver into deep navy, the card's edge (and so the prompt band) navy.
    "moonlit": (
        LogoPalette("#DFE7FF", "#F7E8AD", "#526695",
                    faces=("#FFF3B5", "#D6E7F8", "#C0CBDF", "#9CAED5", "#7D93CD", "#677CC2"), ground="#101931"),
        LogoPalette("#535E6F", "#334889", "#8B98B8",
                    faces=("#91772A", "#576574", "#4B5B77", "#3E517F", "#2E4282", "#26357B"), ground="#F0F4FF"),
    ),
    # Aurora: emerald and teal into violet across the columns; the rails teal, so no chrome reads as the done green.
    "aurora": (
        LogoPalette("#BEA6FF", "#6FE4D1", "#306E6C", sweep=("#70F0AC", "#51E4BF", "#52D9DB", "#80B7FF", "#BC91FF"),
                    ground="#081F21"),
        LogoPalette("#7145B5", "#0E7A6D", "#73ABA3", sweep=("#108846", "#0C7E65", "#00787D", "#3860AC", "#7541B8"),
                    ground="#ECFAF6"),
    ),
    # Ember: amber at the top through orange to crimson; the rails orange, between the warning amber and failure red.
    "ember": (
        LogoPalette("#FFBB81", "#FF9461", "#935043",
                    faces=("#FFD19B", "#FFAC64", "#FF8642", "#FF6741", "#FA5149", "#DE4051"), ground="#21120F"),
        LogoPalette("#B3260E", "#B54900", "#CB8D7D",
                    faces=("#A96000", "#B44A00", "#B83300", "#B31609", "#A9001A", "#9A0027"), ground="#FFF2EA"),
    ),
    # Kanagawa Wave: indigo and spring teal sweeping into violet and wave red; rules chrome on sumi-ink and lotus white.
    # Its Wave (dark) and Lotus (light) colours are rebelot/kanagawa.nvim's (MIT, Copyright (c) 2021 Tommaso Laurenzi).
    "kanagawa-wave": (
        LogoPalette("#7E9CD8", "#957FB8", "#54546D",
                    sweep=("#7AA89F", "#7E9CD8", "#957FB8", "#E46876"), ground="#1F1F28"),
        LogoPalette("#4D699B", "#624C83", "#716E61",
                    sweep=("#4E736B", "#4D699B", "#624C83", "#C84053"), ground="#F2ECBC"),
    ),
    # Hermes Desktop's redesigned shell: its white ink sweeping into the brand blue across the logo, on its canvas
    # navy; the rails the blue's ink, the edges a navy blue. On a light terminal, navy ink into the brand blue on a
    # faintly blue white. The navy (#0B0B24), the white (#F2F2F2), the blue's ink (#8585FF) and the brand blue
    # (#0000F2) are that shell's primitives (raw.css in NousResearch/hermes-agent's desktop app, MIT, Copyright (c)
    # 2025 Nous Research); the sweep's other steps, the edges and the light ground are OMH's own. The dark edge and
    # the sweep's last step are a saturated blue, not a greyer navy: moonlit is white into blue on navy as well, and
    # with a greyer pair the two looks measured nearer than the floor the looks keep between them.
    "desktop-navy": (
        LogoPalette("#F2F2F2", "#8585FF", "#4444CC",
                    sweep=("#F2F2F2", "#C4C4FF", "#9D9DFF", "#8585FF", "#5252F5"), ground="#0B0B24"),
        LogoPalette("#0B0B24", "#0000F2", "#9C9CCB",
                    sweep=("#0B0B24", "#111170", "#0000C4", "#0000F2", "#4747F5"), ground="#F1F1F9"),
    ),
}
# A sent prompt's band: the launch look's card-edge colour moved this far toward the background (on a dark one, on a
# light one), so the band is that look's tint at about 1.2-1.5:1 against the background.
PROMPT_BAND_SHARE = (0.6, 0.8)
# How far the background-process row's `background` word moves from `label` toward the background (owner, 2026-10-28:
# a little darker than the label); it is lifted back to TEXT_CONTRAST where that takes it below.
BACKGROUND_WORD_SHARE = 0.18
# The TUI's pixel wordmark. A coloured cell fills its whole area. If SGR is stripped, the same
# one-column ASCII characters still draw the letters. Dashes mark the two accents in Graphite.
LOGO_BLOCK = "#"
_WIDE_LOGO = (
    " ######   ##   ##      ###   ###  ##    ##      ##   ##  ######  ######   ###   ###  ######   ######",
    "##    ##  ##   ##      #### ####   ##  ##       ##   ##  ##      ##   ##  #### ####  ##      ##",
    "##    ##  ####### ---- ## ### ##    ####   ---- #######  #####   ######   ## ### ##  #####    #####",
    "##    ##  ##   ##      ##  #  ##     ##         ##   ##  ##      ##  ##   ##  #  ##  ##           ##",
    " ######   ##   ##      ##     ##     ##         ##   ##  ######  ##   ##  ##     ##  ######  ######",
)
_COMPACT_LOGO = (
    " ####  ##  ##     ##   ## ##  ##     ##  ## ##### #####  ##   ## #####  #####",
    "##  ## ##  ##     ### ### ##  ##     ##  ## ##    ##  ## ### ### ##    ##",
    "##  ## ###### --- #######  ####  --- ###### ####  #####  ####### ####   ####",
    "##  ## ##  ##     ## # ##   ##       ##  ## ##    ## ##  ## # ## ##        ##",
    " ####  ##  ##     ##   ##   ##       ##  ## ##### ##  ## ##   ## ##### #####",
)
LOGO_SWEEP_SHADE = {0: (WHITE, 0.18), 1: (WHITE, 0.08), 3: (BLACK, 0.06), 4: (BLACK, 0.12)}


@dataclass(frozen=True)
class Theme:
    name: str
    text: Style
    dim: Style
    running: Style  # a running call, turn or agent, in the approved blue (`RUNNING_BLUE`), and nothing else
    label: Style
    ok: Style
    warn: Style
    error: Style
    tool: Style
    thinking: Style
    rule: Style
    prompt: Style
    user: Style  # bold in the terminal's own foreground: a key, a question's mark, what stands out without a state
    heading: Style
    code: Style
    link: Style
    quote: Style
    diff_add: Style
    diff_add_word: Style
    diff_remove: Style
    diff_remove_word: Style
    syntax_keyword: Style
    syntax_string: Style
    syntax_number: Style
    syntax_comment: Style
    status: Style
    menu: Style  # a menu or picker row's name, unhighlighted: the terminal's foreground, no fill
    menu_current: Style  # the highlighted row's pointer and name: bold in the skill hue (`slash`), no fill
    hint: Style
    muted: Style
    mode_accept: Style
    mode_plan: Style
    ok_band: Style  # behind what the person allowed (an approval)
    error_band: Style  # behind a denial or a failure: a denied approval, a failed tool row and its lines, an error notice
    dag_edges: tuple[Style, ...]  # the delegation view's edges, top layer to bottom (`DAG_EDGE_STEPS` of them)
    dag_words: tuple[Style, ...]  # the same steps lifted to TEXT_CONTRAST: a box's title and status words
    faint: Style  # a call's duration and what it printed, dimmer than its arguments on `muted`
    brand: Style  # the banner's title, bold: the palette's accent, which no other role uses
    kinds: tuple[Style, ...]  # a call's name, bold, in its tool family's hue, in `KIND_FAMILIES` order
    slash: Style  # a `/name` that resolves to a command or skill, bold, in the composer and your prompt's rows
    background_word: Style  # the background-process row's `background` and spinner: bold, `label` a step dimmer
    aura: tuple[Style, ...] = ()  # a `dag-ulw` in the composer and the rules around it, bold, `AURA_STOPS` stepped
    aura_glint: tuple[Style, ...] = ()  # the same steps toward `AURA_GLINT`: the band that sweeps through them
    agents: tuple[Style, ...] = ()  # a subagent's handle, bold, in one of `AGENT_HUES` (`agent_style`)
    prompt_band: Style = Style()  # behind a prompt you sent, edge to edge (`with_prompt_band`); none until set
    catch_mark: tuple[Style, ...] = ()  # a catch row's `✦ OMH`, cell by cell, bold, through the launch look's logo
    catch_words: Style = Style()  # what a catch row says: the launch look's label colour (`with_catch_colours`);
    # `build_theme` sets both from the default launch look, so no built theme leaves them unpainted
    accent: Style = Style()  # a tool call's rail (but a failed or denied one's) and the working row's spinner: the
    # launch look's label colour lifted to 3:1 (`with_launch_look`); `build_theme` paints it from the default look
    look: str = DEFAULT_LAUNCH  # the launch look the look's roles (`LOOK_ROLES`) are from, kept by `on_band`
    # An approval's highlighted choice, bold in its tone (deny `error`, an allow `ok`, always `warn`, the tell row
    # `muted`) on a band of that tone mixed into the background (`PICK_BAND_SHARE`); no band when no background was
    # reported. `build_theme` paints all four.
    pick_error: Style = Style()
    pick_ok: Style = Style()
    pick_warn: Style = Style()
    pick_muted: Style = Style()
    agents_aura: tuple[Style, ...] = ()
    agents_aura_glint: tuple[Style, ...] = ()
    persistent_aura: tuple[Style, ...] = ()
    persistent_aura_glint: tuple[Style, ...] = ()


_AURA_ROLES = {
    "dag": ("aura", "aura_glint"),
    "agents": ("agents_aura", "agents_aura_glint"),
    "persistent": ("persistent_aura", "persistent_aura_glint"),
}
_Aura = tuple[tuple[Style, ...], tuple[Style, ...]]


def workflow_aura(theme: Theme, kind: str) -> _Aura:
    """The precomputed word and glint styles for a workflow, empty for ordinary text."""
    names = _AURA_ROLES.get(kind)
    return (getattr(theme, names[0]), getattr(theme, names[1])) if names else ((), ())


def aura_moves(theme: Theme, kind: str = "dag") -> bool:
    """Whether this workflow's band is visible in the theme. The app also checks motion and terminal depth."""
    base, _ = workflow_aura(theme, kind)
    return bool(base) and base[0].fg is not None and base[0].depth == TRUECOLOR


def agent_style(handle: str, theme: Theme, index: int | None = None) -> Style:
    """A subagent's handle: bold, in a hue of `Theme.agents`. A dag node's `index`, its place in its run's definition
    order, picks it, cycling only once every hue is used, so the nodes of one run differ (and neighbours always);
    without one, a stable hash of `handle`, the same in every process (`hash` is salted per process). Bold in the
    terminal's foreground with no hues."""
    if not theme.agents:
        return theme.user
    if index is not None:
        return theme.agents[index % len(theme.agents)]
    digest = hashlib.blake2s(handle.encode("utf-8", "surrogatepass"), digest_size=8).digest()
    return theme.agents[int.from_bytes(digest, "big") % len(theme.agents)]


def profile_style(name: str, theme: Theme) -> Style:
    """A Hermes profile's (bot's) colour: one of the theme's accent steps (its tool hues and the delegation view's word
    steps, each lifted to 4.5:1 on the background), picked by the name's sha256, so a bot reads the same colour on the
    bot board (its face) and in the sessions table (its group heading), on a light page and a dark one."""
    ramp = [style for style in (*theme.kinds, *theme.dag_words) if style.fg]
    if not ramp:
        return theme.text
    return replace(ramp[hashlib.sha256(name.encode("utf-8", "surrogatepass")).digest()[8] % len(ramp)], bold=False)


def tool_family(name: str) -> str:
    """The family a tool's name belongs to (`TOOL_FAMILIES`), or "" for none."""
    if name.startswith("browser_"):
        return "web"
    return next((family for family, names in TOOL_FAMILIES.items() if name in names), "")


def kind_style(name: str, theme: Theme) -> Style:
    """A call's name: bold, in its family's hue, else in the terminal's foreground."""
    family = tool_family(name)
    return theme.kinds[KIND_FAMILIES.index(family)] if family and theme.kinds else theme.tool


def _channel(value: int) -> float:
    srgb = value / 255
    return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4


_CHANNELS = tuple(_channel(value) for value in range(256))  # every 8-bit channel's linear light, worked out once


def contrast_ratio(first: str, second: str) -> float:
    """WCAG 2 contrast between two `#rrggbb` colours, 1.0 to 21.0; 1.0 when either is not a plain hex."""
    rgbs = [hex_to_rgb(first), hex_to_rgb(second)]
    if rgbs[0] is None or rgbs[1] is None:
        return 1.0
    return _ratio(_luminance(rgbs[0]), _luminance(rgbs[1]))


def _luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * _CHANNELS[r] + 0.7152 * _CHANNELS[g] + 0.0722 * _CHANNELS[b]


def _ratio(first: float, second: float) -> float:
    lighter, darker = (first, second) if first >= second else (second, first)
    return (lighter + 0.05) / (darker + 0.05)


@lru_cache(maxsize=16384)
def _mix(start: str, end: str, share: float) -> str:
    one, two = hex_to_rgb(start), hex_to_rgb(end)
    if one is None or two is None:
        return start
    return "#" + "".join(f"{round(a + (b - a) * share):02X}" for a, b in zip(one, two, strict=True))


def _oklab(colour: str) -> tuple[float, float, float]:
    rgb = hex_to_rgb(colour) or (0, 0, 0)
    r, g, b = (_CHANNELS[value] for value in rgb)
    l, m, s = ((0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3),
               (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3),
               (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3))
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def _from_oklab(lightness: float, a: float, b: float) -> str:
    l, m, s = ((lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3,
               (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3,
               (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3)
    linear = (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
              -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
              -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)
    encoded = (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055 for v in
               (min(max(value, 0.0), 1.0) for value in linear))
    return "#" + "".join(f"{round(value * 255):02X}" for value in encoded)


@lru_cache(maxsize=256)
def _hue_held(colour: str, ground: str, share: float) -> str:
    """`colour` moved `share` of the way to `ground` in OKLCH lightness and chroma, its own hue held, so a band of it
    sits on `ground` and still reads as `colour`'s hue (`DARK_SCENE_BAND_SHARE`). A grey (chroma under
    `ACHROMATIC_CHROMA`, rounding noise) has no hue to hold and stays grey."""
    (light, a, b), (ground_light, ground_a, ground_b) = _oklab(colour), _oklab(ground)
    chroma, ground_chroma = (a * a + b * b) ** 0.5, (ground_a * ground_a + ground_b * ground_b) ** 0.5
    scale = (chroma + (ground_chroma - chroma) * share) / chroma if chroma >= ACHROMATIC_CHROMA else 0.0
    return _from_oklab(light + (ground_light - light) * share, a * scale, b * scale)


@lru_cache(maxsize=4096)
def _lifted(colour: str, toward: str, background: str, minimum: float) -> str:
    """`colour` moved toward `toward` in twentieths until it reaches `minimum` against `background`, and on from
    `toward` to pure black or white, whichever reads better there, where `toward` itself falls short.

    `toward` is the palette's ink on a dark background (`banner_text`), not white. On a mid grey just dark enough
    to take light text, a tinted ink such as crimson's #FFEDE6 reaches only 4.36:1 on #707070, while white reaches
    4.95:1. The better of black and white always reaches 4.58:1 or more, so no `minimum` up to that is out of reach.

    Each step is `_mix` measured by `contrast_ratio`, on channels parsed once rather than per step: a launch logo
    lifts some 600 glyph colours in one paint. Cached, as a theme and every later paint ask the same again.
    """
    back = hex_to_rgb(background)
    floor = None if back is None else _luminance(back)
    for start, target in ((colour, toward), (toward, None)):
        if target is None:  # asked only once `toward` falls short
            target = BLACK if is_light(background) else WHITE
        one, two = hex_to_rgb(start), hex_to_rgb(target)
        if one is None or two is None:  # `_mix` gives `start` back at every step
            if contrast_ratio(start, background) >= minimum:
                return start
            continue
        for step in range(_LIFT_STEPS + 1):
            share = step / _LIFT_STEPS
            rgb = (round(one[0] + (two[0] - one[0]) * share), round(one[1] + (two[1] - one[1]) * share),
                   round(one[2] + (two[2] - one[2]) * share))
            if (1.0 if floor is None else _ratio(_luminance(rgb), floor)) >= minimum:
                return "#" + "".join(f"{value:02X}" for value in rgb)
    return BLACK if is_light(background) else WHITE


def _palette(skin: SkinTheme) -> dict[str, str]:
    base = skin_colors(default_theme().skin_name)
    return {**DAG_EDGE_STOPS, **base, **skin_colors(skin.skin_name)}


def _gradient(stops: list[str], steps: int) -> list[str]:
    """`steps` colours evenly through `stops`, the first stop first and the last stop last."""
    colours = []
    for step in range(steps):
        at = step / (steps - 1) * (len(stops) - 1)
        index = min(int(at), len(stops) - 2)
        colours.append(_mix(stops[index], stops[index + 1], at - index))
    return colours


def is_light(background: str) -> bool:
    """Whether dark text reads better than light text on `background` (`#rrggbb`)."""
    return contrast_ratio(background, BLACK) > contrast_ratio(background, WHITE)


def surface_for(skin: SkinTheme, background: str | None) -> str:
    """What the roles are measured against: `background` when it is a plain hex, else the palette's status-bar background."""
    return background if background and hex_to_rgb(background) else _palette(skin)["status_bar_bg"]


def lifted_colour(colour: str, surface: str, minimum: float, ink: str) -> str:
    """`colour` moved toward `ink` only as far as reaching `minimum` against `surface` takes."""
    return _lifted(colour, ink, surface, minimum)


def _visible_aura(base: tuple[Style, ...], glint: tuple[Style, ...]) -> _Aura:
    """Lifting on a mid-grey surface can make the glint indistinguishable from its base."""
    if any(a.fg and b.fg and contrast_ratio(a.fg, b.fg) < AURA_GLINT_MIN_CONTRAST
           for a, b in zip(base, glint, strict=True)):
        plain = (replace(base[0], fg=None),)
        return plain, plain
    return base, glint


@lru_cache(maxsize=128)
def _build_aura(
    stops: tuple[tuple[str, str], ...], band: tuple[str, str], ink: str, surface: str, side: int,
) -> _Aura:
    base = tuple(_lifted(c, ink, surface, TEXT_CONTRAST) for c in _gradient([stop[side] for stop in stops], AURA_STEPS))
    # Lift the glint again. Mixing the lifted step toward its band can pull it below the text floor.
    glint = tuple(_lifted(_mix(c, band[side], AURA_GLINT_SHARE), ink, surface, TEXT_CONTRAST) for c in base)
    return _visible_aura(tuple(Style(fg=c, bold=True) for c in base), tuple(Style(fg=c, bold=True) for c in glint))


def build_theme(skin: SkinTheme, background: str | None = None) -> Theme:
    """Map one shipped palette onto the TUI's roles, measured against `background` (see the module docstring)."""
    c = _palette(skin)
    surface = surface_for(skin, background)
    reported = surface == background  # the terminal said what its background is
    light = is_light(surface)
    ink = BLACK if light else c["banner_text"]
    status_bg = _mix(c["status_bar_bg"], surface, LIGHT_STATUS_SHARE) if reported and light else c["status_bar_bg"]

    def read(key: str) -> str:
        return _lifted(c[key], ink, surface, TEXT_CONTRAST)

    side = 1 if light else 0

    def grey(key: str, minimum: float) -> str:
        return _lifted(NEUTRAL_GREYS[key][side], BLACK if light else WHITE, surface, minimum)

    def hue(family: str) -> str:
        return _lifted(KIND_HUES[family][side], ink, surface, TEXT_CONTRAST)

    def mark(key: str) -> str:
        return _lifted(c[key], ink, surface, EDGE_CONTRAST)

    status_ink = BLACK if is_light(status_bg) else c["banner_text"]
    aura, glint = _build_aura(AURA_STOPS, AURA_GLINT, ink, surface, side)
    agents, agents_glint = _build_aura(AGENTS_AURA_STOPS, AGENTS_AURA_GLINT, ink, surface, side)
    persistent, persistent_glint = _build_aura(PERSISTENT_AURA_STOPS, PERSISTENT_AURA_GLINT, ink, surface, side)

    def on_bar(key: str, minimum: float = TEXT_CONTRAST) -> Style:
        return Style(fg=_lifted(c[key], status_ink, status_bg, minimum), bg=status_bg)

    def pick(colour: str, toward: str) -> Style:
        if not reported:
            return Style(fg=_lifted(colour, toward, surface, TEXT_CONTRAST), bold=True)
        band = _mix(colour, surface, PICK_BAND_SHARE[side])
        return Style(fg=_lifted(colour, toward, band, TEXT_CONTRAST), bg=band, bold=True)

    if not reported:
        ok_band = error_band = Style()
    elif light:
        ok_band = Style(bg=_mix(c["diff_added_word"], surface, LIGHT_BAND_SHARE))
        error_band = Style(bg=_mix(c["diff_removed_word"], surface, LIGHT_BAND_SHARE))
    else:
        ok_band, error_band = Style(bg=c["diff_added"]), Style(bg=c["diff_removed"])
    if light:
        diff_add = Style(bg=_mix(c["diff_added_word"], surface, LIGHT_BAND_SHARE))
        diff_add_word = Style(bg=_mix(c["diff_added_word"], surface, LIGHT_WORD_BAND_SHARE), bold=True)
        diff_remove = Style(bg=_mix(c["diff_removed_word"], surface, LIGHT_BAND_SHARE))
        diff_remove_word = Style(bg=_mix(c["diff_removed_word"], surface, LIGHT_WORD_BAND_SHARE), bold=True)
    else:
        diff_add = Style(fg=c["banner_text"], bg=c["diff_added"])
        diff_add_word = Style(fg=c["diff_added_word"], bg=c["diff_added"])
        diff_remove = Style(fg=c["banner_text"], bg=c["diff_removed"])
        diff_remove_word = Style(fg=c["diff_removed_word"], bg=c["diff_removed"])
    theme = Theme(
        name=skin.short_name,
        text=Style(),
        dim=Style(fg=grey("glyph", EDGE_CONTRAST)),
        running=Style(fg=_lifted(RUNNING_BLUE[side], ink, surface, TEXT_CONTRAST)),
        label=Style(fg=read("ui_label")),
        ok=Style(fg=read("ui_ok")),
        warn=Style(fg=read("ui_warn")),
        error=Style(fg=read("ui_error")),
        tool=Style(bold=True),
        thinking=Style(fg=grey("faint", TEXT_CONTRAST), italic=True),
        rule=Style(),  # the launch look's (`with_launch_look`, below)
        prompt=Style(fg=mark("prompt"), bold=True),
        user=Style(bold=True),
        heading=Style(fg=read("banner_title"), bold=True),
        code=Style(fg=read("syntax_string")),
        link=Style(fg=read("ui_label"), underline=True),
        quote=Style(fg=read("syntax_comment"), italic=True),
        diff_add=diff_add,
        diff_add_word=diff_add_word,
        diff_remove=diff_remove,
        diff_remove_word=diff_remove_word,
        syntax_keyword=Style(fg=read("syntax_keyword"), bold=True),
        syntax_string=Style(fg=read("syntax_string")),
        syntax_number=Style(fg=read("syntax_number")),
        syntax_comment=Style(fg=read("syntax_comment"), italic=True),
        status=on_bar("status_bar_text"),
        menu=Style(),
        menu_current=Style(fg=hue("skill"), bold=True),
        hint=Style(fg=grey("faint", TEXT_CONTRAST)),
        muted=Style(fg=grey("muted", TEXT_CONTRAST)),
        mode_accept=Style(fg=read("ui_warn")),
        mode_plan=Style(fg=read("ui_ok")),
        ok_band=ok_band,
        error_band=error_band,
        dag_edges=tuple(
            Style(fg=_lifted(colour, ink, surface, EDGE_CONTRAST))
            for colour in _gradient([c[key] for key in DAG_EDGE_STOPS], DAG_EDGE_STEPS)
        ),
        dag_words=tuple(
            Style(fg=_lifted(colour, ink, surface, TEXT_CONTRAST))
            for colour in _gradient([c[key] for key in DAG_EDGE_STOPS], DAG_EDGE_STEPS)
        ),
        faint=Style(fg=grey("faint", TEXT_CONTRAST)),
        brand=Style(fg=read("ui_accent"), bold=True),
        kinds=tuple(Style(fg=hue(family), bold=True) for family in KIND_FAMILIES),
        agents=tuple(Style(fg=_lifted(pair[side], ink, surface, TEXT_CONTRAST), bold=True) for pair in AGENT_HUES),
        slash=Style(fg=hue("skill"), bold=True),
        background_word=Style(fg=_lifted(_mix(read("ui_label"), surface, BACKGROUND_WORD_SHARE), ink, surface,
                                         TEXT_CONTRAST), bold=True),
        aura=aura,
        aura_glint=glint,
        agents_aura=agents,
        agents_aura_glint=agents_glint,
        persistent_aura=persistent,
        persistent_aura_glint=persistent_glint,
        pick_error=pick(c["ui_error"], ink),
        pick_ok=pick(c["ui_ok"], ink),
        pick_warn=pick(c["ui_warn"], ink),
        pick_muted=pick(NEUTRAL_GREYS["muted"][side], BLACK if light else WHITE),
    )
    # The default launch look's roles; `with_launch_look` repaints them for the shown one.
    return with_launch_look(theme, skin, background, DEFAULT_LAUNCH)


def launch_palette(name: str, surface: str) -> LogoPalette:
    """The launch look `name`'s colours for `surface` (its light set on a light one); the default look's for an
    unknown name."""
    dark, light = LAUNCH_PALETTES.get(name, LAUNCH_PALETTES[DEFAULT_LAUNCH])
    return light if is_light(surface) else dark


def look_ground(name: str, light: bool) -> str:
    """The background launch look `name` paints the terminal while its wallpaper shows: its light ground on a light
    terminal, else its dark one; the default look's for an unknown name. The theme is then measured against it."""
    dark, pale = LAUNCH_PALETTES.get(name, LAUNCH_PALETTES[DEFAULT_LAUNCH])
    return pale.ground if light else dark.ground


# The mark a catch row opens with, drawn through the launch look's logo colours by the transcript (`Theme.catch_mark`).
# It lives here, not in `panels`, so the approval slot (`prompts`) can draw it without importing `panels`.
CATCH_MARK = "✦ OMH"
# The cells of a catch row's mark (`CATCH_MARK`) the logo's colours are stepped across.
CATCH_MARK_CELLS = 5


def _logo_stops(palette: LogoPalette) -> list[str]:
    """The colours a launch look's logo runs through, first to last: its sweep, its row faces, or graphite's white
    HERMES into its coloured hyphens."""
    if len(palette.sweep) > 1:
        return list(palette.sweep)
    if len(palette.faces) > 1:
        return list(palette.faces)
    return [palette.whites[0] if palette.whites else palette.label, palette.spark or palette.brand]


def with_catch_colours(theme: Theme, skin: SkinTheme, background: str | None, look: str) -> Theme:
    """`theme` with a catch row's colours from launch look `look` (owner's pick of 2026-10-28): the `✦ OMH` mark
    stepped through the logo's colours (`CATCH_MARK_CELLS`), the words in the look's label colour, so the row reads
    as OMH's own and changes with `/theme`."""
    surface = surface_for(skin, background)
    palette = launch_palette(look, surface)
    stops = _logo_stops(palette)
    mark = tuple(Style(fg=colour, bold=True) for colour in _gradient(stops, CATCH_MARK_CELLS))
    ink = BLACK if is_light(surface) else _palette(skin)["banner_text"]
    words = Style(fg=_lifted(palette.label, ink, surface, TEXT_CONTRAST))
    return replace(theme, catch_mark=mark, catch_words=words)


def with_launch_look(theme: Theme, skin: SkinTheme, background: str | None, look: str, scene: bool = False) -> Theme:
    """`theme` with the roles launch look `look` owns (`LOOK_ROLES`, owner's pick of 2026-10-29), measured against
    `background`: `rule` from its card-edge colour and `accent` from its label colour, each lifted to the 3:1 a glyph
    needs, then a catch row's colours (`with_catch_colours`). A name OMH does not have is the
    default look, as `launch_palette` reads it. The band behind a sent prompt is `with_prompt_band`'s.

    `scene`: `background` is the ground of the look's living wallpaper (owner, 2026-11-04). On a dark one the diff
    and outcome bands are the palette's word colours held to their hue and moved onto the ground
    (`DARK_SCENE_BAND_SHARE`), with their words lifted to 4.5:1 there, and the pager's footer bar (`status`) is the
    prompt band's colour, its words lifted to 4.5:1 on it. The light side already mixes both into the ground."""
    c = _palette(skin)
    surface = surface_for(skin, background)
    ink = BLACK if is_light(surface) else c["banner_text"]
    palette = launch_palette(look, surface)
    looked = replace(theme, look=look if look in LAUNCH_PALETTES else DEFAULT_LAUNCH,
                     rule=Style(fg=_lifted(palette.edge, ink, surface, EDGE_CONTRAST)),
                     accent=Style(fg=_lifted(palette.label, ink, surface, EDGE_CONTRAST)))
    if scene and surface == background and not is_light(surface):
        added = _hue_held(c["diff_added_word"], surface, DARK_SCENE_BAND_SHARE)
        removed = _hue_held(c["diff_removed_word"], surface, DARK_SCENE_BAND_SHARE)
        bar = _mix(palette.edge, surface, PROMPT_BAND_SHARE[0])

        def on(colour: str, band: str) -> str:
            return _lifted(colour, c["banner_text"], band, TEXT_CONTRAST)

        looked = replace(
            looked, ok_band=Style(bg=added), error_band=Style(bg=removed),
            diff_add=Style(fg=on(c["banner_text"], added), bg=added),
            diff_add_word=Style(fg=on(c["diff_added_word"], added), bg=added),
            diff_remove=Style(fg=on(c["banner_text"], removed), bg=removed),
            diff_remove_word=Style(fg=on(c["diff_removed_word"], removed), bg=removed),
            status=Style(fg=on(c["status_bar_text"], bar), bg=bar))
    return with_catch_colours(looked, skin, background, look)


# What `readable_on` lifts beyond `TEXT_ROLES` and `GLYPH_ROLES`: the other roles drawn as words (bold hues, a
# catch row's words) and as marks, single and stepped. Styles with a background of their own (bands, the pager's bar,
# an approval's choices) are measured against that band and keep their colours.
WORD_ROLES = ("slash", "menu_current", "catch_words", "background_word")
WORD_STEPS = ("kinds", "agents", "dag_words") + tuple(name for pair in _AURA_ROLES.values() for name in pair)
MARK_STEPS = ("dag_edges", "catch_mark")


def readable_on(theme: Theme, skin: SkinTheme, *backgrounds: str) -> Theme:
    """`theme` with every word and mark drawn on the terminal's own background reaching its floor against each of
    `backgrounds` in turn, lifted toward the ink only as far as that takes; where they are all on one side, a lift
    for a later one keeps the floors an earlier one reached (a light ink only gains against a darker background).

    For the living wallpaper (`wallpaper`): the roles are measured against the look's ground, a catch row's mark
    and the other stepped colours included (`build_theme` takes those from the logo as they are), and the rows
    printed with them stay in the terminal after the wallpaper's background is put back, on the background the
    terminal reported."""
    for background in backgrounds:
        ink = BLACK if is_light(background) else _palette(skin)["banner_text"]
        changes: dict[str, object] = {}
        for name in (*TEXT_ROLES, *WORD_ROLES):
            changes[name] = _lift_ink(getattr(theme, name), ink, background, TEXT_CONTRAST)
        for name in GLYPH_ROLES:
            changes[name] = _lift_ink(getattr(theme, name), ink, background, EDGE_CONTRAST)
        words = {name: tuple(_lift_ink(style, ink, background, TEXT_CONTRAST) for style in getattr(theme, name))
                 for name in WORD_STEPS}
        for base, glint in _AURA_ROLES.values():
            words[base], words[glint] = _visible_aura(words[base], words[glint])
        changes.update(words)
        for name in MARK_STEPS:
            changes[name] = tuple(_lift_ink(style, ink, background, EDGE_CONTRAST) for style in getattr(theme, name))
        theme = replace(theme, **changes)
    return theme


def _lift_ink(style: Style, ink: str, background: str, minimum: float) -> Style:
    """`style`'s foreground lifted to `minimum` against `background`; a style on a band of its own stays as it is."""
    if style.fg is None or style.bg is not None:
        return style
    return replace(style, fg=_lifted(style.fg, ink, background, minimum))


def blend(start: str, end: str, share: float) -> str:
    """`#rrggbb` `start` moved `share` (0 to 1) of the way to `end`."""
    return _mix(start, end, share)


def with_prompt_band(theme: Theme, skin: SkinTheme, background: str | None, look: str) -> Theme:
    """`theme` with the band behind a prompt you sent (`prompt_band`, owner's pick of 2026-10-27): launch look
    `look`'s card-edge colour mixed most of the way into the background (`PROMPT_BAND_SHARE`), so each look tints it
    its own way. None when the terminal reported no background, as with the outcome bands: a band guessed for a dark
    screen would be a dark bar across a light one."""
    surface = surface_for(skin, background)
    if surface != background:
        return replace(theme, prompt_band=Style())
    side = 1 if is_light(surface) else 0
    edge = launch_palette(look, surface).edge
    return replace(theme, prompt_band=Style(bg=_mix(edge, surface, PROMPT_BAND_SHARE[side])))


@lru_cache(maxsize=1)
def _shipped_outline() -> tuple[str, ...]:
    """The Rich wordmark common to the bundled skins. Leave any other artwork alone."""
    return tuple(text for text, _, _ in logo_from_text(skin_payload().decode("utf-8")))


def _logo_face(palette: LogoPalette, row: int, col: int, sweep: list[str], dash: bool, split: int) -> str:
    if palette.faces:
        return palette.faces[min(row, len(palette.faces) - 1)]
    if sweep:
        toward, share = LOGO_SWEEP_SHADE.get(row, (WHITE, 0.0))
        return _mix(sweep[col], toward, share)
    if dash:
        return palette.spark
    ramp = palette.greys if col < split else palette.whites
    return ramp[min(row, len(ramp) - 1)]


def logo_lines(
    skin: SkinTheme, background: str | None, palette: LogoPalette, *, width: int | None = None, depth: str = TRUECOLOR,
) -> list[Line]:
    """Paint the Native TUI wordmark, or a skin's own artwork, in the selected launch colours.

    Matching foreground and background on an ASCII pixel avoid both the seams that some fonts put around
    block glyphs and the two-column rendering of box-drawing characters in some CJK terminals. Where the cell is
    painted the character is concealed too: a terminal with a minimum contrast would draw it in another colour. At
    16 colours and under NO_COLOR no cell is painted, and the character is the letter.
    """
    surface = surface_for(skin, background)
    ink = BLACK if is_light(surface) else _palette(skin)["banner_text"]
    source = skin_logo(skin.skin_name)
    rows = tuple(text for text, _, _ in source)
    pixels = rows == _shipped_outline()
    if pixels:
        rows = _COMPACT_LOGO if width is not None and width < len(_WIDE_LOGO[0]) else _WIDE_LOGO
    else:
        rows = tuple("".join(char for char in strip_escapes(text) if char.isprintable()) for text in rows)
    columns = max(map(len, rows), default=0)
    sweep = _gradient(list(palette.sweep), max(columns, 2)) if palette.sweep else []
    split = rows[2].rfind("-") + 1 if pixels else columns // 2
    lines: list[Line] = []
    for index, text in enumerate(rows):
        spans: list[Span] = []
        for col, char in enumerate(text):
            if char == " ":
                style = Style()
            else:
                face = _logo_face(palette, index, col, sweep, char == "-", split)
                colour = _lifted(face, ink, surface, EDGE_CONTRAST)
                if pixels:
                    char = LOGO_BLOCK
                    style = Style(fg=colour, bg=colour, conceal=depth in (TRUECOLOR, COLOR_256), depth=depth)
                else:
                    style = Style(fg=colour, bold=source[index][2], depth=depth)
            if spans and spans[-1].style == style:
                spans[-1] = Span(spans[-1].text + char, style)
            else:
                spans.append(Span(char, style))
        lines.append(tuple(spans))
    return lines


def launch_wordmark(text: str, skin: SkinTheme, background: str | None, palette: LogoPalette) -> Line:
    """`text` (the brand) in a launch look's logo colours, a colour per character, each lifted to 4.5:1 and bold:
    the middle row's colour of a ramp, a sweep across the characters, or graphite's grey, turquoise hyphens and
    white."""
    c = _palette(skin)
    surface = surface_for(skin, background)
    ink = BLACK if is_light(surface) else c["banner_text"]
    sweep = _gradient(list(palette.sweep), max(len(text), 2)) if palette.sweep else []
    split = text.rfind("-")
    spans: list[Span] = []
    for index, char in enumerate(text):
        if palette.faces:
            colour = palette.faces[min(2, len(palette.faces) - 1)]
        elif sweep:
            colour = sweep[index]
        elif char == "-":
            colour = palette.spark
        else:
            colour = (palette.greys if index < split else palette.whites)[2]
        spans.append(Span(char, Style(fg=_lifted(colour, ink, surface, TEXT_CONTRAST), bold=True)))
    return tuple(spans)


@dataclass(frozen=True)
class LaunchStyles:
    """A launch look's card colours as styles: its title (bold, 4.5:1), its labels (bold, 4.5:1), its edges (3:1)."""

    brand: Style
    label: Style
    edge: Style


def launch_styles(skin: SkinTheme, background: str | None, palette: LogoPalette) -> LaunchStyles:
    """`palette`'s card colours measured against `background`, lifted only as far as their floors take."""
    c = _palette(skin)
    surface = surface_for(skin, background)
    ink = BLACK if is_light(surface) else c["banner_text"]
    return LaunchStyles(
        brand=Style(fg=_lifted(palette.brand, ink, surface, TEXT_CONTRAST), bold=True),
        label=Style(fg=_lifted(palette.label, ink, surface, TEXT_CONTRAST), bold=True),
        edge=Style(fg=_lifted(palette.edge, ink, surface, EDGE_CONTRAST)),
    )


@lru_cache(maxsize=32)
def on_band(theme: Theme, band: Style) -> Theme:
    """`theme`'s roles measured against `band`'s background, for the words and marks drawn on that band, in its
    launch look (`theme.look`); still without colour when `theme` is (`without_colour`)."""
    skin = theme_for_name(theme.name) or default_theme()
    built = with_launch_look(build_theme(skin, band.bg), skin, band.bg, theme.look)
    return without_colour(built) if theme.text.depth == NO_COLOR else built


def without_colour(theme: Theme) -> Theme:
    """`theme` painted at the `NO_COLOR` depth (no-color.org): every style keeps its bold, dim, italic, underline and
    reverse, and the pager's footer bar (`status`), which only its background told apart, is reversed. A menu's
    highlighted row keeps its pointer and its bold."""

    def plain(value: object) -> object:
        if isinstance(value, Style):
            return replace(value, depth=NO_COLOR)
        if isinstance(value, tuple):
            return tuple(plain(item) for item in value)
        return value

    painted = replace(theme, **{field.name: plain(getattr(theme, field.name)) for field in fields(theme)})
    return replace(painted, status=replace(painted.status, reverse=True))


def theme_named(value: str, background: str | None = None) -> Theme:
    """The theme for a short name (`amber`) or skin name (`omh-amber`), the default for anything else, against `background`."""
    skin = theme_for_name(value) or theme_for_skin_name(value) or default_theme()
    return build_theme(skin, background)


DEFAULT_THEME = build_theme(default_theme())
