# Generated clips as shots

Use a generated clip for what code and capture cannot give: people, places,
weather, cloth, water, a real camera move. Draw interfaces, charts, logos, text
and numbers in the renderer. A generated look-alike of a real product screen is
never evidence of that product.

## Check first

- `video_generate` must be in your tool list, or `tool_search` must find it. Its
  description says when no backend is configured. The model is the user's setting
  and not an argument.
- Hermes builds the arguments from the configured model. Use only those your own
  tool list shows:
  - `image_url` animates a still. Some models require it, some refuse it.
  - `end_image_url` fixes the last frame. It needs `image_url`.
  - `reference_image_urls` keeps a person or object the same. It cannot be
    combined with `image_url` in one call.
  - `duration` is clamped to the range the model supports. Measure the file.
- A local image goes to the provider when the call runs. Ask before sending
  a photo of a person or an unreleased product.
- Clips cost far more than stills. Make a table of shots, takes per shot and the
  total, and take it through `omh-spend-gate` before the first call.

## Settle the stills before the motion

1. Make one reference image for each person, object and place that returns.
   Follow the image loop: open it, zoom in, fix it, get it accepted.
2. Make the first frame of every generated shot from those references. Put all
   first frames on one sheet. Fix faces, clothes, light direction and screen
   direction here, where a fix costs an image and not a clip.
3. Animate the accepted frame. In the prompt give one action, one camera move and
   how the shot ends. The image already describes the scene.

## Choose a take

- Look at a sheet of frames from the whole clip, not only the first one. Hands,
  faces, text and objects that change count usually break in the second half.
- Use the good part. Three clean seconds of a six-second clip are a shot.
- Write down for each take: file, used range, and why the others were rejected.
- After two failed takes, change the shot, not the adjectives: a shorter action,
  a closer frame, a still camera, or a cut before the part that breaks.

## Put it on the timeline

- Bring the clip in as a declared local file; any source frame rate works. Match
  its brightness and colour to the shots on both sides of it.
- Compare the last frame before each cut with the first frame after it: the same
  person, the same side of the frame, the same light.
- Mute the clip's own audio unless the brief asked for it. Sound belongs to the
  film's cue list.
- Titles, captions and numbers go on top in the renderer.

Say in the delivery note which shots were generated.
