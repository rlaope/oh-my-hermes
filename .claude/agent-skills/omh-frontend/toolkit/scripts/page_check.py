#!/usr/bin/env python3
"""Capture one local page at several widths and list rendered defects; original OMH code.

MIT, copyright 2026 OMH contributors. Walks the page screen by screen in each
width, colour mode and replay case, measures what was painted, and writes
labelled sheets, numbered crops and report.json. The README holds each check's
method and limits.
"""
from __future__ import annotations

import argparse
import base64
import copy
import html
import json
from pathlib import Path
import math
import re

import page_common as common
from page_common import RunError, phone

SCHEMA = "omh_page_check/v1"
REPLAY_SCHEMA = "omh_page_replay/v1"
DEFAULT_SCREENS, MAX_SCREENS = 6, 40
DEFAULT_TAB_STOPS, MAX_TAB_STOPS = 40, 300
SCREEN_OVERLAP = 0.12           # a line cut by one screen's edge is whole in the next
CONTRAST_BODY, CONTRAST_LARGE = 4.5, 3.0
LARGE_PX, LARGE_BOLD_PX = 24.0, 18.66
FOCUS_CONTRAST = 3.0
FOCUS_MIN_PERIMETER_SHARE = 0.1
CROP_LIMIT = 30
EACH_LIMIT = 50
EDGE_RGB = (220, 0, 40)   # the line in an overflow crop where the screen ends
WIDE_CROP_PX, FAR_PX = 1200, 1000
SUMMARY_LIMIT = 20
FADED_LIMIT = 12
MAX_REPEAT = 100000
LIMITS = [
    "Contrast covers DOM text, field placeholders and values, the shown choice of a <select> and button labels. "
    "SVG text, canvas text, text inside images and ::before/::after text are not measured, and hover, active and "
    "open-menu states are not opened.",
    "Nothing inside an iframe is measured; runs[].frames lists them. Check a frame by opening its own address.",
    "Text still at opacity 0 after the walk is skipped as hidden, so a reveal that never runs is not reported: "
    "look for the empty place in the walk images.",
    "The page is walked by document scroll. Content inside an inner scroll box is measured only where it is "
    "first visible; runs[].inner_scrollers lists those boxes.",
    "The focus walk uses Tab only, at the widest viewport of each colour mode. It opens nothing.",
    "Reduced motion is checked on the first screen: running CSS/Web Animations that move or resize, and pixels "
    "that still change after 600 ms.",
]

# Keeps the text entries in the page, so later calls read the same nodes and
# keep their index; a second call only appends what a scroll has added.
COLLECT_JS = """(before) => {
  const entries = before || [], known = new Set(entries.map((e) => e.node || e.el));
  const add = (entry) => { if (!known.has(entry.node || entry.el)) entries.push(entry); };
  const visit = (root) => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (node.nodeType === 3) {
        const el = node.parentElement || (node.parentNode && node.parentNode.host);
        if (!el || !node.data.trim()) continue;
        if (el.closest('script,style,noscript,template,title,svg,option')) continue;
        add({el, node, kind: 'text'});
      } else {
        if (node.shadowRoot) visit(node.shadowRoot);
        const typed = node.localName === 'textarea' || (node.localName === 'input' &&
          !['checkbox','radio','file','image','range','color','hidden','password'].includes(node.type));
        const label = ['submit', 'reset'].includes(node.type) && node.localName === 'input';
        const choice = node.localName === 'select' && node.selectedIndex >= 0 && !node.multiple && node.size < 2;
        if (label || choice || (typed && (node.value || node.placeholder))) {
          add({el: node, node: null, kind: label || choice || node.value ? 'value' : 'placeholder'});
        }
      }
    }
  };
  visit(document.body || document.documentElement);
  return entries;
}"""

HELPERS_JS = "(() => {" + phone.TREE_JS + """
  const up = (el) => parentOf(el) || (el.getRootNode() instanceof ShadowRoot ? el.getRootNode().host : null);
  const unique = (el) => {
    const root = el.getRootNode();
    let found = path(el);
    // A repeated id is no address: fall back to the whole way down from <body>.
    for (const again of [() => path(el, 60), () => path(el, 60, false)]) {
      try { if (root.querySelectorAll(found).length <= 1) break; } catch (e) { break; }
      found = again();
    }
    return root instanceof ShadowRoot ? unique(root.host) + ' >>> ' + found : found;
  };
  const canvas = new OffscreenCanvas(1, 1).getContext('2d', {willReadFrequently: true});
  // Any CSS colour (oklch, color-mix, ...) as sRGB bytes plus alpha.
  const rgba = (css) => {
    canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = '#000'; canvas.fillStyle = css; canvas.fillRect(0, 0, 1, 1);
    const d = canvas.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255];
  };
  const box = (el) => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    const n = (v) => parseFloat(v) || 0;
    return {left: r.left + n(s.borderLeftWidth), right: r.right - n(s.borderRightWidth),
            top: r.top + n(s.borderTopWidth), bottom: r.bottom - n(s.borderBottomWidth)};
  };
  const lines = (entry) => {
    if (!entry.node) {
      const b = box(entry.el), s = getComputedStyle(entry.el), n = (v) => parseFloat(v) || 0;
      return [{left: b.left + n(s.paddingLeft), right: b.right - n(s.paddingRight),
               top: b.top + n(s.paddingTop), bottom: b.bottom - n(s.paddingBottom)}];
    }
    const range = document.createRange(); range.selectNodeContents(entry.node);
    return Array.from(range.getClientRects()).filter((r) => r.width > 0.5 && r.height > 0.5)
      .map((r) => ({left: r.left, right: r.right, top: r.top, bottom: r.bottom}));
  };
  const shownText = (entry) => {
    const el = entry.el;
    if (entry.node) return entry.node.data;
    if (el.localName === 'select') return el.selectedOptions[0].label;
    return el.value || el.placeholder || {submit: 'Submit', reset: 'Reset'}[el.type] || '';
  };
  const vertical = (el) => /^(vertical|sideways)/.test(getComputedStyle(el).writingMode);
  const sample = (entry) => shownText(entry).trim().replace(/\\s+/g, ' ').slice(0, 80);
  return {parentOf, up, unique, rgba, box, lines, shownText, vertical, sample};
})()"""

# Text in view now, with its declared colour. A box the glyphs do not paint into
# (covered, faded out, off to the side) is dropped later, from the pixels.
VIEW_JS = "(entries) => { const T = " + HELPERS_JS + """;
  const out = [];
  // Under a sticky bar or an opaque layer the glyphs found here belong to
  // something else; the overlapping next screen shows this text uncovered.
  const covered = (el, r) => {
    const x = Math.min(visualViewport.width - 1, Math.max(0, (r.left + r.right) / 2)), y = (r.top + r.bottom) / 2;
    const stack = el.getRootNode().elementsFromPoint(x, y), at = stack.indexOf(el);
    return at > 0 && stack.slice(0, at).some((top) => {
      if (el.contains(top)) return false;
      const c = getComputedStyle(top);
      if (T.rgba(c.backgroundColor)[3] > 0.5 || c.backgroundImage !== 'none') return true;
      for (let up = top; up && !up.contains(el); up = T.up(up)) {
        if (/fixed|sticky/.test(getComputedStyle(up).position)) return true;
      }
      return false;
    });
  };
  entries.forEach((entry, index) => {
    if (!entry.el.isConnected) return;
    const rects = T.lines(entry).filter((r) => r.top >= -0.5 && r.bottom <= visualViewport.height + 0.5
      && r.right > 0 && r.left < visualViewport.width && !covered(entry.el, r));
    if (!rects.length) return;
    const s = getComputedStyle(entry.el, entry.kind === 'placeholder' ? '::placeholder' : null);
    // Text in a closed <details> keeps its boxes but is not rendered; other text shows through there.
    if (!entry.el.checkVisibility({visibilityProperty: true})) return;
    let opacity = 1, blended = false, clipText = false, hidden = false;
    for (let el = entry.el; el; el = T.up(el)) {
      const c = getComputedStyle(el);
      opacity *= parseFloat(c.opacity);
      if (c.mixBlendMode !== 'normal' || c.filter !== 'none') blended = true;
      if (c.backgroundClip.includes('text')) clipText = true;
      if (el.getAttribute('aria-hidden') === 'true') hidden = true;
    }
    const color = T.rgba(s.webkitTextFillColor || s.color);
    if (opacity < 0.05 || (color[3] < 0.05 && !clipText)) return;   // declared invisible: nothing to read here
    const inactive = !!entry.el.closest(':disabled, [aria-disabled=true]') ||
      !!(entry.el.closest('label') && entry.el.closest('label').control && entry.el.closest('label').control.disabled);
    out.push({index, rects, color, opacity, font_px: parseFloat(getComputedStyle(entry.el).fontSize),
      weight: parseInt(s.fontWeight, 10) || 400, inactive, aria_hidden: hidden,
      method: blended || (clipText && color[3] < 0.05) ? 'pixels' : 'computed',
      vertical: T.vertical(entry.el), text: T.sample(entry), kind: entry.kind});
  });
  return out;
}"""

# Finding an address searches the page, so it is done for defects only.
ADDRESS_JS = "([entries, index]) => { const T = " + HELPERS_JS + "; return T.unique(entries[index].el); }"

# Also stops smooth scrolling, so a Tab stop is measured where it ends up.
PROBE_JS = """(color) => {
  if (!window.__omhProbe) {
    const sheet = new CSSStyleSheet();
    Object.defineProperty(window, '__omhProbe', {value: sheet, configurable: true});
    const attach = (root) => {
      root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet];
      for (const el of root.querySelectorAll('*')) if (el.shadowRoot) attach(el.shadowRoot);
    };
    attach(document);
  }
  window.__omhProbe.replaceSync('* { scroll-behavior: auto !important; }' +
    (color ? `*, *::placeholder { -webkit-text-fill-color: ${color} !important; }` : ''));
}"""

# Runs in the lab page. `black` and `white` are the same screen with all text
# forced to those colours: where they differ is exactly where glyphs are painted.
MEASURE_JS = """async ({shot, black, white, items}) => {
  const load = async (b64) => {
    const image = new Image(); image.src = 'data:image/png;base64,' + b64; await image.decode();
    const c = new OffscreenCanvas(image.width, image.height).getContext('2d', {willReadFrequently: true});
    c.drawImage(image, 0, 0);
    return c.getImageData(0, 0, image.width, image.height);
  };
  const [real, dark, light] = await Promise.all([load(shot), load(black), load(white)]);
  const W = dark.width, H = dark.height;
  const coverage = (p) => Math.min(light.data[p] - dark.data[p], light.data[p+1] - dark.data[p+1],
                                   light.data[p+2] - dark.data[p+2]) / 255;
  const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  const lum = (c) => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const median = (list) => list.sort((a, b) => a - b)[list.length >> 1];
  const mid = (pixels) => [0, 1, 2].map((k) => median(pixels.map((c) => c[k])));
  return items.map((item) => {
    const cells = [];
    let painted = 0;
    const width = Math.max(12, item.font_px), reach = Math.max(2, Math.round(item.font_px * 0.12));
    for (const r of item.rects) {
      const x0 = Math.max(0, Math.floor(r.left)), x1 = Math.min(W, Math.ceil(r.right));
      const y0 = Math.max(0, Math.floor(r.top)), y1 = Math.min(H, Math.ceil(r.bottom));
      const down = item.vertical, count = Math.max(1, Math.round((down ? y1 - y0 : x1 - x0) / width));
      for (let n = 0; n < count; n++) {
        const cut = (from, to, k) => Math.round(from + (to - from) * k / count);
        const a = down ? x0 : cut(x0, x1, n), top = down ? cut(y0, y1, n) : y0;
        const w = (down ? x1 : cut(x0, x1, n + 1)) - a, h = (down ? cut(y0, y1, n + 1) : y1) - top;
        if (w <= 0 || h <= 0) continue;
        const cov = new Float32Array(w * h), near = new Uint8Array(w * h);
        let ink = 0, peak = 0;
        for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
          const v = coverage(((top + y) * W + a + x) * 4); cov[y * w + x] = v;
          if (v > peak) peak = v;
          if (v < 0.2) continue;
          ink += 1;
          for (let dy = -reach; dy <= reach; dy++) for (let dx = -reach; dx <= reach; dx++) {
            const nx = x + dx, ny = y + dy;
            if (nx >= 0 && ny >= 0 && nx < w && ny < h) near[ny * w + nx] = 1;
          }
        }
        painted += ink;
        if (ink < 4) continue;
        const around = [], core = [];
        for (let i = 0; i < w * h; i++) {
          const p = ((top + Math.floor(i / w)) * W + a + i % w) * 4;
          if (near[i] && cov[i] < 0.02) around.push([dark.data[p], dark.data[p+1], dark.data[p+2]]);
        }
        if (around.length < 6) continue;
        const bg = mid(around);
        let fg;
        if (item.method === 'pixels') {
          for (let i = 0; i < w * h; i++) {
            if (cov[i] < Math.max(0.5, peak * 0.8)) continue;
            const p = ((top + Math.floor(i / w)) * W + a + i % w) * 4;
            core.push([0, 1, 2].map((k) => Math.max(0, Math.min(255, bg[k] + (real.data[p+k] - bg[k]) / cov[i]))));
          }
          if (core.length < 3) continue;
          fg = mid(core);
        } else {
          const alpha = item.color[3] * item.opacity;
          fg = [0, 1, 2].map((k) => Math.round(item.color[k] * alpha + bg[k] * (1 - alpha)));
        }
        cells.push({ratio: ratio(fg, bg), fg, bg, rect: [a, top, w, h]});
      }
    }
    cells.sort((p, q) => p.ratio - q.ratio);
    const worst = cells[0];
    return {painted, cells: cells.length, worst: worst || null,
            median: worst ? cells[cells.length >> 1].ratio : null};
  });
}"""

# Text that a box cuts, spills out of, or shortens on purpose.
CLIP_JS = "(entries) => { const T = " + HELPERS_JS + """;
  const out = [], sx = scrollX, sy = scrollY, ruler = new OffscreenCanvas(1, 1).getContext('2d');
  const shut = (v) => v === 'hidden' || v === 'clip', scrolls = (v) => v === 'auto' || v === 'scroll';
  const paints = (el, s) => T.rgba(s.backgroundColor)[3] > 0.05 || s.backgroundImage !== 'none' ||
    (parseFloat(s.borderLeftWidth) > 0 && T.rgba(s.borderLeftColor)[3] > 0.05);
  const holds = (s) => s.transform !== 'none' || s.filter !== 'none' || /paint|layout|strict|content/.test(s.contain);
  const moving = new Set(document.getAnimations().map((a) => a.effect && a.effect.target));
  // One defect repeated down a long list is listed a few times and then counted.
  const kinds = new Map(), listed = 40;
  const kindOf = (el, type) => { const names = [type];
    for (let up = el; up && names.length < 7; up = T.up(up)) names.push(up.localName + '.' + up.className);
    return names.join('<'); };
  // The characters each line box holds, in order.
  const lineTexts = (node, lines) => {
    const texts = lines.map(() => ''), range = document.createRange();
    for (let i = 0, at = 0; i < node.length; i++) {
      range.setStart(node, i); range.setEnd(node, i + 1);
      const r = range.getBoundingClientRect(), x = (r.left + r.right) / 2, y = (r.top + r.bottom) / 2;
      const hit = r.width > 0 ? lines.findIndex((l) => x >= l.left - 1 && x <= l.right + 1 && y >= l.top && y <= l.bottom) : -1;
      if (hit >= 0) at = hit;
      texts[at] += node.data[i];
    }
    return texts;
  };
  const shown = (text, s) => s.textTransform === 'uppercase' ? text.toUpperCase()
    : s.textTransform === 'lowercase' ? text.toLowerCase()
    : s.textTransform === 'capitalize' ? text.replace(/(^|\\s)\\S/g, (c) => c.toUpperCase()) : text;
  for (const entry of entries) {
    const el = entry.el;
    if (!el.isConnected || !el.checkVisibility({opacityProperty: true, visibilityProperty: true})) continue;
    const s = getComputedStyle(el), px = parseFloat(s.fontSize), slack = Math.max(1, px * 0.08),
      fine = Math.max(1, px * 0.02);   // for ink measured line by line
    const text = T.sample(entry);
    ruler.font = `${s.fontStyle} ${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    ruler.lang = (el.closest('[lang]') || {lang: ''}).lang;   // `sans-serif` is another font in Korean
    ruler.letterSpacing = s.letterSpacing === 'normal' ? '0px' : s.letterSpacing;
    const add = (type, axis, cut, rect, holder, extra) => {
      const kind = kindOf(el, type), seen = kinds.get(kind) || {count: 0, first: null};
      kinds.set(kind, seen);
      seen.count += 1;
      if (seen.count > listed) { seen.first.more = seen.count - listed; return; }
      out.push({selector: T.unique(el), text, font_px: px, kind: entry.kind, type, axis,
      ...(el.closest('[aria-hidden=true]') ? {exempt: 'aria-hidden'} : {}), cut_px: Math.round(cut * 10) / 10, clipped_by: T.unique(holder), ...extra,
      rect: [rect.left + sx, rect.top + sy, rect.right - rect.left, rect.bottom - rect.top]});
      seen.first = seen.first || out[out.length - 1];
    };
    if (entry.kind !== 'text') {
      // A typed value can be scrolled with the caret; a hint, a choice or a button label cannot.
      const fixed = entry.kind === 'placeholder' || el.localName === 'select' || /^(submit|reset|button)$/.test(el.type);
      if (fixed && el.localName !== 'textarea' && !T.vertical(el)) {
        const room = T.lines(entry)[0], need = ruler.measureText(T.shownText(entry)).width;
        const cut = need - (room.right - room.left), dots = s.textOverflow === 'ellipsis';
        if (cut > slack && room.right - room.left > 2) {
          add(dots ? 'shortened' : 'cut', 'x', cut, room, el, dots ? {on_purpose: 'ellipsis'} : {});
        }
      }
      continue;
    }
    const vertical = T.vertical(el), along = vertical ? 'y' : 'x';
    ruler.fontVariantCaps = s.fontVariantCaps;
    // Ink, not the line box: a tight line height that trims only empty space is not a cut.
    // Vertical glyphs fill about an em around the middle of their line.
    const ink = (r, m) => { const middle = (r.left + r.right) / 2;
      if (vertical) return {left: middle - px / 2, right: middle + px / 2, top: r.top, bottom: r.bottom};
      let scale = (r.bottom - r.top) / (m.fontBoundingBoxAscent + m.fontBoundingBoxDescent);
      if (Math.abs(scale - 1) < 0.08) scale = 1;   // rounding; more than that is a transform
      const line = r.top + m.fontBoundingBoxAscent * scale;
      return {left: r.left - Math.min(0, m.actualBoundingBoxLeft) * scale,
              right: r.right - Math.max(0, m.width - m.actualBoundingBoxRight) * scale,
              top: line - m.actualBoundingBoxAscent * scale, bottom: line + m.actualBoundingBoxDescent * scale}; };
    // The whole text gives every line at least its own ink. Only a line that seems
    // cut is measured again, on the characters it holds.
    const lines = T.lines(entry), whole = ruler.measureText(shown(entry.node.data.trim(), s));
    const rows = lines.map((r) => ({...ink(r, whole), left: r.left, right: r.right}));
    let texts = null;
    const own = (n) => {
      texts = texts || lineTexts(entry.node, lines);
      rows[n] = ink(lines[n], ruler.measureText(shown(texts[n].trim(), s)));
      return rows[n];
    };
    if (!rows.length) continue;
    let position = s.position, doneX = false, doneY = false, painted = false, floated = false;
    for (let box = el, child = null; box; child = box, box = T.up(box)) {
      const c = getComputedStyle(box);
      const skip = box !== el && position === 'absolute' && c.position === 'static' && !holds(c);
      const root = box === document.body || box === document.documentElement;
      if (!skip && c.display !== 'inline') {
        if (root) {
          // Hidden overflow on the root clips at the window's edge, and nothing scrolls there.
          const r = document.documentElement, over = [getComputedStyle(r).overflowX, getComputedStyle(document.body).overflowX];
          if (!doneX && over.some(shut)) for (let n = 0; n < rows.length; n++) {
            const row = rows[n].right + sx - r.clientWidth > slack ? own(n) : rows[n];
            const cut = row.right + sx - r.clientWidth;
            if (cut > slack && row.left + sx < r.clientWidth - 1 && !moving.size) { add('cut', 'x', cut, row, box, {}); break; }
          }
          break;
        }
        const b = T.box(box), wide = b.right - b.left, tall = b.bottom - b.top;
        const shutX = shut(c.overflowX) && !doneX, shutY = shut(c.overflowY) && !doneY;
        if ((shutX || shutY) && (wide <= 2 || tall <= 2)) break;   // closed or for screen readers only
        if (shutX || shutY) {
          const clamp = c.webkitLineClamp !== 'none', dots = c.textOverflow !== 'clip' || clamp;
          const kids = Array.from(box.children).flatMap((k) => k.children.length > 1 ? Array.from(k.children) : [k]);
          const slides = kids.length > 1 && kids.some((k) => { const r = k.getBoundingClientRect();
            return r.width > 0 && (r.left >= b.right - 1 || r.right <= b.left + 1); });
          let runs = false;
          for (let k = el; k && k !== T.up(box); k = T.up(k)) if (moving.has(k)) runs = true;
          let seen = 0, gone = 0, worst = null;
          const least = vertical ? slack : fine;
          const over = (row) => [shutX ? Math.max(row.right - b.right, b.left - row.left) : 0,
                                 shutY ? Math.max(row.bottom - b.bottom, b.top - row.top) : 0];
          for (let n = 0; n < rows.length; n++) {
            let row = rows[n], [cutX, cutY] = over(row);
            if (cutX > least || cutY > least) { row = own(n); [cutX, cutY] = over(row); }
            const outX = shutX && (row.left >= b.right - 1 || row.right <= b.left + 1);
            const outY = shutY && (row.top >= b.bottom - 1 || row.bottom <= b.top + 1);
            if (outX || outY) { gone += (vertical ? outX : outY) ? 1 : 0; continue; }
            seen += 1;
            const found = cutX > least ? ['x', cutX] : cutY > least ? ['y', cutY] : null;
            if (found && (!worst || found[1] > worst[1])) worst = [...found, row];
          }
          if (worst) {
            const on_purpose = worst[0] === along ? (dots ? 'ellipsis' : slides ? 'slider' : runs ? 'moving' : null)
              : (clamp ? 'line-clamp' : runs ? 'moving' : null);
            add(on_purpose ? 'shortened' : 'cut', worst[0], worst[1], worst[2], box, {on_purpose,
              full_text_in: el.closest('[title],[aria-label]') ? 'title or aria-label' : null});
            break;
          }
          // Lines can be separate nodes, so a wholly hidden one counts when its own box, or the next, hides it.
          if (gone && (seen || box === el || box === T.up(el))) {
            add('shortened', vertical ? 'x' : 'y', gone, rows[0], box, {on_purpose: clamp ? 'line-clamp' : null, hidden_lines: gone});
            break;
          }
          if (!seen) break;
        }
        if (scrolls(c.overflowX)) doneX = true;
        if (scrolls(c.overflowY)) doneY = true;
        if (!painted && !floated && !doneX && c.overflowX === 'visible' && paints(box, c)) {
          painted = true;
          const r = box.getBoundingClientRect();
          const past = (row) => [Math.max(row.right - r.right, r.left - row.left),
                                 Math.max(row.bottom - r.bottom, r.top - row.top)];
          for (let n = 0; n < rows.length; n++) {
            let row = rows[n], [cutX, cutY] = past(row);
            if (cutX > slack || cutY > Math.max(2, px * 0.15)) { row = own(n); [cutX, cutY] = past(row); }
            const inside = Math.min(row.right, r.right) - Math.max(row.left, r.left);
            if (inside <= 1) break;
            if (cutX > slack || cutY > Math.max(2, px * 0.15)) {
              add('spill', cutX > slack ? 'x' : 'y', cutX > slack ? cutX : cutY, row, box, {}); break;
            }
          }
        }
      }
      if (c.position === 'absolute' || c.position === 'fixed' || c.transform !== 'none') floated = true;
      if (c.position === 'fixed') break;
      if (!skip) position = c.position;
    }
  }
  return out;
}"""

OVERFLOW_JS = "([width, startRight]) => { const T = " + HELPERS_JS + """;
  const found = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    // A page that starts at its right edge overflows past page x 0 instead.
    const past = startRight ? -(r.left + scrollX) : r.right + scrollX - width;
    if (r.width <= 0 || r.height <= 0 || past <= 0.5) continue;
    let held = false;
    for (let up = T.up(el); up && up !== document.body; up = T.up(up)) {
      if (getComputedStyle(up).overflowX !== 'visible') { held = true; break; }
    }
    if (!held) found.push({el, past, rect: [r.left + scrollX, r.top + scrollY, r.width, r.height]});
  }
  const widest = found.reduce((most, f) => Math.max(most, f.past), 0);
  const last = found.filter((f) => f.past > widest - 0.5).pop();
  return last ? {selector: T.unique(last.el), past: Math.round(last.past * 10) / 10, rect: last.rect} : null;
}"""

PAGE_FACTS_JS = "() => { const T = " + HELPERS_JS + """;
  const inner_scrollers = [];
  for (const el of document.querySelectorAll('body *')) {
    if (el.scrollHeight <= el.clientHeight + 4 || el.clientHeight < 80) continue;
    if (/auto|scroll/.test(getComputedStyle(el).overflowY)) {
      inner_scrollers.push({selector: T.unique(el), hidden_px: el.scrollHeight - el.clientHeight});
    }
  }
  const frames = Array.from(document.querySelectorAll('iframe, frame, object[type="text/html"]')).filter((el) => {
    const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2; }).slice(0, 10)
    .map((el) => ({selector: T.unique(el), src: (el.src || el.data || 'inline').slice(0, 200)}));
  return {height: Math.max(document.documentElement.scrollHeight, Math.floor(visualViewport.height)), frames,
          inner_scrollers: inner_scrollers.slice(0, 10)};
}"""

FOCUS_JS = "() => { const T = " + HELPERS_JS + """;
  let el = document.activeElement;
  while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
  if (!el || el === document.body || el === document.documentElement) return null;
  const r = el.getBoundingClientRect();
  let opacity = 1;
  for (let up = el; up; up = T.up(up)) opacity *= parseFloat(getComputedStyle(up).opacity);
  const stops = window.__omhStops || [];
  if (!window.__omhStops) Object.defineProperty(window, '__omhStops', {value: stops, configurable: true});
  if (!stops.includes(el)) stops.push(el);
  return {selector: T.unique(el), stop: stops.indexOf(el), opacity, frame: el.localName === 'iframe', rect: [r.left, r.top, r.width, r.height], page_y: r.top + scrollY,
    text_entry: el.matches('textarea, [contenteditable], input:not([type=checkbox],[type=radio],[type=button],' +
      '[type=submit],[type=reset],[type=range],[type=color],[type=file],[type=image])'),
    label: (el.getAttribute('aria-label') || el.textContent || el.value || '').trim().replace(/\\s+/g, ' ').slice(0, 60)};
}"""

BLUR_JS = """() => {
  let el = document.activeElement;
  while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
  if (el) el.blur();
}"""

# Changed pixels between two equal captures, their contrast, and where they are.
DIFF_JS = """async ([a, b]) => {
  const load = async (b64) => {
    const image = new Image(); image.src = 'data:image/png;base64,' + b64; await image.decode();
    const c = new OffscreenCanvas(image.width, image.height).getContext('2d', {willReadFrequently: true});
    c.drawImage(image, 0, 0); return c.getImageData(0, 0, image.width, image.height);
  };
  const [p, q] = await Promise.all([load(a), load(b)]);
  const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  const lum = (d, i) => 0.2126 * lin(d[i]) + 0.7152 * lin(d[i+1]) + 0.0722 * lin(d[i+2]);
  const ratios = []; let x0 = 1e9, y0 = 1e9, x1 = -1, y1 = -1;
  for (let i = 0; i < p.data.length; i += 4) {
    const d = Math.max(Math.abs(p.data[i] - q.data[i]), Math.abs(p.data[i+1] - q.data[i+1]), Math.abs(p.data[i+2] - q.data[i+2]));
    if (d < 12) continue;
    const u = lum(p.data, i), v = lum(q.data, i), n = i / 4, x = n % p.width, y = Math.floor(n / p.width);
    ratios.push((Math.max(u, v) + 0.05) / (Math.min(u, v) + 0.05));
    x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
  }
  ratios.sort((m, n) => m - n);
  return {changed: ratios.length, total: p.width * p.height, strong: ratios[Math.floor(ratios.length * 0.8)] || 1,
          box: x1 < 0 ? null : [x0, y0, x1 - x0 + 1, y1 - y0 + 1]};
}"""

MOVING_JS = "() => { const T = " + HELPERS_JS + """;
  const moves = /^(transform|translate|rotate|scale|left|right|top|bottom|width|height|margin.*|offsetDistance|backgroundPosition.*)$/;
  const out = [];
  for (const a of document.getAnimations()) {
    if (a.playState !== 'running' || !a.effect || !a.effect.target) continue;
    const t = a.effect.getComputedTiming();
    const clock = a.timeline instanceof DocumentTimeline;
    if (clock && t.activeDuration < 50) continue;
    const props = [...new Set(a.effect.getKeyframes().flatMap((k) => Object.keys(k)).filter((k) => moves.test(k)))];
    if (!props.length) continue;
    const r = a.effect.target.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    out.push({selector: T.unique(a.effect.target) + (a.effect.pseudoElement || ''),
      animation: a.animationName || a.transitionProperty || a.id || 'script', properties: props,
      seconds: !clock ? 'while scrolling' : Number.isFinite(t.activeDuration) ? t.activeDuration / 1000 : 'endless',
      rect: [r.left + scrollX, r.top + scrollY, r.width, r.height]});
  }
  return out;
}"""

CROP_JS = """async ({shot, scale, rect, pad, edge, edgeColor}) => {
  const image = new Image(); image.src = 'data:image/png;base64,' + shot; await image.decode();
  const x = Math.max(0, (rect[0] - pad) * scale), y = Math.max(0, (rect[1] - pad) * scale);
  const w = Math.min(image.width, (rect[0] + rect[2] + pad) * scale) - x, h = Math.min(image.height, (rect[1] + rect[3] + pad) * scale) - y;
  if (w < 1 || h < 1) return null;
  const c = document.createElement('canvas'); c.width = Math.round(w); c.height = Math.round(h);
  const g = c.getContext('2d'), line = Math.max(2, Math.round(2 * scale));
  g.drawImage(image, x, y, w, h, 0, 0, c.width, c.height);
  if (edge !== null) {
    g.fillStyle = edgeColor;
    for (let at = 0; at < c.height; at += 5 * line) g.fillRect(Math.round(edge * scale - x - line / 2), at, line, 3 * line);
  }
  return c.toDataURL('image/png').split(',')[1];
}"""


# ---- replay --------------------------------------------------------------------

def split_path(path):
    """`orders[*].customer.name` -> ["orders", "*", "customer", "name"]."""
    if not re.fullmatch(r"(\$|[\w-]+)?((\.[\w-]+)|(\[(\*|\d+)\]))*", path) or not path:
        raise ValueError(f"unreadable path {path!r}; write it like orders[*].customer")
    parts = re.findall(r"[\w-]+|\*", path[1:] if path.startswith("$") else path)
    return parts


def apply_at(value, parts, change):
    """Replace every value the path reaches with change(old); return how many."""
    hits = 0
    head, rest = parts[0], parts[1:]
    if isinstance(value, list):
        keys = range(len(value)) if head == "*" else [int(head)] if head.isdigit() and int(head) < len(value) else []
    elif isinstance(value, dict):
        keys = list(value) if head == "*" else [head] if head in value else []
    else:
        keys = []
    for key in keys:
        if rest:
            hits += apply_at(value[key], rest, change)
        else:
            value[key] = change(value[key])
            hits += 1
    return hits


def repeated(count):
    def change(old):
        if not isinstance(old, list) or not old:
            raise RunError("replay `repeat` needs a non-empty array at its path")
        return [copy.deepcopy(old[i % len(old)]) for i in range(count)]
    return change


def edit_json(value, rule):
    """Apply `repeat`, then `set`; return the new value and the paths that matched nothing."""
    holder, missed = [value], []
    changes = [(path, repeated(count)) for path, count in rule.get("repeat", {}).items()]
    changes += [(path, lambda _old, new=new: copy.deepcopy(new)) for path, new in rule.get("set", {}).items()]
    for path, change in changes:
        if not apply_at(holder, ["0", *split_path(path)], change):
            missed.append(path)
    return holder[0], missed


def load_replay(value):
    if not value:
        return {}
    path = phone.safe_path(value)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"--replay could not be read as JSON: {exc}") from exc
    cases = data.get("cases") if isinstance(data, dict) and data.get("schema") == REPLAY_SCHEMA else None
    if not isinstance(cases, dict) or not cases:
        raise ValueError(f'--replay needs {{"schema": "{REPLAY_SCHEMA}", "cases": {{...}}}}')
    for name, rules in cases.items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name):
            raise ValueError(f"replay case name {name!r} must be lower-case letters, digits and hyphens")
        if not isinstance(rules, list) or not rules:
            raise ValueError(f"replay case {name!r} must be a non-empty list of rules")
        for rule in rules:
            check_rule(name, rule)
    return cases


def check_rule(name, rule):
    known = {"url", "method", "status", "json", "set", "repeat", "abort"}
    if not isinstance(rule, dict) or not isinstance(rule.get("url"), str) or set(rule) - known:
        raise ValueError(f"replay case {name!r}: a rule needs `url` and only {', '.join(sorted(known))}")
    actions = [key for key in ("json", "abort") if key in rule] + (["edit"] if "set" in rule or "repeat" in rule else [])
    if len(actions) > 1 or (not actions and "status" not in rule):
        raise ValueError(f"replay case {name!r}: use one of `json`, `abort`, `set`/`repeat`, or a bare `status`")
    if "status" in rule and (type(rule["status"]) is not int or not 200 <= rule["status"] <= 599):
        raise ValueError(f"replay case {name!r}: `status` must be 200-599")
    if "abort" in rule and rule["abort"] is not True:
        raise ValueError(f"replay case {name!r}: `abort` can only be true")
    for key in ("set", "repeat"):
        if not isinstance(rule.get(key, {}), dict):
            raise ValueError(f"replay case {name!r}: `{key}` must map paths to values")
        for path in rule.get(key, {}):
            split_path(path)
    for count in rule.get("repeat", {}).values():
        if type(count) is not int or not 1 <= count <= MAX_REPEAT:
            raise ValueError(f"replay case {name!r}: `repeat` counts must be 1-{MAX_REPEAT}")


def fetch_here(route, events):
    """route.fetch() under --offline: it runs outside the browser, so each hop is checked here."""
    url, method = route.request.url, route.request.method
    for _ in range(10):
        if common.is_outside(url):
            raise RunError(f"--offline: the real answer is on {common.urlparse(url).hostname}")
        response = route.fetch(url=url, method=method, max_redirects=0)
        location = response.headers.get("location")
        if not 300 <= response.status < 400 or not location:
            return response
        url = common.urljoin(url, location)
        method = "GET" if response.status in (301, 302, 303) else method
    raise RunError("too many redirects")


def install_replay(page, events, rules, record, playwright_error):
    """Answer matching fetch/XHR requests; `record` learns what each rule did."""
    def handler_for(rule, entry):
        def handle(route):
            request = route.request
            if request.resource_type not in ("fetch", "xhr") or request.method != rule.get("method", request.method):
                route.fallback()
                return
            entry["matched"] += 1
            status = rule.get("status", 200)
            if rule.get("abort") or status >= 400:
                events.expected.add(request.url)
            if rule.get("abort"):
                route.abort("connectionfailed")
                return
            if "set" not in rule and "repeat" not in rule:
                body = rule.get("json", {"error": "replayed failure"} if status >= 400 else {})
                route.fulfill(status=status, json=body, headers=cors(request))
                return
            try:
                response = fetch_here(route, events) if events.offline else route.fetch()
                value, missed = edit_json(response.json(), rule)
            except (playwright_error, ValueError, RunError) as exc:
                entry["error"] = str(exc).splitlines()[0][:200]
                route.fallback()   # with --offline the browser itself then refuses the other host
                return
            entry["paths_without_match"] = missed
            route.fulfill(response=response, status=rule.get("status", response.status), json=value)
        return handle

    def cors(request):
        # A page on one loopback port calling an API on another needs the answer the API would give.
        origin = request.headers.get("origin")
        return {"access-control-allow-origin": origin, "access-control-allow-credentials": "true"} if origin else {}

    for rule in rules:
        entry = {"url": rule["url"], "matched": 0}
        record.append(entry)
        page.route(rule["url"], handler_for(rule, entry))


# ---- one run -------------------------------------------------------------------

def generic(selector):
    return re.sub(r":nth-of-type\(\d+\)", "", selector)


class Findings:
    """Merges the same defect across list items, widths, modes and cases."""

    def __init__(self, session):
        self.session, self.items = session, {}

    def add(self, run, check, selector, value, measured, better="higher", crop=None, note=False, key="", more=0):
        name = (note, check, generic(selector), key)
        item = self.items.get(name)
        if item is None:
            item = self.items[name] = {"check": check, "note": note, "each": {}, "more": 0, "values": {}, "worst": None}
        item["more"] = max(item["more"], more)
        seen = item["values"].get(run)
        worse = (lambda new, old: new < old) if better == "higher" else (lambda new, old: new > old)
        if seen is None or worse(value, seen):
            item["values"][run] = value
        own = item["each"].get(selector)
        if own is None or worse(value, own):
            item["each"][selector] = value
        item["lowest_first"] = better == "higher"
        if item["worst"] is None or worse(value, item["worst"]):
            item.update(worst=value, worst_in=run, selector=selector, measured=measured, crop=crop)

    def ordered(self, note):
        order = ["page_error", "failed_request", "horizontal_overflow", "clipped_text", "low_contrast",
                 "focus_not_visible", "focus_low_contrast", "motion_under_reduced_motion"]
        rows = [item for item in self.items.values() if item["note"] is note]
        return sorted(rows, key=lambda i: order.index(i["check"]) if i["check"] in order else len(order))


class Shot:
    """One screen as captured: device-scale PNG plus where it sits in the page."""

    def __init__(self, png, scale, scroll_y, height=0):
        self.png, self.scale, self.scroll_y, self.bottom = png, scale, scroll_y, scroll_y + height

    def crop(self, session, rect, pad=24, in_page=True, edge=None):
        """Return a crop maker, so only the findings that are kept pay for one."""
        x, y, w, h = rect
        place = [x, y - self.scroll_y if in_page else y, w, h]

        def make():
            data = session.lab.evaluate(CROP_JS, {"shot": b64(self.png), "scale": self.scale, "rect": place, "pad": pad,
                                                  "edge": edge, "edgeColor": f"rgb{EDGE_RGB}"})
            return base64.b64decode(data) if data else None
        return make


def b64(png):
    return base64.b64encode(png).decode("ascii")


def round_rect(rect):
    return [round(v, 1) for v in rect]


def hex_color(rgb):
    return "#" + "".join(f"{round(v):02x}" for v in rgb[:3])


def required_ratio(font_px, weight):
    large = font_px >= LARGE_PX or (font_px >= LARGE_BOLD_PX and weight >= 700)
    return CONTRAST_LARGE if large else CONTRAST_BODY


def screen_tops(height, view, limit):
    """Scroll offsets that cover the page with a small overlap, and how many it would take."""
    last = max(0, height - view)
    last, view = math.ceil(last), int(view)
    step = max(1, int(view * (1 - SCREEN_OVERLAP)))
    tops = list(range(0, last, step)) + [last]
    tops = sorted(set(tops))
    return tops[:limit], len(tops)


def take_shot(session, page):
    scale, scroll_y, height = page.evaluate("() => [devicePixelRatio * visualViewport.scale, scrollY, visualViewport.height]")
    return Shot(session.capture(page), scale, scroll_y, height)


def overflow_crop(session, page, rect, width, start_right):
    """The element that sticks out, on both sides of the line where the screen ends.

    A full-page picture holds what the window cuts off; its x starts at the page's left end.
    """
    view = session.view()
    edge = 0 if start_right else width
    x, y, w, h = rect
    # Measured outwards from the edge, so that both start sides read the same.
    near, far = (edge - x - w, edge - x) if start_right else (x - edge, x + w - edge)
    inner = max(near, -240) if near < 0 else -60 if near < FAR_PX else near
    outer = min(far, inner + WIDE_CROP_PX)
    left, right = (edge - outer, edge - inner) if start_right else (edge + inner, edge + outer)
    clip = {"x": max(0, left - 24 + view["origin"]), "y": max(0, y - 24), "width": right - left + 48, "height": min(h, 600) + 48}
    scale = page.evaluate("() => devicePixelRatio")
    shot = Shot(page.screenshot(full_page=True, clip=clip), scale, 0)
    line = edge + view["origin"] - clip["x"] if inner < 0 and view["zoom"] > 0.99 else None
    return shot.crop(session, [0, 0, clip["width"], clip["height"]], pad=0, edge=line)


def scroll_to(page, top):
    page.evaluate("(y) => window.scrollTo({top: y, left: 0, behavior: 'instant'})", top)
    page.wait_for_timeout(250)
    page.evaluate(common.FREEZE_JS)
    page.wait_for_timeout(60)
    page.evaluate(common.FREEZE_JS)


def probe_text(session, page, view):
    """Capture the screen with black and with white text and measure each item in it."""
    dpr, zoom = page.evaluate("() => [devicePixelRatio, visualViewport.scale]")
    css = zoom > 0.99   # a zoomed-out page needs every pixel the screen has
    size = 1 if css else dpr * zoom
    probes = []
    for color in ("#000", "#fff"):
        page.evaluate(PROBE_JS, color)
        page.evaluate(common.FREEZE_JS)
        probes.append(session.capture(page, css=css))
    page.evaluate(PROBE_JS, "")
    page.evaluate(common.FREEZE_JS)
    painted = any(item["method"] == "pixels" for item in view)
    items = [{**{key: item[key] for key in ("color", "opacity", "method", "vertical")}, "font_px": item["font_px"] * size,
              "rects": [{side: at * size for side, at in rect.items()} for rect in item["rects"]]} for item in view]
    results = session.lab.evaluate(MEASURE_JS, {
        "shot": b64(session.capture(page, css=css) if painted else probes[0]),
        "black": b64(probes[0]), "white": b64(probes[1]),
        "items": items})
    for result in results:
        if result["worst"]:
            result["worst"]["rect"] = [at / size for at in result["worst"]["rect"]]
    return results


def measure_contrast(session, page, entries, done, faded, run, shot, findings, final=False):
    """Judge the text in view once. Text that fails while see-through waits in `faded`:
    a scroll reveal can still be on its way in, so it is judged again in mid-screen."""
    view = [item for item in page.evaluate(VIEW_JS, entries) if item["index"] not in done]
    if not view:
        return
    results = probe_text(session, page, view)
    low = [n for n, (item, result) in enumerate(zip(view, results)) if result["worst"]
           and result["worst"]["ratio"] < required_ratio(item["font_px"], item["weight"])]
    if low:   # a passing light or a playing video can spoil one probe; a defect fails twice
        page.wait_for_timeout(300)
        for n, again in zip(low, probe_text(session, page, [view[n] for n in low])):
            if again["worst"] and again["worst"]["ratio"] > results[n]["worst"]["ratio"]:
                results[n] = again
    for item, result in zip(view, results):
        if not result["worst"]:
            continue
        worst, need = result["worst"], required_ratio(item["font_px"], item["weight"])
        if worst["ratio"] < need and item["opacity"] < 0.99 and not final:
            faded.add(item["index"])
            continue
        done.add(item["index"])
        if worst["ratio"] >= need:
            continue
        x, y, w, h = worst["rect"]
        left, right = min(r["left"] for r in item["rects"]), max(r["right"] for r in item["rects"])
        findings.add(run, "low_contrast", page.evaluate(ADDRESS_JS, [entries, item["index"]]), round(worst["ratio"], 2), {
            "ratio": round(worst["ratio"], 2), "required": need, "median_ratio": round(result["median"], 2),
            "text_color": hex_color(worst["fg"]), "background": hex_color(worst["bg"]),
            "text_color_from": item["method"], "font_px": item["font_px"], "weight": item["weight"],
            "text": item["text"], "worst_at": [x, round(y + shot.scroll_y), w, h],
            **({"opacity": round(item["opacity"], 2)} if item["opacity"] < 0.99 else {}),
            **({"exempt": "inactive control"} if item["inactive"] else {}),
            **({"exempt": "aria-hidden"} if item["aria_hidden"] else {}),
        }, crop=shot.crop(session, [max(left, x - 260), y, min(right - left, 560), h], in_page=False),
            note=item["inactive"] or item["aria_hidden"])


def check_clipping(session, page, entries, run, shots, findings):
    for item in page.evaluate(CLIP_JS, entries):
        rect = item.pop("rect")
        kind, more = item.pop("type"), item.pop("more", 0)
        intended = kind == "shortened" or "exempt" in item
        item["at"] = round_rect(rect)
        # The screen that shows this line, if the walk reached it.
        shot = next((s for s in shots if s.scroll_y <= rect[1] + 1 and rect[1] + rect[3] <= s.bottom), None)
        findings.add(run, "shortened_text" if kind == "shortened" else "clipped_text", item["selector"], item["cut_px"],
                     {"how": kind, **{k: v for k, v in item.items() if k != "selector" and v is not None}},
                     better="lower", crop=shot.crop(session, rect) if shot else None, note=intended,
                     key=kind, more=more)


def check_focus(session, page, run, limit, findings):
    """Tab through the page; compare each stop focused and blurred."""
    page.evaluate("() => window.scrollTo({top: 0, behavior: 'instant'})")
    view = session.view()
    seen, stops, frames, capped, wrapped = set(), [], [], False, False
    previous, at = None, 0
    for _ in range(limit * 3):
        page.keyboard.press("Tab")
        page.wait_for_timeout(60)
        stop = page.evaluate(FOCUS_JS)
        if stop is None:
            if wrapped:
                break
            wrapped = True   # with `autofocus` the walk began part-way down; go round to the top once
            continue
        if stop["stop"] == previous:   # an iframe keeps the focus while its own controls are tabbed
            continue
        if stop["stop"] in seen:
            break
        if len(stops) >= limit:
            capped = True
            break
        previous = stop["stop"]
        seen.add(previous)
        if stop["frame"]:   # the focus is on a control inside, which this page cannot style
            frames.append(stop["selector"])
            continue
        scrolled = page.evaluate("() => scrollY")
        if scrolled != at:   # content that appears on scroll needs its moment, as in the walk
            at = scrolled
            page.wait_for_timeout(300)
        page.evaluate(common.FREEZE_JS)
        page.wait_for_timeout(30)
        page.evaluate(common.FREEZE_JS)
        stop = page.evaluate(FOCUS_JS) or stop
        stops.append(measure_stop(session, page, stop, view))
        judge_stop(session, stops[-1], run, findings)
    else:
        capped = True   # a frame with many controls can use up every key press
    return {"tab_stops": len(stops), "stopped_at_limit": capped, "frames_not_judged": frames}


def measure_stop(session, page, stop, view):
    x, y, w, h = stop["rect"]
    pad = 10
    left, top = max(0, x - pad), max(0, y - pad)
    right, bottom = min(view["width"], x + w + pad), min(view["height"], y + h + pad)
    if w <= 0 or h <= 0 or right - left < 2 or bottom - top < 2 or x + w <= 0 or y + h <= 0:
        return {**stop, "on_screen": False}
    clip = {"x": left, "y": top, "width": right - left, "height": bottom - top}
    focused = session.capture(page, clip)
    page.evaluate(BLUR_JS)
    page.evaluate(common.FREEZE_JS)
    blurred = session.capture(page, clip)
    diff = session.lab.evaluate(DIFF_JS, [b64(focused), b64(blurred)])
    if stop["text_entry"] and diff["changed"]:
        # Leaving a field can also show an error; focusing it again tells that apart from a focus style.
        page.evaluate("(n) => window.__omhStops[n].focus({preventScroll: true, focusVisible: true})", stop["stop"])
        page.evaluate(common.FREEZE_JS)
        again = session.lab.evaluate(DIFF_JS, [b64(session.capture(page, clip)), b64(blurred)])
        diff = min(diff, again, key=lambda d: d["changed"])
    scale = common.png_size(focused)[0] / clip["width"]
    return {**stop, "on_screen": True, "shots": (focused, blurred), "changed_px": round(diff["changed"] / scale ** 2, 1),
            "perimeter": 2 * (min(w, view["width"]) + min(h, view["height"])), "contrast": round(diff["strong"], 2)}


def judge_stop(session, stop, run, findings):
    facts = {"label": stop["label"], "at": round_rect([stop["rect"][0], stop["page_y"], *stop["rect"][2:]])}
    if not stop["on_screen"]:
        findings.add(run, "focus_not_visible", stop["selector"], 0,
                     {**facts, "reason": "Tab stops on something with no size or outside the screen"})
        return
    facts.update(changed_px=stop["changed_px"], focused_vs_unfocused_contrast=stop["contrast"])
    pair = stop["shots"]

    def crop():
        width = min(600, 2 * common.png_size(pair[0])[0])
        return session.render("<div class=row>" + common.figure(pair[0], "focused", width=width) +
                              common.figure(pair[1], "not focused", width=width) + "</div>", 2 * width + 60)
    if stop["changed_px"] < stop["perimeter"] * FOCUS_MIN_PERIMETER_SHARE:
        caret = stop["text_entry"]
        findings.add(run, "focus_not_visible", stop["selector"], stop["changed_px"],
                     {**facts, "reason": "Tab stops on a control that is faded out" if stop["opacity"] < 0.05
                      else "only the text caret can show focus here" if caret
                      else "focused and unfocused look the same"}, crop=crop, note=caret and stop["opacity"] >= 0.05)
    elif stop["contrast"] < FOCUS_CONTRAST:
        findings.add(run, "focus_low_contrast", stop["selector"], stop["contrast"],
                     {**facts, "required": FOCUS_CONTRAST}, crop=crop)


def check_reduced_motion(session, page, run, findings):
    moving = page.evaluate(MOVING_JS)
    shot = take_shot(session, page)
    before = shot.png
    page.wait_for_timeout(600)
    after = session.capture(page)
    for item in moving:
        rect = item.pop("rect")
        findings.add(run, "motion_under_reduced_motion", item["selector"], 1,
                     {k: v for k, v in item.items() if k != "selector"}, crop=shot.crop(session, rect))
    diff = session.lab.evaluate(DIFF_JS, [b64(before), b64(after)])
    if not moving and diff["changed"] > diff["total"] * 0.0005:
        area = [round(v / shot.scale) for v in diff["box"]]
        findings.add(run, "motion_under_reduced_motion", "(pixels, no CSS animation found)", 1,
                     {"changed_share": round(diff["changed"] / diff["total"], 4), "area": area,
                      "reason": "the screen still changes: script-driven motion, video or live data"},
                     crop=shot.crop(session, area, pad=0))
    return before


def check_run(session, args, plan, viewport_name, mode, case, focus, findings):
    viewport = plan["viewports"][viewport_name]
    run = "-".join(filter(None, (viewport_name, mode, case)))
    replay = []

    def prepare(page, events):
        if case:
            install_replay(page, events, plan["replay"][case], replay, session.error)

    with session.open(plan["target"], plan["url"], viewport, mode, prepare=prepare) as (page, events):
        if not plan["made"]:   # a page that is refused leaves no empty directory behind
            for folder in (plan["out"], plan["out"] / "screens", plan["out"] / "crops"):
                folder.mkdir()
            plan["made"] = True
        facts = page.evaluate(PAGE_FACTS_JS)
        tops, needed = screen_tops(facts["height"], session.view()["height"], args.screens)
        shots, done, faded, files = [], set(), set(), []
        page.evaluate(PROBE_JS, "")
        entries = None
        for number, top in enumerate(tops, 1):
            scroll_to(page, top)
            shot = take_shot(session, page)
            shots.append(shot)
            files.append(f"screens/{run}-{number:02d}.png")
            (plan["out"] / files[-1]).write_bytes(shot.png)
            entries = page.evaluate_handle(COLLECT_JS, entries)
            measure_contrast(session, page, entries, done, faded, run, shot, findings)
        for index in sorted(faded - done)[:FADED_LIMIT]:
            if index in done:
                continue
            page.evaluate("([entries, i]) => entries[i].el.scrollIntoView({block: 'center'})", [entries, index])
            scroll_to(page, page.evaluate("() => scrollY"))
            measure_contrast(session, page, entries, done, faded, run, take_shot(session, page), findings, final=True)
        scroll_to(page, 0)
        check_clipping(session, page, entries, run, shots, findings)
        raw = page.evaluate(phone.PAGE_SCRIPT, phone.page_script_options(viewport["width"]))
        overflow = phone.overflow_px(raw["scroll_width"], viewport["width"])
        if overflow > 0:
            widest = page.evaluate(OVERFLOW_JS, [viewport["width"], raw["start_right"]]) or {}
            rect = widest.get("rect")
            findings.add(run, "horizontal_overflow", "document", overflow, {
                "overflow_px": overflow, "widest": widest.get("selector"), "past_edge_px": widest.get("past")},
                better="lower", crop=overflow_crop(session, page, rect, viewport["width"], raw["start_right"]) if rect else None)
        record = {"id": run, "viewport": {k: viewport[k] for k in ("width", "height", "device_scale_factor", "touch")},
                  "mode": mode, "case": case, "page_height": facts["height"], "screens": files,
                  "screens_needed": needed, "inner_scrollers": facts["inner_scrollers"], "frames": facts["frames"],
                  "horizontal_overflow_px": overflow}
        if viewport["touch"]:
            record["small_targets"] = raw["small_targets_total"]
            record["small_inputs"] = raw["small_inputs_total"]
        if focus:
            record["focus"] = check_focus(session, page, run, args.tab_stops, findings)
        for entry in events.console_errors():
            findings.add(run, "page_error", entry["source"], 1, entry, key=entry["text"])
        for entry in events.failed:
            if not common.is_loopback(common.urlparse(entry["url"]).hostname) and entry["url"].startswith("http"):
                entry = {**entry, "external": True}
            findings.add(run, "failed_request", entry["url"], 1, entry, key=entry["url"])
        for entry in events.aborted:
            findings.add(run, "cancelled_request", entry["url"], 1, entry, note=True, key=entry["url"])
        if case:
            record["replay"] = replay
            for entry in replay:
                if not entry["matched"] or entry.get("error") or entry.get("paths_without_match"):
                    findings.add(run, "replay_rule_without_effect", entry["url"], 1, entry, note=True, key=entry["url"])
        if events.left_for:
            record["tried_to_leave_for"] = events.left_for
        if events.external:
            record["external_hosts"] = dict(events.external)
            record["external_blocked"] = bool(args.offline)
    return record, shots


# ---- sheets --------------------------------------------------------------------

def finish_findings(session, plan, items, start, total_crops):
    """Number the findings and write a crop for each while the limit lasts."""
    rows, sheet = [], []
    for number, item in enumerate(items, start):
        row = {"id": number, "check": item["check"], "selector": item["selector"], "elements": len(item["each"]) + item["more"],
               "seen_in": sorted(item["values"]), "worst_in": item["worst_in"],
               "values": item["values"], "measured": item["measured"], "crop": None}
        if len(item["each"]) > 1:
            each = sorted(item["each"].items(), key=lambda pair: pair[1], reverse=not item["lowest_first"])
            row["each"] = [{"selector": selector, "value": value} for selector, value in each[:EACH_LIMIT]]
        if item["crop"] and total_crops[0] < CROP_LIMIT:
            png = item["crop"]()
            if png:
                total_crops[0] += 1
                row["crop"] = f"crops/{number:02d}-{item['check']}.png"
                (plan["out"] / row["crop"]).write_bytes(png)
                sheet.append(crop_row(row, png))
        rows.append(row)
    return rows, sheet


def crop_row(row, png):
    facts = "; ".join(f"{k}: {v}" for k, v in row["measured"].items() if k not in ("at", "worst_at"))
    seen = ", ".join(row["seen_in"][:4]) + (" ..." if len(row["seen_in"]) > 4 else "")
    return (f"<div class=item><b>{row['id']}</b><div><strong>{html.escape(row['check'])}</strong> &times;{row['elements']}"
            f"<br>{html.escape(seen)}<br><code>{html.escape(row['selector'])}</code><br>{html.escape(facts)}</div>"
            f'<div><img src="{common.data_url(png)}"></div></div>')


def write_sheets(session, plan, firsts, walks):
    """sheet.png is every first screen; walk-*.png is one page read top to bottom."""
    body, columns = "", list(plan["viewports"])
    scale = min(520 / max(v["height"] for v in plan["viewports"].values()),
                1500 / sum(v["width"] for v in plan["viewports"].values()))
    for label, cells in firsts.items():
        body += f"<h1>{html.escape(label)}</h1><div class=row>"
        for name in columns:
            if name in cells:
                view = plan["viewports"][name]
                body += common.figure(cells[name], f"{name} {view['width']}x{view['height']}", width=round(view["width"] * scale))
        body += "</div>"
    width = round(sum(v["width"] for v in plan["viewports"].values()) * scale) + 16 * len(columns) + 40
    (plan["out"] / "sheet.png").write_bytes(session.render(body, max(480, width)))
    files = ["sheet.png"]
    for run, (record, shots) in walks.items():
        if len(shots) < 2:
            continue
        view = record["viewport"]
        cell = 300 if view["width"] < 600 else 480
        body = f"<h1>{html.escape(run)}, {len(shots)} of {record['screens_needed']} screens</h1><div class=row>"
        body += "".join(common.figure(s.png, f"y {round(s.scroll_y)}", width=cell) for s in shots) + "</div>"
        per_row = min(len(shots), 6 if cell == 300 else 4)
        files.append(f"walk-{run}.png")
        (plan["out"] / files[-1]).write_bytes(session.render(body, per_row * (cell + 16) + 40))
    return files


# ---- command -------------------------------------------------------------------

def parser():
    cli = argparse.ArgumentParser(
        description="Capture a local page at several widths, light, dark and with reduced motion, and list rendered defects.")
    cli.add_argument("target", help="loopback URL, .html file or directory holding index.html")
    cli.add_argument("--viewports", default="phone,tablet,desktop",
                     help="comma list of phone, tablet, desktop, WxH or WxH:touch (default all three names)")
    cli.add_argument("--modes", default="light,dark", help="light, dark or light,dark (default both)")
    cli.add_argument("--no-reduced-motion", action="store_true", help="skip the reduced-motion captures")
    cli.add_argument("--no-focus", action="store_true", help="skip the Tab walk")
    cli.add_argument("--screens", type=int, default=DEFAULT_SCREENS,
                     help=f"screens to walk down per run (default {DEFAULT_SCREENS})")
    cli.add_argument("--tab-stops", type=int, default=DEFAULT_TAB_STOPS,
                     help=f"Tab stops to compare per colour mode (default {DEFAULT_TAB_STOPS})")
    cli.add_argument("--replay", help="JSON file of data cases; each case is captured as an extra light run")
    common.add_common_arguments(cli)
    return cli


def plan_run(args):
    out = common.check_common(args)
    if not 1 <= args.screens <= MAX_SCREENS:
        raise ValueError(f"--screens must be between 1 and {MAX_SCREENS}")
    if not 1 <= args.tab_stops <= MAX_TAB_STOPS:
        raise ValueError(f"--tab-stops must be between 1 and {MAX_TAB_STOPS}")
    target, url = common.resolve_page(args.target, args.allow_external)
    return {"out": out, "made": False, "target": target, "url": url, "viewports": common.parse_viewports(args.viewports),
            "modes": common.parse_modes(args.modes), "replay": load_replay(args.replay)}


def work(session, args, plan):
    out = plan["out"]
    findings = Findings(session)
    widest = max(plan["viewports"], key=lambda name: plan["viewports"][name]["width"])
    records, firsts, walks = [], {}, {}
    passes = [(mode, None) for mode in plan["modes"]] + [(plan["modes"][0], case) for case in plan["replay"]]
    for mode, case in passes:
        label = f"{mode}, replay case {case}" if case else mode
        for name in plan["viewports"]:
            record, shots = check_run(session, args, plan, name, mode, case,
                                      not args.no_focus and not case and name == widest, findings)
            records.append(record)
            walks[record["id"]] = (record, shots)
            firsts.setdefault(label, {})[name] = shots[0].png
    if not args.no_reduced_motion:
        for name, viewport in plan["viewports"].items():
            with session.open(plan["target"], plan["url"], viewport, plan["modes"][0], reduced=True) as (page, _):
                firsts.setdefault("reduced motion", {})[name] = check_reduced_motion(
                    session, page, f"{name}-reduced", findings)
    crops = [0]
    rows, sheet = finish_findings(session, plan, findings.ordered(False), 1, crops)
    notes, _ = finish_findings(session, plan, findings.ordered(True), len(rows) + 1, crops)
    files = write_sheets(session, plan, firsts, walks)
    if sheet:
        (out / "findings.png").write_bytes(session.render(f"<h1>Findings with a crop: {len(sheet)} of {len(rows)}</h1>"
                                                          + "".join(sheet), 1180))
        files.insert(1, "findings.png")
    report = {"schema": SCHEMA, "target": plan["target"], "sheets": files, "findings": rows, "notes": notes,
              "runs": records, "limits": LIMITS}
    same = plan["modes"] == ["light", "dark"] and all(
        [s.png for s in walks[f"{name}-light"][1]] == [s.png for s in walks[f"{name}-dark"][1]]
        for name in plan["viewports"])
    if same:
        report["dark_mode"] = "the page looks the same under prefers-color-scheme: dark as under light"
    common.write_json(out / "report.json", report)
    return summary(out, report)


def summary(out, report):
    by_check = {}
    for row in report["findings"]:
        by_check[row["check"]] = by_check.get(row["check"], 0) + 1
    brief = [{key: row[key] for key in ("id", "check", "selector", "elements", "seen_in", "measured")}
             for row in report["findings"][:SUMMARY_LIMIT]]
    partial = {run["id"]: f"{len(run['screens'])} of {run['screens_needed']} screens" for run in report["runs"]
               if len(run["screens"]) < run["screens_needed"]}
    partial.update({run["id"] + " focus": f"stopped after {run['focus']['tab_stops']} Tab stops"
                    for run in report["runs"] if run.get("focus", {}).get("stopped_at_limit")})
    partial.update({run["id"] + " frames": "not measured inside " + ", ".join(frame["selector"] for frame in run["frames"])
                    for run in report["runs"] if run["frames"]})
    partial.update({run["id"] + " navigation": f"the page tried to go to {run['tried_to_leave_for']} and was stopped; "
                    "what it shows there is not checked" for run in report["runs"] if "tried_to_leave_for" in run})
    return {"schema": SCHEMA, "out": str(out), "look_at": report["sheets"], "findings": len(report["findings"]),
            "by_check": by_check, **({"only_partly_checked": partial} if partial else {}), "notes": len(report["notes"]), "first_findings": brief,
            **({"dark_mode": report["dark_mode"]} if "dark_mode" in report else {}),
            "full_report": str(Path(out) / "report.json")}


def main(argv=None):
    return common.run_tool("page_check", argv, parser, plan_run, work)


if __name__ == "__main__":
    raise SystemExit(main())
