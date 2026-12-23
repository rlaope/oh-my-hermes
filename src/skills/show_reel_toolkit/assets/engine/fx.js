/* MIT; Copyright (c) 2026 Minho Hwang (revfactory).
 * From revfactory/showreel@64521220a2f8e91cb9894400c48c15b7f45205d6 assets/engine/fx.js.
 * Modified for OMH: only the layers whose timing is easy to get wrong are kept (camera, wipe, subtitles), with no colour,
 * drift or decoration by default. Impact, floor, dust, rays, flash, leak, letterbox, vignette, grain and HUD are removed.
 * Full permission/warranty: toolkit/LICENSE.upstream. Not imported or executed by OMH core. */
/* Global layers, all optional. Load after engine.js. Each is a pure function of t, so --sub and shuffled seeks work.
 *
 *   FX.camera({ shakes: [[t, amp, decay]], drift: 0, zoom: [[t, scale, ease], ...], whips: [[t, dir, dur]], beat: { hits, amount, decay } })
 *       moves everything inside #cam: hit shake, hand-held drift, keyed zoom, whip pan (the cut belongs at t), beat push
 *   FX.wipe([[t, { colors: ['var(--ink)'], type: 'slats'|'bars', n, dir, dur }]])
 *       covers the picture completely at t, then clears; put the scene boundary at t. colors is required
 *   FX.subtitles({ lines: REEL.TL.vo, size, bottom, font, weight, color, shadow, background })
 *       burned-in captions from the `sub` (or `text`) of each line. A line with "nosub": true is left out here only.
 *       Without `bottom` they sit on the lower edge of REEL.safe, so a 9:16 film clears the app UI.
 */
(function () {
  'use strict';
  const R = window.REEL;
  const { ease, prog, css, h, kf } = R;
  const full = 'position:absolute;inset:0;pointer-events:none;';

  function camera(opts = {}) {
    const shakes = (opts.shakes || []).map(([t0, ...r]) => [R.when(t0), ...r]);
    const drift = opts.drift ?? 0;
    const zoom = opts.zoom || null;
    const whips = (opts.whips || []).map(([t0, dir = 1, d = 0.32]) => [R.when(t0), dir, d]);
    const beat = opts.beat || null;
    R.overlay(t => {
      const s = R.shake(t, shakes);
      const dx = R.noise(t * 0.35, 1) * 6 * drift, dy = R.noise(t * 0.35, 2) * 4 * drift;
      let z = zoom ? kf(t, zoom) : 1;
      if (beat) z *= 1 + (beat.amount ?? 0.012) * R.pulse(t, beat.hits || [], beat.decay ?? 0.18);
      let wx = 0, wb = 0;
      for (const [t0, dir, d] of whips) {
        const lt = t - t0;
        if (lt < -d || lt > d) continue;
        const k = lt < 0 ? ease.inCubic(1 + lt / d) : 1 - ease.outCubic(lt / d);   // 0 → 1 (at t0) → 0
        wx = (lt < 0 ? -dir : dir) * k * R.W * 0.22;
        wb = k * 26;
      }
      R.cam.style.transform = `translate(${(s.x + dx + wx).toFixed(2)}px, ${(s.y + dy).toFixed(2)}px) rotate(${s.r.toFixed(3)}deg) scale(${z.toFixed(4)})`;
      const f = wb > 0.4 ? `blur(${wb.toFixed(1)}px)` : 'none';
      if (R.cam.style.filter !== f) R.cam.style.filter = f;
    }, { layer: 'top', setup: () => css(R.cam, { position: 'absolute', inset: 0, transformOrigin: '50% 50%' }) });
  }

  function wipe(list) {
    const sets = [];
    const items = list.map(([t0, o = {}]) => {
      if (!Array.isArray(o.colors) || !o.colors.length) throw new Error('FX.wipe: give colors from the project palette');
      return { t0: R.when(t0), type: o.type || 'slats', cols: o.colors, n: o.n ?? 7, dir: o.dir ?? 1, d: o.dur ?? 0.22 };
    });
    R.overlay(t => {
      items.forEach((it, k) => {
        const els = sets[k], lt = t - it.t0;
        if (lt < -it.d - 0.05 || lt > it.d * 1.6 + 0.05) { if (els[0].style.display !== 'none') els.forEach(e => (e.style.display = 'none')); return; }
        els.forEach((e, i) => {
          const off = (i / it.n) * it.d * 0.6;
          const pin = prog(t, it.t0 - it.d + off * 0.5, it.d * 0.7, ease.inCubic);   // every strip covers by t
          const pout = prog(t, it.t0 + off, it.d * 0.9, ease.outCubic);             // then clears
          const sgn = (it.type === 'slats' ? (i % 2 ? -1 : 1) : 1) * it.dir;
          const pos = pout > 0 ? sgn * pout * 101 : sgn * (pin - 1) * 101;          // percent, 0 = covering
          e.style.display = Math.abs(pos) >= 100.5 ? 'none' : '';
          e.style.transform = it.type === 'slats' ? `translateX(${pos.toFixed(2)}%)` : `translateY(${(-pos).toFixed(2)}%)`;
        });
      });
    }, { setup: p => {
      const root = h('div', 'fx-wipe', p); root.style.cssText = full + 'overflow:hidden';
      items.forEach(it => {
        const els = [];
        for (let i = 0; i < it.n; i++) {
          const e = h('div', null, root), c = it.cols[i % it.cols.length];
          e.style.cssText = it.type === 'slats'
            ? `position:absolute;left:-1px;right:-1px;top:${(i * 100 / it.n).toFixed(3)}%;height:${(100 / it.n + 0.2).toFixed(3)}%;background:${c};display:none`
            : `position:absolute;top:-1px;bottom:-1px;left:${(i * 100 / it.n).toFixed(3)}%;width:${(100 / it.n + 0.2).toFixed(3)}%;background:${c};display:none`;
          els.push(e);
        }
        sets.push(els);
      });
    } });
  }

  function subtitles(opts = {}) {
    const lines = (opts.lines || R.TL.vo || []).filter(l => (l.sub || l.text) && !l.nosub);
    let el, cur = null;
    R.overlay(t => {
      let hit = null;
      for (const l of lines) if (t >= l.start - 0.05 && t < l.end + 0.25) hit = l;
      if (!hit) { el.style.opacity = 0; cur = null; return; }
      if (cur !== hit) { el.textContent = hit.sub || hit.text; cur = hit; }
      const a = Math.min(prog(t, hit.start - 0.05, 0.15, ease.linear), 1 - prog(t, hit.end + 0.1, 0.15, ease.linear));
      el.style.opacity = a.toFixed(3);
    }, { setup: p => {
      const safe = R.safe;
      el = h('div', 'fx-sub', p);
      css(el, { position: 'absolute', left: safe.x + 'px', width: safe.w + 'px', bottom: (opts.bottom ?? R.H - safe.y - safe.h) + 'px', textAlign: 'center',
        font: `${opts.weight || 600} ${opts.size || Math.round(Math.min(R.W, R.H) * 0.044)}px/1.35 ${opts.font || 'var(--display)'}`, color: opts.color || 'var(--ink)',
        textShadow: opts.shadow || 'none', background: opts.background || 'none', wordBreak: 'keep-all', textWrap: 'balance', pointerEvents: 'none', opacity: 0 });
    } });
  }

  window.FX = { camera, wipe, subtitles };
})();
