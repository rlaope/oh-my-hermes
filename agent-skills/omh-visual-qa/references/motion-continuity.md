# Motion Continuity

For animated or simulated output, a single settled frame can look correct
while the motion itself is wrong. Load this reference when the surface in
scope involves animation, simulation, or replayed sequences, and judge the
continuity of the motion itself as observed evidence, not the stillness.

## Checks

- **Entry and spawn position** — the position at which an object or character
  enters the frame matches the declared origin. An entry from a location other
  than the declared origin is a continuity defect even if the motion after it
  looks smooth.
- **No teleport** — follow one landmark in scene coordinates. Undo the camera
  transform, use actual presentation timestamps and compare distance with
  the declared speed cap times elapsed time plus tracking tolerance. Split at
  cuts and intentional resets. Flag dropped or repeated frames separately.
- **Impulse and braking** — for constant mass, compare the change in velocity
  with the net impulse. Measure velocity on each side of the event from
  position differences divided by elapsed time. A leftward impulse can slow
  a rightward object from +8 to +3 units/s. Acceleration to +12 under the
  same net impulse is a defect. Coasting at +8 with zero net force is valid.
  If timing, scale, camera motion or other forces cannot be resolved, mark
  the physics check `not_observed`. Judge authored easing by its declared curve.
- **Monotonic resource bars** — HP and resource bars fall (or rise) only as
  declared effects allow. An unexplained jump upward or downward between
  frames — a bar that drops in one frame by more than any declared effect
  explains, or recovers without a declared cause — is a continuity defect.
- **Flow replay, not inference** — re-run the full flow (deploy, travel,
  engage) in an independent simulation or replay, and sample frames within
  each phase. Inferring that the flow ran correctly from summary numbers such
  as cost, clear time, or final score is not observation: intermediate phases
  can fail while the summary looks fine.
- **A technical pass is not visual approval** — a passing build, passing
  tests, or healthy metrics are technical results. They never substitute for
  the visual verdict on the motion itself.
- **Record evidence** — for every finding, record the frame indices or
  timestamps at which the defect is observed. A continuity claim that cannot
  be located in time cannot be re-checked.

## Play the transition

Inspect the lead-in, contact, settling pose and both sides of every suspect
cut at delivery size. Track identity, occlusion, gaze and screen direction.
Watch the final encode at normal speed for stutter, missed beats, caption
holds and audio sync when present. Recheck the same timestamps after repair.
Stills alone cannot establish playback or listening quality.

For interactive motion, interrupt the transition mid-flight, reverse it and
repeat with `prefers-reduced-motion: reduce`. Check focus, hit targets and
the resulting state. Replace nonessential travel and parallax with a direct
state change while keeping the outcome understandable. An encoded video
needs a separately authored alternative when requested. A player preference
alone cannot change baked-in motion.

## Boundary

OMH prepares this reference; the captures, replays, and reruns happen in
whichever executor or wrapper lane the user selected. Findings without frame
indices or timestamps are prepared claims, not observed evidence.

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
