"""Contracts and browser-backed checks for page_check, page_compare and page_extract."""
from __future__ import annotations

import argparse
import base64
import contextlib
import http.server
import importlib.util
import io
import json
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from test_frontend_toolkit import browser_available

ROOT = Path(__file__).resolve().parents[1]
TOOLKIT = ROOT / "src/skills/frontend_toolkit"
SCRIPTS = TOOLKIT / "scripts"
NAMES = ("page_check", "page_compare", "page_extract")


def load(name):
    """Import a toolkit script by its own name, as `python scripts/<name>.py` does."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


common = load("page_common")
check = load("page_check")
compare = load("page_compare")
extract = load("page_extract")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def run_main(self, module, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main([str(item) for item in argv])
        return code, out.getvalue(), err.getvalue()

    def refused(self, module, argv, message):
        code, out, err = self.run_main(module, *argv)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn(message, err)

    def page(self, body, css="", name="page.html", head=""):
        path = self.root / name
        path.write_text('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" '
                        'content="width=device-width, initial-scale=1"><title>t</title>'
                        f"{head}<style>body{{margin:0;padding:20px;font:16px/1.5 sans-serif;color:#1c1c1c;"
                        f"background:#fff}}{css}</style>{body}</html>", encoding="utf-8")
        return path


# How far each box's clipped-away ink reaches past the box, in px.
LOST_JS = """async ([shots, boxes]) => {
  const [a, b] = await Promise.all(shots.map(async (shot) => {
    const image = new Image(); image.src = 'data:image/png;base64,' + shot; await image.decode();
    const c = new OffscreenCanvas(image.width, image.height).getContext('2d'); c.drawImage(image, 0, 0);
    return c.getImageData(0, 0, image.width, image.height); }));
  return boxes.map(([left, top, right, bottom]) => { let far = 0;
    for (let y = Math.floor(top) - 18; y < bottom + 18; y++) for (let x = 0; x < a.width; x++) {
      const p = (y * a.width + x) * 4;
      if (Math.abs(a.data[p] - b.data[p]) > 60) far = Math.max(far, left - x, x + 1 - right, top - y, y + 1 - bottom);
    }
    return Math.round(far * 10) / 10; });
}"""


class OfflineTests(Fixture):
    def test_help_needs_no_third_party_package(self):
        for name in NAMES:
            run = subprocess.run([sys.executable, "-S", str(SCRIPTS / f"{name}.py"), "--help"],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)

    def test_every_documented_command_is_accepted_by_its_parser(self):
        text = (TOOLKIT / "README.md").read_text(encoding="utf-8")
        commands = re.findall(r"^uv run --with playwright python scripts/(page_\w+)\.py (.+)$", text, re.M)
        self.assertEqual({name for name, _ in commands}, set(NAMES))
        for name, rest in commands:
            args = load(name).parser().parse_args(shlex.split(rest))
            self.assertIsInstance(args, argparse.Namespace, rest)

    def test_only_this_machine_counts_as_loopback(self):
        for host in ("localhost", "LOCALHOST.", "app.localhost", "127.0.0.1", "127.8.8.8", "::1", "0.0.0.0"):
            self.assertTrue(common.is_loopback(host), host)
        for host in ("example.com", "localhost.example.com", "127.0.0.1.example.com", "10.0.0.2", "192.168.0.4",
                     "169.254.169.254", "", None):
            self.assertFalse(common.is_loopback(host), host)

    def test_external_and_disguised_urls_are_refused(self):
        for url in ("https://example.com/", "http://localhost@example.com/", "http://192.168.0.4:3000/"):
            self.refused(check, [url, "--out", self.root / "o"], "--allow-external")
        for url in ("http://example.com\\@localhost/", "http://localhost /", "http://local\thost/"):
            self.refused(check, [url, "--out", self.root / "o", "--allow-external"], "backslash")
        target, url = common.resolve_page("https://example.com/", allow_external=True)
        self.assertEqual((target["kind"], url), ("url", "https://example.com/"))

    def test_bad_arguments_are_refused_and_leave_no_directory(self):
        page, out = self.page("<p>x"), self.root / "o"
        for extra, message in ((["--viewports", "watch"], "unknown viewport"), (["--viewports", "10x900"], "between"),
                               (["--modes", "sepia"], "--modes"), (["--screens", "0"], "--screens"),
                               (["--tab-stops", "0"], "--tab-stops"), (["--timeout", "0"], "--timeout"),
                               (["--settle", "-1"], "--settle"), (["--browser", "/nope"], "--browser")):
            self.refused(check, [page, "--out", out, *extra], message)
        self.refused(check, [page, "--out", self.root], "new directory")
        self.refused(check, [page, "--out", self.root / "a" / "b"], "parent")
        self.refused(extract, [page, "--out", out, "--viewport", "phone,desktop"], "one value")
        self.assertFalse(out.exists())

    def test_reference_must_be_a_readable_size(self):
        page, png = self.page("<p>x"), self.root / "ref.png"
        base = [page, "--out", self.root / "o", "--reference", png]
        self.refused(compare, base, "PNG file")
        png.write_bytes(b"GIF89a" + b"\0" * 40)
        self.refused(compare, base, "not a PNG")
        png.write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (780).to_bytes(4, "big") + (300).to_bytes(4, "big"))
        self.refused(compare, [*base, "--scale", "3"], "check --scale")
        self.refused(compare, [*base, "--full-page"], "go together")

    def test_viewports(self):
        views = common.parse_viewports("phone,1024x768,360x640:touch")
        self.assertEqual(list(views), ["phone", "1024x768", "360x640-touch"])
        self.assertFalse(views["1024x768"]["touch"])
        self.assertTrue(views["360x640-touch"]["mobile"] and views["360x640-touch"]["user_agent"])

    def test_screens_overlap_and_reach_the_end(self):
        tops, needed = check.screen_tops(3000, 900, 40)
        self.assertEqual((tops[0], tops[-1], needed), (0, 2100, len(tops)))
        self.assertTrue(all(b - a < 900 for a, b in zip(tops, tops[1:])))
        self.assertEqual(check.screen_tops(500, 900, 6), ([0], 1))
        self.assertEqual(len(check.screen_tops(90000, 900, 6)[0]), 6)

    def test_contrast_limits_by_size_and_weight(self):
        self.assertEqual([check.required_ratio(*pair) for pair in ((16, 400), (23.9, 400), (24, 400), (18.66, 700), (18.66, 600))],
                         [4.5, 4.5, 3.0, 3.0, 4.5])

    def test_replay_edits_only_what_its_paths_reach(self):
        data = {"orders": [{"name": "a", "n": 1}, {"name": "b", "n": 2}], "total": 2}
        value, missed = check.edit_json(json.loads(json.dumps(data)), {
            "repeat": {"orders": 5}, "set": {"orders[*].name": "long", "orders[1].n": 9, "nope.x": 1}})
        self.assertEqual([o["name"] for o in value["orders"]], ["long"] * 5)
        self.assertEqual([o["n"] for o in value["orders"]], [1, 9, 1, 2, 1])
        self.assertEqual((value["total"], missed), (2, ["nope.x"]))
        self.assertEqual(check.edit_json([{"a": 1}], {"set": {"$[*].a": 3}}), ([{"a": 3}], []))
        self.assertEqual(check.edit_json(data, {"set": {"orders": []}})[0]["orders"], [])
        with self.assertRaises(common.RunError):
            check.edit_json({"orders": []}, {"repeat": {"orders": 5}})

    def test_replay_files_are_checked_before_a_browser_starts(self):
        path = self.root / "map.json"
        bad = ("[]", "[" * 200_000, "1" * 5_000, '{"schema": "x", "cases": {"a": []}}',
               *(json.dumps({"schema": check.REPLAY_SCHEMA, "cases": cases}) for cases in (
                   {}, {"A b": [{"url": "*", "abort": True}]}, {"a": []}, {"a": [{"url": "*"}]},
                   {"a": [{"url": "*", "abort": False}]}, {"a": [{"url": "*", "json": 1, "abort": True}]},
                   {"a": [{"url": "*", "set": {"a[": 1}}]}, {"a": [{"url": "*", "repeat": {"a": 0}}]},
                   {"a": [{"url": "*", "status": 99}]}, {"a": [{"url": "*", "delay": 1}]})))
        for text in bad:
            path.write_text(text)
            with self.assertRaises(ValueError, msg=text[:80]):
                check.load_replay(str(path))
        self.assertEqual(set(check.load_replay(str(TOOLKIT / "examples/replay-map.json"))),
                         {"long-names", "empty", "very-many", "server-error", "no-network"})

    def test_step_fit_reports_shares_and_no_verdict(self):
        self.assertEqual(extract.step_fit({"8": {"elements": 6}, "4": {"elements": 2}, "5": {"elements": 2}}),
                         {"4": 0.8, "8": 0.6})
        self.assertEqual(extract.step_fit({}), {})


@unittest.skipUnless(browser_available(), "Playwright with a launchable Chromium is not available")
class BrowserFixture(Fixture):
    count = 0

    def report(self, module, target, *extra, file="report.json"):
        self.count += 1
        out = self.root / f"out-{self.count}"
        targets = target if isinstance(target, list) else [target]
        code, _, err = self.run_main(module, *targets, "--out", out, "--settle", "100", *extra)
        self.assertEqual(code, 0, err)
        return json.loads((out / file).read_text(encoding="utf-8")), out

    def serve(self, page, routes=None):
        """A loopback server: `page` at /, JSON at /api/, plus {path: redirect target or None to hang}.

        `self.hits` records "host path" for every request, to show what left for which host.
        """
        self.hits, routes, done = [], routes or {}, threading.Event()
        test = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                test.hits.append(f"{self.headers['host'].split(':')[0]} {self.path}")
                if self.path in routes:
                    if routes[self.path] is None:
                        done.wait(60)
                        return
                    self.send_response(302)
                    self.send_header("location", routes[self.path].replace("PORT", str(self.server.server_port)))
                    self.send_header("access-control-allow-origin", "*")
                    self.end_headers()
                    return
                api = self.path.startswith("/api/")
                body = json.dumps({"total": 1, "orders": [{"customer": "Kim"}]}) if api else page
                self.send_response(200)
                self.send_header("content-type", "application/json" if api else "text/html; charset=utf-8")
                self.send_header("access-control-allow-origin", "*")
                self.end_headers()
                with contextlib.suppress(OSError):
                    self.wfile.write(body.replace("PORT", str(self.server.server_port)).encode())

            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(done.set)
        return f"http://127.0.0.1:{server.server_port}/"

    @contextlib.contextmanager
    def localhost_is_outside(self):
        """Treat the name `localhost` as another machine, so a request that gets out is seen in `hits`."""
        with mock.patch.object(common, "is_loopback", lambda host: host == "127.0.0.1"), \
                mock.patch.object(common, "OFFLINE_ARGS", ["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"],
                                  create=True):
            yield

    def check(self, target, *extra):
        """One desktop light run without the focus and motion passes, unless asked for."""
        flags = [] if "--viewports" in extra else ["--viewports", "900x700"]
        flags += [] if "--modes" in extra else ["--modes", "light"]
        return self.report(check, target, *flags, *extra)[0]

    def quick(self, body, css="", **kwargs):
        return self.check(self.page(body, css, **kwargs), "--no-focus", "--no-reduced-motion")

    def found(self, report, name, key="findings"):
        return {row["selector"]: row for row in report[key] if row["check"] == name}


class ExamplePageTests(BrowserFixture):
    def test_every_injected_defect_is_found_and_dark_only_stays_dark(self):
        report, out = self.report(check, TOOLKIT / "examples/page-defects.html", "--viewports", "phone,desktop")
        rows = {(row["check"], row["selector"]): row for row in report["findings"]}
        for key in (("clipped_text", "button#cut-x"), ("clipped_text", "div#cut-y"), ("clipped_text", "span#spill"),
                    ("low_contrast", "section#gradient > p"), ("low_contrast", "p#dark-only"),
                    ("focus_not_visible", "button#no-focus"), ("focus_low_contrast", "button#faint-focus"),
                    ("motion_under_reduced_motion", "div#spinner"), ("horizontal_overflow", "document"),
                    ("page_error", "console")):
            self.assertIn(key, rows)
        self.assertEqual(rows["low_contrast", "p#dark-only"]["seen_in"], ["desktop-dark", "phone-dark"])
        self.assertEqual(rows["horizontal_overflow", "document"]["seen_in"], ["phone-dark", "phone-light"])
        self.assertEqual(rows["horizontal_overflow", "document"]["measured"]["widest"], "div#wide")
        self.assertEqual(sum(row["check"] == "failed_request" for row in report["findings"]), 1)
        self.assertEqual(sum(row["check"] == "page_error" for row in report["findings"]), 1,
                         "Chromium's echo of the failed request must not be listed again")
        for row in report["findings"]:
            if row["crop"]:
                self.assertGreater(common.png_size((out / row["crop"]).read_bytes())[0], 10)
        for name in report["sheets"]:
            self.assertGreater(common.png_size((out / name).read_bytes())[0], 400)

    def test_near_misses_give_no_finding(self):
        report, _ = self.report(check, TOOLKIT / "examples/page-clean.html", "--viewports", "phone,desktop")
        self.assertEqual(report["findings"], [])
        self.assertEqual({row["measured"]["on_purpose"] for row in report["notes"]}, {"ellipsis", "slider"})


class ContrastTests(BrowserFixture):
    def test_threshold_background_layers_and_painted_colour(self):
        image = ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='600' height='60'%3E"
                 "%3Crect width='300' height='60' fill='%23123'/%3E%3Crect x='300' width='300' height='60' "
                 "fill='%23dde'/%3E%3C/svg%3E\")")
        report = self.quick(
            '<p id="under">Slightly too pale</p><p id="over">Just dark enough</p>'
            '<p id="photo">White words that run from the dark half onto the pale half of it</p>'
            '<p id="photo-ok">Short white words</p><p id="same">Invisible on white</p>'
            '<h1 id="grad-bad">Pale gradient title</h1><h1 id="grad-ok">Dark gradient title</h1>'
            '<p id="alpha">Half transparent</p><p id="nested"><span>Faded by its parent</span></p>'
            '<button id="off" disabled>Unavailable</button><p id="deco" aria-hidden="true">Watermark</p>'
            '<p id="gone">Not shown at all</p><input id="hint" placeholder="Search orders">',
            "#under{color:#777}#over{color:#767676}#same{color:#fff}"
            f"#photo,#photo-ok{{width:600px;color:#fff;font-size:18px;line-height:60px;margin:0;background:{image}}}"
            "h1{-webkit-text-fill-color:transparent;-webkit-background-clip:text;background-clip:text}"
            "#grad-bad{background-image:linear-gradient(90deg,#cde,#eef)}#grad-ok{background-image:linear-gradient(90deg,#124,#336)}"
            "#alpha{color:rgba(0,0,0,.4)}#nested{opacity:.35}#off{color:#bbb;background:#fff}#deco{color:#ddd}"
            "#gone{opacity:0;color:#fff}#hint::placeholder{color:#c4c4c4}")
        bad = self.found(report, "low_contrast")
        self.assertEqual(set(bad), {"p#under", "p#photo", "p#same", "h1#grad-bad", "p#alpha", "p#nested > span",
                                    "input#hint"})
        self.assertAlmostEqual(bad["p#under"]["measured"]["ratio"], 4.48, delta=0.02)
        self.assertEqual(bad["p#same"]["measured"]["ratio"], 1.0)
        self.assertEqual(bad["h1#grad-bad"]["measured"]["text_color_from"], "pixels")
        self.assertLess(bad["p#photo"]["measured"]["ratio"], 1.6)
        self.assertGreater(bad["p#photo"]["measured"]["median_ratio"], 4.5)
        self.assertEqual({k: v["measured"]["exempt"] for k, v in self.found(report, "low_contrast", "notes").items()},
                         {"button#off": "inactive control", "p#deco": "aria-hidden"})

    def test_text_under_a_sticky_bar_and_scroll_reveals_are_judged_in_the_open(self):
        report = self.quick(
            '<header>Menu bar text</header>' + "".join(f"<p>Paragraph number {n}</p>" for n in range(60))
            + '<p id="reveal">Appears on scroll</p><details><summary>More</summary><p id="shut">Folded text</p></details>'
              '<h2 id="below">Pale heading text here</h2>',
            "header{position:fixed;inset:0 0 auto;padding:16px;background:#111;color:#fff}"
            "details{height:28px}#shut{margin:0;color:#fff}#below{margin:0;font-size:24px;line-height:28px;color:#333}"
            "#reveal{opacity:.1;transition:opacity .4s}#reveal.in{opacity:1}",
            head="<script>addEventListener('load',()=>new IntersectionObserver((e)=>e.forEach((x)=>"
                 "x.isIntersecting&&x.target.classList.add('in'))).observe(document.querySelector('#reveal')))</script>")
        self.assertEqual(report["findings"], [])


    def test_an_unfinished_walk_is_said_in_the_summary(self):
        page = self.page("".join(f"<p>Paragraph {n} <a href='#a{n}'>link</a></p>" for n in range(90)))
        code, out, err = self.run_main(check, page, "--out", self.root / "part", "--viewports", "900x700", "--modes", "light",
                                       "--no-reduced-motion", "--screens", "2", "--tab-stops", "3")
        self.assertEqual(code, 0, err)
        partial = json.loads(out)["only_partly_checked"]
        self.assertRegex(partial["900x700-light"], r"^2 of [5-9] screens$")
        self.assertEqual(partial["900x700-light focus"], "stopped after 3 Tab stops")


    def test_scroll_driven_animation_is_left_where_scrolling_puts_it(self):
        css = ("@keyframes r{from{opacity:0;transform:translateY(40px)}to{opacity:1;transform:none}}"
               ".r{animation:r linear both;animation-timeline:view();animation-range:entry 0% entry 60%}"
               "section{height:900px}")
        report = self.quick('<section>Top</section><section class="r"><p id="pale" style="color:#ccc">Pale below the fold</p>'
                            '</section>', css)
        self.assertEqual(set(self.found(report, "low_contrast")), {"p#pale"})

    def test_control_labels_are_measured(self):
        report = self.quick(
            '<select id="pick"><option>Pale choice</option></select><select id="ok"><option>Dark choice</option></select>'
            '<input type="submit" id="send"><input type="submit" id="fine" value="Send it">'
            '<select id="narrow"><option>아주 길어서 다 보이지 않는 선택지 이름</option></select>',
            "select,input{font-size:16px;background:#fff;color:#222}#pick,#send{color:#ddd}#narrow{width:120px}")
        self.assertEqual(set(self.found(report, "low_contrast")), {"select#pick", "input#send"})
        self.assertEqual(set(self.found(report, "clipped_text")), {"select#narrow"})

    def test_vertical_text_contrast_is_read_along_the_line(self):
        report = self.quick('<div id="v">縦書きの文章が明るい側まで続いています</div><div id="v-ok">縦書きの文章</div>',
                            "div{writing-mode:vertical-rl;color:#fff;height:420px;background:linear-gradient(#123,#123 60%,#dde 61%)}"
                            "#v{line-height:40px}")
        self.assertEqual(set(self.found(report, "low_contrast")), {"div#v"})
        self.assertGreater(self.found(report, "low_contrast")["div#v"]["measured"]["median_ratio"], 4.5)

    def test_every_merged_element_keeps_its_own_value(self):
        report = self.quick('<main><p style="color:#ccc">first<p style="color:#bbb">second<p style="color:#aaa">third</main>')
        row, = self.found(report, "low_contrast").values()
        self.assertEqual([entry["value"] for entry in row["each"]], sorted(entry["value"] for entry in row["each"]))
        self.assertEqual(len({entry["selector"] for entry in row["each"]}), 3)


class SelectorTests(BrowserFixture):
    def test_repeated_ids_named_controls_and_right_to_left_overflow(self):
        report = self.quick('<p id="same" style="color:#ccc">one</p><p id="same" style="color:#ccc">two</p>'
                            '<form><input name="id" value="3"><input name="parentElement"><b style="color:#ccc">pale</b></form>')
        rows = [entry["selector"] for row in self.found(report, "low_contrast").values() for entry in row.get("each", [row])]
        self.assertEqual(len(set(rows)), 3)
        self.assertFalse([row for row in rows if "object" in row])
        report = self.quick('<div id="wide" style="width:2000px;background:#eee">רחב מאוד</div>', "body{direction:rtl}")
        self.assertEqual(report["findings"][0]["measured"]["widest"], "div#wide")

    def test_a_tag_name_with_a_colon_is_an_address(self):
        report = self.quick('<p>one</p><p>two<o:p style="color:#ccc">pale</o:p></p>')
        selector, = self.found(report, "low_contrast")
        self.assertTrue(selector.endswith(r"o\:p"), selector)

    def test_a_long_table_is_not_searched_once_per_cell(self):
        rows = "".join(f"<tr><td>{n}</td><td>Name {n}</td><td>Paid</td></tr>" for n in range(1500))
        report = self.quick(f"<table>{rows}</table>", head=(
            "<script>let n=0;const q=Document.prototype.querySelectorAll;Document.prototype.querySelectorAll="
            "function(s){if(++n===600)console.error('600 lookups');return q.call(this,s)}</script>"))
        self.assertEqual(report["findings"], [])

    def test_a_defect_in_every_row_is_counted_without_listing_all(self):
        rows = "".join(f'<div class="n">아주 긴 고객 이름 {n}번 고객</div>' for n in range(300))
        report = self.quick(rows, ".n{width:60px;overflow:hidden;white-space:nowrap}")
        row, = self.found(report, "clipped_text").values()
        self.assertEqual(row["elements"], 300)
        self.assertLessEqual(len(row["each"]), 50)


class ClippingTests(BrowserFixture):
    def test_cut_korean_and_japanese_against_intended_shortening(self):
        report = self.quick(
            '<div id="ko" class="box">주문 내역 전체 내려받기</div><div id="ja" class="box">注文履歴をダウンロードする</div>'
            '<div id="ko-fit" class="box">주문 내역</div><div id="dots" class="box dots">주문 내역 전체 내려받기</div>'
            '<div id="ja-low">領収書を発行</div><div id="ja-low-ok">領収書を発行</div>'
            '<div id="rows">첫 번째 안내 문장<br>두 번째 안내 문장<br>세 번째 안내 문장</div>'
            '<div id="folded"><p>접힌 내용은 보이지 않습니다</p></div>'
            '<div id="scroller"><p>옆으로 밀어서 끝까지 읽을 수 있는 아주 긴 한 줄 안내 문장입니다</p></div>'
            '<input id="hint" placeholder="이름, 이메일 또는 주문 번호로 검색" style="width:120px;color:#111">'
            '<div id="mark" class="box" aria-hidden="true">장식으로 크게 깔아 둔 글자</div>'
            '<div id="holder"><b id="badge">새 소식 12</b></div>',
            ".box{width:110px;overflow:hidden;white-space:nowrap}.dots{text-overflow:ellipsis}"
            "#ja-low{height:12px;line-height:24px;overflow:hidden}#ja-low-ok{height:17px;line-height:17px;overflow:hidden}"
            "#rows{height:48px;overflow:hidden}#folded{height:0;overflow:hidden}"
            "#scroller{width:200px;overflow-x:auto;white-space:nowrap}#hint::placeholder{color:#444}"
            "#holder{position:relative;width:60px;height:24px;border:1px solid #777}"
            "#badge{position:absolute;left:40px;white-space:nowrap}")
        self.assertEqual(set(self.found(report, "clipped_text")), {"div#ko", "div#ja", "div#ja-low", "input#hint"})
        notes = {row["selector"]: row["measured"] for row in report["notes"]}
        self.assertEqual(notes["div#dots"]["on_purpose"], "ellipsis")
        self.assertEqual(notes["div#rows"]["hidden_lines"], 1)
        self.assertEqual(notes["div#mark"]["exempt"], "aria-hidden")
        self.assertNotIn("div#ko-fit", notes)

    def test_vertical_text_cut_by_its_box(self):
        report = self.quick('<div id="cut">縦書きの長い文章がここで切れてしまいます</div><div id="fits">正常な縦書き</div>'
                            '<div id="dots">縦書きの長い文章がここで切れてしまいます</div>',
                            "div{writing-mode:vertical-rl;height:120px;overflow:hidden;white-space:nowrap;line-height:1}"
                            "#dots{text-overflow:ellipsis}")
        self.assertEqual({k: v["measured"]["axis"] for k, v in self.found(report, "clipped_text").items()}, {"div#cut": "y"})
        self.assertEqual({row["selector"]: row["measured"]["on_purpose"] for row in report["notes"]}, {"div#dots": "ellipsis"})

    def test_clipped_text_agrees_with_the_pixels_that_are_lost(self):
        """Each box is drawn with and without clipping; the difference is what a reader loses."""
        cases = [("Plumbing gyp fixed at noon or sooner", ""), ("typography", "text-transform:uppercase"),
                 ("Happy gym", "transform:scale(.5);transform-origin:0 0"),
                 ("Every page, Åg 읽기쉬운", "line-height:.85")]
        for off in (0, 3, 7, 11):
            cases += [("Happy gym", f"--y:{off}"), ("받침 있는 글꼴 값", f"--y:{off}"), ("ALL CAPS", f"--y:{off}"),
                      ("Fixed at noon or sooner by our happy gym", f"--y:{off}"),
                      ("먼저 고친 다음 받침 있는 글꼴 값 읽기", f"--y:{off}"),
                      ("Wide hum", f"white-space:nowrap;width:max-content;--x:{off}"),
                      ("Wide", f"white-space:nowrap;width:max-content;letter-spacing:.3em;--x:{off}")]
        boxes = "".join(f'<h1 id="b{n}" style="{style}">{text}</h1>' for n, (text, style) in enumerate(cases))
        target = self.page(
            boxes + "<script>for(const e of document.querySelectorAll('h1')){const s=getComputedStyle(e),r=e.getBoundingClientRect();"
            "const y=+s.getPropertyValue('--y'),x=+s.getPropertyValue('--x');"
            "if(y)e.style.height=r.height-y+'px';if(x)e.style.width=r.width-x+'px'}</script>",
            "h1{font-size:44px;font-weight:400;line-height:1;margin:0 0 40px;overflow:hidden;width:360px}")
        from playwright.sync_api import sync_playwright
        lost = {}
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page, lab = browser.new_page(viewport={"width": 900, "height": 900}), browser.new_page()
            page.goto(target.as_uri())
            found = {row["selector"]: row for row in page.evaluate(check.CLIP_JS, page.evaluate_handle(check.COLLECT_JS, None))
                     if row["type"] == "cut"}
            shots = []
            for overflow in ("hidden", "visible"):
                page.add_style_tag(content=f"h1{{overflow:{overflow}!important}}")
                shots.append(base64.b64encode(page.screenshot(full_page=True)).decode())
            boxes = page.evaluate("[...document.querySelectorAll('h1')].map(e=>{const r=e.getBoundingClientRect();"
                                  "return [r.left,r.top,r.right,r.bottom]})")
            for n, box in enumerate(lab.evaluate(LOST_JS, [shots, boxes])):
                lost[f"h1#b{n}"] = box
            browser.close()
        self.assertGreaterEqual(sum(1 for px in lost.values() if px >= 3), 5, lost)
        self.assertGreaterEqual(sum(1 for px in lost.values() if px == 0), 5, lost)
        for selector, px in lost.items():
            with self.subTest(case=cases[int(selector[4:])], lost_px=px):
                if px == 0:
                    self.assertNotIn(selector, found)
                elif px >= 3:
                    self.assertIn(selector, found)
                    self.assertEqual(found[selector]["axis"], "x" if "--x" in cases[int(selector[4:])][1] else "y")

    def test_frames_are_named_as_unmeasured(self):
        page = self.page('<iframe id="inner" srcdoc="<p style=color:#ddd>pale in frame</p>" width="300" height="100"></iframe>')
        code, out, err = self.run_main(check, page, "--out", self.root / "o", "--viewports", "900x700", "--modes", "light",
                                       "--no-reduced-motion", "--no-focus")
        self.assertEqual(code, 0, err)
        self.assertIn("iframe#inner", json.loads(out)["only_partly_checked"]["900x700-light frames"])


class FocusTests(BrowserFixture):
    def test_replaced_outline_passes_and_a_clipped_one_does_not(self):
        page = self.page(
            '<button id="removed">Delete</button> <button id="shadow">Save</button> <button id="fill">Open</button>'
            '<div id="clip"><button id="cut">Copy</button></div><input id="caret">'
            '<button id="ghost">Hidden stop</button><div style="height:1500px"></div><a id="far" href="#x">Far link</a>',
            "html{scroll-behavior:smooth}button:focus{outline:none}#shadow:focus{box-shadow:0 0 0 3px #1a5fd0}"
            "#fill{background:#fff;color:#111}#fill:focus{background:#222;color:#fff}"
            "#clip{overflow:hidden;width:70px;height:24px}#cut{width:70px;height:24px;border:0;padding:0}"
            "#cut:focus{outline:2px solid #1a5fd0;outline-offset:2px}#caret:focus{outline:none}#ghost{opacity:0}")
        report = self.check(page, "--no-reduced-motion")
        self.assertEqual(set(self.found(report, "focus_not_visible")), {"button#removed", "button#cut", "button#ghost"})
        self.assertIn("faded", self.found(report, "focus_not_visible")["button#ghost"]["measured"]["reason"])
        self.assertEqual(set(self.found(report, "focus_not_visible", "notes")), {"input#caret"})
        self.assertEqual(self.found(report, "focus_low_contrast"), {})
        self.assertEqual(report["runs"][0]["focus"]["tab_stops"], 7)

    def test_autofocus_and_repeated_ids_do_not_end_the_walk_early(self):
        css = ".bad:focus{outline:none}input:focus{outline:3px solid #000}"
        report = self.check(self.page('<nav><a class="bad" href="#a">Alpha</a> <a class="bad" href="#b">Beta</a></nav>'
                                      '<input autofocus aria-label="q"><button>Go</button>', css), "--no-reduced-motion")
        self.assertEqual(report["runs"][0]["focus"]["tab_stops"], 4)
        row, = self.found(report, "focus_not_visible").values()
        self.assertEqual(row["elements"], 2)
        report = self.check(self.page('<input id="q" aria-label="1"><button>ok</button><input id="q" aria-label="2">'
                                      '<button id="last" class="bad">One</button>', css), "--no-reduced-motion")
        self.assertEqual(report["runs"][0]["focus"]["tab_stops"], 4)
        self.assertEqual(set(self.found(report, "focus_not_visible")), {"button#last"})

    def test_a_frame_that_uses_up_the_walk_is_said_to_have_stopped_it(self):
        inner = "".join("<button>x</button>" for _ in range(20))
        code, out, err = self.run_main(
            check, self.page(f'<iframe srcdoc="{inner}"></iframe><button class="bad">Last</button>', ".bad:focus{outline:none}"),
            "--out", self.root / "o", "--viewports", "900x700", "--modes", "light", "--no-reduced-motion", "--tab-stops", "5")
        self.assertEqual(code, 0, err)
        self.assertIn("900x700-light focus", json.loads(out)["only_partly_checked"])

    def test_an_error_shown_on_blur_does_not_pass_for_a_focus_style(self):
        report = self.check(self.page(
            '<form><input id="m" required onblur="if(!value){e.textContent=\'Required\';this.style.borderColor=\'#b00\'}">'
            '<span id="e"></span></form>', "input{outline:none!important}"), "--no-reduced-motion")
        self.assertEqual(set(self.found(report, "focus_not_visible", "notes")), {"input#m"})


class BoundaryTests(BrowserFixture):
    FLAGS = ("--viewports", "900x700", "--modes", "light", "--no-focus", "--no-reduced-motion", "--settle", "600")

    def outside(self):
        return [hit for hit in self.hits if hit.startswith("localhost")]

    def refused_after_leaving(self, target):
        with self.localhost_is_outside():
            code, out, err = self.run_main(check, target, "--out", self.root / "o", *self.FLAGS)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("localhost", err)
        self.assertIn("--allow-external", err)
        self.assertEqual(self.outside(), [], "the other host must not even be asked")
        self.assertFalse((self.root / "o").exists())

    def test_a_redirect_answer_a_script_and_a_file_cannot_leave(self):
        url = self.serve("<!doctype html><title>t</title><p>x", {"/away": "http://localhost:PORT/there"})
        self.refused_after_leaving(url + "away")
        self.refused_after_leaving(self.serve(
            "<!doctype html><title>t</title><p>x<script>setTimeout(()=>{location.href='http://localhost:PORT/there'},200)</script>"))
        port = self.serve("<!doctype html><title>t</title><p>x").split(":")[2].strip("/")
        self.refused_after_leaving(self.page("<p>x", head=f'<meta http-equiv="refresh" content="0;url=http://localhost:{port}/there">'))

    def test_a_redirect_on_this_machine_is_followed(self):
        url = self.serve("<!doctype html><title>t</title><p>x", {"/old": "/new"})
        with self.localhost_is_outside():
            code, _, err = self.run_main(check, url + "old", "--out", self.root / "o", *self.FLAGS)
        self.assertEqual(code, 0, err)
        self.assertIn("127.0.0.1 /new", self.hits)

    def test_offline_holds_through_a_redirect(self):
        url = self.serve("<!doctype html><title>t</title><p>x</p><img src='/pic' alt=''><img src='http://localhost:PORT/direct' alt=''>"
                         "<script>fetch('/data').catch(()=>0)</script>",
                         {"/pic": "http://localhost:PORT/a.png", "/data": "http://localhost:PORT/api/b"})
        with self.localhost_is_outside():
            report = self.check(url, *self.FLAGS, "--offline")
        self.assertEqual(self.outside(), [])
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["runs"][0]["external_hosts"], {"localhost": 3})

    def test_offline_resolves_only_names_of_this_machine(self):
        rules = common.OFFLINE_ARGS[1].partition("=")[2].split(" , ")
        self.assertEqual(rules[0], "MAP * ~NOTFOUND")
        for rule in rules[1:]:
            self.assertRegex(rule, r"^EXCLUDE (localhost|\*\.localhost|127\.0\.0\.1|0\.0\.0\.0|\[?::1\]?)$")

    def test_offline_sends_no_webrtc_packet_and_names_the_server(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(0.2)
        stun = f"stun:127.0.0.1:{listener.getsockname()[1]}"
        page = self.page("<p>x</p><script>const c=new RTCPeerConnection({iceServers:[{urls:['" + stun + "','stun:stun.example.test:3478']}]});"
                         "c.createDataChannel('d');c.createOffer().then((o)=>c.setLocalDescription(o))</script>")
        flags = ("--viewports", "900x700", "--modes", "light", "--no-focus", "--no-reduced-motion", "--settle", "1500")
        report = self.check(page, *flags)
        self.assertTrue(listener.recv(100), "without --offline the packet is sent, so this listener can see one")
        with contextlib.suppress(TimeoutError):
            while listener.recv(100):
                pass
        code, out, err = self.run_main(check, page, "--out", self.root / "offline", *flags, "--offline")
        self.assertEqual(code, 0, err)
        with self.assertRaises(TimeoutError):
            listener.recv(100)
        report = json.loads((self.root / "offline" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["runs"][0]["external_hosts"], {"stun.example.test": 1})

    def test_a_late_attempt_to_leave_is_stopped_and_keeps_the_report(self):
        url = self.serve("<!doctype html><title>t</title><p style='color:#ccc'>pale<script>"
                         "setTimeout(()=>{location.href='http://localhost:PORT/there'},900)</script>")
        with self.localhost_is_outside():
            code, out, err = self.run_main(check, url, "--out", self.root / "o", *self.FLAGS)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.outside(), [])
        result = json.loads(out)
        self.assertEqual(result["by_check"], {"low_contrast": 1})
        self.assertIn("localhost", result["only_partly_checked"]["900x700-light navigation"])

    def test_offline_replay_does_not_fetch_from_outside(self):
        cases = self.root / "map.json"
        cases.write_text(json.dumps({"schema": check.REPLAY_SCHEMA, "cases": {
            "none": [{"url": "**/api/orders", "set": {"orders": []}}, {"url": "**/moved", "set": {"orders": []}},
                     {"url": "**/near", "set": {"total": 7}}]}}))
        url = self.serve("<!doctype html><title>t</title><p>x</p><script>for(const u of ['http://localhost:PORT/api/orders','/moved',"
                         "'/near'])fetch(u).then((r)=>r.json()).catch(()=>0)</script>",
                         {"/moved": "http://localhost:PORT/api/orders", "/near": "/api/near"})
        with self.localhost_is_outside():
            report = self.check(url, *self.FLAGS, "--offline", "--replay", cases)
        self.assertEqual(self.outside(), [])
        direct, moved, near = report["runs"][1]["replay"]
        self.assertIn("--offline", direct["error"])
        self.assertIn("--offline", moved["error"])
        self.assertNotIn("error", near)

    def test_a_request_that_never_ends_is_named(self):
        url = self.serve("<!doctype html><title>t</title><p>x</p><img src='/stuck.png' alt=''>", {"/stuck.png": None})
        run = subprocess.run([sys.executable, str(SCRIPTS / "page_check.py"), url, "--out", str(self.root / "o"),
                              *self.FLAGS, "--timeout", "8"], capture_output=True, text=True, timeout=60)
        self.assertEqual((run.returncode, run.stdout), (2, ""), run.stderr)
        self.assertIn("/stuck.png", run.stderr)


class ReplayTests(BrowserFixture):
    def test_cases_change_the_page_and_a_dead_rule_is_named(self):
        url = self.serve(
            "<!doctype html><meta charset=utf-8><title>t</title><style>.n{width:120px;overflow:hidden;white-space:nowrap}"
            "</style><div id=list></div><script>fetch('/api/orders').then((r)=>r.json()).then((d)=>{for(const o of d.orders)"
            "{const e=document.createElement('div');e.className='n';e.textContent=o.customer;list.append(e)}})</script>")
        cases = self.root / "map.json"
        cases.write_text(json.dumps({"schema": check.REPLAY_SCHEMA, "cases": {
            "long": [{"url": "**/api/orders", "set": {"orders[*].customer": "아주 긴 고객 이름이 들어온 경우의 표시 확인"}}],
            "many": [{"url": "**/api/orders", "repeat": {"orders": 300}}],
            "broken": [{"url": "**/api/orders", "status": 500}],
            "dead": [{"url": "**/api/users", "abort": True}]}}))
        report = self.check(url, "--no-focus", "--no-reduced-motion", "--replay", cases)
        run = {row["case"]: row for row in report["runs"]}
        self.assertGreater(run["many"]["page_height"], run[None]["page_height"] * 5)
        self.assertEqual([row["seen_in"] for row in self.found(report, "clipped_text").values()], [["900x700-light-long"]])
        self.assertEqual([row["seen_in"] for row in self.found(report, "page_error").values()], [["900x700-light-broken"]])
        self.assertEqual(self.found(report, "failed_request"), {}, "a failure the case asked for is not a finding")
        self.assertEqual(set(self.found(report, "replay_rule_without_effect", "notes")), {"**/api/users"})

    def test_offline_lists_the_host_it_blocked(self):
        url = self.serve("<!doctype html><title>t</title><p>Text</p><img src='http://192.0.2.1/a.png' alt=''>")
        report = self.check(url, "--no-focus", "--no-reduced-motion", "--offline")
        self.assertEqual(report["findings"], [])
        self.assertEqual((report["runs"][0]["external_hosts"], report["runs"][0]["external_blocked"]), ({"192.0.2.1": 1}, True))


class OverWidePageTests(BrowserFixture):
    """A crop must show the planted colour, whatever the browser's zoom, scale or start side."""
    WIDE, PALE, CUT, MOVES, STOP = (255, 0, 255), (0, 170, 0), (0, 0, 238), (255, 136, 0), (0, 200, 200)
    TAGS = {"usual": '<meta name="viewport" content="width=device-width, initial-scale=1">',
            "no-initial-scale": '<meta name="viewport" content="width=device-width">', "no-tag": ""}
    CSS = ("html{direction:DIR}body{margin:0;height:3000px;background:#fff}#root>*{position:absolute;START:20px}"
           "#pale{top:1500px;width:200px;height:40px;font:24px/40px sans-serif;background:#0a0;color:#2b2}"
           "#cut{top:2850px;width:120px;height:40px;font:24px/40px sans-serif;background:#00e;color:#fff;"
           "overflow:hidden;white-space:nowrap}"
           "#wide{top:2300px;START:150px;width:WIDEpx;height:60px;background:#f0f}"
           "#stop{top:700px;width:200px;height:60px;border:0;outline:0;background:#00c8c8}"
           "#moves{top:300px;width:60px;height:60px;background:#f80;animation:m 1s infinite alternate}@keyframes m{to{transform:translateY(4px)}}")
    BODY = ('<div id="root"><div id="moves"></div><button id="stop"></button><div id="pale">pale words</div>'
            '<div id="wide"></div><div id="cut">These words are cut off</div></div>')

    def wide_page(self, tag, wide, side="ltr"):
        css = self.CSS.replace("DIR", side).replace("START", "left" if side == "ltr" else "right").replace("WIDE", str(wide))
        path = self.root / f"{tag}-{side}-{wide}.html"
        path.write_text(f"<!doctype html><meta charset=utf-8>{self.TAGS[tag]}<title>t</title><style>{css}</style>{self.BODY}",
                        encoding="utf-8")
        return path

    def pixels(self, pictures):
        """Per picture: its size, and per planted colour (and the edge line) the box it fills and its pixel count."""
        colors = {"wide": self.WIDE, "pale": self.PALE, "cut": self.CUT, "moves": self.MOVES, "stop": self.STOP, "edge": check.EDGE_RGB}
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            found = browser.new_page().evaluate(COLOR_JS, [{k: base64.b64encode(v).decode() for k, v in pictures.items()}, colors])
            browser.close()
        return found

    def assert_crops(self, target, *flags):
        out = self.root / ("out-" + target.stem + "-" + "".join(filter(str.isalnum, "".join(flags))))
        code, _, err = self.run_main(check, target, "--out", out, "--modes", "light", "--screens", "12", *flags)
        self.assertEqual(code, 0, err)
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        wanted = {("horizontal_overflow", "document"): "wide", ("low_contrast", "div#pale"): "pale",
                  ("clipped_text", "div#cut"): "cut", ("focus_not_visible", "button#stop"): "stop",
                  ("motion_under_reduced_motion", "div#moves"): "moves"}
        rows = {(row["check"], row["selector"]): row for row in report["findings"]}
        if "horizontal_overflow" not in {row["check"] for row in report["findings"]}:   # a page laid out 980 px wide can hold it
            wanted.pop(("horizontal_overflow", "document"))
        self.assertLessEqual(set(wanted), set(rows))
        crops = self.pixels({color: (out / rows[key]["crop"]).read_bytes() for key, color in wanted.items() if rows[key]["crop"]})
        for color in wanted.values():
            with self.subTest(crop=color):
                self.assertIn(color, crops, "no crop was written")
                self.assertGreater(crops[color][color]["count"], 150, crops[color])
        if "phone" in flags and "no-tag" not in target.stem:   # 200x40 and 60x60 page px at three pixels each
            for color, height in (("pale", 120), ("moves", 180)):
                self.assertAlmostEqual(crops[color][color]["box"][3] - crops[color][color]["box"][1], height, delta=3)
        return report, crops

    def assert_edge(self, crop, side="ltr", scale=3):
        """The element is seen whole in height, on both sides of the line that marks where the screen ends."""
        self.assertAlmostEqual(crop["wide"]["box"][3] - crop["wide"]["box"][1], 60 * scale, delta=scale)
        self.assertGreater(crop["edge"]["count"], 20, crop)
        left, _, right, _ = crop["wide"]["box"]
        line = (crop["edge"]["box"][0] + crop["edge"]["box"][2]) / 2
        self.assertGreater(line - left, 20, crop)
        self.assertGreater(right - line, 20, crop)

    def test_phone_page_that_the_browser_could_zoom_out(self):
        for tag in ("usual", "no-initial-scale"):
            with self.subTest(tag=tag):
                report, crops = self.assert_crops(self.wide_page(tag, 700), "--viewports", "phone")
                self.assert_edge(crops["wide"])
                self.assertEqual(report["runs"][0]["horizontal_overflow_px"], 460)

    def test_phone_page_without_a_viewport_tag(self):
        self.assert_crops(self.wide_page("no-tag", 700), "--viewports", "phone")

    def test_desktop_and_an_element_far_past_the_edge(self):
        _, crops = self.assert_crops(self.wide_page("usual", 5000), "--viewports", "1440x900")
        self.assert_edge(crops["wide"], scale=1)

    def test_right_to_left_pages(self):
        for view, wide, scale in (("phone", 700, 3), ("1000x800", 1500, 1)):
            with self.subTest(view=view):
                _, crops = self.assert_crops(self.wide_page("usual", wide, "rtl"), "--viewports", view)
                self.assert_edge(crops["wide"], "rtl", scale)

    def test_compare_names_the_element_that_differs(self):
        for tag, side in (("usual", "ltr"), ("no-tag", "ltr"), ("usual", "rtl")):
            for full in ((), ("--full-page",)):
                with self.subTest(tag=tag, side=side, full=full):
                    target = self.wide_page(tag, 700, side)
                    name = f"{tag}-{side}-{len(full)}"
                    view = ("--scale", "3", "--touch", *full, *(("--height", "844") if full else ()))
                    blank = self.root / f"{name}.png"
                    from playwright.sync_api import sync_playwright
                    with sync_playwright() as pw:
                        browser = pw.chromium.launch()
                        blank.write_bytes(browser.new_page(viewport={"width": 1170, "height": 2532}).screenshot())
                        browser.close()
                    code, _, err = self.run_main(compare, target, "--reference", blank, "--out", self.root / f"a-{name}", *view)
                    self.assertEqual(code, 0, err)
                    made = (self.root / f"a-{name}" / "page.png").read_bytes()
                    changed = self.root / f"changed-{name}.html"
                    changed.write_text(target.read_text(encoding="utf-8").replace("#00c8c8", "#900"), encoding="utf-8")
                    blank = self.root / f"ref-{name}.png"
                    blank.write_bytes(made)
                    code, _, err = self.run_main(compare, changed, "--reference", blank, "--out", self.root / f"b-{name}", *view)
                    self.assertEqual(code, 0, err)
                    report = json.loads((self.root / f"b-{name}" / "report.json").read_text(encoding="utf-8"))
                    self.assertEqual([row["elements"] for row in report["regions"]], [["button#stop"]])

    def test_extracted_component_pictures_show_the_component(self):
        for tag, side in (("usual", "ltr"), ("no-tag", "ltr"), ("usual", "rtl")):
            with self.subTest(tag=tag, side=side):
                target = self.wide_page(tag, 700, side)
                target.write_text(target.read_text(encoding="utf-8").replace(
                    '<button id="stop"></button>', '<button id="stop">Go</button><button style="top:900px">Go</button>'), encoding="utf-8")
                out = self.root / f"x-{tag}-{side}"
                code, _, err = self.run_main(extract, target, "--out", out, "--viewport", "phone")
                self.assertEqual(code, 0, err)
                pictures = {path.name: path.read_bytes() for path in out.rglob("*.png")}
                self.assertTrue(any(row["stop"]["count"] > 1000 for row in self.pixels(pictures).values()), list(pictures))


# Per picture and colour: how many pixels have it, and the box they fill.
COLOR_JS = """async ([pictures, colors]) => {
  const out = {};
  for (const [name, png] of Object.entries(pictures)) {
    const image = new Image(); image.src = 'data:image/png;base64,' + png; await image.decode();
    const c = new OffscreenCanvas(image.width, image.height).getContext('2d'); c.drawImage(image, 0, 0);
    const d = c.getImageData(0, 0, image.width, image.height).data;
    out[name] = {size: [image.width, image.height]};
    for (const [key, rgb] of Object.entries(colors)) {
      let count = 0; const box = [1e9, 1e9, -1, -1];
      for (let i = 0; i < d.length; i += 4) {
        if (Math.abs(d[i] - rgb[0]) + Math.abs(d[i+1] - rgb[1]) + Math.abs(d[i+2] - rgb[2]) > 24) continue;
        const x = (i / 4) % image.width, y = Math.floor(i / 4 / image.width);
        count += 1; box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y); box[2] = Math.max(box[2], x + 1); box[3] = Math.max(box[3], y + 1);
      }
      out[name][key] = {count, box};
    }
  }
  return out;
}"""


class CompareTests(BrowserFixture):
    BODY = '<h1>Orders</h1><p id="a">First paragraph</p><div id="box"></div><p id="b">Last paragraph</p>'
    CSS = "#box{width:120px;height:80px;background:%s;margin:0 0 200px}"

    def test_the_changed_block_is_located_and_the_same_page_has_no_region(self):
        first = self.page(self.BODY, self.CSS % "#246", "one.html")
        _, out = self.report(check, first, "--viewports", "800x600", "--modes", "light", "--no-focus", "--no-reduced-motion")
        reference = out / "screens/800x600-light-01.png"
        same, _ = self.report(compare, first, "--reference", reference)
        self.assertEqual((same["regions_total"], same["topmost_region"]), (0, None))
        changed, out = self.report(compare, self.page(self.BODY, self.CSS % "#c33", "two.html"), "--reference", reference)
        self.assertEqual([row["elements"] for row in changed["regions"]], [["div#box"]])
        self.assertNotIn("score", json.dumps(changed))
        for name in changed["look_at"]:
            self.assertTrue((out / name).is_file(), name)


class ExtractTests(BrowserFixture):
    def test_counts_follow_what_is_visible(self):
        css = (":root{--brand:#1a5fd0}.card{padding:16px;border:1px solid #ccd;border-radius:8px;margin:8px 0}"
               ".btn{background:var(--brand);color:#fff;border:0;border-radius:999px;padding:8px 16px}"
               ".never{color:#ff00aa}.closed{display:none;color:#00aa55}.sr{position:absolute;width:1px;height:1px;"
               "overflow:hidden;color:#aa5500}@media(max-width:640px){.card{padding:8px}}@media(min-width:60em){.btn{padding:8px}}")
        cards = "".join(f'<div class="card"><p>Card {n}</p></div>' for n in range(4))
        one = self.page(cards + '<button class="btn">Save</button><p class="closed">closed</p><span class="sr">hidden</span>',
                        css, "one.html")
        two = self.page(cards + '<button class="btn">Send</button>', css, "two.html")
        tokens, out = self.report(extract, [one, two], file="tokens.json")
        colors = {row["value"]: row for row in tokens["colors"]["light"]}
        self.assertEqual(colors["#1a5fd0"]["names"], ["--brand"])
        self.assertEqual(colors["#1a5fd0"]["roles"]["action_background"]["elements"], 2)
        self.assertEqual(colors["#1a5fd0"]["roles"]["action_background"]["pages"], [1, 2])
        self.assertFalse({"#ff00aa", "#00aa55", "#aa5500"} & set(colors), "declared or hidden, never seen")
        self.assertEqual({row["px"]: row["elements"] for row in tokens["radii"]}, {"8": 8, "full": 2})
        self.assertEqual([row["px"] for row in tokens["breakpoints"]], [640, 960])
        parts = {row["selector"]: row for row in tokens["components"]}
        self.assertEqual((parts["div.card"]["count"], parts["div.card"]["pages"]), (8, [1, 2]))
        self.assertEqual(parts["button.btn"]["count"], 2)
        for row in (parts["div.card"], parts["button.btn"]):
            self.assertTrue((out / row["crop"]).is_file())
        self.assertIn("`div.card`", (out / "summary.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
