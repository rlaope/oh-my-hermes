---
name: Oh-My-Hermes Desktop
colors:
  canvas: "#0d0e11"
  sidebar: "#131418"
  surface: "#191b20"
  popup: "#1b1d23"
  text: "#f3f4f6"
  secondary: "#a4a8b3"
  accent: "#ed8cca"
  lilac: "#c9a3ff"
---

# Desktop surfaces

## Reading path

The project and conversation name stay above the chat. A new conversation leads from the eyes and winged wordmark to an immediately editable draft. Use the same visual center while discovering a profile. If a component is missing, name it and give one clear action. Installation opens only after a deliberate click. No startup animation can delay interaction.

## Typography and spacing

Use the 14px native system stack with CJK fallbacks in desktop.css. Reserve the bundled Oswald font for the wordmark. Use monospace for commands and decorative ASCII. The status line sits on the conversation baseline. Keep subdued, single-line work summaries and show the details on demand. Body text uses the normal ink color, activity uses secondary text, and pink and lilac mark current selections. Avoid raw serialized events in the reading path.

One line stands for a whole stretch of work: "Working" and the time while it runs, then "Worked for", the time and what was done. Open it for the steps and short notes in order. Keep answers, questions, decisions, pictures and the step that stopped the work outside, with the pictures of the whole stretch in one gallery. Count failed, blocked and unanswered steps in the line in amber. The Hermes eyes lead a live line: they read along while a step runs, wander while it thinks, and close on a tick when the work held or a cross when it stopped. Light sweeps over "Working" and "Thinking" beside them, and stops when the turn waits for an answer. Every other row has at most one moving thing. Show a time only when Hermes gave one. Name a long script by its steps, always with anything that deletes, publishes or reaches out, and keep the script in the details. Show it as written when it cannot be read with certainty. What Hermes writes to itself is one quiet line, never a message from the person.

While you dictate, the row under the draft becomes a waveform with the time, a cross to discard, a square to stop and the send arrow. The draft keeps its place, and the words flow into it a few letters at a time. Nothing else in the composer moves.

A dot for each question runs down the left edge of a chat. The bright one is where you are. Hover shows the question, the start of its answer, its place and date; a click goes there, opening folded turns when needed.

## Appearance

The values above describe the default Dark theme. Define each palette once
in `ui/themes.css` so Settings previews, conversations and other surfaces share
the same tokens. Keep message text readable over bright photos. Render chat
backgrounds behind the composer and transcript only. Color changes must
preserve the current session, draft and gateway connection.

## Interaction

Keep the conversation model, effort and provider in one compact picker. Preserve search, scrolling, a visible keyboard target and a way back with Escape. Fit the smallest supported 820 × 560 window and the 1600 × 900 recording frame. Verify the active and completed command states and both configured and missing-profile launches in the native application.

Keep the model name short across chat, gateway, routing and DAG views.
Show the context window in a separate row of the same picker. Distinguish
the chosen limit from live usage and keep exact provider IDs available for
inspection. When names collide, preserve enough detail to select the right route.

## Motion

A pair of eyes sits between two fields of ASCII strokes. Feathers open from the center and recede to a gentle idle drift. Reveal the wordmark between its small wings once on launch. Within two seconds, return to the original sparse field and leave subsequent drafts in that state. Repainting a menu or streaming work must preserve the animation clock. Honor reduced motion immediately, stop work when hidden and keep every decorative layer out of pointer and accessibility navigation. Show progress only while a real Hermes operation is active.

## Agent inspectors

Let the eye follow the work from the graph to its evidence. Fit the whole
graph when opened. Give each category a small recognizable line icon (a pen
for writing), and each outcome a word and a state symbol in the theme's
semantic color. Keep model identity separate from outcome. Put durations and
tokens together and let long identifiers wrap without crowding the result.

In Gateway, make each bot recognizable in a full directory. Use a stable
profile mark and name, platform and provider marks, and a consistent status
column. Use a slim accent edge and quiet tint for selection. Avoid a stack of
outlined cards. Show counts in the context of the current filter and help
operators find available bots. Keep documents within reach on the selected
profile. Never infer online status from a conversation or a configured model.
Keep the graph and usage views readable with one or many profiles.
