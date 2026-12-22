"""Every toolkit command printed in the show-reel texts must be accepted by the shipped script's own parser."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

from _module_patch import patch_module_stubs
from omh.skills.show_reel_references import show_reel_reference_templates

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "src/skills/show_reel_toolkit/scripts"
TOOLS = "--browser b --dependency-root d --ffmpeg f --ffprobe p"
CALL = re.compile(r"(?:\S*/)?([a-z_]+\.(?:py|mjs))(?=\s|$)(.*)")


class Parsed(Exception):
    pass


def documents():
    for name in ("README.md", "REFERENCE.md"):
        yield f"toolkit/{name}", (ROOT / "src/skills/show_reel_toolkit" / name).read_text(encoding="utf-8")
    yield "docs/SHOW-REEL-TOOLKIT.md", (ROOT / "docs/SHOW-REEL-TOOLKIT.md").read_text(encoding="utf-8")
    for template in show_reel_reference_templates():
        yield template.relative_path if hasattr(template, "relative_path") else str(template), template.content if hasattr(template, "content") else str(template)


def commands(text):
    """(script, arguments, complete) for each fenced command and each inline code mention."""
    fences = re.findall(r"^```\w*\n(.*?)^```", text, re.M | re.S)
    lines = [line for block in fences for line in block.replace("\\\n", " ").split("\n")]
    prose = re.sub(r"^```.*?^```", "", text, flags=re.M | re.S)
    spans = re.findall(r"`([^`\n]+)`", prose)
    for complete, source in [(True, line) for line in lines] + [(False, span) for span in spans]:
        source = re.sub(r"\s#.*", "", source).strip()
        if complete and not re.match(r"(python3?|node) ", source):
            continue
        found = CALL.search(source)
        if found is None or not (SCRIPTS / found[1]).is_file():
            continue
        rest = re.sub(r"<([^<>]*)>", lambda m: re.sub(r"\W+", "_", m[1]), found[2]).replace("$TOOLS", TOOLS)
        rest = re.sub(r"\b[A-Z_]*SECONDS\b", "3", rest)
        yield found[1], shlex.split(re.sub(r"[\[\]…]|\.\.\.", " ", rest)), complete or re.match(r"(python3?|node) \S+ \S", source) is not None


def python_parsers(script):
    """Collect the parser the script builds, by running its main up to parse_args."""
    built = []

    def stop(parser, args=None, namespace=None):
        built.append(parser)
        raise Parsed

    with patch.object(argparse.ArgumentParser, "parse_args", stop), patch.object(sys, "argv", [script]), \
            patch.object(sys, "path", [str(SCRIPTS), *sys.path]), patch_module_stubs({"PIL": MagicMock()}):  # Pillow is optional
        with contextlib.suppress(Parsed):
            runpy.run_path(str(SCRIPTS / script), run_name="__main__")
    return built[0]


def flags(parser):
    names = {name for action in parser._actions for name in action.option_strings}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                names |= flags(child)
    return names


class DocumentedCommandTests(unittest.TestCase):
    parsers: dict[str, argparse.ArgumentParser] = {}

    def parser(self, script):
        if script not in self.parsers:
            self.parsers[script] = python_parsers(script)
        return self.parsers[script]

    def render_error(self, args):
        code = f"import({json.dumps((SCRIPTS / 'render.mjs').as_uri())}).then(m=>m.parseArguments({json.dumps(args)})).catch(e=>{{console.log(e.message);process.exitCode=1}})"
        result = subprocess.run([str(shutil.which("node")), "-e", code], capture_output=True, text=True, timeout=30)
        return result.stdout + result.stderr if result.returncode else ""

    def test_documented_commands_parse(self):
        failures, checked = [], 0
        for name, text in documents():
            for script, args, complete in commands(text):
                checked += 1
                where = f"{name}: {script} {' '.join(args)}"
                if script == "render.mjs":
                    allowed = set(re.findall(r"'([a-z-]+)'", re.search(r"RENDER_OPTIONS=new Set\(\[(.*?)\]", (SCRIPTS / script).read_text(encoding="utf-8"))[1]))
                    unknown = [a for a in args if a.startswith("--") and a[2:] not in allowed]
                    if unknown or complete and shutil.which("node") and (error := self.render_error(args)):
                        failures.append(f"{where} -> {unknown or error}")
                elif script == "font-coverage.mjs":
                    continue
                elif complete:
                    error = io.StringIO()
                    try:
                        with contextlib.redirect_stderr(error):
                            self.parser(script).parse_args(args)
                    except SystemExit:
                        failures.append(f"{where} -> {error.getvalue().strip()[-200:]}")
                else:
                    unknown = [a for a in args if a.startswith("--") and a.split("=")[0] not in flags(self.parser(script))]
                    if unknown:
                        failures.append(f"{where} -> {unknown}")
        self.assertGreater(checked, 60)
        self.assertEqual(failures, [], "\n".join(failures))

    def test_no_text_names_a_flag_no_script_has(self):
        scripts = [p.name for p in SCRIPTS.glob("*.py")]
        known = set().union(*(flags(self.parser(s)) for s in scripts))
        known |= {"--" + n for n in re.findall(r"'([a-z-]+)'", re.search(r"RENDER_OPTIONS=new Set\(\[(.*?)\]", (SCRIPTS / "render.mjs").read_text(encoding="utf-8"))[1])}
        for name, text in documents():
            if "craft-" in name or name in ("toolkit/README.md", "toolkit/REFERENCE.md"):
                bare = {s.split()[0].split("=")[0] for s in re.findall(r"`(--[a-z][^`\n]*)`", text)}
                self.assertEqual(bare - known - {"--disable-gpu-vsync", "--mono", "--num"}, set(), name)  # a Chrome flag, two CSS variables

    def test_validator_rejects_the_old_upstream_forms(self):
        text = "```bash\npython3 $S/mix.py p/timeline.json\npython3 $S/motion_check.py d.mp4 --timeline t.json\nnode $S/render.mjs --dir reel --serve\n```\n"
        found = list(commands(text))
        self.assertEqual([c[0] for c in found], ["mix.py", "motion_check.py", "render.mjs"])
        for script, args, _ in found[:2]:
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.parser(script).parse_args(args)


class OneRuleTests(unittest.TestCase):
    """Rules the texts used to state two ways."""

    def test_each_rule_has_one_value(self):
        texts = dict(documents())
        everything = "\n".join(texts.values())
        for gone in ("22 px at 1080", "0.5 frames before the cue", "cue - 0.5 frame", "- 0.5 * F", "Draw a UI mockup in code", "UI mockups drawn in code",
                     "in `.env` in the project folder", "og:image", "browser UA and Referer"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, everything)
        self.assertGreaterEqual(everything.count("every intermediate value was true"), 3)

    def test_no_text_offers_photos_without_a_right_to_use_them(self):
        """Any sentence pairing photos with a place to find them must be a refusal."""
        source = r"\b(press|news|article|official (site|page)|search result|social media|og:image)"
        for name, text in documents():
            if name.startswith("references/craft-"):
                for sentence in re.split(r"(?<=[.;:])\s|\||\n", text):
                    if re.search(rf"photos?\b.*{source}|{source}.*photos?\b", sentence, re.I):
                        with self.subTest(name=name):
                            self.assertRegex(sentence, r"(?i)\b(not|never|without)\b", sentence)
        texts = dict(documents())
        for page in ("workflow", "images", "brief"):
            self.assertIn("carry a licence allowing this use", texts[f"references/craft-{page}.md"])

    def test_no_text_shifts_an_event_by_part_of_a_frame(self):
        for name, text in documents():
            text = "\n".join(line for line in text.splitlines() if "is not needed" not in line)
            with self.subTest(name=name):
                self.assertNotRegex(text, r"[-\u2212]\s*\(?0?\.\d+\s*(\*\s*F\b|/\s*(REEL\.)?fps|frames?\b)")
                self.assertNotRegex(text, r"\b(LEAD|OFFSET|SHIFT)\s*=\s*0?\.\d+\s*\*\s*F\b")

    def test_every_full_flash_or_blackout_names_its_declaration(self):
        for name, text in documents():
            if name.startswith("references/craft-"):
                for line in text.splitlines():
                    if re.search(r"(white|full) (white )?flash", line, re.I):
                        self.assertIn("flash_beats", line, name)
                    if re.search(r"blackout|blank screen together", line, re.I):
                        self.assertIn("black_beats", line, name)

    def test_transcript_checks_apply_only_to_approved_speech(self):
        for line in dict(documents())["references/craft-qa.md"].splitlines():
            if line.startswith("- [ ]") and re.search(r"STT|transcri", line):
                self.assertRegex(line, r"(?i)only if there is speech.*approved")

    def test_playback_pass_is_reachable_and_watching_stays_the_owners(self):
        everything = "\n".join(text for _, text in documents())
        self.assertIn("Watching at full speed is the owner-watch item", everything)
        self.assertNotIn("`playback_verdict` needs observed full-speed viewing", everything)
        self.assertIn("Hearing the mix is an owner-watch item too", everything)
        self.assertNotIn("`listening_verdict` needs observed hearing", everything)


if __name__ == "__main__":
    unittest.main()
