# Design Critique Rubric

Judge clear hierarchy, legible detail and a distinctive response to the brief against the brief. Preserve a deliberate flat
style when the hierarchy reads. Inspect each
applicable axis explicitly. Name the reason for exclusions before scoring.
A print poster has no hover state. Changing a brand mark to win points for
novelty breaks a fidelity brief. A PASS needs evidence for each relevant axis.

## Axes

- **Hierarchy** — one glance names what leads, what supports, what recedes.
  FAIL: adjacent elements competing at equal weight; headings that do not
  organize scanning.
- **Type discipline** — check that readers can separate headings from
  evidence and captions. FAIL: ambiguous levels or broken CJK line-height.
- **Spacing rhythm** — inspect the gaps between and within groups. FAIL:
  a caption attaches to the wrong figure or an approved logo loses its
  required clear space.
- **Color system** — value, contrast and semantic roles guide attention.
  FAIL: indistinguishable states, competing accents or insufficient contrast.
  For a composed frame, map authored colors to roles. Sample text against
  its actual background at the worst crop or frame. Check at least 4.5:1,
  or 3:1 for large type where applicable. Preserve supplied brand colors.
  Use labels or shape alongside color for semantic states and data series.
- **State coverage** — test each reachable state. FAIL when focus,
  availability, progress or recovery cannot be determined.
- **Signature** — for an identity brief, test recognition at its smallest
  intended size. Preserve conventions in a fidelity or repair task. FAIL: the approved mark
  loses its defining feature or becomes unreadable.
- **Motion restraint** — movement may serve expression, orientation or
  feedback. FAIL when it obscures the task, traps scrolling or ignores
  `prefers-reduced-motion`.
- **CJK and localization fit** — when the audience needs it: fallback
  stacks, line-height, and truncation behave in the heavy script. FAIL:
  Latin-tuned metrics breaking CJK text.
- **Fit to the brief** — use the review prompts in
  `omh-frontend/references/taste-foundations.md`. Cite a visible failure
  such as a grid that obscures priority. A familiar pattern can be right.
- **Material credibility** — for photographic product work, inspect
  contact, reflections, surface texture and protected marks. Judge a
  stylized illustration by its intended shapes and edge treatment.
- **Short-clip discipline** — choose by message. A single-stat brand promo
  can hold one hero scene with its approved mark and verified figure. A demo
  needs the action and result. A montage can cut and an event spot can carry
  multiple dates. The brief and required copy take precedence. FAIL: missing
  qualifications, illegible captions, invented UI, visible banding or an
  unreadable transition. Inspect the still sheet before render and play the
  final encode at normal speed.

## Scoring the axes

The axes produce the deductions; the number and the stopping rule live in
`omh-visual-qa/references/visual-verdict-contract.md`. Use them together —
each FAIL named here becomes one entry in that contract's `differences` list,
paired with the smallest change that would flip it, and the round carries an
integer score with its verdict. 90 is the pass line; under it the verdict is
REVISE and another edit-and-recapture round is owed, not a softer adjective.

## Verdict discipline

- Review content accuracy and hierarchy before visual polish; a beautiful
  wrong page fails first on content.
- Name the intended direction and judge inside it. Examples include
  operational, minimalist/editorial, premium/soft and bold/expressive.
  A quiet premium product might rely on precise type and material texture.
  Separate taste preferences from defects that violate the brief.
- Every FAIL names the axis, the evidence, and the smallest change that
  would flip it.
- A PASS requires fresh rendered evidence from the visual-QA owner across
  the declared pages, states, and viewports; the rubric never passes work
  from description alone.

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
