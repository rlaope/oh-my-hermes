# TUI Craft

**Hold terminal UI work to clear hierarchy, legible detail and a distinctive response to the brief.** Check the actual terminal
with focused and unfocused panes, a long selection and a narrow viewport.
Keep a default widget when it communicates the state and supports the task.

## Borders are weight — spend them sparingly

Compare borders with spacing and a muted-color ladder. In a dense dashboard
borders can separate independent streams. In a command log they can cost
the last visible line of context. Check which pane owns the next keypress.

## Terminal directions

Use these as examples. A hybrid can work when keys, labels and selection
remain consistent across screens.

- **Minimal utility** — quiet monochrome plus one accent; density and
  alignment do the hierarchy work. Typical failure: reading as unstyled
  because the accent and the alignment discipline never actually land.
- **Modern product** — the polished-CLI class: light or rounded borders
  used sparingly, a real palette, styled status and help surfaces.
  Typical failure: web-app ornament transplanted into cells.
- **Retro terminal** — amber or green phosphor, DOS-era mainframe mood,
  committed fully: charset, palette, and copy all in period. Typical
  failure: one nostalgic color over otherwise default widgets.
- **Dense operational** — dashboard-grade information density on a
  strict column grid with semantic color states. Typical failure:
  density without the grid, which is clutter.

## Box-drawing and color strategy

- A consistent box-drawing family makes joins easier to read. Mixed weights
  can distinguish an active pane. Inspect corners in the fallback font and
  confirm focus remains clear without color.
- Decide the color floor. Truecolor is not guaranteed: define the
  palette as roles (background layers, text ladder, accent, semantic
  states), give every role a 256-color fallback, and degrade
  deliberately instead of letting the terminal quantize for you.
- Never assume the user's background. The surface survives dark and
  light terminal themes, or `DESIGN.md` states the supported-theme
  decision explicitly.

## Cells, not characters

A terminal is a grid of cells, and text is not one cell per character.

- Measure and truncate by cell width, not by code points: East Asian wide
  characters take two cells, combining marks take none, and emoji vary by
  terminal. Verify one render with Korean (or another wide script) and one
  with emoji-bearing content at 80 columns, because a column that lines up in
  Latin text drifts the box-drawing borders in CJK.
- Honor `NO_COLOR` by dropping color only (bold may stay); on a non-TTY stdout
  drop color, bold, and cursor control too. Keep the hierarchy through spacing
  and labels.
- Redraw on resize (SIGWINCH) and say what the layout does below the minimum
  width.

## Keyboard states are the interaction states

Test without a pointer. Make focus, selection and activation distinguishable
and expose available keys. When mouse input is supported, test click, drag
and wheel behaviour separately, including return to keyboard control.

## Verify at named sizes — the pasted render is the screenshot

Terminal work has a screenshot-equivalent: rendered output captured at
an explicit size. Use the supported sizes, including a short terminal and a
wide one where applicable. Start with 80x24 and 120x40 when unspecified.
Keep the pasted render and dimensions. Without them the result remains a
prepared claim, not an observed one.

## Short-terminal squeeze — a named defect class

When height shrinks, something must yield, and unowned yielding is the
defect: docked chrome crushing the content area, prompts pushed out of
view, scroll regions collapsing to zero. Decide in `DESIGN.md` which
region owns flexibility, what collapses first, and the minimum height
below which the surface degrades gracefully instead of breaking. Verify the transition just above and below that boundary.

## Anti-slop checklist — TUI review

These extend the anti-slop checklist in `taste-foundations.md`. Locate
the user-visible failure before prescribing a change.

- Unstyled default widget: a selected row loses its marker on blur.
- Border noise: adjacent boxes make ownership of content ambiguous.
- Colorless hierarchy: status and selection become indistinguishable.
- Truecolor gamble: a palette that quantizes to mud on a 256-color
  terminal because no fallback was ever chosen.
- Cursor-only focus: interactive widgets whose focus state is invisible
  without hunting for the hardware cursor.
- Keybinding folklore: interactions that exist but appear nowhere on
  screen.
- One-size render: missing evidence at a required terminal size.
- Squeeze blindness: a short terminal crushing chrome into content
  because no region was chosen to yield.

## Boundary

TUI craft guidance shapes the prepared direction and contract. It never
substitutes for observed rendered evidence: the visual-QA owner judges
the pasted renders at their named sizes.

## Attribution

The idea of pairing a design-system contract file with taste-direction
material and an evidence-bound critique lane adapts concepts from the
`frontend` skill of `code-yeongyu/oh-my-openagent@9c62b62` (Sustainable Use
License 1.0) and its permissively licensed design upstreams:
`Leonxlnx/taste-skill` (MIT), `nextlevelbuilder/ui-ux-pro-max-skill` (MIT),
`Owl-Listener/designpowers` (MIT), and `nexu-io/open-design` (Apache-2.0).
No upstream text is reproduced; the wording here is OMH's own, and OMH keeps
its deterministic no-render boundary. Product names appear as quality
analogies only; OMH is not affiliated with, endorsed by, or sponsored by any
named company.

TUI-specific concepts — defaults-as-scaffolding, border restraint, and
the named-terminal-aesthetic discipline — additionally adapt ideas from
the community `tui-design` (kastheco) and `terminal-ui-design` (ingpoc)
skills and the Charm/lipgloss ecosystem's published guidance. No text
from those sources is reproduced either; the wording here is OMH's own.
