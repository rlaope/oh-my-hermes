# Third-party notices for omh-mobile

omh-mobile carries code ported from the project below. It keeps its own licence; the notice is reproduced in full.

## Launch splash

The terminal's launch splash (the spinning ASCII torus or ripples, or omh's own winged orb or caduceus, that fly into the session's first screen) is a
TypeScript port of Omalauncher's Kotlin code:

- `src/splash/art.ts` from `app/src/main/kotlin/dev/omalauncher/ui/terminal/AsciiArt.kt` (`AsciiArt`, `AsciiTorus`,
  `AsciiRipples`, `RAMP`, `noise`) and the `Flight` mapping in `LaunchSplash.kt`
- `src/splash/LaunchSplash.ts` from `app/src/main/kotlin/dev/omalauncher/ui/terminal/LaunchSplash.kt` (the intro,
  the scramble glyphs, the morph, the fade, the timings and the status line)
- `src/terminal/landing.ts` follows `screenText()` and `firstContent()` in
  `app/src/main/kotlin/dev/omalauncher/ui/terminal/NativeTerminalView.kt`
- `src-tauri/gen/android/app/src/main/java/dev/ohmyhermes/omhmobile/AsciiArt.kt` (the torus and ripples widgets and
  the fetch widget's still) from `AsciiTorus`, `AsciiRipples` and `RAMP` in `app/src/main/kotlin/dev/omalauncher/ui/terminal/AsciiArt.kt`

### Omalauncher

```
MIT License

Copyright (c) 2026 Simon Schubert and contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
