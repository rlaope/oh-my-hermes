# Independent artistic acceptance and weakest-scene review

How to set art direction per segment, the predictable screens to avoid, motion
principles, rhythm, typography, safe areas and transitions are in
`references/craft-design.md`. Follow `references/storyboard-and-evidence.md` for
concept scope. Preserve an approved direction. For an open decision, prototype
the uncertain beat before an expensive render. For each useful reference record exact source/locator, revision
or inspection date, what composition/motion/sound decision it informs, rights and
limits. A supplied pinned reference can be enough; do not invent a trend claim or
seek unrelated references just to fill a quota. Never confuse imitation with
brand coherence: retain untouched official masters, establish a restrained visual
language, and select material/effect according to the message.

For every timed segment decide medium, palette, type, texture, composition,
focal point, movement/weight, sound intent, entry/exit and cut motivation. Render
style frames at delivery size AND a short moving proof before full production.
Authentic product captures, material/photographic composition, depth, kinetic
phrases, seeded geometry and quiet holds are options, not a required effect list.

## Hero-frame acceptance before the full render

Name the first thing the viewer should recognize and the detail they must
read before the next beat. Check the hero frame in context, including a
thumbnail when relevant. Keep a deliberate flat illustration flat. For a
photoreal object, check silhouette, occlusion, contact shadows and reflections
at more than one angle before committing to the treatment.

- For a lit model, crop the product region from a
  rendered frame and read its mean luminance and clipped share. A light-coloured
  surface whose bulk sits near white with a radial hotspot reads as a glowing
  panel, so raise roughness, lower clearcoat or dim the key light until its
  tonal range opens.
- For a branded title, check the approved face and colour (see
  `references/storyboard-and-evidence.md`). Remove background treatments
  that compete with the actual product or change the apparent contrast.

When the first frame is the thumbnail, a value it shows is already at its final
state there: a counter caught at zero or mid-roll puts the wrong number on the
film's preview still. A film whose concept opens another way on purpose
(`references/craft-workflow.md` has that intent written in `concept.md`) names
the frame that serves as the still instead and passes its time to
`finish.py --poster`.

## Frame checks before the first style frame

Run these on the storyboard, then again on the rendered style frame. Each is a
measurement with a stated number, not an impression.

- `frame_fill`: measure the actual player bounds, crop and controls, then
  reserve any subtitle band. Record assumed bounds when the player is unknown.
  Fill the available area with the working surface for a straight demo.
  For a side-by-side comparison, align the same detail at the same scale.
  Measure the resulting product bounds, fractions of the usable width and
  height, and smallest essential text row. The 46 px inset and 32 px type
  in `references/craft-design.md` are starting points for its 1920x1080
  example. Apply the target placement and brief first. At a 360 px preview
  width that 32 px row would scale to just 6 px. Check a real string and its
  unit at that size. If either is unreadable, reduce terminal columns, change
  the captured viewport or recompose the comparison in sequence. Avoid
  letterboxing, stretching and cutting off the result.
- `clear_space`: a logo or identity mark (one the product renders, such as an
  ASCII logo) keeps clear space of at least one of its own text rows (one
  terminal row for an ASCII logo) from the frame edge and the window edge.
  Flush against either is REVISE. An intentional crop, as `craft-design.md`
  allows, is exempt; headings follow the type and safe-area rules instead.
- `decorative_text`: no text the product does not render and the brief does
  not need. Window title bars, `cols×rows` dimension labels, invented paths
  and prompts, and fake version strings are removed, not restyled.
- `palette_families`: for a composed frame (promo shot, poster, slide, end
  card), list every hue family on screen with its hex values and where it
  appears (background, window chrome, product palette, logo, captions,
  accents). The captured product or brand palette is given and never
  repainted. For one focal claim start with at most one extra accent family.
  Give every additional hue a distinct job and list neutrals, semantic-state
  colors and data series separately. Check text contrast on its actual
  background, including the worst frame during motion. Require at least
  4.5:1, or 3:1 for large type. Competing cues or missing contrast mean REVISE.

In an authored 9:16 frame, run these checks on a layout composed for that
frame. Use the target's measured overlay zones, or mark the 9:16 zones in
`references/craft-design.md` as assumptions until checked. With
`frame_fill`, record the y of the highest and the lowest content edge. A shrunk
landscape layout, the 16:9 arrangement scaled to the narrow width with unused
height under it that the storyboard does not name as intended space, is REVISE:
recompose it for the tall frame. Captured footage that cannot be recomposed
keeps its lane's framing (`references/game-capture.md`) or takes a virtual
camera that follows the subject.

## Anti-slide evidence, not keyword approval

Record `anti_slide_review` from actual segment and transition evidence. Compare
adjacent shots' hierarchy, focal geometry, media, pose and rhythm. If repeated
headline/card/rail layouts hide the action or evidence, recompose around the
subject, change focal scale or remove an unnecessary card. Keep stable framing
when it helps the audience compare successive states. Rhythm
includes the arc a scene runs. Two adjacent scenes that both build one value and
then rest can deliberately invite comparison. If the second loses attention
without helping that comparison, try opening on its result. A coherent
recurring motif is valid when it develops meaning. Ground the decision in the output.

Name strongest and weakest scenes, why each succeeds/fails, and keep/fix/rebuild
for every segment. A weakest scene can still earn keep. For a defect, locate
the frame or time range, identify what should survive and try the smallest
repair first. Rebuild only when the underlying structure fails the brief.
When the weakness is the subject itself (the feature shown is thin, not its
staging), record `product_gap` with the capability the film needs and report
it to the user as a product change; do not spend the budget on particles,
glow, palette or camera moves to hide it.
After an edit, `before_after_and_boundaries` requires same-time before/after samples, consecutive
moving strips and both entry/exit cut boundaries from real renders. Re-render and
review the final encoded revision; approval of the earlier draft is not approval
of the new file. Budget exhaustion with unresolved defects means REVISE/HOLD.

## The no-context judge

`references/craft-qa.md` (Critique) has a subagent with no context of the
making judge the sheets, the frame strips and its question table. Three
additions bind that pass to the record:

- The record names who judged. Each keep/fix/rebuild row carries `judged_by`,
  `maker` or `no_context`, and `artistic_verdict` says which of the two it
  rests on. Where the host can start no fresh session the value stays `maker`
  and the delivery says the no-context pass was not observed.
- Ask one question before the table's own: what does each scene say, read from
  the frames alone, and is anything misspelled, cut off or at odds with another
  scene? The judge has no script, so the maker compares that reading with the
  segment's `message`; a scene read differently from its message is fix or
  rebuild.
- The judge runs two rounds by default, a number the brief's revision budget
  may change. Each round is a new session, so the second judge also has only
  the frames and the questions. A rebuild still open after the last round goes
  to the person with the judge's rows and the frames: they choose another
  round, cutting the scene, or accepting the film with the defect named in the
  delivery. Until they do, `artistic_verdict` stays REVISE.

## Four independent verdicts

`technical_verdict` binds final hash to decode/frame/color/audio/size observations.
`artistic_verdict` binds that SAME revision to actual delivery-size style, story,
material/motion/cut critique, source fidelity, anti-slide decision and the
weakest scene's disposition. `playback_verdict` binds the final file to checks an
agent can make without watching it. Record full decode with `qa_check.py`,
`motion_check.py` diagnostics at the reported rate (60 fps cap) and native
cadence checks when required by `references/render-qa-delivery.md`. View frames
at 1 s steps and three frames either side of each cut.
Watching at full speed is the owner-watch item. List it in the delivery with the
file path and what to look and listen for, as pending until the person says they
watched; pending alone does not block PASS, and it is never reported as observed.
`listening_verdict` splits the same way: loudness, true peak, sound length and
measured onsets against their cues in the final file decide it, or a reasoned
not_applicable for a muted brief. Hearing the mix is an owner-watch item too:
pending, not blocking PASS, never reported as observed. A missing required
technical check, right or spend approval remains HOLD. Metrics alone never fill
`artistic_verdict`. Native-language and accessibility review remain separately scoped.
A technique/locale fixture is never the complete commissioned film or evidence
that real product actions shown as concepts actually ran.
