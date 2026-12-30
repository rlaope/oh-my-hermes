"""Offline design studies shared by the operator query and installed skills."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Probe:
    capability: str
    check: str


@dataclass(frozen=True)
class Study:
    question: str
    techniques: tuple[str, ...]
    challenge: str
    probes: tuple[Probe, ...]


@dataclass(frozen=True)
class InteractionTrial:
    exercise: str
    interrupt: str
    expected: str


# Observable scenarios, independent of the animation library or art direction.
# Run in a reversible test setting. The operator query never drives a control.
INTERACTION_TRIALS = {
    "drag": InteractionTrial(
        "Grab a movable item off center. Cross a target slowly, then reverse before letting go.",
        "Leave the hit area, cancel during the drag, then repeat with a simple tap or click alternative.",
        "The grab offset stays stable. Cancellation leaves no drop or stuck capture. The alternative reaches the same result as a completed drag.",
    ),
    "scrub": InteractionTrial(
        "Move a playhead or value slowly across a boundary, then fling and take hold again before it settles.",
        "Reverse at the limit, cancel a preview and reach the same value with the keyboard.",
        "The control resumes from its visible position. The value, preview and committed output agree after release. No stale settle overwrites the new choice.",
    ),
    "transition": InteractionTrial(
        "Open an item from a scrolled collection. Follow its identity into detail and back.",
        "Reverse during entry, open a different item and repeat with reduced motion.",
        "Only the last destination is active. No duplicate hit target or stranded focus remains. Returning restores the correct item and context without requiring travel.",
    ),
    "hover": InteractionTrial(
        "Approach a hover panel diagonally across adjacent triggers and move onto its content.",
        "Move away, dismiss while the trigger still has focus and try the equivalent touch and keyboard paths.",
        "The intended content stays reachable, can be dismissed without a pointer chase and does not immediately reopen. Essential actions work without hover.",
    ),
    "scroll": InteractionTrial(
        "Scroll through a sticky region with a nested control, then use a deep link and keyboard navigation.",
        "Reverse at each edge, resize mid-section and repeat with reduced motion.",
        "The page can be exited in both directions. Focus and anchor targets remain visible, and essential content is available without a scroll effect.",
    ),
    "async": InteractionTrial(
        "In a local fixture, make two distinct selections and return their results in reverse order.",
        "Fail the current request, keep the draft, then retry. Check repeated activation during the pending state.",
        "An obsolete response cannot replace the latest intent. Pending, failure and confirmation stay distinct. Recovery preserves unrelated edits and does not duplicate the effect.",
    ),
    "command": InteractionTrial(
        "Open a command picker by keyboard, compose a search term with an input method and move the highlight.",
        "Confirm a composing character, dismiss the picker, then reopen it and activate an item deliberately.",
        "Composing text and browsing never execute a command. Dismissal restores focus. An explicit choice executes once and focus follows the outcome.",
    ),
    "zoom": InteractionTrial(
        "Choose a landmark, zoom around it and inspect a detail as labels change scale.",
        "Change direction during zoom, resize the view and try the non-gesture controls and reset.",
        "The landmark remains traceable. Hit regions follow the transformed scene. Controls reach equivalent content and reset returns to a known view.",
    ),
}


# A technique only makes sense given a job. Its counterexample stops a useful
# local default from becoming an aesthetic prescribed across the entire pack.
STUDIES = {
    "interaction": Study(
        "What should respond immediately, what stays provisional and what commits the user's intent?",
        (
            "For a precision tool, let a coarse drag cover distance and offer a fine adjustment near the target. Show the preview in place, with a clear way back.",
            "For an explorable diagram, link a selection to the same item across views. Leave a visible reference when zoom changes the level of detail. Offer a way to clear the selection.",
            "For a transition, carry a distinctive edge or shared shape between states. Retarget from the current pose on reversal. A direct state change can be better for frequent work.",
            "For a spatial or playful surface, make one material property respond to input such as pressure or speed. Retain the action on ordinary hardware. Drop the effect if it obscures control.",
        ),
        "Interrupt at the least convenient moment. Reverse, cancel, then act again before completion. Compare with an immediate version that has the same final state.",
        (
            Probe("interaction", "Trace input, initial feedback, interruption and final state on a safe fixture. Repeat by keyboard and a non-drag pointer path. Confirm focus, undo or recovery and the number of effects."),
            Probe("pixels", "Inspect the start, handoff and resting states at delivery size. Check target alignment and visible feedback with motion reduced. Still images cannot establish latency."),
            Probe("assistive-tech", "Check the name, role, value, focus sequence and meaningful status changes with the target assistive technology. Watch for stale or repeated announcements."),
        ),
    ),
    "web": Study(
        "Which real task must survive a change in screen width?",
        (
            "For comparison, align values on a common baseline with tabular figures. Keep row identity visible while scrolling. Move secondary fields into a disclosure before compressing the key pair.",
            "For discovery, compose a single editorial opening around a decisive detail. Direct the crop separately at narrow widths with picture sources. Reserve aspect ratio and give the next action a stable location while media loads.",
            "For repeated work, keep the selection and primary control in a stable rail. Preserve filter, focus and scroll on return from detail. Expose empty, pending, failure and retry in the same region.",
            "For a reusable block, let the containing column trigger a layout change. Put it in a sidebar and main column at the same viewport width. Choose a breakpoint where real content starts to collide.",
        ),
        "Use the longest real content and hide decoration on a copy. For dense tools, also try a populated row with an inline failure. If the main task vanishes, change the information order. Keep an existing product's conventions for a local fix.",
        (
            Probe("pixels", "Inspect both sides of the wrap breakpoint with fallback fonts and the longest label. Check crop, baseline and the next action."),
            Probe("interaction", "Complete the primary action by keyboard, induce a recoverable failure and retry. Check the resulting state and restored focus."),
        ),
    ),
    "terminal": Study(
        "Can a reader identify the active pane and next action without relying on color?",
        (
            "Align status, action and value in stable columns. Collapse secondary detail first. Reserve the cursor cell and keep the active command visible when output grows.",
            "Use a textual marker beside color. Check measured display cells for wide glyphs, combining marks and fallback symbols before drawing a border or ellipsis.",
            "Truncate at extended grapheme boundaries, then measure occupied cells in the target terminal. Place a cursor after a joined emoji and a combining sequence. A text cluster may span several cells.",
        ),
        "Resize through a column boundary while an item is selected. Disable color and use mixed-width text. Check that the same item remains identifiable.",
        (
            Probe("pixels", "Inspect actual terminal frames for wrapped prompts, clipped wide glyphs, contrast and broken rules."),
            Probe("interaction", "Move selection, resize, cancel and return. Confirm focus and the pending command survive."),
        ),
    ),
    "diagram": Study(
        "Which relationship should a reader be able to trace through the diagram?",
        (
            "Group by real ownership, order the main path consistently and route return edges outside it. Label direction and the meaning of arrows once.",
            "For a crowded graph, remove incidental detail within the agreed scope before shrinking labels. Keep the source graph and disclose collapsed nodes or omitted links.",
            "In a ranked sequence, keep a feedback edge visible while excluding it from rank assignment when it inverts the main flow. A peer network may have no rank at all.",
        ),
        "Trace a forward path and a dependency that crosses a boundary against the source. Check that nearby labels cannot attach to the wrong edge.",
        (
            Probe("pixels", "Follow both paths in the actual chat-sized preview. Inspect arrowheads, overlap and truncation at full resolution."),
            Probe("export", "Reopen the delivered diagram. Match its scope and revision to the source and check all edges fit within the canvas."),
        ),
    ),
    "native": Study(
        "What must remain reachable when platform settings or available space change?",
        (
            "Use platform text roles and semantic colors. Let adjacent labels stack as type grows and preserve source order through the size change.",
            "For an expanding window, keep an unsaved draft and its insertion point when a destination moves from a sheet into a pane. Test the return to compact width.",
            "For navigation across panes, carry selection into detail and back. Use depth only to explain placement. Provide a stationary change of emphasis under Reduce Motion.",
            "For a hardware keyboard, group related controls by task. Test directional travel inside each group and traversal between groups. Watch for a focus move that accidentally commits a selection.",
        ),
        "Exercise the longest supported content size, increased contrast and a compact window. A desktop menu translated literally into a phone toolbar may hide the primary command.",
        (
            Probe("pixels", "Inspect light and dark appearances, safe areas, large text wrapping and reduced transparency on the requested platform."),
            Probe("interaction", "Open detail, change layout and return. Confirm selection, keyboard focus and back navigation in the running app."),
            Probe("assistive-tech", "Check spoken name, value, actions and reading order with the platform reader."),
        ),
    ),
    "poster": Study(
        "What should someone remember at a glance, and what must they find up close?",
        (
            "For an object-led exhibition, crop for a recognizable contour, let a quiet tonal field carry the title and set provenance on the same axis. Keep type clear of the contour at every crop.",
            "For an event, use a scale jump between name and schedule. Align venue and date as a reading pair. For a type-led bill, let the letterforms define the image and balance their optical edges.",
            "For an explanation, use a shared scale or annotated diagram. Bind each label to its mark by proximity. Keep exact copy in an editable type layer when the image model drifts.",
            "For a series, carry one recognizable relationship across formats, such as the gap between title and image. Recompose the rest for each trim. Check that two events remain distinguishable in a stack.",
        ),
        "Hide all color and shrink to feed size. If the wrong word or decorative prop wins, change area, value or alignment. Preserve required marks and original dates. An empty field can be intentional.",
        (
            Probe("pixels", "Name the first read at thumbnail size, then transcribe every visible string and compare it with the source at final size. Check punctuation, units and CJK glyphs."),
            Probe("export", "Check the requested dimensions and safe crop on the delivered file. For print, use the printer's trim, bleed and profile requirements."),
        ),
    ),
    "photo": Study(
        "Which subject attributes, material cues and parts of the source must remain intact?",
        (
            "For reflective objects, shape the reflection with a large source and a dark flag. Preserve a sharp edge highlight, contact shadow and coherent horizon. For rough surfaces, rake light across the texture without crushing the shadow side.",
            "For portraits or documentary work, choose viewpoint for perspective first and framing second. Lock identity, gesture, light direction and context. Retain natural texture and avoid an invented setting that changes the story.",
            "For a local edit, scope the mask to the change plus affected shadow or reflection. Keep protected text and logos on their original layers. Match edge softness, grain and white balance at the seam.",
            "Align before and after layers and inspect a difference blend over protected areas. Separate exposure changes from shifted outlines, repeated texture or altered lettering. If exact pixels matter, restore them from the original.",
        ),
        "Account for count, attributes, occlusions and spatial relations one by one. A plausible-looking replacement can change the subject. If editing is unavailable, deliver the brief and keep the original intact.",
        (
            Probe("pixels", "Inspect the whole image and native-resolution crops of edges, highlights and contact points. Compare protected areas against the aligned original for edits."),
            Probe("export", "Confirm target crop, profile and dimensions. For cutouts, inspect the exported alpha over light and dark backgrounds."),
        ),
    ),
    "feed": Study(
        "What can a stranger establish about the product from this placement, before opening the link?",
        (
            "For a visible outcome, compare a legible still with a short demonstration using the same claim and source. Prefer the still if movement contributes nothing.",
            "For a change over time, keep the triggering action and its consequence in the same recognizable view. Disclose sped-up waits. Preserve real time when speed is the claim.",
            "For a sequence, let the first item stand alone. Use later items for the edge case, source or next action. Give each a meaningful text equivalent where supported.",
        ),
        "Preview a crop without surrounding post text, then restore the post. Ask what changed, what is proven and what happens on tap. Check an interrupted replay as well as the start.",
        (
            Probe("pixels", "Inspect the actual placement at reading size with controls visible. Check the subject, qualification and next action against the source. Verify in-feed and expanded crops separately."),
            Probe("playback", "For video, watch once muted without scrubbing. Locate the action, result and any hidden wait. Check the delivery encode separately from a platform transcode."),
            Probe("interaction", "For a destination, use an authorized preview in the target in-app browser. Check the promised state, sign-in boundary and back path without posting or completing a transaction."),
            Probe("assistive-tech", "Where available, read the post with its media alternative in sequence. Check that the important difference survives without the image or sound."),
        ),
    ),
    "motion": Study(
        "Where should attention travel, and what must time reveal?",
        (
            "For a reveal, stage anticipation, action and a readable settle. Hold a tracking point through the cut or redirect the eye deliberately. Establish scale with relative motion between near and far objects.",
            "For an explanation, cut on a causal action and let the result breathe. A sound lead can announce the next scene, a sound tail can carry continuity. Keep real product sound and timing faithful.",
            "For a loop, match position and velocity at the seam and avoid a duplicate endpoint. For an interface, replace travel with an immediate state cue under reduced motion.",
            "Shape the spatial path separately from timing. Inspect displacement across the settle for an unintended stop. Keep a stepped cadence where the performance calls for it.",
            "When speech competes with music, lower the bed around the phrase. Tune recovery across short gaps to avoid pumping. Listen to the first consonant and the tail on the intended speaker.",
        ),
        "Try the sequence muted. Test the intended change as well as stability so a frozen shot cannot win on flicker alone. Duration alone does not choose an editing style.",
        (
            Probe("pixels", "Compare adjacent frames at each transition, the fastest interval and the seam. Track identity, occlusion, flicker and caption survival."),
            Probe("playback", "Play the final encode at normal speed and target size. Check pacing, motion intent, dropped frames and the final hold."),
            Probe("audio", "For a sound brief, listen across cuts, sync points and tails in the final mix. Record timecodes for clipping, masked speech or drift."),
        ),
    ),
    "sprite": Study(
        "Which key pose makes the action legible at game scale?",
        (
            "Block silhouette, contact, passing pose and recovery before adding clusters of light. Keep the ground contact and pivot consistent with intended root travel.",
            "Hold the anticipation and compress the breakdown for a sharp action. For a loop, distribute travel across the wrap and keep the last frame distinct from the first.",
            "If odd and even frame sizes alternate, test half-pixel pivots with the camera moving at 1x. For pixel art, snap the rendered edge while preserving simulation position. Smooth painted motion may need subpixel travel.",
        ),
        "Flip direction and switch to a contrasting ground. A centered frame rectangle can hide a drifting foot or cropped trail.",
        (
            Probe("pixels", "Inspect native scale on both grounds, then magnify the strip with nearest-neighbor sampling to locate edge crawl and alpha fringing."),
            Probe("playback", "Play at the intended cadence in the target runtime. Check contact, pivot, direction change and the loop seam."),
        ),
    ),
    "deck": Study(
        "What decision does the audience make after this sequence?",
        (
            "Use a claim and its strongest evidence on one spread. Carry an aligned axis across successive comparisons. Reveal one changed variable at a time.",
            "For reading decks, move qualifications beside the figure and provide a source trail. For talks, put supporting detail in speaker notes and check the silent slide still communicates the claim.",
            "Group each figure with its annotations for reading order. Recheck builds after grouping. Give slides distinct accessible titles. Walk the sequence without the visual layout and check the conclusion still follows from its evidence.",
        ),
        "Read only titles in sequence, then remove the dominant illustration. If the argument breaks, repair the order or the evidence before restyling.",
        (
            Probe("pixels", "Review all slides as a sequence and inspect the densest at presentation size for glyph loss, clipping and visible source labels."),
            Probe("export", "Reopen the final deck and exported pages. Check fonts, builds, editable charts and page count against the requested formats."),
        ),
    ),
    "print": Study(
        "How will the reader find evidence and navigate the physical or exported page?",
        (
            "Set a repeatable text measure and baseline. Anchor captions to their figure, reserve a folio zone and keep a heading with the first lines it introduces.",
            "For a fold or bound spread protect the gutter. Keep continuous-tone work and small vector type separate. Follow the supplier's trim, bleed, ink and color-profile instructions.",
            "For press output, toggle individual plates and simulate overprint to catch disappearing light type, unexpected spot ink or a knockout. Resolve uncertain separations with the printer.",
        ),
        "Replace a short heading with a long translation and cross a page break. Keep numbers with units and table headers with data. A screen preview cannot prove print color.",
        (
            Probe("pixels", "Inspect the rendered spread, every page edge and the smallest caption at intended reading size."),
            Probe("export", "Reopen the output and inspect page boxes, embedded fonts, image resolution at placed size, reading order and the requested color profile."),
        ),
    ),
    "chart": Study(
        "Which comparison or uncertainty must a reader recover?",
        (
            "For ranking use aligned positions with direct labels. Keep the bar origin honest. For trends align time intervals and show gaps. Use small multiples with shared scales for overlapping series.",
            "For uncertainty, show the interval and name its meaning. Distinguish missing, suppressed and zero values. Put units and source beside the claim and supply an equivalent table.",
            "Keep ordered categories in their domain order. When estimates could trade places, inspect uncertainty in the difference before naming a winner. A sorted set of point estimates alone cannot settle that question.",
        ),
        "Swap category order and remove hue. If the conclusion changes, inspect the baseline, sorting, annotation and denominator before styling.",
        (
            Probe("pixels", "Read extrema and an exception from the rendered marks. Reconcile values, units, labels and scale with the source."),
            Probe("assistive-tech", "Verify the summary and data alternative expose the same comparison in reading order."),
        ),
    ),
    "map": Study(
        "Does the spatial encoding answer a question about totals, rates or location?",
        (
            "Use proportional symbols for counts and normalized areas for comparable rates. Label the denominator, projection, interval bounds and missing values.",
            "For navigation, separate the route from context by stroke hierarchy. Preserve landmarks through scale changes and label the route without collision.",
            "When comparing land area, try an equal-area projection and check a high-latitude pair against source areas. For a local route, preserving turns or distance can matter more.",
        ),
        "Change class breaks or zoom. Flag a conclusion that depends on one arbitrary cut or on the apparent size of a region.",
        (
            Probe("pixels", "Inspect the densest region, legend and smallest labels. Reconcile sample features and boundary values with source data."),
            Probe("assistive-tech", "Check a nonvisual route or table exposes the same locations and values."),
        ),
    ),
    "access": Study(
        "Which user journey fails first under a different input method or reading setting?",
        (
            "Trace entry, operation, status and recovery. Keep focus visible above sticky layers. Use a persistent label and attach the error and recovery step to its field.",
            "For web text, test increased line, paragraph, letter and word spacing together where applicable. At 320 CSS px allow local scrolling for genuinely two-dimensional content while the surrounding reading flow reflows.",
            "For localization, keep names, units and punctuation together where the script requires. Check real glyph coverage, bidirectional runs and the longest translation before adjusting type size.",
            "For a drag interaction, offer a tap or click path where dragging is incidental. Complete the task once with a single pointer without dragging and separately by keyboard.",
        ),
        "Turn off motion and remove color cues. Check the same task with keyboard only. Visible focus and a spoken announcement need separate observations.",
        (
            Probe("pixels", "Inspect at reflow width and enlarged type with real localized strings. Record hidden controls and content loss."),
            Probe("interaction", "Traverse both directions, dismiss a dialog and recover from validation. Check focus returns to a useful target."),
            Probe("assistive-tech", "Listen to the role, name, value, status changes and error association in the specified reader."),
        ),
    ),
    "identity": Study(
        "What must still identify the organization when the medium, size or palette changes?",
        (
            "For a new mark, reduce it to a silhouette and inspect the smallest enclosed spaces in reverse and one ink. Draw a small-use variant only if the identity system permits it.",
            "For a campaign, carry a distinctive relationship such as type rhythm, crop or negative space through a wide masthead and a narrow tile. Allow the layout to change around that constant.",
            "For an existing brand, place the supplied master at its intended size. Use authorized variants and exclusion zones. Keep experimental lettering outside the locked mark.",
            "For an app icon, preview the platform's mask and tint on the smallest home screen target. Adjust the safe area if the identifying feature disappears.",
        ),
        "Cover the name on a working copy. Compare what remains with a neighboring brand and a different item in the same series. Record confusion or lost distinctions.",
        (
            Probe("pixels", "Inspect the smallest intended use on light and dark grounds. Compare counters, clear space and approved color roles with the master."),
            Probe("export", "Reopen the delivered variants. Check view boxes, clipping, embedded assets, curves and the specified color space."),
        ),
    ),
    "type": Study(
        "Which words carry the hierarchy, and which scripts and sizes must the type serve?",
        (
            "For a face with an optical size axis, compare display and text settings on the same word at its real sizes. Inspect stroke weight and open counters before adjusting tracking.",
            "For mixed scripts, balance perceived size and baseline using a line with real names, figures, dates and paired punctuation. Isolate direction changes in dynamic text and inspect the logical copy order.",
            "For new lettering, try supported alternate glyphs where repeated letters set the rhythm. Keep the source string selectable in live text and protect approved lettering.",
        ),
        "Substitute the intended fallback font and expand the longest label. Check that line breaks, emphasis and the association between number and unit survive.",
        (
            Probe("pixels", "Compare glyph shapes, collisions and punctuation at final size and after wrapping. Check both the start and the end of a mixed-direction run."),
            Probe("export", "For exported type, reopen with the requested font resources and compare searchable text and shaping against the source."),
        ),
    ),
    "scene": Study(
        "What should the camera reveal, and which changes in depth or light communicate it?",
        (
            "Block the camera with simple masses first. Separate a key silhouette from a tangent by moving the viewpoint. Compare near and far relationships before changing field of view.",
            "For polished material, shape a highlight with a broad source and a dark reflection. Inspect its travel across a bevel while orbiting. For flat or unlit work use value grouping or overlap instead.",
            "For an interactive view, preserve a landmark across camera changes and constrain near clipping around the object of interest. Test the most extreme reachable angle.",
            "For a physically shaded render, treat normal and displacement inputs as data. Isolate material changes with a matte and inspect moving edges for artifacts from blur or a bad color transform.",
        ),
        "Compare the intended opening crop with an edge view and a narrow frame. Check for accidental intersections, disappearing features and a focal change caused by camera motion.",
        (
            Probe("pixels", "Inspect silhouette, contact, occlusion and the brightest edge at the target projection and resolution."),
            Probe("interaction", "For a navigable scene, move to a boundary and return. Confirm camera recovery, input response and selection."),
            Probe("playback", "For moving shots, track the focal point through the fastest move. Check clipping, texture shimmer and exposure changes in motion."),
        ),
    ),
}


INTENTS = {
    "explore": "Start from the brief, audience and protected facts. Develop your own direction before reading examples. If a choice is unresolved, explore independent alternatives before critique. Render options before presenting a choice.",
    "match": "Lock the approved reference, brand and behavior. Measure anchors, type, color and timing in matched conditions. Preserve intentional likeness and explain unavoidable differences.",
    "repair": "Reproduce one defect. Protect everything outside the requested change. Repair the smallest cause, recapture the same state and check a neighboring state for regressions.",
    "verify": "Review the delivered revision read-only. Name the expected result before inspection. Separate a located failure from an unobserved check and a taste preference.",
}

CAPABILITIES = {
    "pixels": "Request a fresh render and a crop from the same revision.",
    "interaction": "Request a live task trace with the action and resulting state.",
    "assistive-tech": "Request observations from the relevant assistive technology in the target environment.",
    "export": "Request a reopened export and its inspected properties.",
    "playback": "Request a real-time playback observation with timecodes.",
    "audio": "Request a listening check of the final audio at the relevant timecodes.",
}


def prepare_design_study(
    surface: str, intent: str, capabilities: tuple[str, ...] = (), *,
    minimal: bool = False, pattern: str | None = None,
) -> dict[str, object]:
    """Select a bounded method. Available tools are never observations."""
    if surface not in STUDIES or intent not in INTENTS or set(capabilities) - CAPABILITIES.keys():
        raise ValueError("Unknown design surface, intent or capability")
    study = STUDIES[surface]
    checks = [
        {
            "capability": probe.capability,
            "check": probe.check,
            "next_step": "inspect" if probe.capability in capabilities else "obtain_evidence",
            "missing_evidence_request": "" if probe.capability in capabilities else CAPABILITIES[probe.capability],
        }
        for probe in study.probes
    ]
    if pattern is not None:
        if surface != "interaction" or pattern not in INTERACTION_TRIALS:
            raise ValueError("--pattern requires --surface interaction and a known interaction pattern.")
        trial = INTERACTION_TRIALS[pattern]
        for check in checks:
            if check["capability"] == "interaction":
                check["check"] += f" {trial.exercise} {trial.interrupt} Expected outcome: {trial.expected}"
    return {
        "schema_version": "design_study/v1",
        "status": "prepared_not_observed",
        "surface": surface,
        "intent": intent,
        "method": INTENTS[intent],
        "question": study.question,
        "techniques": list(study.techniques) if intent == "explore" and not minimal else [],
        "challenge": "" if minimal else study.challenge,
        "checks": checks,
    }
