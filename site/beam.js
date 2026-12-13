/*!
 * omher.app top block: a soft amethyst-orchid-rose aura behind the interactive app window.
 * Light (#6C48B5 into #8F4587 and #CE8FD2, soft dusty-rose bloom #E0A2BA at the core) falls gently behind the window,
 * pooling around its top and sides without clipping or tilting the app UI.
 * The window rises naturally on load via CSS without 3D perspective blur or scroll-sticky snaps, keeping the real
 * interactive omher iframe razor-sharp at 1:1 from frame 1.
 * Smoothness: one WebGL2 fragment pass with zero per-frame layout reads and zero allocations; idles when hidden or
 * off-screen. Canvas 2D fallback at 30 fps; static frame under prefers-reduced-motion.
 */
(() => {
  const RM = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const q = s => document.querySelector(s);
  let cv = q('canvas[data-beam]');
  const pill = q('[data-dlpill]'), sec = q('[data-omher]'), shot = q('[data-app-shot]'), win = q('[data-app-win]') || shot;
  const meta = q('[data-omher] .omher__meta') || q('[data-omher] .omher__t');
  if (!cv || !pill || !sec || !shot) return;

  // the 01-08 section rail belongs to the OMH sections, not to the omher block or the faces band under it
  const above = new Set();
  const railIO = new IntersectionObserver(es => {
    es.forEach(e => e.isIntersecting ? above.add(e.target) : above.delete(e.target));
    document.body.classList.toggle('rail-off', above.size > 0);
  }, {rootMargin: '0px 0px -60% 0px'});
  [sec, q('[data-faces]')].forEach(el => el && railIO.observe(el));

  const PROF = /[?&]beamprof\b/.test(location.search);
  const stats = window.__beam = {mode: '', frames: 0, cpu: [], gpu: [], lean: []};
  const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
  const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };

  let W = 0, H = 0, DPR = 1;
  const S = {I: 0, pour: RM ? 1 : 0, hov: 0, hovT: 0, tx: 0, ty: 0, in: 0, px: 0, py: 0, mz: 0, lean: 0,
    burst: -9, t0: performance.now(), ci: 0};
  const G = {wl: 0, wt: 0, ww: 0, wh: 0, ml: -9e3, mt: -9e3, mr: -9e3, mb: -9e3, fl: 1e9, sy: 0, gap: 999};

  /* ---------- WebGL2 ---------- */
  const GLSL_COMMON = `
float h21(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float pocket(vec2 p, vec4 b, float k){
  vec2 c = (b.xy + b.zw) * .5, h = (b.zw - b.xy) * .5;
  vec2 q = abs(p - c) - h + 30.; float d = length(max(q, 0.)) + min(max(q.x, q.y), 0.) - 30.;
  return mix(.65, 1., smoothstep(-40., 240. * k, d));
}
float inWin(vec2 p, vec4 w){
  return step(w.x, p.x) * step(p.x, w.z) * step(w.y + .5, p.y) * step(p.y, w.w);
}`;
  const VS_BOX = `#version 300 es
uniform vec4 uBox; uniform vec2 uView;
void main(){
  vec2 c = vec2((gl_VertexID == 1 || gl_VertexID == 3) ? 1. : 0., gl_VertexID >= 2 ? 1. : 0.);
  vec2 px = mix(uBox.xy, uBox.zw, c);
  gl_Position = vec4(px.x / uView.x * 2. - 1., 1. - px.y / uView.y * 2., 0., 1.);
}`;
  // Soft multi-hue amethyst -> smoked orchid -> dusty rose aura matching apps/omher/DESIGN.md
  const FS_GLOW = `#version 300 es
precision highp float;
uniform vec2 uView; uniform vec4 uWin, uMeta; uniform vec3 uM;
uniform float uScale, uTime, uK, uI, uFlare, uLean, uFloor, uHov;
out vec4 o;
${GLSL_COMMON}
const vec3 AMETHYST = vec3(.424, .282, .710), ORCHID = vec3(.650, .345, .640), ROSE = vec3(.878, .635, .729), LAVENDER = vec3(.725, .639, .914);
float sdBox(vec2 p, vec2 c, vec2 h, float r){ vec2 q = abs(p - c) - h + r; return length(max(q, 0.)) + min(max(q.x, q.y), 0.) - r; }
float fallBand(float y, float lam, float P, float T, float ph){ return .5 + .5 * sin(6.2831853 * (y / lam - T / P) + ph); }
void main(){
  vec2 p = vec2(gl_FragCoord.x, uView.y * uScale - gl_FragCoord.y) / uScale;
  float T = uTime, K = uK;
  float wl = uWin.x, wt = uWin.y, wr = uWin.z, wb = uWin.w, ww = wr - wl, wh = wb - wt, cx = (wl + wr) * .5;
  if (inWin(p, uWin) > .5) { o = vec4(0.); return; }
  float L = uLean * 56. * K;
  float d = max(sdBox(p, vec2(cx, wt + wh * .5), vec2(ww * .5, wh * .5), 10.), 0.);
  float xr = (p.x - cx - L) / (ww * .5);
  float across = exp(-xr * xr * .22);
  float down = exp(-max(p.y - (wt + wh * .82), 0.) / (wh * 1.1));
  float above = smoothstep(wt - 180. * K, wt + 50. * K, p.y);
  vec2 pe = vec2((p.x - cx - L) / (ww * .68), (p.y - (wt + wh * .4)) / (wh * .74));
  float pool = exp(-dot(pe, pe) * 1.45);
  float under = 1. + .35 * smoothstep(wb - 20., wb + 40., p.y);
  float halo = pool * .75 + (exp(-d / (170. * K)) * .58 + exp(-d / (38. * K)) * .26) * under;
  halo *= mix(.92, .45, smoothstep(0., 1., (wt - p.y) / (110. * K)));
  float aura = halo * across * down * above;
  float fall = .76 + .14 * fallBand(p.y + .18 * p.x, 540. * K, 8.5, T, 0.) + .10 * fallBand(p.y - .14 * p.x, 350. * K, 6.8, T, 2.1);
  float breathe = .93 + .07 * sin(6.2831853 * T / 9.6);
  float e = aura * fall * breathe;
  vec3 hue = mix(ORCHID, AMETHYST, smoothstep(.15, 1.05, abs(xr) * .65 + d / (300. * K)));
  hue = mix(hue, ROSE, .24 * smoothstep(260. * K, 20. * K, d));
  hue = mix(hue, LAVENDER, .16 * smoothstep(140. * K, 380. * K, d));
  vec3 col = hue * e * .58;
  col *= 1. + .16 * uM.z * exp(-dot(p - uM.xy, p - uM.xy) / (2. * 320. * 320. * K * K));
  col *= (1. + .28 * uFlare) * (1. + .22 * uHov) * uI;
  col *= pocket(p, uMeta, max(K, .5)) * smoothstep(uFloor, uFloor - 220. * K, p.y);
  col = 1. - exp(-col);
  col += (h21(gl_FragCoord.xy) - .5) / 255. * step(.004, col.r + col.b);
  o = vec4(col, max(col.r, max(col.g, col.b)));
}`;
  let gl = null, progG = null;
  const UG = {};
  if (window.WebGL2RenderingContext) {
    try { gl = cv.getContext('webgl2', {alpha: true, premultipliedAlpha: true, antialias: false, depth: false, stencil: false, powerPreference: 'low-power'}); } catch (e) { gl = null; }
  }
  if (gl) {
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
    const link = (vs, fs) => { const p = gl.createProgram(); gl.attachShader(p, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs)); gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p)); return p; };
    try {
      progG = link(VS_BOX, FS_GLOW);
      for (const n of ['uBox', 'uView', 'uWin', 'uMeta', 'uM', 'uScale', 'uTime', 'uK', 'uI', 'uFlare', 'uLean', 'uFloor', 'uHov']) UG[n] = gl.getUniformLocation(progG, n);
      gl.bindVertexArray(gl.createVertexArray());
      gl.enable(gl.BLEND); gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_COLOR, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    } catch (e) { console.warn('[beam] shader failed, using canvas 2D', e); gl = null; }
  }
  let cx = null;
  if (!gl) {
    if (progG !== null) { const n = cv.cloneNode(false); cv.replaceWith(n); cv = n; }
    cx = cv.getContext('2d');
  }
  stats.mode = gl ? 'webgl2' : '2d';
  document.documentElement.dataset.beam = stats.mode + (RM ? '-still' : '');
  cv.addEventListener('webglcontextlost', e => { e.preventDefault(); gl = null; stats.mode = 'lost'; });

  function measure() {
    const sy = scrollY, sr = sec.getBoundingClientRect(), st = sr.top + sy;
    const wr = win.getBoundingClientRect();
    G.sy = sy;
    G.wl = wr.left; G.wt = wr.top + sy; G.ww = wr.width; G.wh = wr.height;
    if (meta) { const m = meta.getBoundingClientRect(); G.ml = m.left; G.mr = m.right; G.mt = m.top + sy; G.mb = m.bottom + sy; }
    G.fl = st + sec.offsetHeight - 40;
    G.gap = G.wt - st;
  }
  function size() {
    W = innerWidth; H = innerHeight; DPR = Math.min(devicePixelRatio || 1, 1.5);
    cv.width = Math.max(1, Math.round(W * DPR)); cv.height = Math.max(1, Math.round(H * DPR));
    measure();
  }

  function drawGL(t, wl, wt, wr, wb, k, flare, floor) {
    gl.viewport(0, 0, cv.width, cv.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    if (S.I <= .002) return;
    const sc = cv.width / W, ml = G.ml, mr = G.mr, mt = G.mt - G.sy, mb = G.mb - G.sy;
    const I = S.I * (1 - Math.pow(1 - S.pour, 3));
    const bt = clamp(floor, 0, H);
    if (bt > 2) {
      gl.useProgram(progG);
      gl.uniform4f(UG.uBox, 0, 0, W, bt); gl.uniform2f(UG.uView, W, H); gl.uniform1f(UG.uScale, sc);
      gl.uniform4f(UG.uWin, wl, wt, wr, wb); gl.uniform4f(UG.uMeta, ml, mt, mr, mb);
      gl.uniform3f(UG.uM, S.px, S.py, S.mz); gl.uniform1f(UG.uTime, t); gl.uniform1f(UG.uK, k);
      gl.uniform1f(UG.uI, I); gl.uniform1f(UG.uFlare, flare); gl.uniform1f(UG.uLean, S.lean);
      gl.uniform1f(UG.uFloor, floor); gl.uniform1f(UG.uHov, S.hov);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
  }

  function draw2d(t, wl, wt, wr, wb, k, flare, floor) {
    cx.setTransform(1, 0, 0, 1, 0, 0); cx.clearRect(0, 0, cv.width, cv.height);
    if (S.I <= .002) return;
    const amp = Math.min(1, S.I * (1 - Math.pow(1 - S.pour, 3)) * (1 + .22 * S.hov) * (1 + .28 * flare)) * (.93 + .07 * Math.sin(t * 6.2832 / 9.6));
    const c = (wl + wr) / 2, ww = wr - wl, wh = wb - wt, fy = (t / 8.5 % 1) * 36 * k;
    cx.save(); cx.setTransform(DPR, 0, 0, DPR, 0, 0);
    cx.beginPath(); cx.rect(0, 0, W, Math.min(H, floor)); cx.clip();
    cx.globalCompositeOperation = 'lighter';
    cx.translate(c, wt + wh * .28 + fy); cx.scale(1, (wh * .55 + 200 * k) / (ww * .5 + 200 * k));
    const r = ww * .5 + 200 * k, g = cx.createRadialGradient(0, 0, 0, 0, 0, r);
    g.addColorStop(0, `rgba(206,143,210,${.30 * amp})`); g.addColorStop(.58, `rgba(108,72,181,${.16 * amp})`); g.addColorStop(1, 'rgba(108,72,181,0)');
    cx.fillStyle = g; cx.fillRect(-r, -r, 2 * r, 2 * r);
    cx.restore();
  }

  function frame(now, dt) {
    const t = RM ? 6 : (now - S.t0) / 1000, sy = G.sy, k = clamp(W / 1440, .36, 1.15);
    const ez = rate => RM ? 1 : 1 - Math.exp(-dt / 1000 * rate);
    const wl = G.wl, wt = G.wt - sy, wr = wl + G.ww, wb = wt + G.wh, ox = (wl + wr) * .5;
    const floor = G.fl - sy;
    const vis = smooth(60, 120, G.gap) * smooth(-80, 160, floor);
    if (RM) S.I = vis; else S.I = clamp(S.I + clamp(vis - S.I, -dt / 260, dt / 420), 0, 1);
    if (!RM && vis > 0) S.pour = Math.min(1, S.pour + dt / 1100);
    S.hov += (S.hovT - S.hov) * ez(6);
    const kp = ez(8);
    S.px += (S.tx - S.px) * kp; S.py += (S.ty - S.py) * kp;
    S.mz += (S.in * (S.ty < wb + 120 ? 1 : 0) - S.mz) * ez(4);
    const leanT = clamp((S.px - ox) / (W * .5), -1, 1) * S.mz;
    S.lean += clamp((leanT - S.lean) * ez(4), -.012 * dt / 16.7, .012 * dt / 16.7);
    stats.lean[S.ci % 3000] = S.lean;
    const flare = S.burst > 0 && t > S.burst ? Math.exp(-(t - S.burst) * 2.5) : 0;
    if (gl) drawGL(t, wl, wt, wr, wb, k, flare, floor);
    else if (cx) draw2d(t, wl, wt, wr, wb, k, flare, floor);
  }

  const PX = new Uint8Array(4);
  let raf = 0, last = 0, seen = true;
  const minDt = gl ? 0 : 31;
  function clearAll() { if (gl) { gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); } else if (cx) { cx.setTransform(1, 0, 0, 1, 0, 0); cx.clearRect(0, 0, cv.width, cv.height); } }
  function loop(now) {
    raf = 0;
    if (document.hidden || !seen) { clearAll(); last = 0; return; }
    if (last && now - last < minDt) { raf = requestAnimationFrame(loop); return; }
    const dt = last ? Math.min(50, now - last) : 16; last = now;
    const c0 = performance.now();
    frame(now, dt);
    const c1 = performance.now();
    if (PROF && gl) { gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, PX); stats.gpu[S.ci % 3000] = performance.now() - c1; }
    stats.cpu[S.ci % 3000] = c1 - c0; S.ci++; stats.frames++;
    raf = requestAnimationFrame(loop);
  }
  function kick() {
    if (RM) { if (!raf) raf = requestAnimationFrame(now => { raf = 0; if (!document.hidden && seen) frame(now, 0); else clearAll(); }); return; }
    if (!raf) { last = 0; raf = requestAnimationFrame(loop); }
  }

  addEventListener('pointermove', e => { S.tx = e.clientX; S.ty = e.clientY; if (!S.in && S.mz < .01) { S.px = S.tx; S.py = S.ty; } S.in = RM || e.pointerType !== 'mouse' ? 0 : 1; }, {passive: true});
  document.documentElement.addEventListener('pointerleave', () => { S.in = 0; });
  sec.addEventListener('click', e => {
    if (RM || e.target.closest('a,button,code,.omher__cmd,.omher__live')) return;
    S.burst = (performance.now() - S.t0) / 1000;
  });
  for (const [ev, v] of [['pointerenter', 1], ['pointerleave', 0], ['focus', 1], ['blur', 0]]) pill.addEventListener(ev, () => { S.hovT = v; });

  // Clean immediate visibility — no delayed 450ms black curtain wipe fighting CSS fade
  shot.style.setProperty('--reveal', '1');
  shot.style.setProperty('--lit', '.9');

  size();
  addEventListener('resize', () => { size(); kick(); });
  addEventListener('scroll', () => { G.sy = scrollY; kick(); }, {passive: true});
  addEventListener('load', measure);
  if (document.fonts) document.fonts.ready.then(measure);
  if (window.ResizeObserver) { const ro = new ResizeObserver(measure); ro.observe(win); if (meta) ro.observe(meta); }
  document.addEventListener('visibilitychange', kick);
  new IntersectionObserver(es => { seen = es[0].isIntersecting; kick(); }).observe(sec);
  kick();
})();
