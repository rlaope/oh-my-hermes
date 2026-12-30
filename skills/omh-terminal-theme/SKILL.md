---
name: "omh-terminal-theme"
description: "[omh] Terminal theme or mood on request, for omher: colours, a gradient or a picture behind the text, checked to read well, looked at, applied and easy to undo. Use when the user says: terminal-theme, terminal theme, omher theme, terminal background, terminal wallpaper, terminal colour scheme, terminal color scheme, make my terminal feel like."
license: MIT
author: "oh-my-hermes maintainers"
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, materials]
    category: materials
    phase: terminal-theme
    role: operator
    quality_tier: evidence-gated
    related_skills: [omh-frontend, omh-image-cards]
    fallback_for_tools: [skill_view]
---

# Terminal Theme

Required: the wish, in the person's words, a shell on the computer where omher runs. Output: one theme folder that `omher theme check` passes, what the theme looks like, from its preview, whether it shows now, and how to undo it.

Check text, cursor and selection over the actual background at different window sizes. Use `references/design-study.md` for relevant checks. Techniques are optional.

## Why This Exists

`terminal-theme` exists because a theme written from a mood tends to be hard to read, to look like any other purple gradient, and to be reported as done unseen. `omher theme check` measures every colour over the real background and names a value that passes, and `preview` lets you look before the person does.

## First Steps

- Find omher; it is not on `PATH`. macOS: `/Applications/omher.app/Contents/MacOS/omher`, or under `~/Applications`. Linux: `~/.local/bin/omher`. Windows: `omher.exe` in its folder under `%LOCALAPPDATA%`. Run it with `help` first. When that text has no `omher theme`, stop and say omher needs an update: an older one takes `theme` for a start of the app. Below, `omher` stands for that path.
- Read `references/theme-file.md`: the file format, and what makes a terminal theme good.
- Turn the wish into a plan before you write: the light in the scene, two or three colours from it, one accent for the cursor, dark or light, and gradient or picture.
- Run `omher theme list --json` and take an id that is not there. One marked `bundled` comes with omher: when it already is the wish, preview it and apply it instead. It cannot be edited, so a change to it is a new folder. Write the picture first and `theme.json` last.
- Run `omher theme check <id> --json`. Exit 3: each finding has the field, what it is and, where one exists, a value that only just passes as `try`; keep its hue, go a step past it, move its bright pair along, and check again. Exit 4: the picture was not measured; convert it to an sRGB PNG or JPEG. Go on only at exit 0.
- Run `omher theme preview <id>` and open the PNG it names. Ask: does the dim text read over the brightest part, does one colour shout, and would the person name their wish on seeing it? Too faint: lower `veil` toward `visible.every_colour`. Fix, check and look again. If you cannot open pictures, say that you did not look.
- Run `omher theme apply <id> --json` when they asked for the look, not only for a draft. It changes the look omher is in, dark or light, whatever the theme's `kind`; `look` names it, and `null` is the one omher is in when it takes the theme. When `visible` is false, say that omher shows it at its next start; `null` means that nobody knows whether omher runs. Later edits to an applied theme show at once.
- End with the theme's name, one line on what it shows, and the way back: Undo in omher's Settings > Terminal, or `omher theme undo`.

Contract: `references/full-contract.md` (examples, sibling boundaries, full artifact details).

## Workflow Lane

- Current lane: **Materials and visual summaries** - web, accessibility, visual QA, files, and packages.
- If intent belongs to another lane, hand back to `omh-routing` or name the adjacent workflow.
- Shared product, routing, compatibility, and evidence rules: `skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.

## When to Use

Use when the person wants omher's terminals to look another way, in any words: a mood, a place, a season, a picture of their own, or colours that are easier to read.

    Strong routing signals: `terminal-theme`, `terminal theme`, `omher theme`, `terminal background`, `terminal wallpaper`, `terminal colour scheme`, `terminal color scheme`, `make my terminal feel like`, `make my terminal look like`, `theme for my terminal`, `theme my terminal`, `터미널 테마 만들어`, `터미널 배경 바꿔`, `터미널 분위기`, `omher 테마`

## Catalog Metadata

Category: `materials`
Phase: `terminal-theme`
Hermes role: `operator`
Quality tier: `evidence-gated`
Reasoning demand: `standard`

Quality bar:

- Exit 0 from `check` is the least, not the goal: it means the text reads. Whether it looks like the wish is seen only in the preview.
- Set all sixteen colours, `foreground`, `background`, `cursor` and `selectionBackground`. A colour left out is omher's own and changes with the person's colour set.
- Keep what programs mean: red still reads as red, green as green, yellow as a warning.
- Leave `fontFamily`, `fontSize`, `lineHeight` and `padding` out unless the person asked: theirs stay in use.

Handoff policy:

Write the theme's own folder and run `omher theme` directly on the computer where omher runs. No code changes, so no coding handoff.

Safety rules:

- Write only inside `~/.omher/term-themes/<id>/`, a folder you made or were asked to change. Never edit another theme, omher's settings or `term-theme-choice.json`: `apply` and `undo` are the only way to change what is in use.
- A picture is the person's own, one you generated for this theme, or one whose license allows it. Record it in `author` and `license`. Without a known license, do not use it.
- Copy a person's file into the folder; never move, change or delete the original.
- `apply` refuses a theme that `check` does not pass. `--allow-findings` is the person's to give: use it only after you told them what is hard to read, or that the picture was not measured, and they asked to keep it.
- When a sandbox refuses the write to `~/.omher`, ask for that approval; do not look for another way in.

## Completion Checklist

- The last `omher theme check <id>` after the last change ended with exit 0.
- The preview was opened and looked at after the last change, or the answer says it was not.
- Only the theme's own folder was written, and `author` and `license` say where a picture came from.
- The answer says whether the theme shows now, from `apply`'s own output, and how to undo it.

## Recovery Notes

- `apply` exits 3: the file is not valid; run `check`. Exit 5: valid, but `check` does not pass it, and nothing changed. Fix what it lists.
- `undo` exits 1 with nothing to undo: the person picked or kept a theme since, and that choice stays. Say what its `shows` names: a theme whose folder is gone cannot come back.
- A finding without `try`: no value of that field passes alone; `need` says what else to change.
- The person dislikes it: run `omher theme undo`, then make a new id instead of patching the old one unseen.

## Runtime Evidence

Record observed delegation results; otherwise return `not_available` or `not_observed`.
Prepared OMH routing is not execution, review, CI, merge-readiness, or merge evidence.
- Treat wrapper memory/context summaries as advisory local context, not proof of opaque Hermes memory reads or changes.
Preserve workflow intent and stop conditions; verify before claiming completion.
Reply in the user's or channel's language across replies and progress updates (English tools never switch it; SOUL.md is fallback only); its SOUL.md persona owns tone, speech level, and sentence endings, and OMH shapes structure and content only. When the requested output is delivered, put any open points inside the result and end with no question or offer; only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it, not a list, a generic offer, or a footer; the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule.

Use Hermes-native subagent/delegation features when available: native subagents -> Hermes delegation when available, otherwise sequential lanes.
