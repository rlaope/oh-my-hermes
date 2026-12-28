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

## Appearance

The values above describe the default Dark theme. Define each palette once
in `ui/themes.css` so Settings previews, conversations and other surfaces share
the same tokens. Keep message text readable over bright photos. Render chat
backgrounds behind the composer and transcript only. Color changes must
preserve the current session, draft and gateway connection.

## Interaction

Keep the conversation model, effort and provider in one compact picker. Preserve search, scrolling, a visible keyboard target and a way back with Escape. Fit the smallest supported 820 × 560 window and the 1600 × 900 recording frame. Verify the active and completed command states and both configured and missing-profile launches in the native application.

## Motion

A pair of eyes sits between two fields of ASCII strokes. Feathers open from the center and recede to a gentle idle drift. Reveal the wordmark between its small wings once on launch. Within two seconds, return to the original sparse field and leave subsequent drafts in that state. Repainting a menu or streaming work must preserve the animation clock. Honor reduced motion immediately, stop work when hidden and keep every decorative layer out of pointer and accessibility navigation. Show progress only while a real Hermes operation is active.
