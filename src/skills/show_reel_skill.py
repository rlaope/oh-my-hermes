"""Original multilingual motion-production method; pure prepared catalog data.

Conceptual source: revfactory/showreel at
64521220a2f8e91cb9894400c48c15b7f45205d6 (MIT, Copyright 2026
Minho Hwang (revfactory)). This method prose is original; the craft references
are attributed translations, and the separately packaged toolkit contains the
upstream engine and explicitly attributed modified MIT companion code.
This module grants no execution, network, installation, or publication authority.
"""
from __future__ import annotations

from .catalog_types import ExpertQuestion, HermesSkillLine, ProcedureCheck, ProcedureBail, ProcedureStep, SkillDefinition, SkillExample

SHOW_REEL_ARTIFACTS = (
    "show_reel_brief/v1",
    "show_reel_source_asset_register/v1",
    "show_reel_concept_selection/v1",
    "show_reel_storyboard/v1",
    "show_reel_timing_map/v1",
    "show_reel_renderer_handoff/v1",
    "show_reel_preview_review/v1",
    "show_reel_export_manifest/v1",
    "show_reel_qa_report/v1",
    "show_reel_delivery_manifest/v1",
)
_BRIEF, _SOURCES, _CONCEPT, _STORY, _TIMING, _ADAPTER, _PREVIEW, _EXPORT, _QA, _DELIVERY = SHOW_REEL_ARTIFACTS
_INPUTS = ("objective audience and channel", "duration format and budget", "source brand and asset permissions", "available production tools")

DEFINITION = SkillDefinition(
    "show-reel",
    "Video to make from an idea or a product: an explainer, motion graphics, kinetic type, a logo intro, a 3D scene, a data-viz animation, a music visual, a short or a source-grounded product film, authored and rendered to a measured MP4 with locale/export QA and source delivery.",
    ("show-reel", "show reel", "showreel", "product showcase video", "animated product film", "motion showcase", "animated portfolio", "launch film", "product teaser video",
     "promo video", "promotional video", "launch video", "product launch video", "product video",
     "teaser video", "sizzle reel", "hyperframes video",
     "motion graphics", "kinetic typography", "logo intro animation", "music visualizer"),
    "Use when a user wants a video authored from an idea or a product: an explainer of how something works, motion graphics or kinetic type, a logo or title intro, a 3D scene, a data-viz animation, a music visual, a short or vertical version, or a product, launch or work showcase, from the brief to a rendered, measured MP4, localized variants and source delivery.",
    category="design", phase="motion-production", hermes_role="operator",
    delegation_boundary="retained-catalog-intent",
    progressive_disclosure=True,
    required_inputs=_INPUTS,
    expert_questions=(
        ExpertQuestion(_INPUTS[0], "Who should watch this, on which channel, in which content language, and what should they understand or do?", "누가 어떤 채널에서 어떤 언어로 보고 무엇을 이해하거나 행동해야 하나요?"),
        ExpertQuestion(_INPUTS[1], "Which duration, dimensions/aspect ratio, fps, size cap, deadline and revision budget are explicit?", "명시된 길이, 크기와 비율, fps, 용량 상한, 기한과 수정 예산은 무엇인가요?"),
        ExpertQuestion(_INPUTS[2], "Which source revisions, brand assets and usage/voice permissions are approved, and what may be shared?", "승인된 출처 버전, 브랜드 자료와 사용·음성 권한은 무엇이며 어디까지 공유할 수 있나요?"),
        ExpertQuestion(_INPUTS[3], "Which local production tools and licensed fonts are already available in the approved workspace?", "승인된 작업 폴더에서 이미 사용할 수 있는 제작 도구와 라이선스가 확인된 폰트는 무엇인가요?"),
    ),
    expected_outputs=SHOW_REEL_ARTIFACTS,
    why_this_exists="`show-reel` owns the motion-production method for every authored video, from a 20-second idea explainer to a product film, so factual claims, visual decisions, locale timing, revision budget, measured exports, and delivery receipts cannot drift apart. It does not render inside OMH core.",
    opening_steps=(
        "Pick the lane first. A video from an idea with no product claim, real UI or brand asset on screen takes the idea lane: read `## Idea Videos` below, `references/genres.md`, and `toolkit/README.md` only when `render.mjs` is the renderer, then skip to production. The other steps here name full-method files the idea lane does not need; a product, launch, brand or work film, or any product fact on screen, takes the full method.",
        "Full method: read `references/brief-and-locales.md` and `references/storyboard-and-evidence.md` before proposing visuals. Recover objective, audience, channel, duration, aspect ratio, fps, size cap, source/brand permissions, and tool availability from supplied context; honor explicit format and duration, ask only for irretrievable hard facts, and label reversible creative assumptions. A shot of a UI that exists is drawn from that product's own renderer output, never a look-alike, and every product fact on screen is copied from its canonical source and cited.",
        "Resolve content language from current explicit user/audience/channel instructions, then applicable stable preferences, then user language. Keep reply_language matched to the active user or channel (with host persona voice) and separate content_locale, onscreen_text, subtitle_text, pronunciation_text, voice_policy, font_policy, and direction_policy; never replace literal IDs, commands, URLs, or trademarks.",
        "Preserve an approved direction during matching or repair. Keep verification read-only. For open work, explore independent concepts only where a choice remains. Honor the brief and budget. Full method: read `references/craft-workflow.md` (the full upstream production method), `toolkit/README.md` under the loaded skill directory with a file reader, then `references/renderer-adapter.md` before choosing tools; a missing renderer means HOLD on a requested video, not a completed delivery.",
        "If the reel is captured from a game or simulation instead of authored from static assets, read `references/game-capture.md` before capture and timeline authoring: run the simulate → capture → timeline.json → finish edit pipeline with `timeline.json` as the single source of truth for events, SFX cues and titles, pin and record the source game data version/build, map every gameplay event that needs SFX to a cue in timeline.json (an unmapped event is HOLD), apply the shorts defaults (1080x1920, black letterbox bars, centered white title, fade-in, tuned BGM start offset) only as brief-overridable defaults, and record voice provenance (source clip URL, sha256, excerpt range) for any real voice — never synthesizing an impersonation of a real voice actor or person and labeling timbre-alike or synthetic voice methods honestly in credits, with performer/IP permissions handled in the existing assets-and-rights flow.",
        "If the selected concept is kinetic typography for a hype launch or teaser, read `references/kinetic-type.md` before beat-sheet and scene authoring; this opt-in lane never applies to explainers or evidence films.",
        "If the selected concept is a 60-120 s launch film of a product the team can run and capture, read `references/launch-film.md` before the act sheet and scene authoring. Use the single-stat brand promo recipe in `references/craft-design.md` only when the brief fits.",
        "If the film is a cut-driven sequence written as a shot contract for a builder or a text-to-video generator, or a remake of a supplied reference video, read `references/cut-sheet.md` before writing shots: contract line, subject lock, one row per cut, sound with the rows, measured reference timing, numbered FIX rounds. The brief, rights and required copy take precedence.",
    ),
    handoff_policy="Keep brief, source verification, concept selection, storyboard, critique, and evidence synthesis with the current host. Use only explicitly selected available production tools in an approved workspace. Load `references/procedure.md` for the ordered method and the production references for working templates; the optional local toolkit is declared data, never automatically executed. A prepared handoff is not a render, translation review, listening check, attachment, or publication; never add a core render command.",
    procedure_checks=(
        ProcedureCheck("reel_brief_check", ("objective", "audience_channel", "format_duration_budget", "locale_precedence", "language_tracks", "literal_tokens", "unknowns"), "Require the brief and separate language tracks with decision basis; HOLD on conflicting explicit requirements or missing irretrievable facts, never on an aesthetic choice the author can label as an assumption."),
        ProcedureCheck("reel_source_check", ("claim_source_version", "evidence_class", "brand_verification", "asset_rights", "consent", "conflicts", "product_capture_source", "literal_fact_citations"), "An idea video with no product claim, real UI or brand asset on screen records `no_product_claims` and needs no source or rights register; a literal fact it shows (a date, a command, a number) is still copied from a named source. Otherwise bind claims to dated versioned sources and assets to rights and consent; HOLD on unresolved brand/source conflicts or rights. Label concept visuals as concept on screen and in the manifest, never as captured product evidence. Draw every real product surface from that product's renderer output or capture at a named revision, with the command that produced it, and keep the identity marks it renders such as its logo. A look-alike of a UI that exists is HOLD; an invented UI not yet built passes only when visibly labeled concept; a stylised treatment of a real UI passes when the brief asks for it and it is labeled. Copy every product fact on screen (install command, command and flag names, package name, URL, count) byte-for-byte from its canonical source and cite the path; a fact written from memory is HOLD."),
        ProcedureCheck("reel_concept_check", ("candidates", "shared_rubric", "selection", "rejected_alternatives", "revision_budget"), "For an approved direction, keep its reference as the selection and record any requested change. Keep verification read-only. For open work, justify candidate count by the brief, uncertainty and budget. Compare independent approaches on audience fit, evidence clarity, native script, motion intent, feasibility and legibility. Leave rejected_alternatives empty when no alternative was tried."),
        ProcedureCheck("reel_story_check", ("segments", "source_asset_ids", "art_direction", "motion_intent", "locale_runs", "distinct_compositions", "frame_fill", "clear_space", "decorative_text", "palette_families"), "Every segment must bind time, message, source/asset IDs, medium, palette, typography, texture, composition, movement and transition. Distinguish independent portfolio pieces through their own subject, composition or movement. Keep useful repetition for comparison. For a continuous action, preserve subject identity and screen direction as the state changes. HOLD invented product UI or unsupported claims unless visibly labeled concept. Before the first style frame, size a product-led shot from the subtitle mode (`references/craft-design.md`): with no subtitles it is full-bleed, the full frame minus the 46 px edge inset (at least about 988 px tall at 1080p) with the 9:16 UI zones still clear; with subtitles it fills at least 90% of the width and height of the body safe area and the subtitle band stays clear; text rows are at least 2% of the frame's shorter side; keep at least one of its own text rows between a logo or identity mark and the frame or window edge, intentional crops excepted; add no meta text the product does not render (window title, dimension label, invented path); list every hue family and its role, including semantic states and data series. Preserve brand colors. For one focal claim start with at most one extra accent family."),
        ProcedureCheck("reel_timing_check", ("audio_mode", "measured_cues", "reading_time", "pronunciation_approval", "voice_rights", "sync_status"), "Use measured native-script reading and actual utterance timing, not a fixed character-per-minute formula. When narration is needed require pronunciation, supported locale, voice consent and measured word cues before scene locking; music-only uses beat cues, muted channels need no audio or STT."),
        ProcedureCheck("reel_adapter_check", ("selected_executor", "capabilities", "workspace_scope", "deterministic_time", "commands_timeout_cancel", "partial_resume", "font_readiness", "toolkit_provenance", "source_bound_run"), "A selected renderer needs observed capability and a bounded reproducible recipe with time-based seek, timeout/cancel and partial/resume policy; HOLD missing capability, pageerror or font readiness, and never install tools, download fonts or call paid APIs implicitly."),
        ProcedureCheck("reel_preview_check", ("style_frames", "draft", "transition_strips", "keep_fix_rebuild", "weakest_scene", "revision_spend", "delivery_size_review", "strongest_scene", "anti_slide_review", "composition_variety", "before_after_and_boundaries", "product_gap"), "Inspect actual style frames, then a rendered draft through `motion_check.py`, its frame strip and transition strips at delivery-size, played where the host can; record keep/fix/rebuild for the weakest scene. For an observed defect in scope, repair within budget, re-render and compare. Keep a valid take. Judge a held composition against the brief's motion limits. REVISE a stagnant beat, preserve a deliberate reading hold or a continuous action. Isolated stills without the motion check cannot pass motion QA. When the weak part is the product being shown rather than its staging, record a product_gap naming the missing capability and report it to the user; effects do not fill a thin feature."),
        ProcedureCheck("reel_export_check", ("files_hashes", "codec_dimensions_fps_duration", "color_metadata", "filesize_cap", "audio_metrics", "av_sync"), "Record measured hashes, size, duration, fps, codec, color primaries/range and channel constraints; HOLD unsupported codec, oversized output or missing measurements. Audio requires loudness/true peak and A/V sync, with STT only when speech exists; numerical results are not listening evidence."),
        ProcedureCheck("reel_qa_check", ("content_brand", "locale_font_bidi", "cut_motion", "delivery_size_legibility", "temporal_audio", "critical_defects", "disposition", "evidence_refs", "technical_verdict", "artistic_verdict", "playback_verdict", "listening_verdict", "literal_copy"), "Return PASS/REVISE/HOLD per check and overall HOLD on any critical or unobserved required check; check the final file at delivery size: `playback_verdict` rests on what an agent can verify, `qa_check.py` and `motion_check.py` over every frame plus viewed frames at 1 s steps and both sides of each cut; `listening_verdict` rests on loudness, true peak, sound length and measured onsets against cues. Full-speed watching and hearing are the owner-watch item: list it as pending in `evidence_refs` unless someone watched, never as observed; pending alone does not block PASS. Check native line breaks, shaping and mixed RTL/LTR runs. Read every on-screen literal against the source register: a product fact that differs from its cited source, or a count that disagrees with its noun (1 agents), is REVISE. No linguistic completeness, accessibility safety or human listening claim follows from automated metrics."),
        ProcedureCheck("reel_delivery_check", ("generated_files", "attachment_receipt", "recipient_state", "publication_approval", "source_package", "missing_evidence"), "Separate generated, attached, received and published; a local path proves no transfer. Package reproduction sources, pinned tool versions, locale variants, licenses and QA receipts without secrets/private originals. External upload, spend and publication require exact-target approval and readback; missing requested video or QA keeps delivery HOLD."),
    ),
    procedure_steps=(
        ProcedureStep("reel_brief", "analysis", _INPUTS, (_BRIEF,), ("reel_brief_check",), "Create the audience brief with explicit duration/format, language decision basis, separate reply/content/subtitle/pronunciation/voice/font/direction tracks, literal tokens, budget and missing facts; retrieve what is available before asking."),
        ProcedureStep("reel_verify_sources", "validation", (_INPUTS[0], _INPUTS[2]), (_SOURCES,), ("reel_source_check",), "For an idea video with nothing of a product on screen, record `no_product_claims` and move on. Otherwise verify claim provenance, revision, brand identity, screenshots, font and asset rights; distinguish supplied, observed, vendor-asserted, inferred and concept. Resolve conflicts or HOLD; never fabricate metrics, customers or real demos.",
            on_fail=ProcedureBail(
                still_stands=('show_reel_brief/v1',),
                downgrade_to='unresolved',
                handback='Return show_reel_source_asset_register/v1 with unresolved source revisions, rights, consent and literal-fact citations, plus the decision-changing question needed to clear HOLD.',
            ),
        ),
        ProcedureStep("reel_select_concept", "analysis", (_INPUTS[0], _INPUTS[1], _INPUTS[2]), (_CONCEPT,), ("reel_concept_check",), "Retain an approved direction and limit repair to the requested change. Keep verification read-only. For open work, draft independent candidates before critique when alternatives clarify a decision. Honor the requested count, otherwise size exploration to uncertainty and budget. Record assumptions, selection and any rejected alternatives under one shared rubric. Idea videos may use or adapt `references/genres.md`."),
        ProcedureStep("reel_direct_segments", "production", (_INPUTS[0], _INPUTS[1], _INPUTS[2]), (_STORY,), ("reel_story_check",), "Author each timed segment with message, source/asset IDs, medium, palette, typography, texture, layout, camera/object movement and transition. Name what changes the viewer's focus and what carries across each cut. Bind native-script text runs and visibly distinguish concept from captured product evidence.",
            on_fail=ProcedureBail(
                still_stands=('show_reel_brief/v1', 'show_reel_concept_selection/v1', 'show_reel_source_asset_register/v1'),
                downgrade_to='tentative',
                handback='Return show_reel_storyboard/v1 with the failing segments, source/asset bindings, composition and native-script legibility defects marked for revision.',
            ),
        ),
        ProcedureStep("reel_measure_timing", "production", (_INPUTS[0], _INPUTS[1], _INPUTS[3]), (_TIMING,), ("reel_timing_check",), "Select muted, music-only or narration mode only as needed; measure reading, approved pronunciation and word/beat cues before locking scene times, keep literal onscreen text separate, and HOLD unsupported voice locales or consent.",
            on_fail=ProcedureBail(
                still_stands=('show_reel_brief/v1', 'show_reel_concept_selection/v1', 'show_reel_source_asset_register/v1', 'show_reel_storyboard/v1'),
                downgrade_to='unresolved',
                handback='Return show_reel_timing_map/v1 with available measured cues, missing reading or pronunciation evidence and unresolved voice rights, leaving scene times unlocked.',
            ),
        ),
        ProcedureStep("reel_author_motion", "production", _INPUTS, (_ADAPTER,), ("reel_adapter_check",), "Read the installed `toolkit/README.md`, `references/motion-techniques.md`, `references/craft-engine.md` and `references/craft-techniques.md` with ordinary file tools; write scenes fresh from the segment art direction with the engine or another observed host-tool recipe. Bind toolkit provenance and source-bound run receipts, safe inputs/cwd, versions, deterministic seek, commands, timeout/cancel and font readiness; serial capture has no resume/chunk claim. Author motion without hidden installs or core subprocesses.",
            on_fail=ProcedureBail(
                still_stands=('show_reel_brief/v1', 'show_reel_concept_selection/v1', 'show_reel_source_asset_register/v1', 'show_reel_storyboard/v1', 'show_reel_timing_map/v1'),
                downgrade_to='not_observed',
                handback='Return show_reel_renderer_handoff/v1 with the bounded recipe, missing capability or font evidence, timeout/cancel limits and partial-resume boundaries, without claiming a render.',
            ),
        ),
        ProcedureStep("reel_review_revise", "validation", (_INPUTS[0], _INPUTS[1], _INPUTS[3]), (_PREVIEW,), ("reel_preview_check",), "Render style frames, then a draft checked with `motion_check.py`, its frame strip and transition strips at delivery-size; record keep/fix/rebuild by scene, identify strongest and weakest scenes, preserve purposeful repetition and fix a located defect within scope. After edits re-render and compare same-time before/after plus both cut boundaries. Stop when criteria are met or budget runs out and report remaining defects.",
            on_fail=ProcedureBail(
                still_stands=('show_reel_brief/v1', 'show_reel_concept_selection/v1', 'show_reel_renderer_handoff/v1', 'show_reel_source_asset_register/v1', 'show_reel_storyboard/v1', 'show_reel_timing_map/v1'),
                downgrade_to='tentative',
                handback='Return show_reel_preview_review/v1 with observed previews, missing motion checks, keep/fix/rebuild findings and remaining weakest-scene work at the revision budget.',
            ),
        ),
        ProcedureStep("reel_export", "production", (_INPUTS[1], _INPUTS[3]), (_EXPORT,), ("reel_export_check",), "Export actual master/share variants as requested; measure codec, color, dimensions, fps, duration, filesize and hashes, audio loudness/true peak and sync when audio exists. Keep failed and partial outputs distinct from final files.",
            on_fail=ProcedureBail(
                still_stands=('show_reel_brief/v1', 'show_reel_concept_selection/v1', 'show_reel_preview_review/v1', 'show_reel_renderer_handoff/v1', 'show_reel_source_asset_register/v1', 'show_reel_storyboard/v1', 'show_reel_timing_map/v1'),
                downgrade_to='not_observed',
                handback='Return show_reel_export_manifest/v1 separating failed or partial files from final files and listing missing codec, color, size, hash and audio measurements needed before export can pass.',
            ),
        ),
        ProcedureStep("reel_validate", "validation", _INPUTS, (_QA,), ("reel_qa_check", "reel_export_check"), "Check the final file at delivery size over every frame and at each cut, content/brand, localized native line breaks, glyph fallback, Arabic shaping/bidi isolation, cuts, motion and audio; return evidence-linked PASS/REVISE/HOLD, keep technical, artistic, playback and listening verdicts independent, and hand full-speed viewing and hearing to the person as the owner-watch item; never whole-video PASS from a screenshot, score, metric or preset.",
            on_fail=ProcedureBail(
                still_stands=('show_reel_brief/v1', 'show_reel_concept_selection/v1', 'show_reel_export_manifest/v1', 'show_reel_preview_review/v1', 'show_reel_renderer_handoff/v1', 'show_reel_source_asset_register/v1', 'show_reel_storyboard/v1', 'show_reel_timing_map/v1'),
                downgrade_to='tentative',
                handback='Return show_reel_qa_report/v1 with evidence-linked REVISE/HOLD findings, missing required checks and separate technical, artistic, playback and listening verdicts for the next correction.',
            ),
        ),
        ProcedureStep("reel_deliver", "validation", _INPUTS, (_DELIVERY,), ("reel_delivery_check", "reel_qa_check"), "Deliver requested files and source package with selected sources, pinned versions, licenses, locale variants, regeneration recipe and QA receipts; distinguish generated/attached/received/published with exact-target readback and honest missing evidence. HOLD a video request if only a storyboard exists.",
            on_fail=ProcedureBail(
                still_stands=('show_reel_brief/v1', 'show_reel_concept_selection/v1', 'show_reel_export_manifest/v1', 'show_reel_preview_review/v1', 'show_reel_qa_report/v1', 'show_reel_renderer_handoff/v1', 'show_reel_source_asset_register/v1', 'show_reel_storyboard/v1', 'show_reel_timing_map/v1'),
                downgrade_to='not_observed',
                handback='Return show_reel_delivery_manifest/v1 with generated files, available source-package files, QA receipts and missing attachment or recipient evidence, keeping transfer and publication unconfirmed.',
            ),
        ),
    ),
    artifact_expectations=("Keep media, source files and authored text in the approved project folder; durable OMH records contain only bounded safe references, digests, states and gaps, never raw media, private source text or credentials.",),
    safety_rules=(
        "No automatic network/model/API calls, subprocess execution, dependency installation, font downloads, account discovery, voice cloning or paid defaults inside core; every chosen external action needs scope and authority.",
        "A renderer unavailable, timeout, pageerror, missing font or partial export is HOLD or failed, never successful delivery. Never invent a tool receipt, translation, listening review or product capture.",
        "Use user/official/rights-cleared assets first; generated visuals carry generation provenance and concept labels. Publish/spend/voice cloning requires separate explicit consent and exact-target approval.",
        "A paid call billed to the user's own subscription credits or plan usage (`eleven.py` and `narrate.py` narration, voice, STT, SFX or music; every codex image run, `codex_imagegen_batch.sh` and `codex_ref_image.sh` alike; every `codex exec` text run, the script review and concept candidates, with its spend-only cap set in calls) goes through `omh-spend-gate` first: its card names the exact target (the lines, voice and model, or the job and its length) with the expected credits read from the provider's own price for that model, `references/craft-brief.md`'s estimates serving only as a rough guide, or says the cost is unknown so the gate's spend-only cap applies; the person's typed yes to that card is the exact-target spend approval for that run only.",
    ),
    quality_tier="evidence-gated",
    quality_bar=(
        "Preserve the approved direction for a match or repair. Use independent options for open decisions and record the selection, assumptions and per-segment art direction. Preserve source-grounded motion and explicit duration, format and audio requirements.",
        "Use keep/fix/rebuild critique and a weakest-scene revision budget. Require delivery-size moving evidence and check both cut boundaries after a change. Technical metrics never fill the artistic verdict or stand for watching or hearing.",
        "Read `references/assets-and-rights.md`, `references/render-qa-delivery.md` and `references/source-package.md` before export and delivery; missing required evidence keeps HOLD, never fabricated success.",
    ),
    do_not_use_when=(
        "Only a static infographic or summary card is needed; use `img-summary`.",
        "The request is a website, landing page or interactive UI build, or an animation inside an app's own UI (a button, modal, page transition or loading state); use `frontend`.",
        "Summarizing or transcribing a recording that already exists; use `media-input-operator`. Trimming, converting or burning in captions is plain ffmpeg through `command-operator`.",
        HermesSkillLine("A math proof, equation or algorithm animation in the 3Blue1Brown style belongs to Hermes' bundled `manim-video` skill; converting existing footage to ASCII art belongs to `ascii-video`.", ("manim-video", "ascii-video")),
        "The output is a deck, PDF, spreadsheet or office document; use `materials-package`.",
        "Only a premium layout quality assessment is wanted; use `design-quality-gate`.",
        "The user already has rendered frames and needs a visual verdict, not new production; use `visual-qa`.",
        "Routine trimming, file conversion, live broadcasting, fishing equipment, tape storage, film criticism and social posting alone do not need this method.",
    ),
    good_example=SkillExample("Create a 20-second muted product showcase video for a Japanese audience using these approved screenshots and English brand names.", "Verify sources and locale, compare possible openings, direct segments, author motion with available tools, inspect the measured export, and deliver sources with honest gaps.", "An authored time-based showcase needs one coherent production method, not only an image prompt or critique."),
    bad_example=SkillExample("Convert this existing clip to a smaller MP4.", "Use a scoped media conversion tool; do not begin concept development.", "An existing file conversion is not an authored showcase."),
    final_checklist=(
        "Brief, source rights, selected concept and per-segment art direction exist; current explicit audience language beats stable preferences and user language, with reply and each content track kept separate.",
        "Actual style frames, a motion-checked draft, keep/fix/rebuild, weakest-scene review and delivery-size checks are observed or HOLD; codec/color/filesize, cuts, motion and locale QA are not inferred from file existence.",
        "Requested video and source package are generated and transferred only when receipts exist; source package is reproducible and rights-cleared, and every missing evidence item remains named.",
    ),
    recovery_notes=(
        "If sources, rights or irretrievable audience facts conflict, HOLD and ask one decision-changing question; label creative assumptions rather than interviewing for every aesthetic choice.",
        "If font, renderer or voice capability is unavailable, return the useful storyboard and source handoff but keep the requested video HOLD; offer a subtitle-only or available-tool alternative without silently changing scope.",
        "If revision budget is exhausted or export/transfer fails, keep the last observed partial state, exact defect and next repair; do not claim completion or retry an external mutation blindly.",
    ),
    situations=("a concept needs a short animated explainer", "a channel or brand needs a logo intro", "our work needs a compelling introduction", "turn approved product captures into a timed narrative", "portfolio needs movement instead of static slides", "audiences need different scripts and reading rhythms", "short product teaser with reproducible sources"),
)
