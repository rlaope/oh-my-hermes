# Screenshot Iteration Loop

Judge clear hierarchy, legible detail and a distinctive response to the brief on fresh captures. Set an iteration budget.
Keep the best valid revision and record any unresolved finding.

## Live environment first

Judge the running UI before re-reading the code. Load the real pages
with real content, real fonts, and real breakpoints, and interact with
them — hover, focus, scroll, open the modal — before forming any
opinion from the source. Reviewing the implementation by reading what
was supposed to produce it is working blind; the capture, not the
diff, is the surface under review.

## During implementation

Inspect each visible change as a coherent unit. A batch of unseen edits compounds
risk, so capture the affected state before moving to a different problem.
For a 3D scene inspect the default camera and each declared preset. This
does not replace the loop at target widths such as 1440/768/375.

## The loop

1. Implement against `DESIGN.md` (the contract from
   `design-system-contract.md` — it exists before any component code).
2. Capture the affected pages and states at the required widths and both
   sides of risky breakpoints. If unspecified, start with 1440px, 768px, and 375px
   for desktop, tablet and mobile, like the TUI's 80x24 and 120x40.
   Capture each in every theme the contract
   defines, and once with `prefers-reduced-motion: reduce` for any surface
   that animates. Take the 375 capture with touch and mobile-user-agent
   emulation when the session supports both. Use the same settings at
   other phone widths. A width-only capture is named as such. A surface people use on a phone also goes through
   `references/mobile-density-gate.md`.
3. Compare each capture against the comparison target, side by side.
4. Separate defects from approved differences and preferences. Record the
   reason for each accepted difference. Preserve exact targets for a match.
5. Fix the smallest cause, recapture under identical conditions and check a
   neighboring state. Revert a regression to the stronger valid version.
6. Stop once required checks pass and no unresolved defects remain. If the
   budget runs out, report the outstanding defects and missing evidence.

## Comparison target

- A user-supplied mock, reference screenshot, or Figma export is the
  target; differences are read against it directly.
- Otherwise `DESIGN.md` is the target: each difference cites the token,
  spacing rule, type step, or state treatment it violates.
- Neither exists: stop. The contract gate was skipped — iterating
  toward an unstated target converges on generic. Write the contract
  first.

## Triage every finding

Label each difference the moment it is listed:

- **[Blocker]** — broken layout, unusable control, unreadable text,
  contract violation on a primary surface.
- **[High]** — clearly visible deviation from the target on any
  covered viewport or state.
- **[Medium]** — noticeable in a side-by-side but not at a glance.
- **Nit:** — polish; record it even when it will be accepted.

State problems, not prescriptions — name what is wrong and where, and
let the fix be decided at the code. Every finding attaches the capture
that shows it, cropped or annotated when the defect is small. Triage
orders the fixing and, when a loop is cut short, states exactly what
remains at which severity.

## Where `omh-visual-qa` takes over

This loop is the builder's inner iteration, not the QA verdict. The
enumeration of what to capture — every route, viewport, scroll
position, modal/tab state, and CJK-heavy region — is owned by
`omh-visual-qa`'s viewport_state_capture_matrix/v1; when the surface has
more than the pages just touched, capture from that matrix instead of
re-deriving a private list. A completed loop closes the builder's review
only. On its own it is not PASS. PASS, REVISE, or BLOCK stays with
`omh-visual-qa`, judged on observed captures whose source lineage matches
the target.

## Boundary

OMH never launches a browser or takes a screenshot. The loop runs
where the implementation runs, and its captures are executor-observed
evidence. A loop claim without attached captures at named widths is a
prepared claim, not an observed one.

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

The screenshot-iterate concept additionally adapts published guidance
from Anthropic's Claude Code best practices (implement, screenshot,
compare, iterate) and the OneRedOak design-review workflow
(live-environment-first review, 1440/768/375px responsiveness passes,
severity-triaged findings with attached screenshots). No text from
those sources is reproduced either; the wording here is OMH's own.
