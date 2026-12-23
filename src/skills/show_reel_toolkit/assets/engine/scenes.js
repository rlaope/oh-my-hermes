/* MIT; Copyright (c) 2026 Minho Hwang (revfactory).
 * Replaces revfactory/showreel@64521220a2f8e91cb9894400c48c15b7f45205d6 assets/engine/scenes.js for OMH: one placeholder scene.
 * Full permission/warranty: toolkit/LICENSE.upstream. Not imported or executed by OMH core. */
/* Scene code. new_project.py fills the REEL.config line and copies this file to reel/scenes.js.
 * The scene below is a PLACEHOLDER that shows the canvas, the safe area and the project's own colours and type.
 * Delete it and write scenes from the art direction in concept.md; it is not a layout to build on.
 * For many segments split into scenes_s01.js ... and add each to index.html and to render_files in project.json. */
const { ease, prog, win, kf, spring, clamp, lerp, rand, noise, split, stagger, css, h, s, cue } = REEL;
REEL.config({ duration: 60, fps: 30, width: 1920, height: 1080, audio: null });

/* PLACEHOLDER: delete from here to the end of the file. */
REEL.scene({
  id: 'placeholder', start: 0, end: REEL.duration,
  setup(el) {
    const a = REEL.safe, line = Math.max(2, Math.round(Math.min(REEL.W, REEL.H) / 360));
    const box = h('div', 'a', el);
    css(box, { left: a.x + 'px', top: a.y + 'px', width: a.w + 'px', height: a.h + 'px', boxSizing: 'border-box', border: `${line}px dashed var(--dim)` });
    const label = h('div', 'a display', el, 'PLACEHOLDER');
    css(label, { left: a.x + a.w * 0.1 + 'px', top: a.y + a.h * 0.3 + 'px', textAlign: 'center' });
    REEL.fit(label, a.w * 0.8, a.h * 0.25, { min: 4 });
    const note = h('div', 'a', el, `${REEL.W} x ${REEL.H}, ${REEL.fps} fps, ${REEL.duration} s`);
    css(note, { left: a.x + a.w * 0.2 + 'px', top: a.y + a.h * 0.58 + 'px', textAlign: 'center', color: 'var(--dim)' });
    REEL.fit(note, a.w * 0.6, a.h * 0.08, { min: 4 });
    this.bar = h('div', 'a', el);
    css(this.bar, { left: a.x + 'px', top: a.y + a.h - line * 4 + 'px', width: a.w + 'px', height: line * 4 + 'px', background: 'var(--accent)', transformOrigin: '0 50%' });
  },
  render(lt, { p }) { css(this.bar, { transform: `scaleX(${p.toFixed(5)})` }); },
});
