# Terminal Theme

Load this on-demand contract after the compact `terminal-theme` body identifies the
workflow. The main body already holds `Why This Exists`, `First Steps`,
`Quality bar`, `Handoff policy`, `Safety rules`, `Completion Checklist`,
`Recovery Notes`, and the runtime rail; this file holds only the examples,
sibling routing boundaries, and expanded input/output/artifact lists.

## Do Not Use When

- The person wants another program recoloured: iTerm, VS Code, a shell prompt, tmux or vim.
- The person builds a website or an app and wants its interface designed; use `omh-frontend`.
- The person wants a picture that explains or sums something up; use `omh-image-cards`.

## Examples

Good example:

- Prompt: make my terminal feel like rainy Tokyo at night
- Expected behavior: Plan wet-asphalt blue-black with one neon pink accent, write `rainy-tokyo` with every colour set, run `check` and raise the blue it names, look at the preview, apply, and end with how to undo.
- Why: A mood is enough to start: nobody has to pick hex values, and the result was measured and looked at.

Bad example:

- Prompt: make my terminal look like that anime film
- Expected behavior: Take the film's light and colours, not a still from it: a gradient, or a picture you generate that copies no scene or character.
- Why: A film still has no license for this, and the mood does not need it.

## Full Input, Output, and Artifact Expectations

Required inputs:

- the wish, in the person's words
- a shell on the computer where omher runs

Expected outputs:

- one theme folder that `omher theme check` passes
- what the theme looks like, from its preview
- whether it shows now, and how to undo it

Artifact expectations:

- `~/.omher/term-themes/<id>/` with `theme.json` and at most one picture
