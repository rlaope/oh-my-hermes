# Rendered Scene Craft

Judge the first frame and the promised experience separately. A WebGL
landscape, an unlit diagram and a generative canvas can succeed with very
different treatments. Name the intended read and when it should happen.

## The first frame is the product

- Boot on the view the scene's own words promise. If the title or subtitle
  says golden hour, night market, or snowfall, the first rendered frame shows
  it; a time slider that boots at a position reading as flat noon contradicts
  the copy, whatever the cycle can reach later.
- Every claim the scene makes about itself (title, subtitle, HUD counters,
  README) is a check against that frame: the named landmarks are in view, the
  advertised effects are visible, and a count the HUD prints matches what the
  scene draws.
- For a complete object view, check the silhouette at the narrowest aspect
  ratio. Keep an intentional crop for a detail or reveal and inspect the
  promised view at the relevant time. Verify the transition in playback.

## Light before geometry

For a naturalistic scene, try the following tools where they improve depth.
For unlit graphics or abstract scenes, compare silhouette, overlap, motion
and value at delivery size. Preserve flat fills when they carry the design.

- One key light with a colour temperature chosen for the time of day, low and
  warm for golden hour, high and neutral at noon, cool and dim at night. An
  ambient term alone produces the flat, shadowless look.
- A fill from the sky and ground colours (a hemisphere-style light), so faces
  turned from the key keep hue instead of going grey.
- For high dynamic range light, compare tone mapping on the brightest and
  darkest materials. Match the output display and avoid converting twice.
- Shadows from the key light wherever geometry stacks or overlaps; voxel faces
  of similar value merge into one mass without them.
- Distance fog or depth haze coloured from the sky gradient can separate
  planes. Remove it when it hides landmarks or flattens a small screen.
- Stacked similar layers (roof tiers, terraces, cliff bands) need value
  separation, either from the light or from a step in the palette.

## Small things must read as what they are

- Every small animated object (birds, petals, insects, sparks, particles)
  reads as what it is at the default camera distance: a silhouette (a wing
  pair, a V, an elongated petal), a palette colour, and motion that fits it. A
  single dark cube reads as floating debris, even when the code calls it a bird.
- A black silhouette can be intentional. Check its separation from the
  background throughout the motion before changing the material.
- Advertised quantities are visible quantities. If the copy promises thousands
  of petals and the first frame shows a handful, the copy or the emitter is
  wrong.

## What the scene's verdict captures

The scene's visual-QA round (`omh-visual-qa`) captures, at the target
revision:

- the first frame exactly as booted, before any input;
- each named camera preset or tour stop;
- every time of day the scene advertises, plus night when it has a cycle;
- a settled frame and a motion frame for each particle or creature layer.

Record a `differences` entry for each broken promise or obscured detail.
Locate it by camera, time and object. A lighting technique earns no points.
A frame rate is reported only with the device class and resolution it was
measured on.

## Boundary

A lighting plan, a capture matrix, or a prepared handoff is not a rendered
frame, a frame-rate measurement, or a visual-QA PASS. Those stay
`prepared_not_observed` until the selected coding owner or wrapper supplies
captures from the target revision.
