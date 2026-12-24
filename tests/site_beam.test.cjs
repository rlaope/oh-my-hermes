const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const beam = fs.readFileSync(path.join(__dirname, '../site/beam.js'), 'utf8');

// Runs site/beam.js once on its 2D, reduced-motion path and returns the window it draws the glow round.
function glowWindow({ width, position, stage, shot, win }) {
  const style = { setProperty() {} };
  const element = extra => ({ style, addEventListener() {}, ...extra });
  const sec = element({ offsetHeight: 1400, getBoundingClientRect: () => ({ left: 0, top: 0 }) });
  const meta = element({ offsetTop: 88, offsetHeight: 94, getBoundingClientRect: () => ({ left: 0, right: width, top: 88, bottom: 182 }) });
  const stageEl = element({ offsetTop: 206, offsetHeight: 700, ...stage });
  const shotEl = element({ ...shot, offsetParent: position === 'static' ? sec : stageEl });
  const winEl = element({ offsetLeft: 0, offsetTop: 0, ...win });
  let centre;
  const context = new Proxy({}, { get: (_, name) => {
    if (name === 'translate') return (x, y) => { centre = [x, y]; };
    if (name === 'createRadialGradient') return () => ({ addColorStop() {} });
    return () => {};
  }, set: () => true });
  const found = {
    'canvas[data-beam]': element({ getContext: () => context }),
    '[data-dlpill]': element(), '[data-omher]': sec, '[data-app-shot]': shotEl, '[data-app-win]': winEl,
    '[data-omher] .omher__meta': meta, '[data-omher-stage]': stageEl
  };
  const frames = [];
  const sandbox = {
    document: { querySelector: s => found[s] ?? null, addEventListener() {}, hidden: false,
      documentElement: { dataset: {}, addEventListener() {} }, body: { classList: { toggle() {} } } },
    matchMedia: () => ({ matches: true }), location: { search: '' }, performance: { now: () => 0 },
    IntersectionObserver: class { observe() {} }, addEventListener() {}, console,
    requestAnimationFrame: f => frames.push(f), innerWidth: width, innerHeight: 800, devicePixelRatio: 1, scrollY: 0,
    getComputedStyle: e => e === stageEl ? { position, top: '68px', marginTop: '24px' } : { paddingBottom: '40px' }
  };
  sandbox.window = sandbox;
  vm.runInNewContext(beam, sandbox);
  frames.shift()(0);
  const drift = (6 / 8.5) * 36 * Math.max(0.36, width / 1440);
  return { centreX: centre[0], top: centre[1] - drift - win.offsetHeight * 0.28 };
}

test('on a phone the glow follows the window of the static stage', () => {
  const glow = glowWindow({ width: 390, position: 'static', stage: { offsetLeft: 18 },
    shot: { offsetLeft: 18, offsetTop: 206 }, win: { offsetWidth: 354, offsetHeight: 410 } });
  assert.equal(glow.centreX, 195);
  assert.ok(Math.abs(glow.top - 206) < 0.01, `glow top ${glow.top}`);
});

test('on a desktop the glow follows the window of the sticky stage', () => {
  const glow = glowWindow({ width: 1280, position: 'sticky', stage: { offsetLeft: 58 },
    shot: { offsetLeft: 0, offsetTop: 0 }, win: { offsetWidth: 1164, offsetHeight: 570 } });
  assert.equal(glow.centreX, 640);
  assert.ok(Math.abs(glow.top - 206) < 0.01, `glow top ${glow.top}`);
});
