---
name: "omh-show-reel"
description: "[omh] Video to make from an idea or a product: an explainer, motion graphics, kinetic type, a logo intro, a 3D scene, a data-viz animation, a music visual, a short or a source-grounded product film, authored and rendered to a measured MP4 with locale/export QA and source delivery. Use when the user says: show-reel, show reel, showreel, product showcase video, animated product film, motion showcase, animated portfolio, launch film."
license: MIT
author: "oh-my-hermes maintainers"
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, design]
    category: design
    phase: motion-production
    role: operator
    quality_tier: evidence-gated
    related_skills: [omh-image-cards, omh-frontend, omh-media-input, omh-terminal, manim-video, ascii-video, omh-materials-package, omh-visual-qa]
    fallback_for_tools: [skill_view]
---

# Show Reel

Choose a cut or continuous shot by what the viewer needs to follow. Verify the final encode. Use `references/design-study.md` for relevant checks. Techniques are optional.

## Why This Exists

`show-reel` owns the motion-production method for every authored video, from a 20-second idea explainer to a product film, so factual claims, visual decisions, locale timing, revision budget, measured exports, and delivery receipts cannot drift apart. It does not render inside OMH core.

## First Steps

- Read `references/film-loop.md` first, for every film: it names the one or two method files this film needs besides the renderer's own README, the cheap draft and the checks of each round. Open the remaining references when a question comes up, not up front.
- Pick the lane. A video from an idea with no product claim, real UI or brand asset on screen takes the idea lane: `## Idea Videos` below and `references/genres.md`. A product, launch, brand or work film, or any product fact on screen, takes the full method: read `references/brief-and-locales.md` and `references/storyboard-and-evidence.md` before proposing visuals.
- Recover objective, audience, channel, duration, aspect ratio, fps, size cap, source/brand permissions and tool availability from supplied context; honor explicit format and duration, ask only for irretrievable hard facts, and label reversible creative assumptions. A shot of a UI that exists is drawn from that product's own renderer output, never a look-alike, and every product fact on screen is copied from its canonical source and cited.
- Resolve content language from current explicit user/audience/channel instructions, then applicable stable preferences, then user language. Keep reply_language matched to the active user or channel (with host persona voice) and separate content_locale, onscreen_text, subtitle_text, pronunciation_text, voice_policy, font_policy, and direction_policy; never replace literal IDs, commands, URLs, or trademarks.
- Preserve an approved direction during matching or repair. Keep verification read-only. For open work, explore independent concepts only where a choice remains. Honor the brief and budget. Read `toolkit/README.md` under the loaded skill directory with a file reader when `render.mjs` is the renderer, and `references/renderer-adapter.md` for any other; a missing renderer means HOLD on a requested video, not a completed delivery.
- A shot of people, places or weather can be a generated clip when `video_generate` is in your tool list or tool_search finds it: read `references/generated-clips.md`, take the whole shot table through `omh-spend-gate`, and settle the still frames first. Without the tool, use supplied footage or a drawn shot and say so.
- If the reel is captured from a game or simulation instead of authored from static assets, read `references/game-capture.md` before capture and timeline authoring: `timeline.json` is the single source of truth for events, SFX cues and titles, the source game version is pinned and recorded, a gameplay event that needs SFX and has no cue is HOLD, and a real voice keeps its provenance and is never impersonated by synthesis.
- A remake of a supplied reference video, or a sequence written as a shot contract, starts from `references/cut-sheet.md` and a measurement of the reference. `references/kinetic-type.md` (hype type, never for explainers or evidence films) and `references/launch-film.md` (a 60-120 s launch film of a product the team can run) are optional methods, and the single-stat brand promo recipe in `references/craft-design.md` is for the brief that fits it; the brief, rights and required copy take precedence.

## Idea Videos

An explainer, motion graphics, kinetic type, a logo or title intro, a 3D scene, a data-viz animation, a music visual or a short, with no product claim, real UI or brand asset on screen, takes this lane. It skips the source register, the rights register and the full concept comparison; it never skips a render.

- Defaults, each labeled as an assumption and overridden by anything the user said: the channel's shape (9:16 for a Reel, Short or TikTok, else 16:9 1920x1080), 30 fps, 20-30 s when no duration is given, muted unless music is asked for, on-screen text in the user's language. Ask only for a fact that cannot be recovered.
- Probe the renderer read-only before writing, because the file you write depends on it: the `hyperframes` CLI only when `command -v hyperframes` finds it (`npx` would download it), then `toolkit/scripts/render.mjs` (setup in `toolkit/README.md`: `skill_view(name='omh-show-reel', file_path='toolkit/README.md')`) with a local Chrome, `puppeteer-core` and FFmpeg, then a frame renderer already installed (such as Python with Pillow) piped to FFmpeg. If none runs, HOLD with the exact install command and ask for consent once; never install, download fonts or call a paid API on your own.
- Author for the renderer found, with a deterministic seek and no `Math.random()` or wall clock: HyperFrames takes `data-*` timing and a paused GSAP timeline; `render.mjs` renders only a `new_project.py NEW --font FILE` scaffold, not a standalone HTML.
- Work through `references/film-loop.md`: story on a rough cut, worst beat first, then the encoded file. Measure codec, dimensions, fps, duration, size and sha256 with `ffprobe` and deliver the path with those facts. A storyboard or an HTML file alone is HOLD, not delivery.
- Hold the camera still when the action carries the beat, keep required dates, captions and evidence readable, and leave out decorative meta text (window titles, dimension labels, invented paths).
- A product claim, a real UI or a brand asset on screen moves the video to the full method below.

**Do Not Use When:** A math proof, equation or algorithm animation in the 3Blue1Brown style belongs to Hermes' bundled `manim-video` skill; converting existing footage to ASCII art belongs to `ascii-video`.

## Production Method

This section is for product, launch, brand and work films. An idea video needs none of its files, registers or manifests: `references/film-loop.md` and the checks it names are the whole method.

Read `references/procedure.md` for the ordered brief → source verification → concept selection → segment direction → measured timing → authored motion → critique/revision → export → QA → delivery method. `references/full-contract.md` owns boundaries, quality and completion criteria; read it before production, not after export.

Require actual style frames and a moving draft checked by `motion_check.py`, keep/fix/rebuild critique and a weakest-scene revision budget. Inspect the final encoded artifact at delivery-size; no tiny crowded labels or PASS from full-resolution stills alone. Requested video, codec/color/filesize, cut/motion, localization and source-package checks need observed receipts or remain HOLD.

Required: objective/audience/channel, explicit duration/format/budget, source/brand rights and available tools. Outputs: brief, source register, concept selection, storyboard, timing map, renderer handoff, preview review, export, QA and delivery manifests. These are authored contracts, not new executable schemas or core runtime operations. Missing renderer permits useful preparation, never a completed video claim.

## When to Use

Use when a user wants a video authored from an idea or a product: an explainer of how something works, motion graphics or kinetic type, a logo or title intro, a 3D scene, a data-viz animation, a music visual, a short or vertical version, or a product, launch or work showcase, from the brief to a rendered, measured MP4, localized variants and source delivery.

## Catalog Metadata

Category: `design`. Phase: `motion-production`. Hermes role: `operator`. Quality tier: `evidence-gated`. Detailed quality and authority checks: `references/full-contract.md`.

## Completion Checklist

- For the full method, load the full-contract checklist and `references/render-qa-delivery.md` before claiming completion. For every film, separate generated, attached, received and published.
- Preserve the user's stop conditions, language choices and literal tokens. Keep conversation reply language and host voice independent of content language.
- Report actual files, source package, observed checks and every missing required check; publication needs separate exact-target approval, and every paid call on the user's own credits or plan (ElevenLabs narration, voice, STT, SFX or music; codex images or `codex exec` text runs) runs only after `omh-spend-gate`'s card and their typed yes to it.

## Recovery Notes

- If source rights, audience facts or explicit requirements conflict, HOLD and ask only the decision-changing question. Label reversible creative assumptions instead of blocking on them.
- Missing renderer/font/voice or failed/partial exports remain visible; do not install tools, call APIs or fabricate receipts.

## Workflow Lane

- Current lane: **Materials and visual summaries** - web, accessibility, visual QA, files, and packages.
- If intent belongs to another lane, hand back to `omh-routing` or name the adjacent workflow.
- Shared product, routing, compatibility, and evidence rules: `skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.

## Runtime Evidence

Preferred harness for this skill: `show-reel`.

```sh
omh runtime record --skill show-reel --harness show-reel --status started
```

Record observed delegation results; otherwise return `not_available` or `not_observed`.
Prepared OMH routing is not execution, review, CI, merge-readiness, or merge evidence.
- Treat wrapper memory/context summaries as advisory local context, not proof of opaque Hermes memory reads or changes.
Preserve workflow intent and stop conditions; verify before claiming completion.
Reply in the user's or channel's language across replies and progress updates (English tools never switch it; SOUL.md is fallback only); its SOUL.md persona owns tone, speech level, and sentence endings, and OMH shapes structure and content only. When the requested output is delivered, put any open points inside the result and end with no question or offer; only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it, not a list, a generic offer, or a footer; the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule.

Use Hermes-native subagent/delegation features when available: native subagents -> Hermes delegation when available, otherwise sequential lanes.
