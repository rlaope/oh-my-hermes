/*!
 * omher.app top block, the live parts around the app window (our own code; ideas only from other sites).
 *  1. The live app: on a desktop-sized screen, once the page has loaded, the real omher UI (site/app-preview,
 *     staged data, nothing leaves the page) loads into the window and crossfades smoothly in over the pixel-matched
 *     poster/film (260 ms) when it says it is ready. Phones and reduced motion keep the still picture. The window
 *     never traps the page's scroll: the preview hands wheel movement back unless the visitor clicked into a
 *     scrollable pane.
 *  2. A feathered light orbiting the window's edge: a soft amethyst-orchid-rose comet travelling the rounded frame
 *     at constant speed (~7.5 s a lap) inside a generously padded SVG viewBox so the bloom never clips. Hovering the
 *     window or a Download button gently speeds it up and brightens the rim.
 *  3. A border spotlight that follows the cursor along the window's edge, smoothed.
 * One rAF loop; it writes CSS variables and SVG attributes and never reads layout inside rAF. It idles while the tab
 * is hidden or the block is off-screen.
 */
(() => {
  const q = (s, r = document) => r.querySelector(s);
  const sec = q('[data-omher]'), shot = q('[data-app-shot]'), win = q('[data-app-win]'), pill = q('[data-dlpill]');
  if (!sec || !shot || !win) return;
  const RM = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const DESK = matchMedia('(min-width: 761px)');
  const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
  const ez = (dt, rate) => 1 - Math.exp(-dt / 1000 * rate);
  const stats = window.__hero = {frames: 0, cpu: [], ready: false};
  let frameEl = null, live = null;
  const NS = 'http://www.w3.org/2000/svg';
  const PAD = 36;

  /* ---------- light source: the header pill and the hero's main download button ---------- */
  let hot = 0, hotT = 0;
  const setHot = v => { hotT = v; sec.classList.toggle('is-hot', !!v); pill && pill.classList.toggle('is-hot', !!v); };
  pill && pill.addEventListener('pointerenter', () => setHot(1));
  pill && pill.addEventListener('pointerleave', () => setHot(0));
  const dl = q('[data-dl]', sec);
  dl && dl.addEventListener('pointerover', e => { if (e.target.closest('.osbtn--main')) setHot(1); });
  dl && dl.addEventListener('pointerout', e => { if (e.target.closest('.osbtn--main') && !(e.relatedTarget && e.relatedTarget.closest && e.relatedTarget.closest('.osbtn--main'))) setHot(0); });
  let overWin = 0;
  shot.addEventListener('pointerenter', () => { overWin = 1; });
  shot.addEventListener('pointerleave', () => { overWin = 0; });

  /* ---------- the rim: one generously padded SVG over the window's frame (zero clipped bloom) ---------- */
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('class', 'omher__rim'); svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = `<defs>
      <filter id="rimBlur" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="5.5"/></filter>
      <radialGradient id="rimSpot" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="160"><stop offset="0" stop-color="#f5f2f8" stop-opacity=".85"/><stop offset=".45" stop-color="#ce8fd2" stop-opacity=".32"/><stop offset="1" stop-color="#6c48b5" stop-opacity="0"/></radialGradient>
    </defs>
    <rect class="r-base"/><rect class="r-hot"/><rect class="r-spot" stroke="url(#rimSpot)"/>
    <rect class="r-c r-b3" filter="url(#rimBlur)"/><rect class="r-c r-b2" filter="url(#rimBlur)"/><rect class="r-c r-b1"/><rect class="r-c r-t"/><rect class="r-c r-m"/><rect class="r-c r-h"/>`;
  shot.appendChild(svg);
  const rects = [...svg.querySelectorAll('rect')];
  const comet = {b3: q('.r-b3', svg), b2: q('.r-b2', svg), b1: q('.r-b1', svg), t: q('.r-t', svg), m: q('.r-m', svg), h: q('.r-h', svg)};
  const spot = q('#rimSpot', svg), spotRect = q('.r-spot', svg);
  const DASH = {b3: 185, b2: 145, b1: 105, t: 240, m: 92, h: 22};
  for (const [k, el] of Object.entries(comet)) { el.setAttribute('pathLength', '1000'); el.setAttribute('stroke-dasharray', `${DASH[k]} ${1000 - DASH[k]}`); el.style.setProperty('--d', DASH[k]); }
  let RW = 0, RH = 0;
  function sizeRim() {
    RW = win.offsetWidth; RH = win.offsetHeight;
    if (!RW || !RH) return;
    svg.setAttribute('viewBox', `${-PAD} ${-PAD} ${RW + PAD * 2} ${RH + PAD * 2}`);
    svg.style.width = (RW + PAD * 2) + 'px'; svg.style.height = (RH + PAD * 2) + 'px';
    const r = parseFloat(getComputedStyle(win).borderTopLeftRadius) || 10;
    for (const el of rects) { el.setAttribute('x', '.5'); el.setAttribute('y', '.5'); el.setAttribute('width', RW - 1); el.setAttribute('height', RH - 1); el.setAttribute('rx', r); }
  }

  function measure() { sizeRim(); fit(); }

  /* ---------- the frame loop ---------- */
  let raf = 0, last = 0, seen = true, head = Math.random() * 1000, speed = 1, bright = 1, hotW = -1, brightW = -1, sOnW = 1;
  const WR = {l: 0, t: 0, r: 0, b: 0};
  const readWin = () => { const r = win.getBoundingClientRect(); WR.l = r.left; WR.t = r.top; WR.r = r.right; WR.b = r.bottom; };
  addEventListener('scroll', readWin, {passive: true});
  addEventListener('resize', readWin);
  let cx = -1e4, cy = -1e4, tcx = -1e4, tcy = -1e4, pin = 0, pinT = 0, sOn = 0;
  addEventListener('pointermove', e => {
    readWin();
    tcx = e.clientX; tcy = e.clientY; pinT = e.pointerType === 'mouse' ? 1 : 0;
    if (pin < .01) { cx = tcx; cy = tcy; }
  }, {passive: true});
  document.documentElement.addEventListener('pointerleave', () => { pinT = 0; });
  function frame(now, dt) {
    const c0 = performance.now();
    hot += (Math.max(hotT, overWin * .55) - hot) * ez(dt, 6);
    speed += ((1 + .95 * hot) - speed) * ez(dt, 3);
    bright += ((1 + .3 * hot) - bright) * ez(dt, 4);
    head = (head + dt / 7500 * 1000 * speed) % 1000;
    svg.style.setProperty('--off', head.toFixed(2));
    if (Math.abs(hot - hotW) > .002 || Math.abs(bright - brightW) > .002) { svg.style.setProperty('--hot', hot.toFixed(3)); svg.style.setProperty('--glow', bright.toFixed(3)); hotW = hot; brightW = bright; }
    cx += (tcx - cx) * ez(dt, 10); cy += (tcy - cy) * ez(dt, 10); pin += (pinT - pin) * ez(dt, 5);
    const near = pin * clamp(1 - (Math.max(WR.l - cx, cx - WR.r, WR.t - cy, cy - WR.b, 0)) / 96, 0, 1);
    sOn += (near - sOn) * ez(dt, 6);
    if (sOn > .003 || sOnW > .003) {
      spot.setAttribute('cx', (cx - WR.l).toFixed(1)); spot.setAttribute('cy', (cy - WR.t).toFixed(1));
      spotRect.style.opacity = (sOn * .85).toFixed(3); sOnW = sOn;
    }
    stats.cpu[stats.frames % 3000] = performance.now() - c0; stats.frames++;
  }
  function loop(now) {
    raf = 0;
    if (document.hidden || !seen || !DESK.matches) { last = 0; return; }
    const dt = last ? Math.min(50, now - last) : 16; last = now;
    frame(now, dt);
    raf = requestAnimationFrame(loop);
  }
  const kick = () => { if (!RM && !raf) { last = 0; raf = requestAnimationFrame(loop); } };

  measure(); readWin();
  if (RM) svg.classList.add('still');
  addEventListener('resize', () => { measure(); kick(); });
  addEventListener('load', measure);
  if (document.fonts) document.fonts.ready.then(measure);
  if (window.ResizeObserver) new ResizeObserver(measure).observe(win);
  document.addEventListener('visibilitychange', () => { kick(); tellPreview(); });
  new IntersectionObserver(es => { seen = es[0].isIntersecting; kick(); tellPreview(); }).observe(sec);
  kick();

  /* ---------- the interactive live omher preview in the hero window ---------- */
  function tellPreview() {
    if (!frameEl || !frameEl.contentWindow) return;
    try { frameEl.contentWindow.postMessage({type: 'omher-preview:visible', visible: seen && !document.hidden}, location.origin); } catch (e) { /* not loaded yet */ }
  }
  const LW = 1320, LH = 777;
  function fit() {
    if (!live || !frameEl) return;
    const body = live.querySelector('.omher__lbody'), k = body.clientWidth / LW;
    if (!k) return;
    frameEl.style.height = Math.round(body.clientHeight / k) + 'px';
    frameEl.style.transform = `scale(${k.toFixed(5)})`;
  }
  function previewUrl() {
    const p = location.pathname || '/';
    return /^\/(ko|ja|zh)(\/|$)/.test(p) ? '../app-preview/' : 'app-preview/';
  }
  function mountLive() {
    if (live || !DESK.matches || RM) return;
    live = document.createElement('div');
    live.className = 'omher__live'; live.dataset.live = 'loading';
    live.innerHTML = '<div class="omher__bar" aria-hidden="true"><i></i><i></i><i></i><span>omher</span><b class="omher__try">Live preview · click around</b></div><div class="omher__lbody"></div>';
    frameEl = document.createElement('iframe');
    frameEl.title = 'Interactive omher preview';
    frameEl.width = LW; frameEl.height = LH;
    frameEl.setAttribute('tabindex', '0');
    frameEl.src = previewUrl();
    live.querySelector('.omher__lbody').appendChild(frameEl);
    win.appendChild(live);
    fit();
    if (window.ResizeObserver) new ResizeObserver(fit).observe(live);
  }
  addEventListener('message', e => {
    if (e.origin !== location.origin || !frameEl || e.source !== frameEl.contentWindow) return;
    const d = e.data || {};
    if (d.type === 'omher-preview:ready' && live) {
      live.dataset.live = 'ready'; stats.ready = true; tellPreview();
      setTimeout(() => { const v = q('[data-app-film]'); if (v) v.pause(); }, 350);
    } else if (d.type === 'omher-preview:touched' && live) {
      live.dataset.touched = '1';
    } else if (d.type === 'omher-preview:wheel') {
      scrollBy({left: 0, top: +d.dy || 0, behavior: 'instant'});
    }
  });
  const later = () => (window.requestIdleCallback ? requestIdleCallback(mountLive, {timeout: 450}) : setTimeout(mountLive, 120));
  if (document.readyState === 'complete') later(); else addEventListener('load', later);
  DESK.addEventListener('change', () => { if (DESK.matches) { mountLive(); kick(); } });
})();
