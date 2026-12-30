"""Optional interaction engineering studies for direct manipulation and feedback."""

INTERACTION_METHODS = """## Interaction engineering

Start with the decision, object and consequence. A familiar control can be
the best solution. Pick a study only when it makes a relationship tangible,
reduces effort or protects the reader from a mistake. Invent a different
mapping if it suits the material. Keep a path that works without effects.

### Give the input a job

- **Reveal a relationship.** Move a lens over a print to separate its inks,
  pin it to compare two areas or show both layers side by side. On a chart,
  brush an interval to highlight the same records in a table. Keep the full
  scale visible so a filter cannot masquerade as a trend. Offer named ranges
  or editable endpoints and a clear way back.
- **Make precision possible.** For a long timeline, try stepping away from
  the track to reduce scrub speed. Rebase the pointer and value when gain
  changes so the playhead stays put. Let people pause tracking, reposition
  and resume without a jump. Offer direct entry or small step controls.
  For discrete stops, test a wider exit than entry band to prevent chatter.
- **Give exploration a safe boundary.** Preview on focus or deliberate
  inspection. Allow a pinned comparison to survive pointer travel. Separate
  preview from activation and distinguish the committed choice. Keep
  essential information available by touch and keyboard.

### Handle interruption as part of the gesture

Keep a committed value and a provisional one. Track the active pointer and
grab offset. For a horizontal web control inside a scrolling page, try
`touch-action: pan-y pinch-zoom` on its handle. Leave page gestures intact.
Use pointer capture when tracking must continue beyond the handle. On
cancel, Escape or unexpected capture loss, clear provisional work and
release tracking. Finish once. Normal capture loss after release must not
undo a completed change. Offer a single-pointer alternative to dragging
and separate keyboard operation. Check the resulting value by each route.

During direct manipulation, follow the hand. For momentum, prefer platform
scrolling. If a custom settle is useful, estimate release velocity from
recent timestamped samples, discard stale motion after a pause and choose
a reachable destination. Carry visible position and velocity into a spring
when retargeting. Tune stiffness for response and damping for overshoot.
Catch a moving object where it is and let direct input take over. Test a
slow release, a fast reversal, re-grab and a boundary. Skip inertia where a
wrong resting value would be costly.

### Preserve identity and intent

For a list item opening into detail, carry a stable visual landmark. Try
measuring old and new bounds, inverting their difference on a wrapper and
animating the transform away. Keep text sharp and the real control usable.
Check clipping, overlap, fixed headers, restored scroll and visible focus on
return. If the source disappeared, open directly. With reduced motion,
replace travel, parallax and bounce with a stationary state change. Preserve
the selection, meaning and route to completion.

For a same-document web transition, define one update that changes the
view and restores meaningful focus. If motion is welcome and supported,
pass it to `document.startViewTransition`. Otherwise run it directly.
Interrupt the transition with Back. Check the selected item, history and
focus. A skipped animation must never replay the action. Try forced colors
with shadows gone and verify that focus and selection remain distinct.

On Apple platforms, try resizing a list and detail view with a draft open.
At an accessibility Dynamic Type size, let secondary actions move while
preserving the draft and selection. With VoiceOver, follow the item into
detail and back. Check where focus lands if the item was removed. Repeat
with Reduce Motion and an opaque fallback for Reduce Transparency.

For a delayed action, acknowledge input locally. Preview a reversible
change while pending and reserve final success for confirmation. Correlate
responses with their request and item. Test two edits whose replies arrive
in reverse order. A failed earlier edit must not erase a later one. Preserve
valid input and offer recovery. For irreversible work, keep uncertain
outcomes explicit and reconcile before repeating the action.

### Trace the response

Compare the same task and device with and without the enhancement. For a
slow tap, separate input delay, handler time and presentation delay from
the wait for the final result. For a continuous drag, inspect the frame
trace and finger-to-object gap through the busiest segment. Event Timing
excludes continuous pointer moves. Batch geometry reads before writes,
update visual transforms on the frame clock and retain intermediate samples
where the path matters, as in drawing. Recheck the original failure under
load. A screenshot proves neither responsiveness nor interruption behavior.

For custom motion, use elapsed time from `requestAnimationFrame` timestamps
or the native display clock. A fixed step per callback doubles the speed
when callbacks double. Replay the same distance at 60 Hz and 120 Hz where
available. Check duration and endpoint, then isolate the longest gaps.
Separate a background pause from an active drag. On resume, rebase an
interactive gesture or resync playback to its media clock. Record the
device, power mode, sample source and refresh changes. Callback intervals
alone cannot establish which frames reached the display.
"""
