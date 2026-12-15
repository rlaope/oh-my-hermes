"""Optional color studies for design work and inspection."""

COLOR_METHODS = """## Color in context

Use the study that answers a live question. In review, describe the observed
conflict and a way to test the repair. Preserve locked artwork and brand values.

### Let the subject set the relationship

Look for a specific relation in the source. In a photograph of a kiln, a thin
orange seam cuts through a large field of cool clay. Try carrying that ratio of
areas into the page. Then try a tonal version in the clay family, using a sharp
light edge or a change in scale to draw the eye. Compare the first thing you
notice at delivery size with the brief. If a stock accent could move unchanged
to an unrelated project, identify what job it does here before keeping it.

Place the same swatch against both its original neighbor and the proposed
surround. A vivid surround can shift the perceived color of an unchanged mark.
If two edges merge in grayscale, separate their lightness or add space. If the
values already separate but the hues vibrate, reduce the competing area's
chroma, change its extent or insert a quiet boundary. Recompare with the
original in color. Keep deliberate tension when it serves the piece.

Monochrome can let a print's grain carry depth. A signature gradient can trace
light across a product. A festival program can use many distinct inks to help
visitors track stages across a timetable and map. Preserve the stage names and
symbols too. Choose by purpose, with no fixed palette or accent count.

### Build and challenge the actual pairs

For interfaces, map roles such as surface, ink, action, selection and warning
to the project's tokens. Try a selected row with an error and keyboard focus
at once. Can you still tell which item is selected, where focus is and what
needs repair without hue? Tune each theme against its actual layers. A dark
surface can make a large saturated fill dominate a small warning. Try a tinted
surface with a strong label, then check the same state in light mode.

For data, preserve category assignments across views. Use ordered lightness for
magnitude and diverge around a meaningful reference such as zero change. Try
reading two neighboring series at their crossing without the hue cue. Add
direct labels, line styles or patterns where the distinction disappears.

When exploring in OKLCH, vary lightness to test hierarchy and chroma to test
emphasis. For a color outside the delivery gamut, try backing off chroma while
holding hue and lightness steady. Inspect the mapped export against the source,
including any sRGB fallback. Recheck distinctions after conversion. OKLCH
lightness alone cannot establish a contrast ratio.

### Measure the delivered combination

For WCAG 2.2 AA on the web, ordinary text needs 4.5:1 and large text 3:1.
Required visual cues for active controls, states and meaningful graphics
generally need 3:1 against adjacent colors. Apply the criterion's exceptions.
Compare unrounded values. Keep information recoverable without color alone.

For normal source-over in encoded sRGB on an opaque background, mix each
channel as `alpha * foreground + (1 - alpha) * background`. Linearize the
result and background for WCAG relative luminance, then divide the lighter
luminance plus 0.05 by the darker plus 0.05. On `#FAF5EB`, ink `#143250` at
60% yields `#70808E` (3.74:1, fails ordinary text). At 80% it yields `#42596F`
(6.69:1, passes). These are calculated examples for this background only.

For texture, gradients or motion, check the weakest local background behind
the lettering across crops, states and frames. Use intended foreground colors
before glyph antialiasing. If a bright patch crosses a title, test a new crop,
a local backing or a different position. Record the failing location and
repeat there after export. Name any frames or themes left unverified.
"""
