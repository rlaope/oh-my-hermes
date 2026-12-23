#!/usr/bin/env python3
"""Collect the design tokens and components a running product shows; original OMH code.

MIT, copyright 2026 OMH contributors. Counts what visible elements use, not
what the stylesheets declare, over one or more pages of the same product.
"""
from __future__ import annotations

import argparse
from collections import defaultdict

import page_common as common
import page_check as check
from page_common import RunError

SCHEMA = "omh_page_tokens/v1"
MAX_PAGES = 12
MAX_COMPONENTS = 24
CROP_MAX_PX = (900, 600)
LIMITS = [
    "Counts cover elements that are visible after load and one scroll down each page. Closed menus, dialogs, "
    "hover, focus and other states are not opened.",
    "Something under another layer is still counted. Text inside images and canvas is not read.",
    "These are observed values. Which of them are the intended tokens is a decision for the design document.",
]

TOKENS_JS = "(mode) => { const T = " + check.HELPERS_JS + """;
  const colors = {}, types = {}, spacing = {}, radii = {}, shadows = {}, gradients = {}, groups = {};
  const hex = (c) => '#' + [c[0], c[1], c[2]].map((v) => v.toString(16).padStart(2, '0')).join('') +
    (c[3] < 0.995 ? Math.round(c[3] * 255).toString(16).padStart(2, '0') : '');
  const bump = (table, key, amounts, el) => {
    const row = table[key] || (table[key] = {elements: 0, example: T.unique(el)});
    row.elements += 1;
    for (const [name, value] of Object.entries(amounts || {})) row[name] = (row[name] || 0) + value;
  };
  const color = (css, role, amounts, el) => {
    if (!css || css === 'none') return;
    const c = T.rgba(css);
    if (c[3] < 0.02) return;
    const roles = colors[hex(c)] || (colors[hex(c)] = {});
    bump(roles, role, amounts, el);
  };
  const px = (v) => Math.round(parseFloat(v) * 10) / 10 || 0;
  const all = [];
  const visit = (root) => { for (const el of root.querySelectorAll('*')) { all.push(el); if (el.shadowRoot) visit(el.shadowRoot); } };
  all.push(document.documentElement); visit(document);
  const page = {w: document.documentElement.clientWidth, h: document.documentElement.scrollHeight};
  const shown = (el) => {
    if (el.closest('head,script,style,noscript,template')) return null;
    if (!el.checkVisibility({opacityProperty: true, visibilityProperty: true})) return null;
    const r = el.getBoundingClientRect(), x = r.left + scrollX, y = r.top + scrollY;
    if (r.width < 1 || r.height < 1 || x + r.width <= 0 || y + r.height <= 0 || x >= page.w || y >= page.h) return null;
    // Screen-reader-only text and collapsed panels take no space a person can see.
    for (let up = el; up && up !== document.body; up = T.up(up)) {
      const c = getComputedStyle(up);
      if (c.overflow !== 'visible' && (up.offsetWidth <= 1 || up.offsetHeight <= 1) && up instanceof HTMLElement) return null;
    }
    return {x, y, w: r.width, h: r.height};
  };
  const ACTION = 'button, [role=button], input[type=submit], input[type=button]';
  for (const el of all) {
    const at = shown(el);
    if (!at) continue;
    const s = getComputedStyle(el), area = Math.round(at.w * at.h);
    const inAction = !!el.closest(ACTION), inLink = !!el.closest('a[href]');
    if (el instanceof SVGElement) {
      if (el.localName !== 'svg' && el.localName !== 'g') {
        if (s.fill !== 'none' && !s.fill.startsWith('url')) color(s.fill, 'icon', {}, el);
        if (s.stroke !== 'none' && !s.stroke.startsWith('url')) color(s.stroke, 'icon', {}, el);
      }
      continue;
    }
    const chars = Array.from(el.childNodes).filter((n) => n.nodeType === 3).reduce((n, t) => n + t.data.trim().length, 0);
    if (chars) {
      color(s.webkitTextFillColor || s.color, inAction ? 'action_text' : inLink ? 'link_text' : 'text', {chars}, el);
      const line = s.lineHeight === 'normal' ? 'normal' : Math.round(parseFloat(s.lineHeight) / parseFloat(s.fontSize) * 100) / 100;
      const key = JSON.stringify({size: px(s.fontSize), weight: parseInt(s.fontWeight, 10), line_height: line,
        letter_spacing: s.letterSpacing === 'normal' ? 0 : px(s.letterSpacing), family: s.fontFamily});
      bump(types, key, {chars}, el);
    }
    const background = T.rgba(s.backgroundColor)[3] >= 0.02;
    if (background) color(s.backgroundColor, inAction && el.matches(ACTION) ? 'action_background' : 'background', {area_px: area}, el);
    for (const layer of s.backgroundImage.match(/(?:repeating-)?(?:linear|radial|conic)-gradient\\((?:[^()]|\\((?:[^()]|\\([^()]*\\))*\\))*\\)/g) || []) {
      bump(gradients, layer, {area_px: area}, el);
    }
    const edges = ['Top', 'Right', 'Bottom', 'Left'].filter((side) => parseFloat(s[`border${side}Width`]) > 0 &&
      s[`border${side}Style`] !== 'none' && T.rgba(s[`border${side}Color`])[3] >= 0.02);
    for (const css of new Set(edges.map((side) => s[`border${side}Color`]))) color(css, 'border', {}, el);
    const shadow = s.boxShadow !== 'none' && !/^(rgba\\(\\d+, \\d+, \\d+, 0\\)[^,]*(, )?)+$/.test(s.boxShadow);
    if (shadow) bump(shadows, s.boxShadow, {}, el);
    const painted = background || edges.length > 0 || shadow || s.backgroundImage !== 'none' || el.localName === 'img';
    const radius = px(s.borderTopLeftRadius);
    const full = s.borderTopLeftRadius.endsWith('%') ? parseFloat(s.borderTopLeftRadius) >= 50 : radius >= Math.min(at.w, at.h) / 2 - 0.5;
    if (painted && radius > 0) bump(radii, full ? 'full' : String(radius), {}, el);
    if (s.display !== 'inline' && s.display !== 'contents') {
      const used = [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft];
      if (/flex|grid/.test(s.display) && el.children.length > 1) used.push(s.columnGap, s.rowGap);
      for (const value of new Set(used.map(px))) if (value > 0) bump(spacing, String(value), {}, el);
    }
    // Same tag, role, classes and painted style: one component used again.
    const role = el.getAttribute('role') || '', control = el.matches(ACTION + ', input, select, textarea, summary');
    if ((painted || control || el.matches('li, tr, article, a[href], [role=tab], [role=menuitem]')) && area >= 300 &&
        el !== document.body && el !== document.documentElement && el.localName !== 'img') {
      const style = {background: background ? hex(T.rgba(s.backgroundColor)) : null,
        text: hex(T.rgba(s.color)), border: edges.length ? hex(T.rgba(s[`border${edges[0]}Color`])) : null,
        radius: full && radius ? 'full' : radius, padding: [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft].map(px).join(' '),
        font: `${px(s.fontSize)}/${s.fontWeight}`, shadow: shadow ? s.boxShadow : null};
      const classes = Array.from(el.classList).sort().join('.');
      const shape = classes || Array.from(el.children).slice(0, 6).map((c) => c.localName).join('+');
      const key = [el.localName, el.type && control ? el.type : '', role, shape, JSON.stringify(style)].join('|');
      const group = groups[key] || (groups[key] = {tag: el.localName, role, classes, painted, control, style, count: 0, members: [], first: null});
      group.count += 1;
      if (group.members.length < 400) group.members.push(el);
      if (!group.first && at.w <= page.w) group.first = {selector: T.unique(el), rect: [at.x, at.y, at.w, at.h],
        text: (el.innerText || el.value || '').trim().replace(/\\s+/g, ' ').slice(0, 60)};
    }
  }
  const list = Object.entries(groups).filter(([, g]) => g.first && (g.count > 1 || g.control));
  const components = list.map(([key, g]) => {
    let shared = null;
    if (g.classes) {
      const css = g.tag + '.' + g.classes.split('.').map((c) => CSS.escape(c)).join('.');
      shared = document.querySelectorAll(css).length >= g.count ? css : null;
    }
    // A part that always sits inside another repeated component belongs to it.
    const parent = list.find(([k, h]) => k !== key && h.count >= g.count / 6 && h.count > 1 &&
      g.members.every((m) => h.members.some((p) => p !== m && p.contains(m))));
    return {...g.first, key, tag: g.tag, role: g.role, count: g.count, control: g.control, painted: g.painted, style: g.style,
            selector: shared || g.first.selector, matches_all: !!shared, part_of: parent ? parent[0] : null,
            example: g.first.selector};
  });
  const variables = {}, media = {}, unreadable = [];
  try {
    for (const [name, value] of document.documentElement.computedStyleMap()) {
      if (!name.startsWith('--')) continue;
      const text = value.toString().trim();
      if (CSS.supports('color', text)) (variables[hex(T.rgba(text))] ||= []).push(name);
    }
  } catch (e) { /* no typed OM: names are left out */ }
  const walk = (rules) => { for (const rule of rules) {
    if (rule instanceof CSSMediaRule) for (const m of rule.conditionText.matchAll(
        /(min|max)-width:\\s*([\\d.]+)(px|em|rem)|width\\s*(>=|<=|<|>)\\s*([\\d.]+)(px|em|rem)|([\\d.]+)(px|em|rem)\\s*(<=|<)\\s*width/g)) {
      const amount = parseFloat(m[2] || m[5] || m[7]) * ((m[3] || m[6] || m[8]) === 'px' ? 1 : 16);
      const kind = m[1] ? m[1] : m[4] ? (m[4][0] === '>' ? 'min' : 'max') : 'min';
      const row = media[amount] || (media[amount] = {min: 0, max: 0, rules: 0});
      row[kind] += 1; row.rules += rule.cssRules.length;
    }
    if (rule.styleSheet) read(rule.styleSheet); else if (rule.cssRules) walk(rule.cssRules);
  } };
  const read = (sheet) => { try { walk(sheet.cssRules); } catch (e) { unreadable.push(sheet.href || 'inline'); } };
  for (const sheet of [...document.styleSheets, ...document.adoptedStyleSheets]) read(sheet);
  return {title: document.title, colors, types, spacing, radii, shadows, gradients, components, variables, media, unreadable};
}"""


# ---- merging pages -------------------------------------------------------------

def merge_counts(into, rows, page):
    for key, row in rows.items():
        item = into.setdefault(key, {"elements": 0, "pages": [], "example": row["example"]})
        for name, value in row.items():
            if name != "example":
                item[name] = item.get(name, 0) + value
        if page not in item["pages"]:
            item["pages"].append(page)


def ranked(table, by="elements", label="value"):
    rows = [{label: key, **row} for key, row in table.items()]
    return sorted(rows, key=lambda row: (-row.get(by, 0), str(row[label])))


def step_fit(spacing):
    """Share of uses that are a multiple of 4 and of 8; the reader decides what the step is."""
    uses = {float(value): row["elements"] for value, row in spacing.items()}
    total = sum(uses.values())
    return {str(step): round(sum(n for value, n in uses.items() if value % step == 0) / total, 2)
            for step in (4, 8)} if total else {}


def color_rows(colors, variables):
    rows = []
    for value, roles in colors.items():
        rows.append({"value": value, "elements": sum(role["elements"] for role in roles.values()),
                     "names": sorted(variables.get(value, ()))[:6],
                     "roles": dict(sorted(roles.items(), key=lambda kv: -kv[1]["elements"]))})
    return sorted(rows, key=lambda row: (-row["elements"], row["value"]))


def merge_components(pages):
    merged = {}
    for page, found in pages:
        for part in found:
            item = merged.setdefault(part["key"], {**part, "count": 0, "pages": [], "page": page})
            item["count"] += part["count"]
            item["pages"].append(page)
    # Controls and painted boxes first, then by how often they repeat; parts of another component last.
    return sorted(merged.values(), key=lambda c: (c["part_of"] is not None, not (c["control"] or c["painted"]), -c["count"]))


# ---- command -------------------------------------------------------------------

def parser():
    cli = argparse.ArgumentParser(
        description="Collect colours, type, spacing, radii, shadows, breakpoints and repeated components in visible use.")
    cli.add_argument("targets", nargs="+", help="one or more pages of the same product: loopback URL, .html or directory")
    cli.add_argument("--viewport", default="desktop", help="phone, tablet, desktop, WxH or WxH:touch (default desktop)")
    cli.add_argument("--modes", default="light", help="light, dark or light,dark; dark adds its own colours (default light)")
    common.add_common_arguments(cli)
    return cli


def plan_run(args):
    out = common.check_common(args)
    if len(args.targets) > MAX_PAGES:
        raise ValueError(f"at most {MAX_PAGES} pages in one run")
    viewports = common.parse_viewports(args.viewport)
    if len(viewports) != 1:
        raise ValueError("--viewport takes one value")
    pages = [common.resolve_page(target, args.allow_external) for target in args.targets]
    return {"out": out, "pages": pages, "viewport": next(iter(viewports.values())), "modes": common.parse_modes(args.modes)}


def read_page(session, plan, target, url, mode):
    """Return one page's raw counts and a crop of each component's first example."""
    view = plan["viewport"]
    with session.open(target, url, view, mode) as (page, _events):
        page.evaluate(check.PROBE_JS, "")
        height = page.evaluate("() => document.documentElement.scrollHeight")
        for top in check.screen_tops(height, session.view()["height"], 30)[0]:   # lazy and revealed content
            check.scroll_to(page, top)
        check.scroll_to(page, 0)
        raw = page.evaluate(TOKENS_JS, mode)
        crops = {}
        ordered = sorted(raw["components"], key=lambda c: (c["part_of"] is not None, -c["count"]))
        for part in ordered[:MAX_COMPONENTS]:
            crops[part["key"]] = crop_component(session, page, part)
        return raw, crops


def crop_component(session, page, part):
    box = page.evaluate("""(css) => {
      const parts = css.split(' >>> '); let root = document, el = null;
      for (const css of parts) { el = root.querySelector(css); if (!el) return null; root = el.shadowRoot; }
      el.scrollIntoView({block: 'center', behavior: 'instant'});
      const r = el.getBoundingClientRect(); return [r.left, r.top, r.width, r.height];
    }""", part["example"])
    if not box:
        return None
    page.wait_for_timeout(60)
    page.evaluate(common.FREEZE_JS)
    view = session.view()
    left, top = max(0, box[0] - 8), max(0, box[1] - 8)
    width = min(view["width"] - left, box[2] + 16, CROP_MAX_PX[0])
    height = min(view["height"] - top, box[3] + 16, CROP_MAX_PX[1])
    if width < 2 or height < 2:
        return None
    try:
        return session.capture(page, {"x": left, "y": top, "width": width, "height": height})
    except session.error:
        return None


def work(session, args, plan):
    tables = {name: {} for name in ("types", "spacing", "radii", "shadows", "gradients")}
    colors = {mode: defaultdict(dict) for mode in plan["modes"]}
    variables = {mode: defaultdict(set) for mode in plan["modes"]}
    media, unreadable, parts, crops, pages = {}, set(), [], {}, []
    for number, (target, url) in enumerate(plan["pages"], 1):
        for mode in plan["modes"]:
            raw, found = read_page(session, plan, target, url, mode)
            for value, roles in raw["colors"].items():
                merge_counts(colors[mode][value], roles, number)
            for value, names in raw["variables"].items():
                variables[mode][value].update(names)
            if mode != plan["modes"][0]:
                continue
            pages.append({"id": number, "target": target["value"], "title": raw["title"]})
            for name, table in tables.items():
                merge_counts(table, raw[name], number)
            for width, row in raw["media"].items():
                seen = media.setdefault(width, row)
                for key, value in row.items():
                    seen[key] = max(seen[key], value)   # pages usually share one stylesheet
            unreadable.update(raw["unreadable"])
            parts.append((number, raw["components"]))
            for key, png in found.items():
                if png:
                    crops.setdefault(key, png)
    if not any(colors[plan["modes"][0]].values()):
        raise RunError("no visible element was found on any page; try --wait-for or a longer --settle")
    components = merge_components(parts)
    report = {
        "schema": SCHEMA, "pages": pages, "viewport": {k: plan["viewport"][k] for k in ("width", "height", "touch")},
        "colors": {mode: color_rows(colors[mode], variables[mode]) for mode in plan["modes"]},
        "type_styles": [{**common.json.loads(row.pop("value")), **row} for row in ranked(tables["types"], "chars")],
        "spacing": {"multiples_of": step_fit(tables["spacing"]), "values": ranked(tables["spacing"], label="px")},
        "radii": ranked(tables["radii"], label="px"), "shadows": ranked(tables["shadows"]),
        "gradients": ranked(tables["gradients"], "area_px"),
        "breakpoints": [{"px": float(width), **media[width]} for width in sorted(media, key=float)],
        "unreadable_stylesheets": sorted(unreadable), "components": [], "components_total": len(components),
        "limits": LIMITS,
    }
    out = plan["out"]
    out.mkdir()
    (out / "components").mkdir()
    ids = {part["key"]: n for n, part in enumerate(components[:MAX_COMPONENTS], 1)}
    figures = []
    for part in components[:MAX_COMPONENTS]:
        number = ids[part["key"]]
        row = {"id": number, **{k: part[k] for k in ("tag", "role", "count", "pages", "selector", "matches_all", "example",
                                                      "text", "style")},
               "size": [round(v) for v in part["rect"][2:]], "part_of": ids.get(part["part_of"]), "crop": None}
        png = crops.get(part["key"])
        if png:
            row["crop"] = f"components/{number:02d}-{part['tag']}.png"
            (out / row["crop"]).write_bytes(png)
            scale = plan["viewport"]["device_scale_factor"]
            figures.append(common.figure(png, f"{number}. {part['tag']} x{part['count']}",
                                         width=min(560, round(common.png_size(png)[0] / scale))))
        report["components"].append(row)
    common.write_json(out / "tokens.json", report)
    (out / "summary.md").write_text(summary_markdown(report), encoding="utf-8")
    look = ["summary.md"]
    if figures:
        (out / "components.png").write_bytes(session.render("<div class=row>" + "".join(figures) + "</div>", 1240))
        look.append("components.png")
    return {"schema": SCHEMA, "out": str(out), "look_at": look, "full_report": str(out / "tokens.json"),
            "pages": len(pages), "colors": {mode: len(rows) for mode, rows in report["colors"].items()},
            "type_styles": len(report["type_styles"]), "components": len(report["components"]),
            "unreadable_stylesheets": report["unreadable_stylesheets"]}


def cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def table(head, rows):
    if not rows:
        return ["None seen.", ""]
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(cell(v) for v in row) + " |" for row in rows), ""]


def summary_markdown(report):
    view = report["viewport"]
    text = ["# Design values in visible use", "",
            f"Measured at {view['width']}x{view['height']} on: " + "; ".join(p["target"] for p in report["pages"]) + ".",
            "Counts are visible elements. They show what is used, not what was intended.", ""]
    for mode, rows in report["colors"].items():
        text += [f"## Colours ({mode})", ""]
        text += table(["colour", "CSS names", "roles (elements)"], [
            (row["value"], ", ".join(row["names"]) or "-",
             ", ".join(f"{role} {data['elements']}" for role, data in row["roles"].items())) for row in rows[:16]])
    text += ["## Type", ""]
    text += table(["size / line height", "weight", "family", "characters", "example"], [
        (f"{t['size']:g}px / {t['line_height']}", t["weight"], t["family"][:60], t["chars"], f"`{t['example']}`")
        for t in report["type_styles"][:12]])
    fits = ", ".join(f"{share:.0%} of uses are multiples of {step}" for step, share in report["spacing"]["multiples_of"].items())
    text += ["## Spacing, corners, shadows, breakpoints", "",
             "- Padding and gap: " + (", ".join(f"{r['px']}px ({r['elements']})" for r in report["spacing"]["values"][:12]) or "none")
             + (f". {fits}." if fits else ""),
             "- Radius: " + (", ".join(f"{r['px']}{'' if r['px'] == 'full' else 'px'} ({r['elements']})"
                                      for r in report["radii"][:8]) or "none"),
             "- Shadow: " + ("; ".join(f"`{r['value']}` ({r['elements']})" for r in report["shadows"][:5]) or "none"),
             "- Breakpoints: " + (", ".join(f"{b['px']:g}px" for b in report["breakpoints"]) or "none found")]
    if report["unreadable_stylesheets"]:
        text.append("- Breakpoints in these stylesheets could not be read: " + ", ".join(report["unreadable_stylesheets"]))
    text += ["", f"## Repeated components ({len(report['components'])} of {report['components_total']})", ""]
    text += table(["#", "selector", "uses", "size", "look", "first text"], [
        (c["id"], f"`{c['selector']}`" + (f" (in {c['part_of']})" if c["part_of"] else ""), c["count"],
         "x".join(map(str, c["size"])), look_of(c["style"]), c["text"][:32]) for c in report["components"]])
    return "\n".join(text + ["## Limits", "", *(f"- {line}" for line in report["limits"]), ""])


def look_of(style):
    parts = [f"bg {style['background']}" if style["background"] else "", f"text {style['text']}",
             f"border {style['border']}" if style["border"] else "", f"radius {style['radius']}" if style["radius"] else "",
             f"font {style['font']}"]
    return ", ".join(part for part in parts if part)


def main(argv=None):
    return common.run_tool("page_extract", argv, parser, plan_run, work)


if __name__ == "__main__":
    raise SystemExit(main())
