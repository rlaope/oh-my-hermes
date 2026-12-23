#!/usr/bin/env python3
"""Locate where a page differs from a reference screenshot; original OMH code.

MIT, copyright 2026 OMH contributors. Writes the pair, an overlay and a
difference image, and lists the regions that differ most. It gives no score.
"""
from __future__ import annotations

import argparse
import base64
import math

import page_check as check
import page_common as common
from page_common import phone

SCHEMA = "omh_page_compare/v1"
DEFAULT_REGIONS, MAX_REGIONS = 8, 40
MAX_REFERENCE_BYTES = 40_000_000
MAX_REFERENCE_SIDE = 16000

# Tiles with enough changed pixels are joined into regions, ranked by how much changed in them.
COMPARE_JS = """async ({page, reference, tile, limit}) => {
  const load = async (b64) => {
    const image = new Image(); image.src = 'data:image/png;base64,' + b64; await image.decode(); return image;
  };
  const [a, b] = await Promise.all([load(page), load(reference)]);
  const W = Math.min(a.width, b.width), H = Math.min(a.height, b.height);
  const read = (image) => {
    const c = document.createElement('canvas'); c.width = W; c.height = H;
    const g = c.getContext('2d', {willReadFrequently: true});
    g.fillStyle = '#fff'; g.fillRect(0, 0, W, H); g.drawImage(image, 0, 0);
    return g.getImageData(0, 0, W, H).data;
  };
  const p = read(a), r = read(b), cols = Math.ceil(W / tile), rows = Math.ceil(H / tile);
  const count = new Uint32Array(cols * rows), sum = new Float64Array(cols * rows);
  const out = new ImageData(W, H);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const i = (y * W + x) * 4;
    const d = Math.max(Math.abs(p[i] - r[i]), Math.abs(p[i+1] - r[i+1]), Math.abs(p[i+2] - r[i+2]));
    const grey = 200 + (p[i] * 0.3 + p[i+1] * 0.59 + p[i+2] * 0.11) * 0.2, hit = d > 24;
    out.data[i] = hit ? 220 : grey; out.data[i+1] = hit ? 220 - d * 0.8 : grey; out.data[i+2] = hit ? 220 - d * 0.8 : grey;
    out.data[i+3] = 255;
    if (hit) { const t = Math.floor(y / tile) * cols + Math.floor(x / tile); count[t] += 1; sum[t] += d; }
  }
  const seen = new Uint8Array(cols * rows), regions = [], floor = tile * tile * 0.04;
  for (let t = 0; t < count.length; t++) {
    if (seen[t] || count[t] < floor) continue;
    const queue = [t]; seen[t] = 1;
    let x0 = cols, y0 = rows, x1 = 0, y1 = 0, changed = 0, total = 0;
    while (queue.length) {
      const at = queue.pop(), cx = at % cols, cy = Math.floor(at / cols);
      x0 = Math.min(x0, cx); x1 = Math.max(x1, cx); y0 = Math.min(y0, cy); y1 = Math.max(y1, cy);
      changed += count[at]; total += sum[at];
      for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
        const nx = cx + dx, ny = cy + dy, n = ny * cols + nx;
        if (nx < 0 || ny < 0 || nx >= cols || ny >= rows || seen[n] || count[n] < floor) continue;
        seen[n] = 1; queue.push(n);
      }
    }
    const x = x0 * tile, y = y0 * tile, w = Math.min(W, (x1 + 1) * tile) - x, h = Math.min(H, (y1 + 1) * tile) - y;
    regions.push({rect: [x, y, w, h], changed_share: changed / (w * h), mean_difference: total / changed, total});
  }
  regions.sort((m, n) => n.total - m.total);
  const canvas = (paint) => { const c = document.createElement('canvas'); c.width = W; c.height = H;
    paint(c.getContext('2d')); return c.toDataURL('image/png').split(',')[1]; };
  const mark = (g) => { g.font = 'bold 20px system-ui, sans-serif'; g.lineWidth = 2;
    regions.slice(0, limit).forEach((region, n) => {
      const [x, y, w, h] = region.rect; g.strokeStyle = '#0a45c9'; g.strokeRect(x + 1, y + 1, w - 2, h - 2);
      g.fillStyle = '#0a45c9'; g.fillRect(x, y, 26, 24); g.fillStyle = '#fff'; g.fillText(String(n + 1), x + 5, y + 19); }); };
  return {width: W, height: H, regions_total: regions.length, regions: regions.slice(0, limit),
    difference: canvas((g) => { g.putImageData(out, 0, 0); mark(g); }),
    overlay: canvas((g) => { g.drawImage(b, 0, 0); g.globalAlpha = 0.5; g.drawImage(a, 0, 0); })};
}"""

# The smallest element that holds most of a region, or, where several blocks
# changed together, the outermost ones inside it: where to start reading the code.
OWNER_JS = "(rects) => { const T = " + check.HELPERS_JS + """;
  const boxes = Array.from(document.querySelectorAll('body *'), (el) => {
    const r = el.getBoundingClientRect(); return {el, x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height};
  }).filter((b) => b.w > 0 && b.h > 0);
  return rects.map(([x, y, w, h]) => {
    let best = null;
    const inside = [];
    for (const b of boxes) {
      const shared = Math.max(0, Math.min(x + w, b.x + b.w) - Math.max(x, b.x)) *
                     Math.max(0, Math.min(y + h, b.y + b.h) - Math.max(y, b.y));
      if (shared >= 0.6 * w * h && (!best || b.w * b.h <= best.w * best.h)) best = b;
      if (shared >= 0.6 * b.w * b.h && !inside.some((o) => o.el.contains(b.el))) inside.push(b);
    }
    return best ? [T.unique(best.el)] : inside.slice(0, 4).map((b) => T.unique(b.el));
  });
}"""


def parser():
    cli = argparse.ArgumentParser(description="Show where a local page differs from a reference screenshot. No score.")
    cli.add_argument("target", help="loopback URL, .html file or directory holding index.html")
    cli.add_argument("--reference", required=True, help="PNG screenshot to compare with")
    cli.add_argument("--scale", type=float, default=1.0,
                     help="device pixels per CSS px in the reference, e.g. 2 for a Retina capture (default 1)")
    cli.add_argument("--touch", action="store_true", help="open the page with touch and mobile emulation")
    cli.add_argument("--full-page", action="store_true",
                     help="the reference is a full-page capture; needs --height for the window")
    cli.add_argument("--height", type=int, help="window height in CSS px with --full-page")
    cli.add_argument("--mode", choices=("light", "dark"), default="light")
    cli.add_argument("--regions", type=int, default=DEFAULT_REGIONS,
                     help=f"differing regions to list (default {DEFAULT_REGIONS})")
    common.add_common_arguments(cli)
    return cli


def plan_run(args):
    out = common.check_common(args)
    if not 1 <= args.regions <= MAX_REGIONS:
        raise ValueError(f"--regions must be between 1 and {MAX_REGIONS}")
    if not 0.5 <= args.scale <= 4:
        raise ValueError("--scale must be between 0.5 and 4")
    if args.full_page != (args.height is not None):
        raise ValueError("--full-page and --height go together")
    path = phone.safe_path(args.reference)
    if not path.is_file() or path.stat().st_size > MAX_REFERENCE_BYTES:
        raise ValueError("--reference must be a PNG file of at most 40 MB")
    reference = path.read_bytes()
    width, height = common.png_size(reference)
    if max(width, height) > MAX_REFERENCE_SIDE:
        raise ValueError(f"--reference sides must be at most {MAX_REFERENCE_SIDE} px")
    view = {"width": round(width / args.scale), "height": args.height or math.ceil(height / args.scale),
            "device_scale_factor": args.scale, "mobile": args.touch, "touch": args.touch,
            "user_agent": phone.PHONE_USER_AGENT if args.touch and width / args.scale < 600 else None}
    if not all(phone.MIN_SIDE_PX <= view[side] <= phone.MAX_SIDE_PX for side in ("width", "height")):
        raise ValueError(f"the window would be {view['width']}x{view['height']} CSS px; "
                         f"sides must be {phone.MIN_SIDE_PX}-{phone.MAX_SIDE_PX} (check --scale)")
    target, url = common.resolve_page(args.target, args.allow_external)
    return {"out": out, "target": target, "url": url, "view": view, "reference": reference, "path": str(path)}


def work(session, args, plan):
    out, scale = plan["out"], args.scale
    with session.open(plan["target"], plan["url"], plan["view"], args.mode) as (page, _events):
        page.evaluate(common.FREEZE_JS, True)
        shot = page.screenshot(full_page=True) if args.full_page else session.capture(page)
        view = session.view()
        result = session.lab.evaluate(COMPARE_JS, {
            "page": base64.b64encode(shot).decode("ascii"), "reference": base64.b64encode(plan["reference"]).decode("ascii"),
            "tile": max(8, round(16 * scale)), "limit": args.regions})
        rects = [[round(v / scale, 1) for v in region["rect"]] for region in result["regions"]]
        # From the picture to the page: a full-page picture starts at the page's left end, a window can be zoomed out.
        shift, zoom = (view["origin"], 1) if args.full_page else (0, view["zoom"])
        owners = page.evaluate(OWNER_JS, [[x / zoom - shift, y / zoom, w / zoom, h / zoom] for x, y, w, h in rects])
    out.mkdir()
    size, wanted = common.png_size(shot), common.png_size(plan["reference"])
    column = min(900, round(size[0] / scale))
    images = {"page.png": shot, "overlay.png": base64.b64decode(result["overlay"]),
              "difference.png": base64.b64decode(result["difference"])}
    images["side_by_side.png"] = session.render(
        "<div class=row>" + common.figure(plan["reference"], "reference", width=column) +
        common.figure(shot, "page", width=column) + common.figure(images["difference.png"], "difference", width=column) +
        "</div>", 3 * column + 80)
    for name, data in images.items():
        (out / name).write_bytes(data)
    report = {
        "schema": SCHEMA, "target": plan["target"], "reference": plan["path"], "mode": args.mode,
        "window": {"width": plan["view"]["width"], "height": plan["view"]["height"], "scale": scale},
        "page_px": list(size), "reference_px": list(wanted), "compared_px": [result["width"], result["height"]],
        "regions_total": result["regions_total"],
        "regions": [{"id": n, "rect": rect, "elements": owner, "changed_share": round(region["changed_share"], 3),
                     "mean_difference": round(region["mean_difference"])}
                    for n, (region, rect, owner) in enumerate(zip(result["regions"], rects, owners), 1)],
        "look_at": ["side_by_side.png", "difference.png", "overlay.png"],
        "topmost_region": min(range(len(rects)), key=lambda n: rects[n][1]) + 1 if rects else None,
        "note": "rect is in CSS px of the page. Regions are ordered by how much changed inside them. Content that "
                "moved down marks everything below it, so start with topmost_region and run again.",
    }
    common.write_json(out / "report.json", report)
    return {"out": str(out), **report}


def main(argv=None):
    return common.run_tool("page_compare", argv, parser, plan_run, work)


if __name__ == "__main__":
    raise SystemExit(main())
