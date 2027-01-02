---
name: omher Desktop UI
colors:
  primary: "#6C48B5"
  on-primary: "#FFFFFF"
  primary-container: "#1F172A"
  on-primary-container: "#DDD7E9"
  secondary: "#8F4587"
  on-secondary: "#FFFFFF"
  accent-end: "#A84E73"
  page: "#050408"
  surface: "#08070D"
  on-surface: "#F5F2F8"
  surface-side: "#100D14"
  surface-raised: "#13111A"
  surface-raised-2: "#1D1928"
  surface-active: "#1A1626"
  surface-popover: "#13111A"
  surface-segment-on: "#262131"
  surface-bot-bubble: "#13111A"
  surface-user-bubble: "#1F172A"
  border-soft: "#1B1724"
  border: "#27222E"
  border-strong: "#3B3350"
  text-primary: "#F5F2F8"
  text-body: "#DDD7E9"
  text-muted: "#A39BB3"
  text-quiet: "#8E81A6"
  accent-ink: "#B9A3E9"
  link: "#C0ADF3"
  spinner: "#B9A3E9"
  success: "#6FD1A0"
  warning: "#EAAF55"
  danger: "#EE868E"
  ring: "#8E81A6"
  scrollbar: "#2B2538"
typography:
  wordmark:
    fontFamily: "system-ui"
    fontSize: "14px"
    fontWeight: "600"
    lineHeight: "1"
  heading-page:
    fontFamily: "system-ui"
    fontSize: "15px"
    fontWeight: "600"
    lineHeight: "1.35"
  heading-section:
    fontFamily: "system-ui"
    fontSize: "11px"
    fontWeight: "600"
    lineHeight: "1.2"
  body-ui:
    fontFamily: "system-ui"
    fontSize: "13px"
    fontWeight: "400"
    lineHeight: "1.5"
  body-message:
    fontFamily: "system-ui"
    fontSize: "13px"
    fontWeight: "400"
    lineHeight: "1.55"
  label-small:
    fontFamily: "system-ui"
    fontSize: "12px"
    fontWeight: "500"
    lineHeight: "1.4"
  meta-quiet:
    fontFamily: "system-ui"
    fontSize: "11px"
    fontWeight: "400"
    lineHeight: "1.35"
  code-inline:
    fontFamily: "ui-monospace"
    fontSize: "11.5px"
    fontWeight: "400"
    lineHeight: "1.45"
spacing:
  unit: "4px"
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
  sidebar-inset: "8px"
  sidebar-width: "248px"
  panel-width: "300px"
  thread-max-width: "920px"
rounded:
  sm: "4px"
  base: "6px"
  bubble: "10px"
  full: "9999px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.label-small}"
    rounded: "{rounded.base}"
  button-primary-hover:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.on-primary}"
  button-quiet:
    backgroundColor: "{colors.surface-raised}"
    textColor: "{colors.text-body}"
    typography: "{typography.label-small}"
    rounded: "{rounded.base}"
  button-quiet-hover:
    backgroundColor: "{colors.surface-raised-2}"
    textColor: "{colors.text-primary}"
  sidebar-row:
    backgroundColor: "{colors.surface-side}"
    textColor: "{colors.text-body}"
    typography: "{typography.body-ui}"
    rounded: "{rounded.base}"
  sidebar-row-active:
    backgroundColor: "{colors.surface-active}"
    textColor: "{colors.text-primary}"
  sidebar-row-meta:
    backgroundColor: "{colors.surface-side}"
    textColor: "{colors.text-quiet}"
    typography: "{typography.meta-quiet}"
  bubble-bot:
    backgroundColor: "{colors.surface-bot-bubble}"
    textColor: "{colors.text-body}"
    typography: "{typography.body-message}"
    rounded: "{rounded.bubble}"
  bubble-user:
    backgroundColor: "{colors.surface-user-bubble}"
    textColor: "{colors.text-primary}"
    typography: "{typography.body-message}"
    rounded: "{rounded.bubble}"
  composer:
    backgroundColor: "{colors.surface-raised}"
    textColor: "{colors.text-primary}"
    typography: "{typography.body-message}"
    rounded: "{rounded.bubble}"
  popover:
    backgroundColor: "{colors.surface-popover}"
    textColor: "{colors.text-body}"
    typography: "{typography.body-ui}"
    rounded: "{rounded.base}"
  modal-launcher:
    backgroundColor: "{colors.surface-raised}"
    textColor: "{colors.text-primary}"
    typography: "{typography.body-ui}"
    rounded: "{rounded.bubble}"
  badge-unread:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.meta-quiet}"
    rounded: "{rounded.full}"
  status-ok:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.success}"
    typography: "{typography.meta-quiet}"
  status-needs:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.warning}"
    typography: "{typography.meta-quiet}"
  status-danger:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.danger}"
    typography: "{typography.meta-quiet}"
  link-inline:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.link}"
    typography: "{typography.body-message}"
  accent-label:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.accent-ink}"
    typography: "{typography.label-small}"
omitted:
  glass: "Intentionally forbidden. omher uses 100% solid opaque matte surfaces with zero backdrop-filter, blur, or frosted-glass veils."
  motion: "Google DESIGN.md format has no motion token group; all duration and easing profiles live in the Motion & Interaction section."
---

# omher Desktop UI Design Contract

This document is the single source of truth for the `apps/omher/` desktop application (macOS, Windows, and Linux).
The repository root [`DESIGN.md`](../../DESIGN.md) covers only the static documentation and marketing site (`site/styles.css`).
This file is a prepared design contract, not observed visual-QA, browser, or accessibility PASS evidence.

## Overview

- **Audience:** Technical operators, developers, and personal-agent users running Hermes bots, Multi-Bot Rooms, coding CLI terminals, and SSH remotes side by side for hours every day.
- **Three adjectives:** Quiet, matte, high-contrast.
- **Taste direction:** **Operational** primary (Antigravity / Linear / Orca class crisp neutral charcoal-slate workspace clarity, unambiguous status, zero chrome theater), paired with a restrained OMH violet-to-pink brand gradient (`--g-logo`, `--g-accent`, `--g-word`, `--g-mark`) reserved strictly for primary send actions, unread counts, live indicators, composer focus/send aura, and the top-left brand lockup. Default `omh` uses deep neutral charcoal matte surfaces (`#09090b` / `#0d0e11` / `#131418` / `#191b20` dark, `#e8eaee` / `#ffffff` / `#f5f6f8` / `#eef0f3` light); `amethyst` and `hermes` remain selectable surface-redefining colour sets.
- **2026-12-11 Deep Neutral Charcoal Redesign:** Removed purple surface casts from the default `omh` theme in favor of deep neutral charcoal matte layers that harmonize with OMH pink-violet accents and terminal output; made the top-left brand tag (`--g-mark`), wordmark (`--g-word`), and `--accent` adapt across both Dark/Light themes and all 8 colour sets; promoted `Oswald` (`assets/fonts/Oswald.woff2`) to the default display face for the brand wordmark and primary titles; kept `soft` chat bubbles as default; redesigned the composer into an Antigravity-style 2-row rounded card with quick model pill, circular gradient send CTA, and pink-violet focus/running/send-spark aura; upgraded `PanelBlobs` to glossy 3D jelly blobs with theme-synced aura/lights; unified `--term-run`, `--needs*`, `--usage-*`, and `--pr-*` into `tokens.css`; aligned xterm `OMHER_DARK`/`OMHER_LIGHT`; removed the 28px/24px top focus wash over terminal splits and compacted terminal headers to 38px; removed subagent card glow/shimmer; normalized sidebar mode switcher, SpaceRail, right-panel tabs, border radii, and font scale.

## Signature Element

The **unboxed Hermes character mark + toned-down multi-hue `omher` wordmark** paired with a **3-tier multi-device workspace (`Device → Folder → Session`) and live terminal split map**:

- **Top-left brand lockup (`Sidebar.tsx`, `<OmherMark />`)** and its three secondary appearances (`BridgeGate.tsx`, `TermLinkChip.tsx`, `Details.slot.tsx`): renders the crisp Hermes character silhouette (`src/assets/omher-mark-glyph.png`) adapted to the active theme's diagonal gradient — a diagonal-gradient tile (`--g-accent`) on `omh` / `graphite` / `ocean` / `forest` / `sunset` / `rose` / `hermes`, and an unboxed Concept A silhouette filled with `--g-mark` (`#B9A3E9 → #CE8FD2 → #E29EB8` dark, `#6441AB → #8B4284 → #AE4F74` light) under the `amethyst` theme.
- **Why this product earns it:** Every other harness mark in the sidebar (`Claude`, `Codex`, `Gemini`, `opencode`, `pi`, `omp`, `agy`, etc.) sits bare next to its row; keeping the Hermes character unboxed and unmistakable anchors `omher` visually without adding another heavy badge or generic geometric monogram.

## Colors

Default theme is **Dark** (`:root`); **Light** overrides the exact same CSS custom properties under `[data-theme="light"]`. Components consume semantic tokens from `apps/omher/src/theme/tokens.css` and never branch on `dark:` overrides or hardcode raw hex colors.

### Proportion & Contrast Floor

- **Surface proportion:** ~85% deep neutral-obsidian matte surfaces (`--bg`, `--side`, `--raise`), ~10% hairline structure & text hierarchy, <=5% multi-hue accent (`--g-accent`, `--g-word`, live dots, send button, unread badges).
- **Contrast floor:** WCAG 2.2 AA minimum everywhere — **>= 4.5:1** for all text (`--ink`, `--body`, `--muted`, `--quiet`, `--link`, `--accent`, `--ok-text`, `--danger`, `--on-accent`, all 16 `--ansi-*` colors on `--bg`, `--bub-bot`, and code blocks) and **>= 3.0:1** for UI boundaries and non-text indicators (`--a3` live dot on `--bg`, focus rings, spinners).
- **Verification target:** `apps/omher/src/theme/tokens.test.ts` parses `tokens.css` directly and enforces contrast across both Dark and Light themes (extending beyond `hermes` to default `omh` and all colour sets).

### Amethyst Theme Palette (`[data-palette="amethyst"]`, Dark & Light)

`omh` remains the default colour set for backwards compatibility; the obsidian + multi-hue amethyst/orchid/rose/gold system below ships as the selectable **`amethyst`** colour set in `Settings › General › Appearance` (mirroring how `hermes` provides a full surface-redefining theme).

| Token | Role | Dark (`:root`) | Light (`[data-theme="light"]`) | Contrast Floor |
| --- | --- | --- | --- | --- |
| `--page` | Outer window canvas | `#050408` | `#EAE7F1` | Canvas base |
| `--bg` | Main stage / chat / terminal | `#08070D` | `#FFFFFF` | Primary surface |
| `--side` | Left sidebar & rail | `#100D14` | `#F5F2F8` | Secondary surface |
| `--raise` | Cards, composer, inputs | `#13111A` | `#EFEBF5` | Raised surface |
| `--raise2` | Hover / secondary raised control | `#1D1928` | `#E5DFEE` | Interactive raise |
| `--active-row` | Selected sidebar / picker row | `#1A1626` | `#E7E0F4` | Active selection (fill only, no extra border) |
| `--pop` | Popovers, menus, dialogs | `#13111A` | `#FFFFFF` | Solid opaque popover |
| `--seg-on` | Active segmented-control pill | `#262131` | `#FFFFFF` | Segmented active |
| `--line-soft` | Subtle internal divider | `#1B1724` | `#EAE5F2` | Hairline |
| `--line` | Structural 1px divider | `#27222E` | `#DCD5E8` | Structural border |
| `--line-strong` | Popover / modal / input boundary | `#3B3350` | `#C1B7D4` | Focusable boundary |
| `--ink` | Primary headings & emphasis | `#F5F2F8` | `#13111A` | >= 15:1 on `--bg` |
| `--body` | Default prose & labels | `#DDD7E9` | `#27222E` | >= 12:1 on `--bg` |
| `--muted` | Secondary metadata | `#A39BB3` | `#594F6B` | >= 4.5:1 on all 6 surfaces incl. `--bub-me` |
| `--quiet` | Timestamps, 11px captions | `#8E81A6` | `#685E7A` | >= 4.5:1 on `--side` and `--bg` |
| `--accent` | Accent text / active icon ink | `#B9A3E9` | `#6A48B0` | >= 4.5:1 on `--bg` |
| `--link` | Hyperlinks in chat & bubbles | `#C0ADF3` | `#5D42A8` | >= 4.5:1 on `--bg`, `--bub-bot`, `--bub-me` |
| `--spin` | Thin activity spinner | `#B9A3E9` | `#6A48B0` | >= 4.5:1 on `--bg` and `--side` |
| `--l1` / `--a1` | Accent gradient start (amethyst) | `#6C48B5` | `#6441AB` | `--on-accent` `#FFF` >= 4.5:1 |
| `--l2` / `--a2` | Accent gradient mid (smoked orchid) | `#8F4587` | `#883F80` | `--on-accent` `#FFF` >= 4.5:1 |
| `--l3` / `--a3` | Accent gradient end (dusty rose) | `#A84E73` | `#A1486C` | `--on-accent` `#FFF` >= 4.5:1; `--a3` >= 3:1 on dark `--bg` |
| `--on-accent` | Foreground on `--g-accent` | `#FFFFFF` | `#FFFFFF` | >= 4.5:1 on `--a1`, `--a2`, `--a3` |
| `--bub-bot` | Assistant message fill | `#13111A` | `#F2EFF8` | Filled, borderless |
| `--bub-me` | User message solid fallback | `#1F172A` | `#EBE4F7` | Solid fallback + subtle 135deg gradient tint |
| `--ok` / `--ok-text` | Running OK / passing check | `#6FD1A0` | `#166C44` | >= 4.5:1 on `--bg` and `--side` |
| `--needs` / `--needs-text` | Needs-you / approval attention | `#EAAF55` | `#8B5808` | Reserved exclusively for user attention |
| `--danger` | Error / destructive state | `#EE868E` | `#BF3844` | >= 4.5:1 on `--bg` |

### Gradients (Toned-Down Multi-Hue)

- **Accent gradient (`--g-accent`):** `linear-gradient(120deg, var(--a1), var(--a2) 55%, var(--a3))` — amethyst → smoked orchid → dusty rose. Used strictly on primary send CTA, unread badges, live dots, and active accent accents.
- **Wordmark gradient (`--g-word`):**
  - Dark: `linear-gradient(90deg, #B9A3E9 0%, #CE8FD2 46%, #E0A2BA 78%, #EAAF55 100%)` (lavender → orchid → dusty rose → warm gold; replaces neon lime).
  - Light: `linear-gradient(90deg, #5C3DA3 0%, #883F80 48%, #A84C72 80%, #B07420 100%)`.
- **User message bubble gradient:** subtle directional wash with solid fallback `--bub-me`:
  - Dark: `linear-gradient(135deg, #211834 0%, #2C1D30 100%)`
  - Light: `linear-gradient(135deg, #ECE5FA 0%, #F5E6F0 100%)`

### Colour Sets (`PALETTES`) & Terminal Themes

- `Settings › General › Appearance` exposes eight colour sets (`PALETTES` in `src/state/store.ts`): `omh` (default), `graphite`, `ocean`, `forest`, `sunset`, `rose`, `hermes`, and `amethyst`.
  - Sets `graphite` through `rose` override `--a1..--a3`, `--spin`, `--link`, `--bub-me`, and `--g-word` (both dark and light), and `<OmherMark />` automatically follows `--g-accent`. Selection rows stay neutral.
  - `hermes` additionally overrides surfaces, ink ladder, Oswald display headings, and tighter corners (`--r: 4px`, `--r-sm: 3px`, `--r-bubble: 9px`) to match Hermes Agent's navy/neutral palette.
  - `amethyst` additionally overrides surfaces, ink ladder, solid hairlines, multi-hue `--g-word` / `--bub-me-grad`, and switches `<OmherMark />` to the unboxed Concept A diagonal-gradient silhouette (`--g-mark`) while keeping `omher`'s layout and corner geometry intact.
- **Terminal theme parity (`src/sessions/term/themes.ts`):** `omher Dark` (`omher-dark`) and `omher Light` (`omher-light`) mirror `--bg`, `--body`, `--ink`, `--line-strong`, and the 16 ANSI colors so xterm.js panes feel native to the stage (automatically switching to `HERMES_DARK`/`HERMES_LIGHT` under `hermes` and `AMETHYST_DARK`/`AMETHYST_LIGHT` under `amethyst` via `termThemeAsDrawn()`).

## Typography

- **Pairing:** Two families only — native platform sans-serif (`--font`) for all UI and chat prose, and native platform monospace (`--mono`) for code, commands, paths, git branches, and terminal output. Zero web-font network fetches.
- **Stacks (defined in `tokens.css`):**
  - `--font-latin`: `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", "Inter", system-ui`
  - `--font-ko`: `"Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans CJK KR", "Noto Sans KR"`
  - `--font-ja`: `"Hiragino Sans", "Hiragino Kaku Gothic ProN", "Yu Gothic UI", "Meiryo UI", "Meiryo", "Noto Sans CJK JP", "Noto Sans JP"`
  - `--font-zh`: `"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", "Noto Sans SC"`
  - `--mono`: `"SF Mono", ui-monospace, Menlo, "Cascadia Mono", Consolas, monospace`
- **CJK discipline:**
  - `:root:lang(ko)` and `:root:lang(ja)` reorder the CJK fallback stack so Han/Kanji glyphs render in the active UI language's forms and widths (`src/i18n/` sets `<html lang>` across `en`, `ko`, `ja`, `zh`).
  - `[lang="ko"]` sets `word-break: keep-all; overflow-wrap: break-word;` once on the root window (`base.css`) so Korean breaks at eojeol boundaries while long paths/URLs wrap cleanly without shrinking tight flex labels to single syllables. Japanese and Chinese keep standard character wrapping.
- **Message sizing:** `Settings › General › Appearance` scales `--fs-msg` (`13px` small, `14px` medium, `15px` large) and `--lh-msg` (`1.55` / `1.6`) for messages and the composer only; chrome density stays fixed.

## Layout

- **Base unit:** `4px` spacing grid (`4 / 8 / 12 / 16 / 24px`).
- **Primary shell geometry (`tokens.css` & `layoutConfig.ts`):**
  - Optional 36px **Space Rail** (`--rail-w`) when enabled.
  - Resizable left **Sidebar** (`--side-w: 248px` default, `180px`–`480px` range, `--side-x: 8px` horizontal inset) with independent scroll regions for BOTS/Rooms and TERMINALS, plus a mode switcher (`All | Spaces | Agents`).
  - Central **Stage** (`--bg`) housing Bot Chat / Threads (`--thread-w: 920px` max reading measure), Multi-Bot Rooms, Tasks / GitHub views, 1–4 pane **TERMINALS** splits, optional **Built-in Preview** split (`480px` default, `320px` min), or Shape-by-Asking **Kanban** / **Focus Terminals** layouts.
  - Collapsible right **Details / Plans / Diff / Rollback / Subagents / oh-my-her** panel (`--panel-w: 300px`).
  - Optional bottom login-shell terminal drawer (`Ctrl+\``).
- **Scroll ownership:** `body` has `overflow: hidden`. Every pane owns its own vertical scroll container (`bot-list`, `sessions-list`, chat timeline, right panel tab body, xterm viewport) so headers, top ops bar, and composers never scroll away.

## Elevation & Depth

- **100% solid opaque matte layering — zero translucency.** Depth comes strictly from three stepped opaque surface values (`--page` < `--bg` < `--side` < `--raise` < `--raise2`) separated by solid 1px `--line` / `--line-strong` hairlines.
- **Popovers & floating modals (`--pop`):** Solid opaque fill with a crisp 1px `--line-strong` border and `--pop-shadow` drop shadow.
- **No glassmorphism / blur (2026-12-08):** `backdrop-filter: blur(...)` and `-webkit-backdrop-filter: blur(...)` are forbidden across all `apps/omher/src/**/*.css` files (including `gotoPicker.css`, `nowline.css`, `media.css`, `layout.css`, `sessions.css`, and `term-media.css`). Backdrop dimmers use plain solid or flat opacity scrims without blur.
- **One exception: a terminal background the user turned on** (Settings › Terminal › Background, off by default). A gradient or the user's own picture is drawn behind the terminals' text, under a veil of the theme's background that keeps body text at 4.5:1. It reaches the terminals and their preview only. The blur ban holds here too: Soften is drawn into the picture once when it is loaded, never a live filter.

## Shapes

- **One radius scale (`tokens.css`):**
  - `--r-sm: 4px` — small chips, inline badges, compact icon buttons, scrollbars (`3px` under `hermes`).
  - `--r: 6px` — sidebar rows, buttons, popovers, cards, segmented controls (`4px` under `hermes`).
  - `--r-bubble: 10px` — chat message bubbles, composer card, centered `Cmd+N` / `Cmd+P` launchers (`9px` under `hermes`).
  - `9999px` — unread pills, live status dots, avatars.
- No arbitrary intermediate border-radius values outside this closed set.

## Components

Every interactive primitive uses semantic tokens and implements default, hover, `:focus-visible`, active, disabled, loading, empty, and error states without copying raw colors:

- **Brand lockup (`Sidebar.tsx`, `BridgeGate.tsx`, `TermLinkChip.tsx`, `Details.slot.tsx`):** Unboxed Hermes character mark (`omher-mark.png`) + `--g-word` gradient `omher` wordmark. Never wrapped in a square card or tinted tile.
- **Sidebar rows (Bots, Threads, Rooms, 3-tier Devices → Folders → Sessions):** Transparent on `--side` at rest, `--hover` on pointer hover, `--active-row` fill when selected (no extra border ring around active rows). Bare official harness marks (`AgentMark.tsx` / `HarnessMark.tsx`).
- **Chat bubbles & composer (`src/chat/`):** Filled soft bubbles by default (`data-bubbles="soft"`, deep charcoal `--bub-bot` and subtle mauve-charcoal `--bub-me`; `open` and `solid` remain selectable in Settings › Appearance); Antigravity-style 2-row rounded composer (`16px` radius) in `--raise` (`--bg` on light) with quick model pill, circular `--g-accent` send button, and subtle palette-synced aura on focus, running, and send spark (flat under `hermes`). Subagent cards use solid `--raise` matte cards with 1px borders and thin progress bars (no ambient glow or row shimmer).
- **Terminal splits & header (`src/sessions/`, `src/terminal/`):** Compact 38px terminal header (`.head.ss-head-term`) for terminal sessions; focused split panes draw only a crisp 2px top edge + 1px perimeter hairline with no top gradient wash interfering with TUI line 1.
- **Centered launchers (`Cmd+N` New Terminal, `Cmd+P` GotoPicker):** Solid `--raise`/`--pop` surface, `--line-strong` border, keyboard arrow navigation with active row fill (`--active-row`), Escape dismissal, and focus restoration.
- **Status indicators:** Semantic meaning is never color-only — paired with icons/glyphs/labels (`✓`, spinner, amber attention badge for Needs you, red x/text for failed).
- **Split terminal cards (`SplitLayoutCard.tsx`):** Edge states communicate live status (focused accent edge, flowing busy edge, dashed background-work edge, amber approval edge, red error edge) with static fallbacks under reduced motion.

Use `--accent-fill` under on-accent text and reserve the original gradient for decorative surfaces when it would lower contrast. The `--focus-ring` token separates keyboard focus from neutral dialog borders. Check all eight palettes in dark and light modes.

### OMH Swarm

A new swarm and a run share two panes: the work on the left, the people and their words on the right. Starting a run does not move the page.

**New swarm.** The goal takes the main pane, with pending tickets and session summaries under it. Choosing one must leave the user in the editable draft and preserve existing text, then mark that row as added. The team stays in the right pane with the consent line and the one Start button. Say what is missing under a disabled Start. List the bots kept in the sidebar first. Each unpicked row names the seat the next click fills. Offer the role menu only on selected rows.

**Flow.** A run is always plan, tickets, review and report, so draw that route and nothing else. Down is later and side by side is at the same time. A ticket keeps its place from the moment the plan creates it, and only its state changes. Split tickets into steps when they depend on each other, and name the work a ticket waits for by title. Show the later stages and their owners while planning. Keep the avatar and machine on each ticket, ring only the face of a bot that is working, and pair each status glyph with a label. Show measured completion, and elapsed time for active attempts only. The line leaving a finished stage takes the finished color. Introduce a new plan's tickets once, respecting reduced motion. On narrow panes the stage name moves above its tickets.

**Needs a decision.** When a run stops, one notice above the flow gives the reason once, retries everything that stopped and leads to the full reason. A paused run uses the same place for Resume. Never rerun a ticket while a correction for it is unsent. Open the ticket that holds one. Send a typed team instruction first, and label the button Send and retry in both places. Use amber for the notice edge, glyph and state label. Keep the reason itself in body ink.

**Conversation.** Keep it and its destination visible while the team works. Selecting a ticket scopes the composer to that ticket and shows why it stopped, its result, then its assignment. Show real replies, distinguish saved instructions from acknowledged delivery, and keep uncertain delivery visible. Put the panel beneath the flow when two panes cannot fit.

**Result.** When work finishes the answer leads the main pane at display size, above who wrote and who checked it. The goal steps back to a caption and the flow below becomes the record. Preserve a direct route to evidence.

**Entry.** Swarm is a row under Tasks with the same shape, never a button inside the search field. Its state stands at the right of the row. A window 640px high or less folds it to an icon at the end of the Tasks row, because the bot list and the footer need that height.

During work, show the current assignment on the bot row and a short activity summary on the Swarm entry. Prefer a needed decision over passive progress. Restore normal previews when work ends. Provide a keyboard accessible ticket shortcut alongside the existing chat action.

### Characters

A bot's face comes in the sizes of `AV` (`src/ui/Avatar.tsx`) and no others: 16 beside a word, 20 in a dense row, 28 in a header or a row, 34 in the bot list, 40 on a card, 64 on a page's head, 112 alone on a page. Two exceptions: a corner badge may be smaller, and the bot list on a phone uses 30.

The face says the state before the text does. It works (`focus`, `run`, `read`, `write`, `search`, `reply`), is stopped (`stuck`: worried brows and an amber mark), has finished (`done`: smiling eyes and a green check) or greets (`hello`). Use a pose only for an observed state. A finished face moves once and then rests. Each pose must read with motion off, and a personal picture only takes the corner mark.

An empty bot chat shows the face at 112 with one line and a few first messages. Choosing one writes it in the composer, keeps what was typed and never sends.

### Approval control

One button beside the model. While the bot asks for approval it is as quiet as its neighbours: a shield and the rule. It takes amber only when actions run without asking: "No approval" from the profile, or a filled "YOLO ON". Never outline the off state.

### Selected-text quote

A selection within one completed Bot Chat answer can show one compact action above the selection (below it if clipped). Borrow the OpenClaw reference’s near-selection placement and single-line button treatment, not its palette or other actions. Use omher’s opaque `--pop`, `--line`, `--ink` and `--r` tokens, with the standard focus ring and no animation. Activating the button stages a removable “1 quote” chip above the message field, like the reference’s comment chip. The quoted text is available in the chip’s preview, separate from the draft. Focus returns to the composer; the action never sends. Selections spanning messages or outside visible answer text show no action.

## Motion & Interaction

- **Working bot faces:** Only the live face in a conversation, the bot row and the compact dock follow observed work. Built-ins move their eyes and hands; a custom picture keeps its crop with a moving corner icon. Pause redundant ring motion while the face moves. An open request takes precedence over the pose. Keep completed messages still and use static poses under reduced motion.
- **Mark on a bot's face (`.bot-mark`):** One accent pill on the top right corner of the bot row's face: the unread count (`1` to `9`, then `9+`), or three moving dots while the bot writes; both share the pill. It never covers the name. An open request hides the count, as its amber dot says more.

- **Bot chat activity.** While the bot works, connect up to two recent actions to the current line. Keep the live trail above the disclosure when it opens so the heading stays under the pointer. The latest live row leaves space above the composer for the first detail. Let the details fade in over 200ms without resizing the timeline during the animation. On a collapsed heading, show a hint after 320ms only for extra information such as a path. Never repeat the visible action label. Pair the scanning text with a small tool glyph in a fixed column. Only the current action animates, and its glyph follows the same motion and waiting rules as the text. Related calls share one label. Parallel agents share a disclosure while healthy, with up to three small marks. Keep blocked, failed, quiet and unfinished background workers visible. A soft 3.2s sweep changes only the current text from `--muted` to `--ink`. It stops on a request, a stall, completion, forced colors or reduced motion.
- **Attachments and links.** Give the filename the most space. The side-panel icon opens the same view as the name, the folder reveals the file, and the outward arrow in the panel opens the original in its default app. Keep Preview and Changes labeled. Show the site host above web content and retain a visible way back to the document. Keep web pages and raw HTML out of the app’s own document.
- **Finished work.** Place the disclosure directly beneath its own answer. Use a verified action title for a coherent run and a localized work log label otherwise. Keep normal step counts out of the summary. Preserve failure counts and a direct jump to the first failure. One hairline connects 13px tool rows with 12px monospace previews and trailing times. Rotate only the activated arrow and keep click targets at least 24px tall.
- **File details.** Lead with the filename and add a folder hint when two files share a name. Keep the full masked path available by hover, click and keyboard. Show the preview limit when a clipped command is visible.
- **Command approval.** Start at the same text column as the work log. Put the question, command, reason, folder and any risk warning above a compact row of actions. Give ordinary bot requests a neutral Allow once button next to Deny. Keep Deny first for flagged commands, plans and CLI sessions. Place session access, when offered, and recognized OMH rule attribution under More approval options. Never turn a plugin description into a shell command. A card that lists several scheduled jobs shows one checkbox per job, all ticked at first, with the whole of what each would do. It offers Allow selected and Deny only, and no number shortcuts, because a digit there reads as a job's number. Keep focus-scoped number shortcuts on every other card, and visible focus rings. Fold confirmed approvals into the completed answer’s log when the turn is known. Keep denials and expired requests visible.
- **Room approval.** The chat and the board show the same ask: Hermes' description, its reason and the whole command, with the answers under it and Deny first for a flagged command. A command over 400 characters or 8 lines shows its start, says how much of it that is, and keeps Allow off until the person opens the rest. With neither command nor description, offer Deny only and say why.

- **Named profiles (`tokens.css`):**
  - `--ease-snappy: cubic-bezier(0.05, 0.9, 0.1, 1)` — fast initial response, crisp deceleration (row focus, pane switches, split FLIP).
  - `--ease-out-quint: cubic-bezier(0.23, 1, 0.32, 1)` — drawer/panel reveals.
  - `--dur-focus: 140ms`, `--dur-pane: 160ms`, `--dur-panel: 180ms`.
- **What animates:** Focus/hover fills, split-pane FLIP transitions, collapsible panel width, live activity spinner/pulse, and `oh-my-her` 3D character (15 fps idle / 60 fps active, paused when hidden or folded).
- **First local setup:** The welcome screen and install review use the original pink app icon with its 24% corner radius. A bundled, stationary light trail and the mark enter once using opacity and transform, with no playback loop. Reduced motion shows the final artwork immediately. The four language choices stay visible above the scrollable review. The lowercase `start` button opens the review by click or Enter. Only a separate Install action runs the installer.
- **What never animates:** Initial message text appearance, static dividers, workspace backgrounds, or decorative idle gradients.
- **`prefers-reduced-motion: reduce` (`base.css`):** Globally collapses `animation-duration` and `transition-duration` to `0.001ms !important`, switches split-card animated edges to steady lines, and sets `oh-my-her` to reduced motion by default.

## Do's and Don'ts

- **Do** keep all surfaces 100% solid opaque matte and separate hierarchy by value step (`--bg` / `--side` / `--raise` / `--active-row`) plus 1px `--line`.
- **Do** preserve the Hermes male character silhouette (`omher-mark.png`) unboxed across all four callsites and keep the multi-hue violet → orchid → rose (→ gold on wordmark) gradient restrained to accent points.
- **Do** verify visual changes on the **real `apps/omher` UI** (via Vite + `e2e/mock-bridge.mjs` or `pnpm tauri dev`) in both Dark and Light themes at desktop widths.
- **Do** add/keep automated contrast tests in `src/theme/tokens.test.ts` whenever any token changes.
- **Don't** add `backdrop-filter: blur(...)`, translucent glass cards, semi-transparent modal surfaces, or frosted overlays. A terminal background the user turned on is the one exception to opaque surfaces, and it uses no blur filter either.
- **Don't** wrap active sidebar rows (`.bot.active`, `.m-row.active`) or the top-left Hermes mark in extra boxes or double borders (box-in-box clutter).
- **Don't** replace the Hermes character mark with generic abstract geometry, or drift back to neon hot-pink (`#d33c8d`) / neon lime (`#ccd465`) accents.
- **Don't** evaluate or present UI changes using hand-coded fake HTML mockups instead of the real application.

## Accessibility Constraints & Accepted Debt

- **Honored constraints:**
  - WCAG 2.2 AA contrast >= 4.5:1 for all text (including 11px `--quiet` and all 16 `--ansi-*` colors) and >= 3:1 for non-text UI marks, enforced by `src/theme/tokens.test.ts`.
  - Full keyboard paths: `Cmd/Ctrl+P` GotoPicker, `Cmd/Ctrl+T` / `Cmd/Ctrl+N` New Terminal, `Cmd/Ctrl+Shift+]`/`[` terminal cycling, `Cmd/Ctrl+D` / `Cmd/Ctrl+Shift+D` splits, `Ctrl+\`` bottom shell, `Alt+ArrowUp/Down` message navigation, and visible `:focus-visible` (`1px solid var(--quiet)`, `1px` offset).
  - Non-color-only state cues (icons + labels + ARIA attributes alongside status tones).
  - Single-pointer / keyboard alternatives to drags (split card height grip supports `ArrowUp`/`ArrowDown` and double-click reset; split actions have menu and shortcut equivalents).
  - Focus restoration when closing modals and pickers (`GotoPicker`, popovers).
- **Accepted debt (tracked for implementation/verification):**
  - Default `omh` (cool-slate) plus both surface-redefining themes (`hermes` and `amethyst`) are all enforced at WCAG 2.2 AA (`>= 4.5:1` text / `>= 3:1` UI) in both Dark and Light modes by `src/theme/tokens.test.ts` and `src/sessions/term/themes.test.ts`.
  - All six legacy `backdrop-filter: blur(...)` declarations (`gotoPicker.css`, `nowline.css`, `media.css`, `layout.css`, `sessions.css`, `term-media.css`) have been removed in favor of solid opaque matte surfaces.
  - Some compact icon-only toolbar buttons remain below 44×44 touch targets (desktop pointer environment; minimum 24×24 CSS px per WCAG 2.2 SC 2.5.8).
  - Lint status via `npx -y @google/design.md lint apps/omher/DESIGN.md`: **observed** (2026-12-08) — `0 errors`, `10 warnings` (all expected `orphaned-tokens` for structural/border/focus-ring/scrollbar/gradient-stop tokens not assigned as a component `backgroundColor`/`textColor`; `0` contrast, heading-order, or broken-reference findings).
  - Observed Visual QA and Accessibility PASS evidence: `not_observed` until fresh post-implementation captures and checks are recorded.

## Research Log

- **2026-12-08 — Local reference palette & visual direction:** Audited the maintainer's dark-obsidian multi-hue violet/orchid/rose/gold palette (`#08070D` void stage, `#100D14` sidebar, `#13111A` raised cards, `#27222E` / `#3B3350` solid hairlines, `#B9A3E9` lavender, `#EAAF55` warm gold) and verified WCAG 2.2 AA contrast across all Dark and Light surface/foreground pairs (0 failures).
- **2026-12-08 — Peer desktop terminal/agent workspace audit:** Reviewed KasaTerm, Orca, and Herdr workspace density patterns — adopted quiet solid-matte surface stepping, bare agent marks, and borderless active-row fill; rejected translucent glass chrome and nested card outlines.
- **2026-12-08 — Existing `apps/omher` codebase audit:** Inspected `src/theme/tokens.css`, `base.css`, `tokens.test.ts`, `sidebar/Sidebar.tsx`, `sessions/term/themes.ts`, `settings/Appearance.tsx`, `layout/layoutConfig.ts`, and all four `omher-mark.png` callsites; verified color-only preview renders on the real Vite + mock-bridge application before authoring this contract.
