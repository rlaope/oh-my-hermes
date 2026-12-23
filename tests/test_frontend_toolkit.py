"""Offline contracts plus browser-backed measurements for the frontend phone-check toolkit."""
from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from unittest import mock

from _local_package import load_local_package
from _module_patch import patch_modules
from _toolkit_path_guard import (POSIX_ONLY, assert_alias_does_not_exempt_links_below,
                                 assert_only_system_aliases_trusted)

load_local_package()
ROOT = Path(__file__).resolve().parents[1]
TOOLKIT = ROOT / "src/skills/frontend_toolkit"
SCRIPT = TOOLKIT / "scripts/phone_check.py"
CLEAN = TOOLKIT / "examples/phone-clean.html"
OVERFLOW = TOOLKIT / "examples/phone-overflow.html"


def helper_api():
    spec = importlib.util.spec_from_file_location("phone_check_helper", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def browser_available():
    """True only when Playwright imports and its Chromium actually launches."""
    if importlib.util.find_spec("playwright") is None:
        return False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception:
        return False
    return True


def fake_playwright(on_goto):
    """A stand-in for `playwright.sync_api` whose `goto` runs `on_goto` first.

    Its `screenshot` behaves like the real one: given a path it opens it with
    "wb" (truncating an existing file and following a link), and it always
    returns the image bytes.
    """
    error = type("FakePlaywrightError", (Exception,), {})
    raw = {"viewport_meta": None, "scroll_width": 390, "client_width": 390, "inner_width": 390,
           "document_height": 844, "past_right": [], "past_right_total": 0, "data_selector": ".row",
           "first_data_y": 120, "first_action_y": 200, "targets_total": 0, "small_targets_total": 0,
           "small_targets": [], "fields_total": 0, "small_inputs_total": 0, "small_inputs": [],
           "measure": []}

    class Page:
        def set_default_timeout(self, *_):
            pass

        def on(self, *_):
            pass

        def goto(self, *_, **__):
            on_goto()

        def wait_for_timeout(self, *_):
            pass

        def evaluate(self, *_):
            return raw

        def screenshot(self, path=None, **_):
            data = b"\x89PNG fake shot"
            if path is not None:
                with open(path, "wb") as handle:
                    handle.write(data)
            return data

    class Browser:
        def new_context(self, **_):
            return self

        def new_page(self):
            return Page()

        def close(self):
            pass

    class Runner:
        def __init__(self):
            self.chromium = self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def launch(self, **_):
            return Browser()

    module = types.ModuleType("playwright.sync_api")
    module.Error = error
    module.sync_playwright = Runner
    return {"playwright": types.ModuleType("playwright"), "playwright.sync_api": module}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_main(self, *argv):
        stderr, stdout = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
            code = helper_api().main([str(item) for item in argv])
        return code, stdout.getvalue(), stderr.getvalue()

    def refused(self, argv, message):
        code, out, err = self.run_main(*argv)
        self.assertEqual(code, 2, err)
        self.assertIn(message, err)
        self.assertEqual(out, "")


class OfflineCliTests(Fixture):
    def test_help_works_without_site_packages(self):
        result = subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), "--help"],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--data", result.stdout)

    def test_argument_refusals(self):
        page = str(CLEAN)
        cases = (
            ([page, "--width", "50"], "--width"),
            ([page, "--height", "99999"], "--height"),
            ([page, "--timeout", "0"], "--timeout"),
            ([page, "--timeout", "9999"], "--timeout"),
            ([page, "--scroll", "-1", "--shot", self.root / "a.png"], "--scroll"),
            ([page, "--scroll", "10"], "--scroll only applies"),
            ([page, "--data", "  "], "--data"),
            ([page, "--measure", " , "], "--measure"),
            ([page, "--browser", self.root / "missing"], "--browser"),
            ([self.root / "nope.html"], "not a file"),
            ([self.root], "index.html"),
            ([ROOT / "README.md"], ".html"),
            (["ftp://example.com/x.html"], "http(s)"),
            ([page, "--shot", self.root / "a.txt"], ".png"),
            ([page, "--shot", self.root / "no-parent" / "a.png"], "parent"),
        )
        for argv, message in cases:
            with self.subTest(argv=argv):
                self.refused(argv, message)

    def test_shot_to_existing_path_or_link_refused(self):
        existing = self.root / "taken.png"
        existing.write_bytes(b"x")
        self.refused([str(CLEAN), "--shot", existing], "new path")
        link = self.root / "link.png"
        link.symlink_to(existing)
        self.refused([str(CLEAN), "--shot", link], "symlink")
        self.assertEqual(existing.read_bytes(), b"x")

    def test_shot_path_that_appears_during_load_is_left_untouched(self):
        # The early check passes, then a file or a link is created while the
        # page loads; the write must refuse instead of replacing or following it.
        victim = self.root / "victim.txt"
        victim.write_bytes(b"victim bytes")
        for name in ("file", "symlink"):
            with self.subTest(planted=name):
                shot = self.root / f"shot-{name}.png"

                def plant(shot=shot, name=name):
                    if name == "file":
                        shot.write_bytes(b"planted bytes")
                    else:
                        shot.symlink_to(victim)

                with patch_modules(fake_playwright(plant)):
                    code, out, err = self.run_main(CLEAN, "--shot", shot)
                self.assertEqual(code, 2, err)
                self.assertEqual(out, "")
                self.assertIn("--shot", err)
                self.assertEqual(victim.read_bytes(), b"victim bytes")
                if name == "file":
                    self.assertEqual(shot.read_bytes(), b"planted bytes")
                else:
                    self.assertTrue(shot.is_symlink())

    @POSIX_ONLY
    def test_shot_parent_replaced_by_a_link_during_load_is_refused(self):
        folder = self.root / "out"
        folder.mkdir()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()

        def swap_parent():
            folder.rmdir()
            folder.symlink_to(elsewhere, target_is_directory=True)

        with patch_modules(fake_playwright(swap_parent)):
            code, _, err = self.run_main(CLEAN, "--shot", folder / "shot.png")
        self.assertEqual(code, 2, err)
        self.assertIn("symlink", err)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def swap_after_the_last_path_check(self, api, swap):
        """Patch the write's own path check so that `swap` runs right after it passed."""
        checked = api.safe_path

        def safe_path_then_swap(value):
            path = checked(value)
            swap()
            return path

        return mock.patch.object(api, "safe_path", safe_path_then_swap)

    @POSIX_ONLY
    def test_shot_directory_swapped_for_a_link_after_the_last_check_is_refused(self):
        # The path check and the create are two steps. A directory above the
        # file that becomes a link between them must not move the write.
        for depth in ("parent", "grandparent"):
            with self.subTest(swapped=depth):
                api = helper_api()
                if not api.can_hold_directory():
                    self.skipTest("this platform cannot create a file inside a held directory")
                top = self.root / f"out-{depth}"
                folder = top / "inner" if depth == "grandparent" else top
                folder.mkdir(parents=True)
                elsewhere = self.root / f"elsewhere-{depth}"
                (elsewhere / "inner").mkdir(parents=True)

                def swap(top=top, folder=folder, elsewhere=elsewhere):
                    if folder != top:
                        folder.rmdir()
                    top.rmdir()
                    top.symlink_to(elsewhere, target_is_directory=True)

                with self.swap_after_the_last_path_check(api, swap), self.assertRaises(api.RunError) as refused:
                    api.write_new_file(folder / "shot.png", b"bytes")
                self.assertIn("symlink", str(refused.exception))
                self.assertEqual([p for p in elsewhere.rglob("*") if p.is_file()], [])

    def test_shot_write_failure_leaves_no_partial_file(self):
        api = helper_api()
        shot = self.root / "shot.png"

        def failing_fdopen(fd, *_, **__):
            os.close(fd)
            raise OSError(28, "No space left on device")

        with mock.patch.object(api.os, "fdopen", failing_fdopen):
            with self.assertRaises(api.RunError) as refused:
                api.write_new_file(shot, b"bytes")
        self.assertIn("could not be written", str(refused.exception))
        self.assertFalse(os.path.lexists(shot))

    def test_shot_is_written_where_a_directory_cannot_be_held(self):
        # Windows has no directory-relative create; the second check and the
        # exclusive create still write a new file and refuse an existing one.
        api = helper_api()
        shot = self.root / "shot.png"
        with mock.patch.object(api, "can_hold_directory", lambda: False):
            self.assertEqual(api.write_new_file(shot, b"bytes"), shot)
            self.assertEqual(shot.read_bytes(), b"bytes")
            with self.assertRaises(api.RunError):
                api.write_new_file(shot, b"other")
        self.assertEqual(shot.read_bytes(), b"bytes")

    @POSIX_ONLY
    def test_unsearchable_directory_is_refused_not_crashed(self):
        if os.geteuid() == 0:
            self.skipTest("root can search every directory")
        locked = self.root / "locked"
        (locked / "inner").mkdir(parents=True)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        self.refused([CLEAN, "--shot", locked / "inner" / "shot.png"], "path could not be checked")

    @POSIX_ONLY
    def test_unsearchable_directory_is_refused_when_is_symlink_swallows_errors(self):
        # Python 3.14's Path.is_symlink() returns False instead of raising, so the
        # refusal must not depend on it raising; pin that on every Python.
        if os.geteuid() == 0:
            self.skipTest("root can search every directory")
        api = helper_api()
        locked = self.root / "locked"
        (locked / "inner").mkdir(parents=True)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        with mock.patch.object(Path, "is_symlink", lambda self: False), \
                self.assertRaisesRegex(ValueError, "path could not be checked"):
            api.safe_path(locked / "inner" / "shot.png")

    @POSIX_ONLY
    def test_directory_walk_keeps_one_descriptor_and_none_when_refused(self):
        api = helper_api()
        live = set()  # descriptor numbers are reused, so track what is open now
        real_open, real_close = os.open, os.close

        def tracking_open(*args, **kwargs):
            fd = real_open(*args, **kwargs)
            live.add(fd)
            return fd

        def tracking_close(fd):
            live.discard(fd)
            real_close(fd)

        def walk(path):
            with mock.patch.object(api.os, "open", tracking_open), \
                    mock.patch.object(api.os, "close", tracking_close):
                return api.open_directory_without_links(path)

        top = self.root.resolve()
        deep = top / "a" / "b"
        deep.mkdir(parents=True)
        held = walk(deep)
        self.addCleanup(real_close, held)
        self.assertEqual(live, {held})
        self.assertTrue(os.path.samestat(os.fstat(held), os.stat(deep)))

        live.clear()
        (top / "a" / "link").symlink_to(deep)
        with self.assertRaises(OSError):
            walk(top / "a" / "link" / "below")
        self.assertEqual(live, set())

    @POSIX_ONLY
    def test_directory_walk_interrupted_before_any_statement_leaves_no_descriptor(self):
        api = helper_api()
        walk_code = api.open_directory_without_links.__code__
        source, first_line = inspect.getsourcelines(api.open_directory_without_links)
        returns = [first_line + node.lineno - 1
                   for node in ast.walk(ast.parse(textwrap.dedent("".join(source))))
                   if isinstance(node, ast.Return)]
        self.assertEqual(len(returns), 1)
        live = set()
        real_open, real_close = os.open, os.close

        def tracking_open(*args, **kwargs):
            fd = real_open(*args, **kwargs)
            live.add(fd)
            return fd

        def tracking_close(fd):
            live.discard(fd)
            real_close(fd)

        deep = self.root.resolve() / "a" / "b"
        deep.mkdir(parents=True)

        def walk(stop_at=None):
            """Run the walk, raising KeyboardInterrupt just before its `stop_at`-th statement."""
            seen = []

            def local(frame, event, arg):
                if event == "line":
                    seen.append(frame.f_lineno)
                    if len(seen) - 1 == stop_at:
                        raise KeyboardInterrupt
                return local

            def tracer(frame, event, arg):
                return local if frame.f_code is walk_code else None

            previous = sys.gettrace()
            with mock.patch.object(api.os, "open", tracking_open), \
                    mock.patch.object(api.os, "close", tracking_close):
                sys.settrace(tracer)
                try:
                    return api.open_directory_without_links(deep), seen
                finally:
                    sys.settrace(previous)

        held, lines = walk()
        real_close(held)
        live.clear()
        # Every statement up to and including the one that hands the descriptor
        # back. An interrupt that lands in the cleanup after it, or inside a
        # statement, can still drop one descriptor; that is not covered here.
        last = max(index for index, line in enumerate(lines) if line == returns[0])
        self.assertGreater(len(set(lines[:last + 1])), 6, lines)
        for stop_at in range(last + 1):
            with self.subTest(statement=stop_at, line=lines[stop_at] - first_line):
                # Whatever this pass left open is closed before it is judged, so
                # one leak is one failure and nothing stays open after the test.
                left = None
                try:
                    with self.assertRaises(KeyboardInterrupt):
                        walk(stop_at)
                    left = set(live)
                finally:
                    for descriptor in live:
                        real_close(descriptor)
                    live.clear()
                self.assertEqual(left, set())

    def test_shot_is_written_once_when_the_path_stays_new(self):
        shot = self.root / "shot.png"
        with patch_modules(fake_playwright(lambda: None)):
            code, out, err = self.run_main(CLEAN, "--shot", shot)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["shot"], str(shot))
        self.assertEqual(shot.read_bytes(), b"\x89PNG fake shot")

    def test_symlinked_target_refused(self):
        link = self.root / "page.html"
        link.symlink_to(CLEAN)
        self.refused([link], "symlink")

    def test_missing_playwright_is_a_clear_exit_2(self):
        code = (
            "import sys, importlib.util\n"
            "sys.modules['playwright'] = None\n"
            "sys.modules['playwright.sync_api'] = None\n"
            f"spec = importlib.util.spec_from_file_location('pc', {str(SCRIPT)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            f"raise SystemExit(m.main([{str(CLEAN)!r}]))\n")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("pip install playwright", result.stderr)
        self.assertIn("playwright install chromium", result.stderr)

    def test_only_macos_system_aliases_are_trusted(self):
        api = helper_api()
        assert_only_system_aliases_trusted(self, api.safe_path, api.system_alias, self.root,
                                           "symlink paths", traversal="path traversal")

    @POSIX_ONLY
    def test_a_trusted_alias_does_not_exempt_a_link_below_it(self):
        assert_alias_does_not_exempt_links_below(self, helper_api().safe_path, "symlink paths")


class PureHelperTests(unittest.TestCase):
    def test_overflow_is_measured_against_the_requested_width(self):
        api = helper_api()
        self.assertEqual(api.overflow_px(520, 390), 130)
        self.assertEqual(api.overflow_px(390, 390), 0)
        self.assertEqual(api.overflow_px(300, 390), 0)
        self.assertEqual(api.overflow_px(390.5, 390), 0.5)

    def test_finding_counts_everything_and_lists_a_bounded_few(self):
        api = helper_api()
        examples = [{"path": f"b{i}"} for i in range(25)]
        result = api.finding(25, examples)
        self.assertEqual(result["count"], 25)
        self.assertEqual(len(result["first"]), 20)
        # The count is the page's total, not the length of the example list.
        self.assertEqual(api.finding(7000, examples[:1]), {"count": 7000, "first": examples[:1]})
        self.assertEqual(api.finding(0, []), {"count": 0, "first": []})

    def test_report_counts_come_from_the_page_totals(self):
        # A page with 5001 targets and 5001 fields where only the last of each
        # is undersized: the page script returns totals over all of them and one
        # example each, and the report must carry those totals unchanged.
        api = helper_api()
        args = api.parser().parse_args([str(CLEAN)])
        plan = api.validate(args)
        raw = {"viewport_meta": None, "scroll_width": 390, "client_width": 390, "inner_width": 390,
               "document_height": 844, "past_right": [{"path": "p", "right": 400}] * 20,
               "past_right_total": 5001, "data_selector": ".row", "first_data_y": 120,
               "first_action_y": 200, "targets_total": 5001, "small_targets_total": 1,
               "small_targets": [{"path": "b5000", "width": 43, "height": 44}], "fields_total": 5001,
               "small_inputs_total": 1, "small_inputs": [{"path": "i5000", "font_px": 15}], "measure": []}
        report = api.build_report(args, plan, api.emulation(args), raw, [])
        self.assertEqual((report["small_targets"]["count"], report["small_targets"]["checked"]), (1, 5001))
        self.assertEqual((report["small_inputs"]["count"], report["small_inputs"]["checked"]), (1, 5001))
        self.assertEqual(report["elements_past_right_edge"]["count"], 5001)
        self.assertEqual(len(report["elements_past_right_edge"]["first"]), 20)

    def test_only_text_entry_controls_are_font_checked(self):
        api = helper_api()
        for name, kind in (("textarea", ""), ("select", ""), ("input", ""), ("input", "text"),
                           ("input", "search"), ("input", "email"), ("input", "number"), ("input", "date")):
            self.assertTrue(api.is_text_entry(name, kind), (name, kind))
        for kind in ("checkbox", "radio", "button", "submit", "reset", "file", "image", "range",
                     "color", "hidden", "RADIO"):
            self.assertFalse(api.is_text_entry("input", kind), kind)
        self.assertIn("opts.non_text_types", api.PAGE_SCRIPT)

    def test_first_action_must_reach_into_the_document_area(self):
        api = helper_api()
        self.assertTrue(api.in_document_area(bottom=48, right=120))
        self.assertFalse(api.in_document_area(bottom=-60, right=120))  # skip link parked above
        self.assertFalse(api.in_document_area(bottom=48, right=-1))    # parked left of the page
        self.assertFalse(api.in_document_area(bottom=0, right=120))
        self.assertIn("firstOnPage(opts.action_selector)", api.PAGE_SCRIPT)
        # A control fixed to the viewport is judged by its viewport box, not by box plus scroll.
        self.assertIn("if (fixedToViewport(el)) return r.bottom > 0 && r.right > 0;", api.PAGE_SCRIPT)
        # `position: fixed` under a containing ancestor is not fixed to the viewport.
        self.assertIn("const holder = offsetParentOf(node);", api.PAGE_SCRIPT)
        self.assertIn("if (!holder) return true;", api.PAGE_SCRIPT)

    def test_start_side_follows_the_principal_writing_mode(self):
        api = helper_api()
        self.assertFalse(api.starts_at_right("horizontal-tb", "ltr"))
        self.assertTrue(api.starts_at_right("horizontal-tb", "rtl"))
        self.assertTrue(api.starts_at_right("vertical-rl", "ltr"))
        self.assertTrue(api.starts_at_right("sideways-rl", "ltr"))
        self.assertFalse(api.starts_at_right("vertical-lr", "rtl"))
        # The page script reads the start side from <body>, not from <html>.
        self.assertIn("getComputedStyle(pageBody || pageRoot)", api.PAGE_SCRIPT)

    def test_both_start_sides_keep_the_geometric_first_action_test(self):
        api = helper_api()
        self.assertIn("out.first_action_y = top(firstOnPage(opts.action_selector));", api.PAGE_SCRIPT)
        for absent in ("firstFromRight", "tapLands", "elementFromPoint", "IntersectionObserver",
                       "scrollTo", "scrollBy", "scrollIntoView"):
            self.assertNotIn(absent, api.PAGE_SCRIPT)

    def test_past_edge_note_names_the_left_side_on_a_right_start_page(self):
        api = helper_api()
        args = api.parser().parse_args([str(CLEAN)])
        plan = api.validate(args)
        raw = {"viewport_meta": None, "scroll_width": 520, "client_width": 390, "inner_width": 520,
               "document_height": 844, "past_right": [{"path": "div", "left": -130}], "past_right_total": 1,
               "data_selector": ".row", "first_data_y": None, "first_action_y": 50, "targets_total": 0,
               "small_targets_total": 0, "small_targets": [], "fields_total": 0, "small_inputs_total": 0,
               "small_inputs": [], "measure": [], "start_right": True}
        report = api.build_report(args, plan, api.emulation(args), raw, [])
        self.assertEqual(report["horizontal_overflow_px"], 130)
        self.assertEqual(report["elements_past_right_edge"]["note"], api.PAST_LEFT_EDGE_NOTE)
        self.assertIn("left edge", api.PAST_LEFT_EDGE_NOTE)
        raw["start_right"] = False
        report = api.build_report(args, plan, api.emulation(args), raw, [])
        self.assertEqual(report["elements_past_right_edge"]["note"], api.PAST_EDGE_NOTE)

    def test_page_script_takes_thresholds_and_list_limit_as_arguments(self):
        api = helper_api()
        for name in ("opts.min_target_px", "opts.min_input_font_px", "opts.list_limit"):
            self.assertIn(name, api.PAGE_SCRIPT)
        self.assertNotIn("raw_limit", api.PAGE_SCRIPT)

    def test_measure_list_splits_at_the_top_level(self):
        api = helper_api()
        self.assertEqual(api.split_selectors("header, .a:is(.b, .c) ,[x='1,2']"),
                         ["header", ".a:is(.b, .c)", "[x='1,2']"])

    def test_emulation_flags(self):
        api = helper_api()
        phone = api.emulation(api.parser().parse_args(["x"]))
        self.assertEqual((phone["width"], phone["height"], phone["device_scale_factor"]), (390, 844, 3))
        self.assertTrue(phone["mobile"] and phone["touch"] and phone["user_agent"])
        desk = api.emulation(api.parser().parse_args(["x", "--desktop"]))
        self.assertEqual((desk["width"], desk["height"]), (1440, 900))
        self.assertFalse(desk["mobile"] or desk["touch"])
        self.assertIsNone(desk["user_agent"])
        wide = api.emulation(api.parser().parse_args(["x", "--width", "320", "--height", "600"]))
        self.assertEqual((wide["width"], wide["height"]), (320, 600))


class ResourceTests(unittest.TestCase):
    def test_manifest_digests_match_bytes(self):
        from omh.skills import frontend_support as support
        manifest = json.loads((TOOLKIT / "upstream-manifest.json").read_text())
        self.assertEqual(manifest["schema"], "omh_frontend_toolkit_provenance/v1")
        self.assertEqual(set(manifest["files"]), set(support.TOOLKIT_RESOURCES) - {"upstream-manifest.json"})
        for name, entry in manifest["files"].items():
            digest = hashlib.sha256((TOOLKIT / name).read_bytes()).hexdigest()
            self.assertEqual(entry["local_sha256"], digest, name)
            self.assertEqual(entry["source_sha256"], digest, name)
            self.assertEqual(entry["classification"], "original_omh")
            self.assertEqual(entry["upstream"], [])
        self.assertEqual(support.frontend_toolkit_provenance_manifest()["files"], manifest["files"])

    def test_every_file_on_disk_is_a_declared_resource(self):
        from omh.skills import frontend_support as support
        on_disk = {p.relative_to(TOOLKIT).as_posix() for p in TOOLKIT.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts}
        self.assertEqual(on_disk, set(support.TOOLKIT_RESOURCES))

    def test_support_templates_validate(self):
        from omh.skills import frontend_support as support
        templates = support.frontend_toolkit_support_templates()
        self.assertEqual({t.relative_path for t in templates},
                         {"toolkit/" + p for p in support.TOOLKIT_RESOURCES})
        self.assertEqual({t.skill_name for t in templates}, {"frontend"})

    def test_registered_in_the_builtin_support_inventory(self):
        from omh.skills.support_files import builtin_skill_support_templates
        paths = {t.relative_path for t in builtin_skill_support_templates() if t.skill_name == "frontend"}
        self.assertIn("toolkit/scripts/phone_check.py", paths)

    def test_registered_in_package_data_and_gitattributes(self):
        pyproject = (ROOT / "pyproject.toml").read_text()
        attributes = (ROOT / ".gitattributes").read_text()
        for line in ("src/skills/frontend_toolkit/** text eol=lf",
                     "skills/omh-frontend/toolkit/** text eol=lf",
                     "agent-skills/omh-frontend/toolkit/** text eol=lf"):
            self.assertIn(line, attributes)
        from omh.skills.frontend_support import TOOLKIT_RESOURCES
        self.assertEqual([name for name in TOOLKIT_RESOURCES if f'"frontend_toolkit/{name}"' not in pyproject], [])


@unittest.skipUnless(browser_available(), "Playwright with a launchable Chromium is not available")
class BrowserTests(Fixture):
    def measure(self, page, *extra):
        code, out, err = self.run_main(page, *extra)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_overflow_fixture(self):
        report = self.measure(OVERFLOW, "--data", ".row", "--measure", "header,.wide")
        self.assertEqual(report["schema"], "omh_phone_check/v1")
        self.assertEqual(report["emulation"]["mobile"], True)
        self.assertEqual(report["emulation"]["touch"], True)
        self.assertEqual(report["viewport"], {"width": 390, "height": 844, "device_scale_factor": 3})
        self.assertEqual(report["horizontal_overflow_px"], 130)
        self.assertEqual(report["elements_past_right_edge"]["count"], 1)
        self.assertEqual(report["first_data_y"], 600)
        self.assertEqual(report["small_targets"]["count"], 1)
        self.assertEqual(report["small_inputs"]["count"], 1)
        self.assertEqual([m["height_px"] for m in report["measure"]], [600, 40])
        self.assertEqual(report["console_errors"], [])

    def test_clean_fixture(self):
        report = self.measure(CLEAN, "--data", ".row")
        self.assertEqual(report["horizontal_overflow_px"], 0)
        self.assertEqual(report["elements_past_right_edge"]["count"], 0)
        self.assertEqual(report["first_data_y"], 120)
        self.assertEqual(report["small_targets"]["count"], 0)
        self.assertEqual(report["small_inputs"]["count"], 0)

    def test_data_guess_and_not_found_hint(self):
        self.assertEqual(self.measure(CLEAN)["first_data_y"], 120)
        page = self.root / "empty.html"
        page.write_text("<!doctype html><title>t</title><p>no rows</p>")
        report = self.measure(page)
        self.assertEqual(report["first_data_y"], "not_found")
        self.assertIn("--data", report["first_data_hint"])

    def test_desktop_flag_drops_emulation(self):
        report = self.measure(CLEAN, "--desktop")
        self.assertEqual((report["viewport"]["width"], report["viewport"]["height"]), (1440, 900))
        self.assertEqual((report["emulation"]["mobile"], report["emulation"]["touch"]), (False, False))

    def test_console_and_page_errors_reported(self):
        page = self.root / "errors.html"
        page.write_text("<!doctype html><title>t</title><script>console.error('boom');"
                        "setTimeout(() => { throw new Error('late'); }, 0);</script>")
        sources = {e["source"] for e in self.measure(page)["console_errors"]}
        self.assertEqual(sources, {"console", "pageerror"})

    def test_shot_is_first_viewport_only(self):
        shot = self.root / "shot.png"
        self.measure(OVERFLOW, "--shot", shot, "--scroll", "200")
        data = shot.read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        self.assertEqual((width, height), (390 * 3, 844 * 3))

    def test_counts_cover_every_element_past_a_few_thousand(self):
        # 5001 targets and 5001 fields; only the last of each is undersized.
        # Every other button is exactly 44 px, the boundary that is not small.
        buttons = "".join('<button style="width:44px;height:44px">b</button>' for _ in range(5000))
        buttons += '<button style="width:43px;height:44px">last</button>'
        fields = "".join('<input style="height:48px;font-size:16px">' for _ in range(5000))
        fields += '<input style="height:48px;font-size:15px">'
        wide = "".join('<div style="width:500px;height:2px"></div>' for _ in range(25))
        page = self.root / "many.html"
        page.write_text('<!doctype html><meta name="viewport" content="width=device-width">'
                        f'<style>body{{margin:0}} button,input{{display:block}}</style>{buttons}{fields}{wide}')
        report = self.measure(page, "--timeout", "120")
        self.assertEqual(report["small_targets"]["checked"], 10002)
        self.assertEqual(report["small_targets"]["count"], 1)
        self.assertEqual(report["small_targets"]["first"][0]["width"], 43)
        self.assertEqual(report["small_inputs"]["checked"], 5001)
        self.assertEqual(report["small_inputs"]["count"], 1)
        self.assertEqual(report["small_inputs"]["first"][0]["font_px"], 15)
        self.assertEqual(report["elements_past_right_edge"]["count"], 25)
        self.assertEqual(len(report["elements_past_right_edge"]["first"]), 20)

    def test_choice_controls_are_not_font_checked(self):
        page = self.root / "choices.html"
        page.write_text('<!doctype html><meta name="viewport" content="width=device-width"><style>'
                        'input{font-size:13.3px;width:48px;height:48px}</style>'
                        + '<input type="radio" name="r">' * 6
                        + '<input type="checkbox"><input type="range"><input type="text">')
        report = self.measure(page)
        self.assertEqual(report["small_inputs"]["checked"], 1)
        self.assertEqual(report["small_inputs"]["count"], 1)
        self.assertEqual(report["small_inputs"]["first"][0]["font_px"], 13.3)

    def test_skip_link_parked_above_the_page_is_not_the_first_action(self):
        page = self.root / "skip.html"
        page.write_text('<!doctype html><meta name="viewport" content="width=device-width"><style>'
                        'body{margin:0} .skip{position:absolute;top:-100px;left:0}'
                        ' main{padding-top:150px}</style>'
                        '<a class="skip" href="#main">Skip to content</a>'
                        '<main id="main"><a href="/start" style="display:block;height:48px">Start</a></main>')
        self.assertEqual(self.measure(page)["first_action_y"], 150)

    def scrolled_page(self, name, fixed_top):
        # The page scrolls itself by 200 px before it is measured, and carries
        # one control fixed to the viewport at `fixed_top`.
        page = self.root / name
        page.write_text('<!doctype html><meta name="viewport" content="width=device-width"><style>'
                        'body{margin:0;min-height:3000px} main{padding-top:150px}'
                        f' .pinned{{position:fixed;top:{fixed_top}px;left:0;display:block;height:48px}}</style>'
                        '<a class="pinned" href="#main">Pinned</a>'
                        '<main id="main"><a href="/start" style="display:block;height:48px">Start</a></main>'
                        '<script>window.scrollTo(0, 200)</script>')
        return page

    def test_fixed_control_parked_above_the_screen_stays_skipped_after_scroll(self):
        # Fixed at -100 px its box is above the screen at every scroll position;
        # adding the scroll offset would report it at 100 instead of skipping it.
        report = self.measure(self.scrolled_page("parked.html", -100))
        self.assertEqual(report["first_action_y"], 150)

    def test_fixed_control_on_screen_is_placed_by_its_viewport_box(self):
        report = self.measure(self.scrolled_page("pinned.html", 20))
        self.assertEqual(report["first_action_y"], 20)

    def contained_page(self, name, containing, fixed_top):
        # A `position: fixed` control under an ancestor that makes its own
        # containing block is fixed to that ancestor and scrolls with the page.
        page = self.root / name
        page.write_text('<!doctype html><meta name="viewport" content="width=device-width"><style>'
                        'body{margin:0;height:2500px} a,button{display:block;width:120px;height:48px}'
                        ' #real{position:absolute;top:150px}</style>'
                        f'<div style="position:absolute;top:0;left:0;width:200px;{containing}">'
                        f'<button style="position:fixed;top:{fixed_top}px">In the page</button></div>'
                        '<button id="real">Real</button>'
                        '<script>addEventListener("load", () => scrollTo(0, 200))</script>')
        return page

    def test_fixed_under_a_containing_ancestor_is_a_page_control(self):
        # Scrolled by 200 px, the control sits at document y 20 (viewport -180).
        # It is reachable by scrolling back, so it is the first action, at 20;
        # read as fixed to the viewport it was skipped and 150 was reported.
        for name, containing in (("transform", "transform:translateZ(0)"), ("filter", "filter:blur(0px)"),
                                 ("contain", "contain:paint"), ("will-change", "will-change:transform")):
            with self.subTest(containing=name):
                report = self.measure(self.contained_page(f"contained-{name}.html", containing, 20))
                self.assertEqual(report["first_action_y"], 20)

    def test_fixed_under_a_containing_ancestor_is_placed_in_page_px(self):
        # At 350 px inside the ancestor the control is at document y 350
        # (viewport 150 after the scroll); read as fixed to the viewport it
        # was reported at its viewport position.
        page = self.contained_page("contained-low.html", "transform:translateZ(0)", 350)
        report = self.measure(page, "--data", "div > button")
        self.assertEqual(report["first_action_y"], 350)
        self.assertEqual(report["first_data_y"], 350)

    def test_fixed_ancestor_inside_a_containing_ancestor_is_followed_to_the_top(self):
        # The control's own fixed ancestor is fixed to a transformed box, and
        # that box is fixed to the viewport: the control does not scroll.
        page = self.root / "nested.html"
        page.write_text('<!doctype html><meta name="viewport" content="width=device-width"><style>'
                        'body{margin:0;height:2500px} a{display:block;width:120px;height:48px}</style>'
                        '<div style="position:fixed;top:30px;left:0;transform:translateZ(0)">'
                        '<div style="position:fixed;top:10px;left:0"><a href="#x">Pinned</a></div></div>'
                        '<script>addEventListener("load", () => scrollTo(0, 200))</script>')
        self.assertEqual(self.measure(page)["first_action_y"], 40)

    def page(self, name, root_attrs, style, body):
        path = self.root / name
        path.write_text(f'<html {root_attrs}><head><meta name="viewport" content="width=device-width,'
                        'initial-scale=1"><style>body{margin:0;height:2000px} a,button{display:block;'
                        f'width:120px;height:48px;box-sizing:border-box}} {style}</style></head>{body}</html>')
        return path

    def left_overflow_page(self, name, root_attrs='dir="rtl"', body_attrs="", first="right:400px",
                           scroll=""):
        # A 520 px absolutely placed row on a page that starts at the right
        # overflows 130 px to the left; Chromium starts it at scrollX -130.
        # `#first` at right 400 px sits inside that left overflow at y 50.
        script = f'<script>addEventListener("load", () => scrollTo({scroll}))</script>' if scroll else ""
        return self.page(name, root_attrs,
                         ".wide{position:absolute;top:0;right:0;width:520px;height:10px}"
                         f" #first{{position:absolute;top:50px;{first}}}"
                         " #real{position:absolute;top:300px;right:0}",
                         f'<body {body_attrs}><div class="wide"></div><button id="first">first</button>'
                         f'<button id="real">real</button>{script}</body>')

    def test_rtl_page_overflowing_left_is_measured_where_the_reader_pans(self):
        # Overflow is corrected (the root used to report 0), but first_action_y
        # deliberately keeps the original geometric edge test. The control
        # wholly in the left overflow stays skipped even when on screen.
        cases = (("plain", "right:400px", "", 300), ("scrolled", "right:400px", "-130, 200", 300),
                 ("visible-first", "right:0", "-130, 200", 50))
        for label, first, scroll, action in cases:
            with self.subTest(case=label):
                report = self.measure(self.left_overflow_page(f"rtl-{label}.html", first=first, scroll=scroll),
                                      "--data", "#first")
                self.assertEqual(report["first_action_y"], action)
                self.assertEqual(report["first_data_y"], 50)
                self.assertEqual(report["horizontal_overflow_px"], 130)
                past = report["elements_past_right_edge"]
                self.assertIn({"path": "body > div", "left": -130}, past["first"])
                self.assertIn("left edge", past["note"])

    def test_the_start_side_is_read_from_body(self):
        # <body dir="rtl"> and body{direction:rtl} start at the right while
        # <html> still computes ltr; <html dir="rtl"><body dir="ltr"> starts at
        # the left and is measured exactly as a left-to-right page.
        for label, root, body in (("body-dir", "", 'dir="rtl"'), ("body-css", "", 'style="direction:rtl"')):
            with self.subTest(case=label):
                report = self.measure(self.left_overflow_page(f"{label}.html", root, body))
                self.assertEqual((report["first_action_y"], report["horizontal_overflow_px"]), (300, 130))
        ltr_body = self.page("ltr-body.html", 'dir="rtl"',
                             ".wide{position:absolute;top:0;left:0;width:520px;height:10px}"
                             " #first{position:absolute;top:50px;left:400px}",
                             '<body dir="ltr"><div class="wide"></div><button id="first">first</button></body>')
        report = self.measure(ltr_body)
        self.assertEqual((report["first_action_y"], report["horizontal_overflow_px"]), (50, 0))
        self.assertEqual(report["elements_past_right_edge"]["first"][0], {"path": "body > div", "right": 520})

    def test_rtl_control_parked_past_the_right_edge_is_still_counted(self):
        # An RTL page cannot scroll past its right edge, so a link parked
        # 200 px beyond it is off the page, and the button at 150 is what the
        # reader meets. The edge test counts the link, as it did before this
        # script read right-start pages, and a control that test counts is
        # never dropped: a stated limit, with or without a left overflow.
        parked = "#parked{position:absolute;top:20px;right:-200px} #real{position:absolute;top:150px;right:0}"
        body = '<a id="parked" href="#">Parked</a><button id="real">real</button>'
        wide = '<div style="position:absolute;top:0;right:0;width:520px;height:10px"></div>'
        for label, extra in (("no-overflow", ""), ("left-overflow", wide)):
            with self.subTest(case=label):
                report = self.measure(self.page(f"parked-{label}.html", 'dir="rtl"', parked, extra + body))
                self.assertEqual(report["first_action_y"], 20)

    def test_rtl_scrolled_page_keeps_the_fixed_skip_link_skipped(self):
        # Scrolled down 200 px: a fixed skip link parked above stays skipped.
        # The left-overflow control is skipped by the unchanged geometric test;
        # the fallback at 600 is first, not the control visible at 250.
        page = self.page("rtl-fixed.html", 'dir="rtl"',
                         ".wide{position:absolute;top:0;right:0;width:520px;height:10px}"
                         " #skip{position:fixed;top:-100px;right:0} #pinned{position:fixed;top:400px;left:0}"
                         " #first{position:absolute;top:250px;right:400px}"
                         " #real{position:absolute;top:600px;right:0}",
                         '<div class="wide"></div><a id="skip" href="#">Skip</a>'
                         '<button id="pinned">left of the screen</button><button id="first">first</button>'
                         '<button id="real">real</button>'
                         '<script>addEventListener("load", () => scrollTo(0, 200))</script>')
        report = self.measure(page)
        self.assertEqual(report["first_action_y"], 600)
        self.assertEqual(report["horizontal_overflow_px"], 130)

    def test_vertical_rl_page_starts_at_the_right(self):
        # Vertical-rl text starts at the right edge: its overflow is measured
        # on the left. The only control lies in that overflow and stays skipped
        # by the original geometric first_action_y test.
        page = self.page("vertical.html", 'style="writing-mode:vertical-rl"',
                         "body{height:auto} .wide{width:520px;height:10px}",
                         '<div class="wide"></div><button id="first">first</button>')
        report = self.measure(page)
        self.assertEqual(report["first_action_y"], "not_found")
        self.assertEqual(report["horizontal_overflow_px"], 250)

    def parked_left_page(self, name, style, body):
        # Standards mode, right-to-left: a skip link parked at left:-9999px,
        # y 20, the way a left-to-right site hides one, and the control the
        # reader meets first at y 300.
        path = self.root / name
        path.write_text('<!doctype html><html dir="rtl"><head><meta name="viewport" content="width=device-width,'
                        'initial-scale=1"><style>body{margin:0;height:2000px} a,button{display:block;'
                        'width:120px;height:48px;box-sizing:border-box}'
                        ' #skip{position:absolute;top:20px;left:-9999px} #real{position:absolute;top:300px;right:0}'
                        f' {style}</style></head><body>{body}<button id="real">real</button></body></html>')
        return path

    def test_rtl_link_parked_left_inside_a_clipping_box_is_not_the_first_action(self):
        # No scroll or pan shows a link clipped away by its container, so the
        # reachable button at 300 is first; counting every box left of the
        # start edge reported the link at 20. The same link in a box the
        # reader can scroll needs that scroll first: it is not on screen as
        # the page loads and is not counted either, a stated limit.
        box = ".box{position:absolute;top:0;right:0;width:390px;height:100px;overflow-x:%s}"
        body = '<div class="box"><a id="skip" href="#">Skip</a></div>'
        for overflow, expected in (("hidden", 300), ("auto", 300)):
            with self.subTest(overflow=overflow):
                report = self.measure(self.parked_left_page(f"box-{overflow}.html", box % overflow, body))
                self.assertEqual(report["first_action_y"], expected)
                self.assertEqual(report["horizontal_overflow_px"], 0)

    def test_rtl_link_parked_left_of_a_held_viewport_is_not_the_first_action(self):
        # With overflow-x hidden on the root the pan stops 1170 px out, far
        # short of the link. Without it the same link is 9999 px of real left
        # overflow the reader can pan to, but it is not on screen as the page
        # loads, so it is not counted: a stated limit.
        body = '<a id="skip" href="#">Skip</a>'
        for label, style, expected in (("held", "html,body{overflow-x:hidden}", 300), ("open", "", 300)):
            with self.subTest(viewport=label):
                report = self.measure(self.parked_left_page(f"viewport-{label}.html", style, body))
                self.assertEqual(report["first_action_y"], expected)

    def test_rtl_left_overflow_keeps_the_edge_test_beside_a_clipped_link(self):
        # One page with both: both links wholly in the left overflow stay
        # skipped. Overflow is 130; first_action_y keeps the fallback at 300.
        page = self.parked_left_page(
            "both.html",
            ".box{position:absolute;top:0;right:0;width:390px;height:100px;overflow:hidden}"
            " .wide{position:absolute;top:0;right:0;width:520px;height:10px}"
            " #first{position:absolute;top:50px;right:400px}",
            '<div class="wide"></div><div class="box"><a id="skip" href="#">Skip</a></div>'
            '<button id="first">first</button>')
        report = self.measure(page)
        self.assertEqual(report["first_action_y"], 300)
        self.assertEqual(report["horizontal_overflow_px"], 130)

    def test_rtl_link_the_browser_has_not_rendered_yet_counts_when_scrolling_reaches_it(self):
        # `content-visibility: auto` leaves off-screen content unrendered.
        # Scrolling down renders the link at 5000; the edge test counts it, so
        # it is the first action. A link parked far left inside such a box is
        # skipped by the edge test and no tap lands on it: the button at 300
        # is first. The same box inside a container that clips it away is
        # never rendered, but its link passes the edge test and is counted at
        # 5000, as before this script read right-start pages: a stated limit.
        lazy = ('<div style="position:absolute;top:5000px;right:0;width:300px;height:200px;'
                'content-visibility:auto"><a id="first" href="#"%s>first</a></div>')
        clip = '<div style="position:absolute;top:0;right:0;width:390px;height:100px;overflow:hidden">%s</div>'
        parked = ' style="position:absolute;left:-9999px"'
        # A box with `overflow-clip-margin` paints past its own edge: the box
        # lies off the page to the right, its link 500 px to its left is on it.
        past_edge = ('<div style="position:absolute;top:5000px;right:-500px;width:300px;height:200px;'
                     'content-visibility:auto;overflow-clip-margin:1000px">'
                     '<a id="first" href="#" style="position:absolute;left:-500px;top:0">first</a></div>')
        cases = (("reachable", lazy % "", 5000), ("clipped", clip % (lazy % ""), 5000),
                 ("parked-left", lazy % parked, 300), ("painted-past-the-box", past_edge, 5000))
        for label, body, expected in cases:
            with self.subTest(lazy=label):
                report = self.measure(self.parked_left_page(f"lazy-{label}.html", "", body))
                self.assertEqual(report["first_action_y"], expected)

    def test_rtl_link_inside_a_scroll_box_is_read_by_the_edge_test_alone(self):
        # Whether a scroll box can bring its link into view is not inferred:
        # which way a box scrolls depends on its writing mode, direction and
        # flex flow, and every rule that read those met a box it got wrong.
        # A link in a box is counted where the edge test counts it and
        # nowhere else, as before this script read right-start pages. So a
        # link the reader scrolls a reversed line to is found above the
        # scrollport (152) and missed left of it (300, where a reader gets
        # 500), and a link parked on the side a box cannot scroll toward is
        # counted (800 and 500, where a reader gets 300). Stated limits.
        box = "position:absolute;top:500px;right:0;width:300px;height:100px;"
        tall = '<div style="height:400px;flex:none"></div>'
        wide = '<div style="width:600px;flex:none"></div>'
        link = '<a id="first" href="#" style="flex:none">first</a>'
        cases = (
            ("column-reverse", f'<div style="{box}overflow-y:auto;display:flex;flex-direction:column-reverse">'
                               f'{tall}{link}</div>', 152),
            ("column-reverse-below", f'<div style="{box}overflow-y:auto;display:flex;flex-direction:column-reverse">'
                                     '<div style="height:448px;flex:none"></div>'
                                     '<a id="first" href="#" style="position:absolute;top:300px;right:0">first</a></div>',
             800),
            ("row-reverse", f'<div dir="ltr" style="{box}overflow-x:auto;display:flex;flex-direction:row-reverse">'
                            f'{wide}{link}</div>', 300),
            ("row-left-parked", f'<div dir="ltr" style="{box}overflow-x:auto">'
                                '<a id="first" href="#" style="position:absolute;left:-200px;top:0">first</a>'
                                '<div style="width:720px;height:10px"></div></div>', 500),
            ("legacy-box-reverse", f'<div dir="ltr" style="{box}overflow:auto;display:-webkit-box;'
                                   '-webkit-box-direction:reverse"><div style="width:600px;height:20px"></div>'
                                   '<a id="first" href="#">first</a></div>', 300),
            ("vertical-lr", f'<div style="{box}overflow:auto;writing-mode:vertical-lr">'
                            '<div style="width:600px;height:50px"></div><a id="first" href="#">first</a></div>', 552),
        )
        for label, body, expected in cases:
            with self.subTest(box=label):
                report = self.measure(self.parked_left_page(f"reverse-{label}.html", "", body))
                self.assertEqual(report["first_action_y"], expected)

    def test_rtl_link_painted_left_of_a_page_that_does_not_scroll_there_is_skipped(self):
        # The box holds its layout (`content-visibility: auto`) and paints past
        # its edge, so its link is drawn left of page x 0 at y 100 while the page
        # stays 390 px wide: no pan reaches it, and the button at 300 is first.
        body = ('<div style="position:absolute;top:-500px;right:-500px;width:300px;height:200px;'
                'content-visibility:auto;overflow-clip-margin:1000px">'
                '<a id="first" href="#" style="position:absolute;left:-1000px;top:600px">first</a></div>')
        report = self.measure(self.parked_left_page("painted-left.html", "", body))
        self.assertEqual(report["horizontal_overflow_px"], 0)
        self.assertEqual(report["first_action_y"], 300)

    def no_scrolling_element_page(self, name, body, rules=""):
        # Quirks mode with `overflow-x: auto` on both <html> and <body>: the
        # browser reports no scrolling element. The root's scrollWidth then
        # stays at its client width however far the page pans, a zoom or a
        # width on the root moves its clientWidth, and <body> reports the
        # viewport's size as its own.
        path = self.root / name
        path.write_text('<html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'
                        f'html,body{{direction:rtl;overflow-x:auto}} body{{margin:0;height:2000px}} {rules}'
                        ' a,button{display:block;position:absolute;width:120px;height:48px}'
                        f' #real{{top:300px;right:0}}</style></head><body>{body}<button id="real">real</button>'
                        '</body></html>', encoding="utf-8")
        return path

    def test_rtl_page_with_no_scrolling_element_is_read_without_its_own_numbers(self):
        # Earlier reach rules trusted numbers such pages can report wrong.
        # These fixtures retain their pre-PR geometric edge answers; no
        # reachability is inferred from a fallback scrolling element.
        clipped = ('<div style="position:absolute;left:-500px;top:100px;width:120px;height:60px;overflow:hidden">'
                   '<a id="first" href="#" style="left:0;top:0;width:700px">first</a></div>')
        painted = ('<div style="position:absolute;left:0;top:100px;width:300px;height:200px;contain:layout">'
                   '<a id="first" href="#" style="left:-200px;top:0">first</a></div>')
        small = '<a id="first" href="#" style="top:100px;right:0;width:60px">first</a>'
        cases = [
            # The page loads panned 500 px left with the link on screen; the
            # root's scrollWidth of 390 put it out of range (300).
            ("on-screen", clipped, "", (), 100),
            ("on-screen-desktop", clipped, "", ("--desktop", "--width", "390"), 100),
            # A zoom on the root moves its clientWidth to 780 (150).
            ("zoomed-out-root", clipped, "html{zoom:.5}", (), 50),
            # A root 200 px wide: a link at the start edge lay past it (not_found).
            ("narrow-root", small, "html{width:200px}", (), 100),
            # <body> scrolls by itself 500 px, and reports the viewport's 390
            # as its client width, which left 310 px of travel (600).
            ("body-scrolls", clipped, "body{position:absolute;width:200px;right:-100px;zoom:2}", (), 200),
            # A link painted left of a page that does not scroll: a far end
            # mixing the root's width at zoom 2 with the page's counted it (200).
            ("painted-left", painted, "html{zoom:2}", (), 600),
        ]
        for name, body, rules, extra, expected in cases:
            with self.subTest(page=name):
                page = self.no_scrolling_element_page(f"no-scroller-{name}.html", body, rules)
                self.assertEqual(self.measure(page, *extra)["first_action_y"], expected)

    def test_rtl_quirks_page_is_read_the_same_with_or_without_a_scrolling_element(self):
        # The link lies wholly left of document x 0 and stays skipped, with
        # or without a scrolling element. This is the pre-PR edge answer,
        # not a claim that the on-screen link cannot be tapped.
        body = '<a id="first" href="#" style="top:100px;left:-300px">first</a>'
        for value, expected in (("clip", 300), ("auto", 300), ("hidden", 300)):
            with self.subTest(overflow_x=value):
                path = self.root / f"quirks-{value}.html"
                path.write_text('<html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'
                                f'html,body{{overflow-x:{value}}} body{{direction:rtl;margin:0;height:2000px}}'
                                ' a,button{display:block;position:absolute;width:120px;height:48px}'
                                f' #real{{top:300px;right:0}}</style></head><body>{body}<button id="real">real</button>'
                                '</body></html>', encoding="utf-8")
                self.assertEqual(self.measure(path)["first_action_y"], expected)

    def test_rtl_named_markup_cannot_replace_the_browser_scrolling_element(self):
        # A browser-supported named property, not a page-authored accessor:
        # a hidden form/image/object supplies a false zero width; an iframe
        # supplies a Window and duplicate names supply a collection.
        first = '<a id="first" href="#" style="top:100px;right:0">first</a>'
        for mode in ("quirks", "standards"):
            for tag in ("form", "img", "object", "embed", "iframe", "two-forms"):
                with self.subTest(mode=mode, tag=tag):
                    markup = ('<form name="scrollingElement" style="display:none"></form>' * 2 if tag == "two-forms"
                              else f'<{tag} name="scrollingElement" style="display:none"></{tag}>')
                    path = self.no_scrolling_element_page(f"named-{mode}-{tag}.html", markup + first)
                    if mode == "standards":
                        path.write_text("<!doctype html>" + path.read_text(encoding="utf-8"), encoding="utf-8")
                    report = self.measure(path)
                    self.assertEqual(report["first_action_y"], 100)
                    self.assertEqual(report["horizontal_overflow_px"], 0)

    def test_a_field_named_id_does_not_stand_in_for_the_form_id(self):
        # <input name="id"> makes its <form> answer `id` with that input.
        page = self.root / "named-id.html"
        for form, expected in (("<form>", "body > form > button"), ('<form id="order">', "form#order > button")):
            with self.subTest(form=form):
                page.write_text('<!doctype html><meta name="viewport" content="width=device-width">'
                                f'{form}<input type="hidden" name="id"><button>Go</button></form>', encoding="utf-8")
                report = self.measure(page)
                self.assertEqual([item["path"] for item in report["small_targets"]["first"]], [expected])

    def measure_in_a_child(self, page, *extra):
        # The script's own time limit ends the process, so a page that may
        # hang it is measured in a child: a hang fails the test, it does not
        # end the test run.
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(item for item in sys.path if item))
        result = subprocess.run([sys.executable, str(SCRIPT), str(page), "--timeout", "15", *extra],
                                capture_output=True, text=True, encoding="utf-8", timeout=90, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def rtl_page(self, name, body, rules=""):
        path = self.root / name
        path.write_text('<!doctype html><html dir="rtl"><head><meta name="viewport" content="width=device-width,'
                        f'initial-scale=1"><style>body{{margin:0;height:2000px}} a,button{{display:block;'
                        f'width:120px;height:48px;box-sizing:border-box}} {rules}</style></head><body>{body}'
                        '<button id="real" style="position:absolute;top:1300px;right:0">real</button></body></html>',
                        encoding="utf-8")
        return path

    def test_rtl_control_the_edge_test_counts_is_never_dropped(self):
        # The link sits 400 px down a scroll box, at page y 900, and the
        # reader scrolls the box to it. The box is not on the link's own
        # ancestor chain: it is the `::details-content` box of a <details>, or
        # a box in a shadow tree the link is slotted into. An earlier rule
        # that inferred reach from the ancestor chain found no way to the link
        # and dropped it for the button at 1300. A control the edge test
        # counts is never dropped now.
        spacer = '<div style="height:400px"></div>'
        at = 'position:absolute;top:500px;right:0;width:300px'
        cases = (
            ("details-content", "details::details-content{height:100px;overflow-y:auto}",
             f'<details open style="{at}"><summary style="height:0;overflow:hidden">s</summary>'
             f'{spacer}<a href="#">first</a></details>'),
            ("shadow-tree", "",
             f'<div style="{at}"><template shadowrootmode="open"><div style="height:100px;overflow-y:auto">'
             f'{spacer}<slot></slot></div></template><a href="#">first</a></div>'),
        )
        for name, rules, body in cases:
            with self.subTest(box=name):
                report = self.measure(self.rtl_page(f"flat-{name}.html", body, rules))
                self.assertEqual(report["first_action_y"], 900)

    def test_rtl_deeply_nested_scroll_boxes_do_not_cost_the_time_limit(self):
        # 250 scroll boxes one inside the other, each to be scrolled before the
        # link shows. An earlier rule walked them with one observer round per
        # box and the run ended on its time limit. Nothing is walked now. With
        # the link where the edge test counts it, it is read (25100). With the
        # link in the left overflow, where the edge test skips it and no tap
        # lands on it as the page loads, the button at 1300 stands.
        def nested(depth):
            inner = '<a href="#">first</a>'
            for _ in range(depth):
                inner = f'<div style="height:100px;overflow-y:auto"><div style="height:100px"></div>{inner}</div>'
            return inner

        counted = f'<div style="position:absolute;top:100px;right:0;width:300px">{nested(250)}</div>'
        skipped = ('<div style="width:990px;height:20px"></div>'
                   f'<div style="position:absolute;top:100px;left:-600px;width:300px">{nested(250)}</div>')
        for name, body, expected in (("counted", counted, 25100), ("skipped", skipped, 1300)):
            with self.subTest(link=name):
                report = self.measure_in_a_child(self.rtl_page(f"deep-{name}.html", body))
                self.assertEqual(report["first_action_y"], expected)

    def test_rtl_left_overflow_keeps_the_geometric_edge_test(self):
        # First action is a geometric measurement, not an activation test.
        # The left overflow stays skipped on RTL pages regardless of whether
        # a control takes a tap; the mirrored LTR control stays eligible.
        at = "position:absolute;top:100px;left:%dpx"
        cover = ('<a href="#" style="{at}">first</a><div style="position:absolute;top:0;left:{under}px;'
                 'width:400px;height:250px;background:#888;z-index:5%s"></div>')
        cases = (("covered", cover % ""),
                 ("covered-by-a-box-that-paints-nothing", cover % ";opacity:0"),
                 ("covered-by-a-box-that-lets-taps-through", cover % ";pointer-events:none"),
                 ("see-through", '<a href="#" style="{at};opacity:0">first</a>'),
                 ("disabled", '<button disabled style="{at}">first</button>'),
                 ("no-pointer-events", '<a href="#" style="{at};pointer-events:none">first</a>'),
                 ("visibility-collapse", '<a href="#" style="{at};visibility:collapse">first</a>'),
                 ("inert", '<div inert style="{at}"><a href="#">first</a></div>'))
        for side, edge, far in (("ltr", "left", 500), ("rtl", "right", -300)):
            for name, body in cases:
                expected = 100 if side == "ltr" else 300
                with self.subTest(side=side, link=name):
                    path = self.root / f"untappable-{side}-{name}.html"
                    path.write_text(f'<!doctype html><html dir="{side}"><head><meta name="viewport" '
                                    'content="width=device-width,initial-scale=1"><style>body{margin:0;height:2000px}'
                                    ' a,button{display:block;width:120px;height:48px;box-sizing:border-box}'
                                    '</style></head><body>'
                                    f'<div style="position:absolute;top:0;{edge}:0;width:700px;height:10px"></div>'
                                    f'{body.format(at=at % far, under=far - 100)}'
                                    f'<button style="position:absolute;top:300px;{edge}:0">real</button></body></html>',
                                    encoding="utf-8")
                    self.assertEqual(self.measure(path)["first_action_y"], expected)

    def test_rtl_nested_documents_and_touch_styles_do_not_add_an_action(self):
        # A hit on a descendant says nothing about link activation. Nested
        # documents can take the tap, and :active / :hover can change the hit.
        # Withdraw the addition instead of guessing these cases. Even the
        # plain link and pointer-events:none frame stay at the prior answer:
        # this is the edge test, not a claim that every skipped link is inert.
        fill = 'display:block;width:120px;height:48px;border:0'
        svg = 'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" width="120" height="48"/%3E'
        cases = (
            ("plain", "first", ""),
            ("frame", f'<iframe srcdoc="inner" style="{fill}"></iframe>', ""),
            ("frame-through", f'<iframe srcdoc="inner" style="{fill};pointer-events:none"></iframe>', ""),
            ("object", f"<object type='image/svg+xml' data='{svg}' style='{fill}'></object>", ""),
            ("embed", f"<embed type='image/svg+xml' src='{svg}' style='{fill}'>", ""),
            ("disabled-child", f'<button disabled style="{fill}">inner</button>', ""),
            ("active-hides", "first", "#first:active{visibility:hidden}"),
            ("hover-refuses", "first", "#first:hover{pointer-events:none}"),
        )
        for name, inside, rules in cases:
            with self.subTest(case=name):
                path = self.rtl_page(f"edge-only-{name}.html",
                                     '<a id="first" href="#hit" style="position:absolute;top:100px;left:-300px">'
                                     f'{inside}</a>', rules)
                self.assertEqual(self.measure(path)["first_action_y"], 1300)

    def test_rtl_link_that_needs_a_scroll_first_is_not_counted(self):
        # The link sits 100 px down a scroll box in the left overflow. The
        # reader scrolls the box and taps it (page y 200), but as the page
        # loads no part of it is on screen, and nothing is scrolled to look:
        # the button at 1300 stands, as before this script read right-start
        # pages. A stated limit.
        body = ('<div style="width:990px;height:20px"></div>'
                '<div style="position:absolute;top:100px;left:-600px;width:300px">'
                '<div style="height:100px;overflow-y:auto"><div style="height:100px"></div>'
                '<a href="#">first</a></div></div>')
        self.assertEqual(self.measure(self.rtl_page("one-scroll-away.html", body))["first_action_y"], 1300)

    def test_rtl_page_with_a_form_control_named_after_a_tree_link_is_measured(self):
        # <input name="parentElement"> makes its <form> answer `parentElement`
        # with that input, whose parent is the form again. The walk that asks
        # whether a control is fixed to the viewport climbed that loop until
        # the time limit. A right-start page asks about every control, so one
        # such form after the first link was enough; a left-start page stops
        # at the first control and never met it.
        first = '<a id="first" href="#" style="position:absolute;top:100px;right:0">first</a>'
        real = '<button id="real" style="position:absolute;top:300px;right:0">real</button>'
        hidden = '<input type="hidden" name="parentElement">'
        box = 'position:absolute;top:600px;right:0;width:200px'
        cases = [
            ("link", "<!doctype html>", "html{direction:rtl}",
             first + f'<form style="{box}">{hidden}<a href="#">later</a></form>', 100),
            ("button", "<!doctype html>", "html{direction:rtl}",
             first + f'<form style="{box}">{hidden}<button>go</button></form>', 100),
            ("nested", "<!doctype html>", "html{direction:rtl}",
             first + f'<form style="{box}">{hidden}<div><span><a href="#">deep</a></span></div></form>', 100),
            ("quirks", "", "html{direction:rtl}",
             first + f'<form style="{box}">{hidden}<a href="#">later</a></form>', 100),
            ("vertical-rl", "<!doctype html>", "body{writing-mode:vertical-rl}",
             first + f'<form style="{box}">{hidden}<a href="#">later</a></form>', 100),
            # The same loop through `offsetParent`, which the walk takes from a fixed box.
            ("fixed-form", "<!doctype html>", "html{direction:rtl}",
             first + '<form style="position:fixed;bottom:0;right:0;width:200px;height:80px">'
             '<input type="hidden" name="offsetParent"><a href="#">later</a></form>', 100),
            # The first link itself sits in such a form, in a box that scrolls
            # to it: the left-start path hung on this one as well.
            ("first-link", "<!doctype html>", "html{direction:rtl}",
             '<form style="position:absolute;top:500px;right:0;width:300px;height:100px;overflow-y:auto">'
             f'{hidden}<div style="height:400px"></div><a id="first" href="#" style="position:static">first</a></form>',
             900),
        ]
        for name, doctype, rules, body, expected in cases:
            with self.subTest(page=name):
                path = self.root / f"tree-link-{name}.html"
                path.write_text(f'{doctype}<html><head><meta name="viewport" content="width=device-width,'
                                f'initial-scale=1"><style>{rules} body{{margin:0;height:2000px}}'
                                ' a,button{display:block;width:120px;height:48px;box-sizing:border-box}'
                                f'</style></head><body>{body}{real}</body></html>', encoding="utf-8")
                self.assertEqual(self.measure_in_a_child(path)["first_action_y"], expected)

    def test_listed_path_follows_the_tree_past_a_form_control_named_after_a_tree_link(self):
        # The path listed for a small target climbed the same exposed names:
        # under <input name="parentElement"> it read "form > input > form >
        # div > button", and under <input name="nodeType"> it stopped at the
        # form ("div > button"). On either start side.
        for side, edge in (("rtl", "right"), ("ltr", "left")):
            for name in ("parentElement", "nodeType"):
                with self.subTest(side=side, name=name):
                    path = self.root / f"tree-path-{side}-{name}.html"
                    path.write_text(f'<!doctype html><html dir="{side}"><head><meta name="viewport" '
                                    'content="width=device-width,initial-scale=1"><style>body{margin:0;height:2000px}'
                                    ' a{display:block;width:120px;height:48px}</style></head><body>'
                                    f'<a href="#" style="position:absolute;top:100px;{edge}:0">first</a>'
                                    f'<form style="position:absolute;top:600px;{edge}:0;width:200px">'
                                    f'<input type="hidden" name="{name}">'
                                    '<div><button style="width:30px;height:30px">s</button></div></form></body></html>',
                                    encoding="utf-8")
                    report = self.measure_in_a_child(path)
                    self.assertEqual(report["first_action_y"], 100)
                    self.assertEqual([item["path"] for item in report["small_targets"]["first"]],
                                     ["body > form > div > button"])

    def test_ltr_body_named_form_does_not_change_the_start_side(self):
        path = self.root / "named-body-ltr.html"
        path.write_text('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
                        '<style>body{margin:0;height:2000px}a,button{position:absolute;width:120px;height:48px}</style>'
                        '<form name="body" dir="rtl" style="display:none"></form>'
                        '<a href="#" style="top:100px;left:500px">first</a>'
                        '<button style="top:300px;left:0">real</button>', encoding="utf-8")
        self.assertEqual(self.measure(path)["first_action_y"], 100)

    def test_rtl_measuring_runs_no_scroll_listener_of_the_page(self):
        # The link sits in a reversed scroll box whose listener loads more
        # content on the first scroll. Finding the link must not scroll the box:
        # the input and button the listener adds were counted as the page's own.
        body = ('<div id="box" style="position:absolute;top:500px;right:0;width:300px;height:100px;'
                'overflow-y:auto;display:flex;flex-direction:column-reverse">'
                '<div style="height:400px;flex:none"></div><a id="first" href="#" style="flex:none">first</a></div>'
                '<script>document.getElementById("box").addEventListener("scroll", () => {'
                'const more = document.createElement("article");'
                'more.innerHTML = "<input style=\'font-size:12px\'><button>loaded</button>";'
                'document.body.prepend(more); }, {once: true});</script>')
        report = self.measure(self.parked_left_page("scroll-listener.html", "", body))
        self.assertEqual(report["first_action_y"], 152)
        self.assertEqual(report["small_targets"]["checked"], 2)
        self.assertEqual(report["small_inputs"]["checked"], 0)

    def test_rtl_measuring_calls_no_scroll_and_fires_no_scroll_event(self):
        # The page reports every scroll call, every focus call (focusing
        # scrolls), every write to scrollTop or
        # scrollLeft and every scroll event as a console error. A reversed scroll box that hides the first link is the
        # case the script once scrolled; a scroll made after the counts are
        # taken would pass the count assertions and is caught here.
        body = ('<div id="box" style="position:absolute;top:500px;right:0;width:300px;height:100px;'
                'overflow-y:auto;display:flex;flex-direction:column-reverse">'
                '<div style="height:400px;flex:none"></div><a id="first" href="#" style="flex:none">first</a></div>'
                '<script>for (const [owner, names] of [[window, ["scrollTo", "scrollBy", "scroll"]],'
                ' [Element.prototype, ["scrollTo", "scrollBy", "scroll", "scrollIntoView", "scrollIntoViewIfNeeded"]],'
                ' [HTMLElement.prototype, ["focus"]]]) {'
                ' for (const name of names) { const native = owner[name];'
                ' owner[name] = function (...args) { console.error("scroll call " + name);'
                ' return native.apply(this, args); }; } }'
                ' for (const name of ["scrollTop", "scrollLeft"]) {'
                ' const native = Object.getOwnPropertyDescriptor(Element.prototype, name);'
                ' Object.defineProperty(Element.prototype, name, {get: native.get,'
                ' set(value) { console.error("scroll set " + name); native.set.call(this, value); }}); }'
                ' for (const type of ["scroll", "scrollend"]) {'
                ' document.addEventListener(type, () => console.error("event " + type), true); }</script>')
        report = self.measure(self.parked_left_page("no-scroll.html", "", body))
        self.assertEqual(report["first_action_y"], 152)
        self.assertEqual(report["console_errors"], [])

    def test_left_to_right_neighbours_are_unchanged(self):
        # These pass on the code before the right-to-left change as well; they
        # pin the left-to-right numbers the change must not move.
        parked = self.page("ltr-parked.html", "",
                           "#parked{position:absolute;top:20px;left:-200px} #real{position:absolute;top:150px;left:0}",
                           '<a id="parked" href="#">Parked</a><button id="real">real</button>')
        self.assertEqual(self.measure(parked)["first_action_y"], 150)
        hidden = self.page("hidden.html", 'style="overflow-x:hidden"',
                           "body{overflow-x:hidden} .wide{width:600px;height:20px}",
                           '<div class="wide"></div><button>b</button>')
        clip = self.page("clip.html", "", "body{overflow-x:clip} .wide{width:600px;height:20px}",
                         '<div class="wide"></div><button>b</button>')
        self.assertEqual(self.measure(hidden)["horizontal_overflow_px"], 0)
        self.assertEqual(self.measure(clip)["horizontal_overflow_px"], 210)

    def test_bad_selector_is_exit_2(self):
        self.refused([str(CLEAN), "--data", "li["], "measuring failed")

    def test_navigation_failure_is_exit_2(self):
        self.refused(["http://127.0.0.1:9/", "--timeout", "5"], "navigation failed")


if __name__ == "__main__":
    unittest.main()
