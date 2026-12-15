# Interaction studies

## Interaction checks

Use a matching case only for interactive work. For other patterns, specify
the initial state, input, interruption and expected outcome in the same way.
Keep live effects out of the test. Use a reversible fixture. Record the
actual device, input path, observed outcome and gaps in the host's evidence.
With OMH installed, agents can isolate a check via
`omh design study --surface interaction --intent verify --pattern drag`.

### Drag

Grab a movable item off center. Cross a target slowly, then reverse before letting go.
Leave the hit area, cancel during the drag, then repeat with a simple tap or click alternative.
**Expected** — The grab offset stays stable. Cancellation leaves no drop or stuck capture. The alternative reaches the same result as a completed drag.

### Scrub

Move a playhead or value slowly across a boundary, then fling and take hold again before it settles.
Reverse at the limit, cancel a preview and reach the same value with the keyboard.
**Expected** — The control resumes from its visible position. The value, preview and committed output agree after release. No stale settle overwrites the new choice.

### Transition

Open an item from a scrolled collection. Follow its identity into detail and back.
Reverse during entry, open a different item and repeat with reduced motion.
**Expected** — Only the last destination is active. No duplicate hit target or stranded focus remains. Returning restores the correct item and context without requiring travel.

### Hover

Approach a hover panel diagonally across adjacent triggers and move onto its content.
Move away, dismiss while the trigger still has focus and try the equivalent touch and keyboard paths.
**Expected** — The intended content stays reachable, can be dismissed without a pointer chase and does not immediately reopen. Essential actions work without hover.

### Scroll

Scroll through a sticky region with a nested control, then use a deep link and keyboard navigation.
Reverse at each edge, resize mid-section and repeat with reduced motion.
**Expected** — The page can be exited in both directions. Focus and anchor targets remain visible, and essential content is available without a scroll effect.

### Async

In a local fixture, make two distinct selections and return their results in reverse order.
Fail the current request, keep the draft, then retry. Check repeated activation during the pending state.
**Expected** — An obsolete response cannot replace the latest intent. Pending, failure and confirmation stay distinct. Recovery preserves unrelated edits and does not duplicate the effect.

### Command

Open a command picker by keyboard, compose a search term with an input method and move the highlight.
Confirm a composing character, dismiss the picker, then reopen it and activate an item deliberately.
**Expected** — Composing text and browsing never execute a command. Dismissal restores focus. An explicit choice executes once and focus follows the outcome.

### Zoom

Choose a landmark, zoom around it and inspect a detail as labels change scale.
Change direction during zoom, resize the view and try the non-gesture controls and reset.
**Expected** — The landmark remains traceable. Hit regions follow the transformed scene. Controls reach equivalent content and reset returns to a known view.
