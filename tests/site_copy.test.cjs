const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const app = fs.readFileSync(path.join(__dirname, '../site/app.js'), 'utf8');
const copyCode = app.slice(
  app.indexOf('  var COPY_LABELS ='),
  app.indexOf('  /* =============================================================== demo */')
);

function fixture({ kind = 'install', lang = 'en', command = 'omh setup', hero = false } = {}) {
  const original = { en: 'Copy', ko: '복사', ja: 'コピー', zh: '复制' }[lang];
  const classes = new Set();
  const attrs = new Map(
    kind === 'agent' ? [['data-copy', '#cmd-agent']] :
    kind === 'direct' ? [['data-copy-text', command]] : [['data-cbtn', '']]
  );
  const writes = [];
  const pending = [];
  const timers = new Map();
  let nextTimer = 0;
  let behavior = 'success';
  let clipboard;
  let status;
  let handler;
  const container = {
    insertAdjacentElement(position, element) {
      assert.equal(position, 'afterend');
      status = element;
    }
  };
  const installBox = {
    querySelector(selector) {
      assert.equal(selector, '[data-cmd], code[data-k]:not([hidden])');
      return { textContent: command };
    },
    closest(selector) { return selector === '.hero' && hero ? {} : null; }
  };
  const button = {
    textContent: original,
    dataset: kind === 'direct' ? { copyText: command } : {},
    hasAttribute: name => attrs.has(name),
    getAttribute: name => attrs.get(name),
    setAttribute: (name, value) => attrs.set(name, value),
    removeAttribute: name => attrs.delete(name),
    classList: { add: name => classes.add(name), remove: name => classes.delete(name) },
    closest(selector) {
      return selector === '[data-inst]' ? installBox : container;
    },
    addEventListener(event, fn) { assert.equal(event, 'click'); handler = fn; }
  };
  const normal = {
    writeText(text) {
      writes.push(text);
      if (behavior === 'deny') return Promise.reject(new Error('denied'));
      if (behavior === 'throw') throw new Error('sync failure');
      if (behavior === 'pending') return new Promise((resolve, reject) => pending.push({ resolve, reject }));
      return Promise.resolve();
    }
  };
  clipboard = normal;
  const context = {
    currentLang: lang,
    navigator: { get clipboard() { return clipboard; } },
    document: {
      querySelectorAll(selector) {
        assert.equal(selector, '[data-copy], [data-inst] [data-cbtn], #install .mini [data-copy-text], [data-omher-cmd] [data-copy-text]');
        return [button];
      },
      querySelector(selector) {
        assert.equal(selector, '#cmd-agent');
        return { textContent: command };
      },
      createElement(tag) {
        assert.equal(tag, 'div');
        return { textContent: '', setAttribute(name, value) { this[name] = value; } };
      }
    },
    window: {
      setTimeout(fn, ms) { timers.set(++nextTimer, { fn, ms }); return nextTimer; },
      clearTimeout(id) { timers.delete(id); }
    }
  };
  vm.runInNewContext(copyCode + '\ninitCopy();', context);
  return {
    button, original, writes, pending, timers, status,
    marked: () => classes.has('ok') || attrs.has('data-copied'),
    mode(value) {
      behavior = value;
      clipboard = value === 'unavailable' ? undefined : value === 'missing-method' ? {} : normal;
    },
    click: () => handler(),
    expire() { for (const [id, timer] of timers) { timers.delete(id); timer.fn(); } }
  };
}

const installCommands = [
  'curl -fsSL https://omher.app/install | sh',
  'brew install rlaope/tap/omh',
  'bun install -g oh-my-hermes',
  'npm install -g oh-my-hermes',
  'irm https://omher.app/install.ps1 | iex'
];
const cases = [
  ...installCommands.flatMap(command => [true, false].map(hero => ({ kind: 'install', command, hero }))),
  { kind: 'direct', command: 'omh setup' },
  { kind: 'direct', command: 'omh doctor' },
  { kind: 'direct', command: 'curl -fsSL https://omher.app/omher | sh' },
  { kind: 'direct', command: 'irm https://omher.app/omher.ps1 | iex' },
  { kind: 'agent', command: '\n Install and fully configure.\n Keep the pinned SHA.\n ' }
];

const labels = { en: 'Copied', ko: '복사했습니다', ja: 'コピーしました', zh: '已复制' };
const hints = {
  en: 'Copy failed. Select and copy manually.',
  ko: '복사 실패. 텍스트를 선택해 직접 복사하세요.',
  ja: 'コピーに失敗しました。選択して手動でコピーしてください。',
  zh: '复制失败。请选择文本手动复制。'
};
for (const lang of Object.keys(labels)) {
  for (const options of cases) {
    test(lang + ': ' + options.kind + ' ' + options.command, async () => {
      const f = fixture({ ...options, lang });
      const expected = options.kind === 'agent' ? options.command.trim() :
        options.command + (options.hero ? '\nomh setup' : '');
      assert.equal(f.status.role, 'status');
      for (const mode of ['deny', 'unavailable', 'missing-method', 'throw']) {
        f.mode(mode);
        await f.click();
        assert.equal(f.marked(), false);
        assert.equal(f.button.textContent, f.original);
        assert.equal(f.status.textContent, hints[lang]);
        assert.equal(f.timers.size, 0);
      }
      f.mode('success');
      await f.click();
      assert.equal(f.writes.at(-1), expected);
      assert.equal(f.button.textContent, options.kind === 'agent' ? '✓' : labels[lang]);
      assert.equal(f.marked(), true);
      assert.equal(f.status.textContent, '');
      await f.click();
      assert.equal(f.timers.size, 1);
      assert.equal([...f.timers.values()][0].ms, options.kind === 'agent' ? 1600 : 1400);
      f.expire();
      assert.equal(f.button.textContent, f.original);
      assert.equal(f.marked(), false);
    });
  }
}
for (const kind of ['install', 'agent']) {
  test(kind + ': pending completion cannot overwrite newer feedback', async () => {
    const f = fixture({ kind });
    f.mode('pending');
    const first = f.click();
    assert.equal(f.marked(), false);
    f.mode('deny');
    await f.click();
    f.pending.shift().resolve();
    await first;
    assert.equal(f.marked(), false);
    assert.ok(f.status.textContent);
    f.mode('pending');
    const second = f.click();
    f.mode('success');
    await f.click();
    f.pending.shift().reject(new Error('late failure'));
    await second;
    assert.equal(f.marked(), true);
    assert.equal(f.status.textContent, '');
    f.expire();
    assert.equal(f.button.textContent, f.original);
  });
}
for (const kind of ['install', 'agent']) {
  test(kind + ': failure after success clears the marker and cancels reset', async () => {
    const f = fixture({ kind });
    await f.click();
    assert.equal(f.marked(), true);
    f.mode('deny');
    await f.click();
    assert.equal(f.marked(), false);
    assert.equal(f.button.textContent, f.original);
    assert.equal(f.timers.size, 0);
    const hint = f.status.textContent;
    assert.ok(hint);
    f.expire();
    assert.equal(f.status.textContent, hint);
    f.mode('success');
    await f.click();
    assert.ok(f.marked());
    assert.equal(f.status.textContent, '');
    f.expire();
    assert.equal(f.button.textContent, f.original);
  });
}

test('Start Guide: one click still writes once through guide.js only', async () => {
  const guide = fs.readFileSync(path.join(__dirname, '../site/guide/guide.js'), 'utf8');
  const guideCopy = guide.slice(guide.indexOf('  /* copy */'), guide.indexOf('  /* dag-ulw graph:'));
  const handlers = [];
  const writes = [];
  const timers = [];
  const attrs = new Map([['data-copy-text', 'omh setup']]);
  const button = {
    textContent: 'Copy',
    dataset: { copyText: 'omh setup' },
    hasAttribute: name => attrs.has(name),
    getAttribute: name => attrs.get(name),
    setAttribute: (name, value) => attrs.set(name, value),
    removeAttribute: name => attrs.delete(name),
    classList: { add() {}, remove() {} },
    closest() { return null; },
    insertAdjacentElement() { assert.fail('App runtime must not add feedback to a Guide button'); },
    addEventListener(event, handler) {
      assert.equal(event, 'click');
      handlers.push(handler);
    }
  };
  // This fixture represents Guide's .cmd ancestor, not a home install
  // container. Actual Guide and home markup are checked by the Python test.
  function select(selector) {
    return selector.split(',').some(part => part.trim() === '[data-copy-text]') ? [button] : [];
  }
  const context = {
    currentLang: 'en',
    document: {
      querySelectorAll: select,
      createElement() { return { setAttribute() {} }; }
    },
    $$: select,
    tr: () => 'Copy',
    navigator: { clipboard: { writeText(text) { writes.push(text); return Promise.resolve(); } } },
    window: { setTimeout(fn) { timers.push(fn); } }
  };
  vm.runInNewContext(copyCode + '\ninitCopy();\n' + guideCopy, context);
  assert.equal(handlers.length, 1);
  handlers.forEach(handler => handler());
  await Promise.resolve();
  assert.deepEqual(writes, ['omh setup']);
  assert.equal(button.textContent, '✓');
  assert.equal(timers.length, 1);
  timers[0]();
  assert.equal(button.textContent, 'Copy');
});
