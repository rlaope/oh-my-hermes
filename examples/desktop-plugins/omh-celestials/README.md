# OMH Celestials for Hermes Desktop

Celestials adds three themes to the Hermes Desktop theme picker. Each gives **New chat** a different landscape behind Kami, the OMH portrait. All artwork ships in one local file.

## Install once

**With OMH** — A regular `omh setup` or `omh update` installs the themes in the primary Hermes home. Your existing theme stays selected. No separate download is needed.

**Standalone** — Download `omh-celestials.zip` from the [GitHub release](https://github.com/rlaope/oh-my-hermes/releases). Extract it and put the enclosed `omh-celestials` folder inside `~/.hermes/desktop-plugins/`. For a custom Hermes home, use its `desktop-plugins` directory. Check that the result is `desktop-plugins/omh-celestials/plugin.js`, with only one `omh-celestials` directory. The ZIP needs neither OMH nor Node.js.

## Choose a theme

1. Restart Hermes Desktop. If necessary, enable **OMH Celestials** under Desktop plugins.
2. In the redesigned interface, open **New chat** and press **Cmd+K** on macOS or **Ctrl+K** on Windows/Linux.
3. Search for **omh**. Hover to preview, press **Escape** to cancel, or select a theme to keep it.

## Explore the skies

| Theme | Landscape | Try it |
| --- | --- | --- |
| OMH · Elysium | A lamplit citadel above a forested valley | Move through the silver flecks. Only those nearby catch the gust. |
| OMH · Aegean | A moonlit harbor with blue domes and reflections on the water | Skim the surface to leave ripples. Click the sea for a splash or the sky to send a falling star into the water. |
| OMH · Olympus | A marble sanctuary with fluted columns above the clouds | Watch the small feathers drift in the breeze. Brush past one to turn it in flight. |

In Elysium and Olympus, click a clear patch of sky away from the input bar for a brief wing-shaped glint. In Elysium and Aegean, occasional silver fireworks light the distant sky.

In any theme, move past Kami's eye to catch a glint, or brush along the top of the input bar to scatter the particles. They settle back in a few seconds. Typing clears pointer effects. The plugin reads no prompt text.

## Updates and removal

OMH refreshes its own unmodified copy during regular updates. It leaves standalone copies and local edits alone, even with `--force`. To update a standalone copy, back up any edits and replace that folder with the one from the new ZIP.

To turn off Celestials, select another theme and disable **OMH Celestials** in Desktop. For a standalone install, you can also remove its folder and restart Desktop. A full `omh uninstall --all` removes the managed copy if it is unchanged. The OMH status plugin is independent.

## Rendering

The lower landscape uses local WebGL 2 geometry, a depth buffer, a directional shadow map and a slow camera drift that runs independently of the pointer. The sky, lettering, portrait and atmospheric particles are separate layers. If WebGL 2 is unavailable or the context is lost, a lighter Canvas 2D landscape takes over. Reduced motion uses a still frame. No assets are fetched.

## Compatibility and development

Tested with the macOS Desktop source build at Hermes Agent revision `2e0157dd9307`. This plugin uses the [Hermes Desktop SDK](https://github.com/NousResearch/hermes-agent/blob/2e0157dd930767521e3f9ed1a7f61a7b59a0576d/apps/desktop/src/sdk/index.ts) for theme registration, the composer underside slot and theme state. The slot supplies a local anchor. The adapter depends on the redesigned chat's landing marker, bounds, dock and composer surface attributes. They are internal layout details that may change. The illustration stays off in other layouts, during setup, on transcripts and while the input is detached. Theme colors remain available. The artwork stops when hidden and respects the system's reduced-motion preference. Frame cadence depends on display refresh rate, visibility and GPU load.

In a source checkout, the build writes `src/install/desktop/omh-celestials/plugin.js`. Run these commands from the repository root after changing the sources or logo.

```sh
node examples/desktop-plugins/omh-celestials/build.mjs
node examples/desktop-plugins/omh-celestials/build.mjs --check
PYTHONPATH=tests uv run python -m unittest tests/test_desktop_celestials.py -v
```

For a manual check, hover a different theme in the palette, cancel the preview, then commit a change. Check the moon at both sidebar widths. Try the input, resize the pane, hide and restore it, detach and redock the input, switch to another theme and disable the plugin. Each eligible pane should have one sky and the original input controls should remain usable.
