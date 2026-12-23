"""Contract tests for `benchmarks/visual-ab/v1`. No test here calls a model."""

from __future__ import annotations

import copy
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

LANE = Path(__file__).resolve().parents[1] / "benchmarks" / "visual-ab" / "v1"
_PATH = list(sys.path)
sys.path.insert(0, str(LANE))

from visual_ab import arms, checks, collect, control, executors, judging, report, suspects, tasks  # noqa: E402
from visual_ab.base import REPO, BenchError, Root, _load, digest, load_object, refuse_root, tree_digest, write_json  # noqa: E402

bench = _load("visual_ab_bench", LANE / "bench.py")  # other lanes have a module called bench too
sys.path[:] = _PATH

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
MODELS = {"strong": {"family": "fake", "model": "big", "effort": None}, "cheap": {"family": "fake", "model": "small", "effort": None}}
#: Stands in for Chromium: a two-colour picture, one colour for a page that paints black on black, and the page's own markup.
FAKE_BROWSER = '''#!{python}
import struct, sys, urllib.parse, urllib.request, zlib
page = open(urllib.request.url2pathname(urllib.parse.urlparse(sys.argv[-1]).path), encoding="utf-8").read()
flags = dict(part.split("=", 1) for part in sys.argv[1:-1] if "=" in part)
wide, high = map(int, flags.get("--window-size", "800,600").split(","))
if "--dump-dom" in sys.argv:
    print(page.replace("<!--viewport-->", f"{{max(wide, {narrowest})}}x{{high}}"))
else:
    ink = 0 if "color:#000" in page else 255
    rows = b"".join(b"\\0" + bytes([0 if y < high // 2 else ink]) * wide for y in range(high))
    chunk = lambda name, data: struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    open(flags["--screenshot"], "wb").write(b"\\x89PNG\\r\\n\\x1a\\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
'''
GRADIENT = {"palette": [1], "layout": [[0, 1, 2]]}


def fake_browser(place: Path, *, narrowest: int = 0) -> str:
    place.write_text(FAKE_BROWSER.format(python=sys.executable, narrowest=narrowest), encoding="utf-8")
    place.chmod(0o755)
    return str(place)


def make_plan(root: Root, names: list[str], *, seconds: int = 30, checkers: list | None = None) -> dict:
    """A fake plan over small arms, without git or the real skill pack."""
    corpus = [task for task in tasks.load() if task["id"] in names]
    manifest = load_object(LANE / "manifest.json")
    for arm in ("current", "new"):
        skill = root.skills / arm / "omh-show-reel"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: omh-show-reel\n---\n{arm}\n", encoding="utf-8")
    for task in corpus:
        (root.fixtures / task["id"]).mkdir(parents=True)
        for item in task["inputs"]:
            if "file" in item:
                place = root.fixtures / task["id"] / item["as"]
                place.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(LANE / item["file"], place)
    slots = [{"id": digest([task["id"], tier, arm])[:12], "arm": arm, "task": task["id"], "tier": tier, "repeat": 0}
             for task in corpus for tier in ("strong", "cheap") for arm in ("none", "current", "new")]
    plan = {
        "schema_version": "omh_visual_ab_plan/v1", "seed": "test", "live": False, "models": MODELS, "tasks": corpus, "slots": slots,
        "arms": {"none": {"skills": []}, "current": {"skills": ["omh-frontend", "omh-show-reel"]}, "new": {"skills": ["omh-show-reel"]}},
        "limits": {kind: {"seconds": seconds, "tokens": 100_000} for kind in ("film", "screen")}, "comparisons": manifest["comparisons"],
        "decision": manifest["decision"], "claim_boundary": "test", "checkers": {"config": checkers or [], "folders": {}},
        "tools": executors.Tools(ffmpeg=shutil.which("ffmpeg") or "ffmpeg", ffprobe=shutil.which("ffprobe") or "ffprobe").__dict__, "tool_versions": {}}
    write_json(root.plan_file, plan)
    return plan


def slot_id(plan: dict, task: str, arm: str, tier: str = "strong") -> str:
    return next(slot["id"] for slot in plan["slots"] if (slot["task"], slot["arm"], slot["tier"]) == (task, arm, tier))


def put_result(root: Root, slot: str, *, usable: bool = True, sha: str | None = None, **more: object) -> None:
    """A collected result without running anything."""
    write_json(root.collected / slot / "result.json", {
        "id": slot, "kind": "screen", "usable": usable, "loss_reason": None if usable else "no_artifact (crashed)", "findings": [], "unmeasured": [],
        "leaks": {"hidden": [], "visible": []}, "pictures": {}, "look": None, "artifact": {"sha256": sha or slot}, **more})


posix_only = unittest.skipIf(sys.platform == "win32", "the runner needs macOS or Linux, and refuses Windows")


class ScratchCase(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.scratch = Path(holder.name).resolve()
        self.root = Root(self.scratch / "work")


class DataTests(unittest.TestCase):
    def test_tasks_and_checkers_are_valid(self) -> None:
        self.assertEqual(tasks.problems(load_object(tasks.TASKS_FILE)), [])
        self.assertEqual(checks.problems(load_object(checks.CHECKERS_FILE)), [])

    def test_a_request_that_hints_at_the_measurement_is_refused(self) -> None:
        corpus = load_object(tasks.TASKS_FILE)
        corpus["tasks"][0]["request"] += " Use the show-reel skill."
        self.assertTrue(any("hints" in text for text in tasks.problems(corpus)))

    def test_a_checker_rule_without_a_severity_is_refused(self) -> None:
        config = load_object(checks.CHECKERS_FILE)
        del config["checkers"][2]["rules"][0]["severity"]
        self.assertTrue(any("a rule needs" in text for text in checks.problems(config)))

    def test_order_fixture_is_stable_and_its_facts_match_its_rows(self) -> None:
        script = LANE / "fixtures/make_orders.py"
        with tempfile.TemporaryDirectory() as folder:
            files = [Path(folder) / name for name in ("a.csv", "b.csv")]
            for path in files:
                subprocess.run([sys.executable, "-I", str(script), str(path)], check=True)
            self.assertEqual(files[0].read_bytes(), files[1].read_bytes())
            lines = files[0].read_text(encoding="utf-8").splitlines()
        facts = json.loads(subprocess.run([sys.executable, "-I", str(script), "--facts"], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(len(lines) - 1, facts["orders"])
        self.assertEqual(sum(",packing," in line for line in lines), facts["by_status"]["packing"])
        self.assertTrue(facts["still_packing_and_promised_before_today"])


class ArmTests(ScratchCase):
    def pack(self) -> Path:
        """A git repository with a minimal generated pack."""
        pack = self.scratch / "checkout" / "agent-skills"
        names = load_object(LANE / "manifest.json")["required_skills"]
        files = {}
        for name in names:
            (pack / name).mkdir(parents=True)
            (pack / name / "SKILL.md").write_text(name, encoding="utf-8")
            files[f"{name}/SKILL.md"] = collect.file_digest(pack / name / "SKILL.md")
        write_json(pack / arms.PACK_MANIFEST, {"files": files})
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "pack")
        return pack

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.scratch / "checkout"), *args], check=True, capture_output=True)

    def materialise(self, name: str) -> dict:
        return arms.materialise(str(self.scratch / "checkout"), load_object(LANE / "manifest.json"), self.scratch / name)

    def test_a_committed_pack_is_copied_without_its_manifest(self) -> None:
        self.pack()
        record = self.materialise("arm")
        self.assertEqual(record["skills"], sorted(load_object(LANE / "manifest.json")["required_skills"]))
        self.assertFalse((self.scratch / "arm" / arms.PACK_MANIFEST).exists())
        self.assertIn("omh-image-cards", record["absent"])

    def test_a_retired_skill_may_be_absent_and_a_lost_one_may_not(self) -> None:
        pack = self.pack()
        self.assertIn("omh-award-bar-score", self.materialise("retired")["absent"])
        listed = load_object(pack / arms.PACK_MANIFEST)
        listed["files"]["omh-award-bar-score/SKILL.md"] = "0" * 64
        write_json(pack / arms.PACK_MANIFEST, listed)
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qam", "lost")
        with self.assertRaisesRegex(BenchError, "incomplete: omh-award-bar-score"):
            self.materialise("lost")

    def test_an_arm_without_a_required_skill_is_refused(self) -> None:
        pack = self.pack()
        shutil.rmtree(pack / "omh-visual-qa")
        listed = load_object(pack / arms.PACK_MANIFEST)
        del listed["files"]["omh-visual-qa/SKILL.md"]
        write_json(pack / arms.PACK_MANIFEST, listed)
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "gone")
        with self.assertRaisesRegex(BenchError, "incomplete: omh-visual-qa"):
            self.materialise("arm")

    def test_uncommitted_and_hand_edited_packs_are_refused(self) -> None:
        pack = self.pack()
        (pack / "omh-frontend/SKILL.md").write_text("edited", encoding="utf-8")
        with self.assertRaisesRegex(BenchError, "uncommitted"):
            self.materialise("one")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qam", "edit")
        with self.assertRaisesRegex(BenchError, "own digest"):
            self.materialise("two")


class IsolationTests(ScratchCase):
    def test_billing_variables_stop_a_real_run_and_an_empty_one_does_not(self) -> None:
        for name in executors.BILLING_VARIABLES:
            with self.assertRaisesRegex(BenchError, name):
                executors.refuse_billing({name: "x"})
        executors.refuse_billing({"ANTHROPIC_API_KEY": "", "PATH": "/bin"})

    def test_only_a_chatgpt_login_without_a_stored_key_may_run_codex(self) -> None:
        login = self.scratch / ".codex/auth.json"
        login.parent.mkdir()
        with mock.patch.object(Path, "home", return_value=self.scratch):
            for held in (None, "{broken", {"auth_mode": "apikey", "OPENAI_API_KEY": "planted"}, {"auth_mode": "chatgpt", "OPENAI_API_KEY": "planted"},
                         {"OPENAI_API_KEY": None, "tokens": {}}):
                login.unlink(missing_ok=True)
                if held is not None:
                    login.write_text(held if isinstance(held, str) else json.dumps(held), encoding="utf-8")
                with self.assertRaises(BenchError) as caught:
                    executors.refuse_billing({}, {"codex"})
                self.assertNotIn("planted", str(caught.exception))
                executors.refuse_billing({}, {"claude"})
            login.write_text(json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "planted"}), encoding="utf-8")
            plan = make_plan(self.root, ["screen-landing"])
            write_json(self.root.plan_file, {**plan, "live": True, "models": {**MODELS, "cheap": {"family": "codex", "model": "m", "effort": None}}})
            with mock.patch.object(executors, "confinement"), mock.patch.object(executors, "BILLING_VARIABLES", ()):
                for start in (lambda: control.isolation_check(self.root, ["codex"]), lambda: control.run_plan(self.root),
                              lambda: judging.judge_with_model(self.root, executors.Model.parse("codex:m"))):
                    with self.assertRaisesRegex(BenchError, "ChatGPT"):
                        start()
            self.assertFalse(self.root.runs.exists())
            login.write_text(json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None}), encoding="utf-8")
            executors.refuse_billing({}, {"codex"})

    def test_no_variable_of_the_caller_reaches_the_agent(self) -> None:
        planted = {name: "planted-value" for name in ("OPENAI_API_KEY", "FAL_KEY", "ELEVENLABS_API_KEY", "GEMINI_API_KEY", "CLAUDE_CODE_SESSION_ID", "OMH_HOME")}
        with mock.patch.dict(os.environ, planted):
            for family in executors.FAMILIES:
                env = executors.child_environment(self.scratch / "run", family, executors.Tools("ffmpeg", "ffprobe"))
                self.assertNotIn("planted-value", env.values())
                self.assertFalse(set(planted) & set(env))
                self.assertEqual(env["HOME"], str(self.scratch / "run/home"))

    def test_session_start_records_show_a_breach(self) -> None:
        clean = {"skills": ["omh-show-reel", "simplify"], "mcp_servers": [], "plugins": [{"name": "x", "path": "builtin"}], "apiKeySource": "none"}
        self.assertEqual(executors.claude_breaches(clean, ["omh-show-reel"]), [])
        for change in ({"skills": ["omh-show-reel", "omh-frontend"]}, {"skills": []}, {"mcp_servers": [{"name": "mail"}]},
                       {"plugins": [{"name": "mine", "path": "/x"}]}, {"apiKeySource": "ANTHROPIC_API_KEY"}):
            self.assertTrue(executors.claude_breaches({**clean, **change}, ["omh-show-reel"]), change)
        self.assertTrue(executors.claude_breaches(None, []))

    def test_codex_prompt_shows_a_breach(self) -> None:
        run = self.scratch / "run"
        prompt = lambda root, skill: json.dumps([{"content": [{"text": f"### Skill roots\n- `r0` = `{root}`\n### Available skills\n- {skill}: (file: r0/x)\n"}]}])
        self.assertEqual(executors.codex_breaches(prompt(run / "project/.agents/skills", "omh-show-reel"), run, ["omh-show-reel"]), [])
        self.assertTrue(executors.codex_breaches(prompt("/elsewhere/skills", "omh-show-reel"), run, ["omh-show-reel"]))
        self.assertTrue(executors.codex_breaches(prompt(run / "x", "omh-frontend"), run, []))
        self.assertTrue(executors.codex_breaches("not json", run, []))

    def test_agent_commands_carry_no_request_and_no_media_generation(self) -> None:
        with mock.patch.object(executors, "executable", side_effect=lambda name: f"/bin/{name}"):
            claude = executors.agent_command(executors.Model.parse("claude:some-model@high"))
            codex = executors.agent_command(executors.Model.parse("codex:some-model"))
        self.assertIn("--strict-mcp-config", claude)
        self.assertEqual(claude[-2:], ["--effort", "high"])
        self.assertIn("image_generation", codex)
        self.assertEqual(codex[-1], "-")

    def test_the_sandbox_hides_other_runs_or_the_run_is_refused(self) -> None:
        run = self.root.runs / "one"
        (run / "project").mkdir(parents=True)
        (run / "project/mine.txt").write_text("mine", encoding="utf-8")
        self.root.plan_file.write_text("{}", encoding="utf-8")
        if sys.platform != "darwin":
            with self.assertRaisesRegex(BenchError, "sandbox-exec"):
                executors.confinement()
            return
        tools = executors.Tools("ffmpeg", "ffprobe")
        read = lambda path: subprocess.run(executors.confined(["/bin/cat", str(path)], run, "fake", tools), capture_output=True, check=False).returncode
        self.assertEqual(read(run / "project/mine.txt"), 0)
        self.assertNotEqual(read(self.root.plan_file), 0)
        self.assertNotEqual(read(LANE / "manifest.json"), 0)
        paste = subprocess.run(executors.confined(["/usr/bin/pbpaste"], run, "fake", tools), capture_output=True, check=False)
        self.assertEqual(len(paste.stdout), 0)
        profile = executors.sandbox_profile(run, "fake", tools)
        for path in executors.HIDDEN:
            self.assertIn(f'(subpath "{path}")', profile)

    def test_a_root_the_agent_could_learn_from_is_refused(self) -> None:
        for path in (REPO / "x", Path.home() / "x", Path("/private/tmp/visual-ab-run"), Path("/private/tmp/new-skills")):
            with self.assertRaises(BenchError):
                refuse_root(path)
        refuse_root(Path("/private/tmp/vw1"))


class StreamTests(unittest.TestCase):
    def test_claude_usage_counts_a_repeated_message_once_and_prefers_the_final_total(self) -> None:
        stream = executors.Stream("claude")
        event = json.dumps({"type": "assistant", "message": {"id": "a", "usage": {"input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": 100},
                                                            "content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "omh-frontend"}}]}})
        stream.feed(event)
        stream.feed(event)
        self.assertEqual(stream.tokens()["counted"], 12)
        self.assertEqual(stream.skills_opened, {"omh-frontend"})
        stream.feed(json.dumps({"type": "result", "is_error": False, "result": "ok", "modelUsage": {"m": {"inputTokens": 6, "outputTokens": 9, "cacheCreationInputTokens": 1}}}))
        self.assertEqual((stream.tokens()["counted"], stream.finished), (16, True))

    def test_codex_usage_separates_cached_input(self) -> None:
        stream = executors.Stream("codex")
        stream.feed(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 80, "output_tokens": 5}}))
        self.assertEqual((stream.tokens()["counted"], stream.tokens()["cache_read"]), (25, 80))

    def test_a_limit_or_a_lost_login_is_not_the_agents_failure(self) -> None:
        for family, event, expected in (
            ("claude", {"type": "result", "is_error": True, "api_error_status": 429, "result": "x"}, "usage_limit"),
            ("claude", {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}, "usage_limit"),
            ("claude", {"type": "result", "is_error": True, "api_error_status": 529, "result": "busy"}, "provider_error"),
            ("codex", {"type": "turn.failed", "error": {"message": "You've hit your usage limit."}}, "usage_limit"),
            ("codex", {"type": "error", "message": "Not logged in"}, "signed_out"),
            ("codex", {"type": "turn.failed", "error": {"message": "stream disconnected before completion: error sending request"}}, "provider_error"),
            ("codex", {"type": "turn.failed", "error": {"message": "unexpected status 503 Service Unavailable"}}, "provider_error"),
            ("claude", {"type": "result", "is_error": True, "result": "API Error: Connection error."}, "provider_error"),
            ("claude", {"type": "result", "is_error": True, "result": "API Error: 500 Internal server error"}, "provider_error"),
            ("codex", {"type": "turn.failed", "error": {"message": "context window exceeded after 503 messages"}}, None),
            ("codex", {"type": "turn.failed", "error": {"message": "stream disconnected before completion: Your input exceeds the context window of this model"}}, None),
            ("codex", {"type": "turn.failed", "error": {"message": "stream disconnected before completion: upstream took too long to respond"}}, "provider_error"),
            ("claude", {"type": "result", "is_error": True, "result": "API Error: Connection error. The request took too long"}, "provider_error"),
            ("claude", {"type": "result", "is_error": True, "result": "Prompt is too long"}, None),
            ("claude", {"type": "system", "subtype": "api_retry", "attempt": 1, "error_status": 429}, "provider_error"),
            ("claude", {"type": "result", "is_error": True, "result": "tool loop"}, None)):
            stream = executors.Stream(family)
            stream.feed(json.dumps(event))
            self.assertEqual(stream.stop, expected, event)


    def test_claude_going_on_after_a_retry_is_not_a_fault(self) -> None:
        stream = executors.Stream("claude")
        for event in ({"type": "system", "subtype": "api_retry", "error_status": 529}, {"type": "assistant", "message": {"id": "a"}}):
            stream.feed(json.dumps(event))
        self.assertIsNone(stream.stop)

    def test_a_connection_that_came_back_is_not_a_fault(self) -> None:
        lost = json.dumps({"type": "error", "message": "Reconnecting... 1/5 (stream disconnected before completion)"})
        for last, expected in (({"type": "turn.completed", "usage": {}}, None), ({"type": "turn.failed", "error": {"message": "context window exceeded"}}, None)):
            stream = executors.Stream("codex")
            stream.feed(lost)
            self.assertEqual(stream.stop, "provider_error")
            stream.feed(json.dumps(last))
            self.assertEqual(stream.stop, expected)


@posix_only
class RunTests(ScratchCase):
    """The runner with the fake executor. Screens need no FFmpeg, so these run anywhere."""

    def run_with(self, behaviours: dict[str, str], **more: object) -> dict:
        return control.run_plan(self.root, behaviours=behaviours, **more)

    def test_failures_are_recorded_and_other_runs_go_on(self) -> None:
        plan = make_plan(self.root, ["screen-landing"], seconds=2)
        ids = [slot["id"] for slot in plan["slots"]]
        outcome = self.run_with(dict(zip(ids, ("crash", "slow", "none", "burn", "good", "good"))), concurrency=3)
        self.assertEqual((outcome["done_now"], outcome["left"]), (6, 0))
        self.assertEqual([self.root.record(name)["exit_reason"] for name in ids], ["crashed", "timeout", "completed", "token_limit", "completed", "completed"])
        self.assertEqual(self.root.record(ids[4])["tokens"]["counted"], 150)

    def test_a_usage_limit_stops_the_run_and_the_next_one_does_it_again(self) -> None:
        plan = make_plan(self.root, ["screen-landing"])
        first = plan["slots"][0]["id"]
        outcome = self.run_with({first: "limit"})
        self.assertEqual((outcome["stopped_by"], outcome["done_now"], outcome["left"]), (["usage_limit"], 0, 6))
        self.assertFalse((self.root.runs / first).exists())
        self.assertEqual(self.run_with({})["left"], 0)
        record = self.root.record(first)
        self.assertEqual((record["attempts"], record["exit_reason"]), (2, "completed"))
        self.assertEqual(record["attempt_history"][0]["exit_reason"], "usage_limit")

    def faulty(self, slot: str):
        real = control._supervise
        return mock.patch.object(control, "_supervise", lambda run, *rest: {**real(run, *rest), **({"exit_reason": "provider_error"} if run.name == slot else {})})

    def test_a_fault_that_never_ends_is_blocked_and_never_a_loss(self) -> None:
        plan = make_plan(self.root, ["screen-landing"])
        held = slot_id(plan, "screen-landing", "new")
        with self.faulty(held):
            outcomes = [self.run_with({}) for _ in range(control.MAX_PROVIDER_FAULTS)]
        self.assertEqual({tuple(item["stopped_by"]) for item in outcomes[:-1]}, {("provider_error",)})
        self.assertEqual((outcomes[-1]["stopped_by"], outcomes[-1]["blocked"], outcomes[-1]["left"]), ([], [held], 0))
        self.assertEqual(self.root.record(held)["exit_reason"], "blocked")
        with mock.patch.object(collect, "collect_one", lambda root, plan, slot: put_result(root, slot["id"]) or root.result(slot["id"])):
            self.assertEqual(collect.collect_all(self.root)["blocked"], [held])
        self.assertIsNone(self.root.result(held))
        pair = next(row for row in report.pair_rows(self.root, plan) if row["first"] == held and row["comparison"] == ["new", "current"])
        self.assertEqual((pair["winner"], pair["state"]), (None, "blocked"))
        built = report.build(self.root)
        self.assertEqual(built["decision"]["outcome"], "incomplete")
        self.assertTrue(any("blocked" in text for text in built["decision"]["unfinished"]))
        self.assertEqual((built["sample"]["runs_finished"], built["sample"]["runs_planned"]), (5, 6))
        arm = next(row for row in built["arms"] if row["arm"] == "new")
        self.assertEqual((arm["blocked"], arm["unusable"], arm["attempts"]), (1, 0, control.MAX_PROVIDER_FAULTS + 1))
        self.assertEqual(self.run_with({})["done_now"], 0)
        with self.faulty(held):
            self.assertEqual(self.run_with({}, retry_blocked=True)["stopped_by"], ["provider_error"])
        self.assertEqual((self.run_with({})["left"], self.root.record(held)["exit_reason"]), (0, "completed"))

    def supervise_codex(self, script: str, seconds: int) -> str:
        run = self.scratch / "run"
        (run / "project").mkdir(parents=True)
        (run / "home/.codex/sessions").mkdir(parents=True)
        with mock.patch.object(executors, "codex_look", return_value=[]), mock.patch.object(executors, "confined", lambda command, *_: command), \
                mock.patch.object(executors, "agent_command", return_value=[sys.executable, "-c", "import json,sys,time\nsys.stdin.read()\nsay=lambda **e: print(json.dumps(e), flush=True)\n" + script]):
            return control._supervise(run, executors.Model("codex", "m"), executors.Tools("ffmpeg", "ffprobe"), {"request": "x"}, [],
                                      {"seconds": seconds, "tokens": 10**6}, threading.Event(), "good")["exit_reason"]

    def test_a_limit_the_cli_retries_itself_does_not_stop_the_run(self) -> None:
        self.assertEqual(self.supervise_codex("say(type='error', message='Reconnecting... 2/5 (last status: 429 Too Many Requests)')\ntime.sleep(1)\n"
                                              "say(type='turn.completed', usage={})", 30), "completed")

    def test_a_limit_that_ends_the_turn_still_stops_the_run(self) -> None:
        self.assertEqual(self.supervise_codex("say(type='turn.failed', error={'message': '429 Too Many Requests'})\nsys.exit(1)", 30), "usage_limit")

    def test_time_that_runs_out_during_a_fault_is_not_the_agents(self) -> None:
        self.assertEqual(self.supervise_codex("say(type='error', message='Reconnecting... 1/5 (stream disconnected before completion)')\ntime.sleep(60)", 2), "provider_error")

    def test_time_that_runs_out_after_a_passed_fault_is(self) -> None:
        self.assertEqual(self.supervise_codex("say(type='error', message='Reconnecting... 1/5 (stream disconnected before completion)')\n"
                                              "say(type='item.completed', item={'type': 'agent_message', 'text': 'on'})\ntime.sleep(60)", 2), "timeout")

    def test_a_provider_fault_stays_pending_however_often_it_happens(self) -> None:
        plan = make_plan(self.root, ["screen-landing"])
        first, real = plan["slots"][0]["id"], control._supervise
        with mock.patch.object(control, "_supervise", lambda run, *rest: {**real(run, *rest), **({"exit_reason": "provider_error"} if run.name == first else {})}):
            for _ in range(4):
                self.assertEqual(self.run_with({})["stopped_by"], ["provider_error"])
        self.assertIsNone(self.root.record(first))
        self.assertEqual(self.run_with({})["left"], 0)
        self.assertEqual((self.root.record(first)["attempts"], self.root.record(first)["exit_reason"]), (5, "completed"))

    def test_resume_keeps_finished_runs_and_restarts_a_broken_one_from_nothing(self) -> None:
        plan = make_plan(self.root, ["screen-landing"])
        self.assertEqual(self.run_with({}, limit=2)["left"], 4)
        done, broken = plan["slots"][0]["id"], plan["slots"][2]["id"]
        before = (self.root.runs / done / "run.json").read_bytes()
        (self.root.runs / broken).mkdir()
        (self.root.runs / broken / "half").write_text("x", encoding="utf-8")
        write_json(self.root.runs / f"{broken}.attempts.json", {"attempts": [{"started_at": "then", "exit_reason": None}]})
        self.assertEqual(self.run_with({})["left"], 0)
        self.assertEqual((self.root.runs / done / "run.json").read_bytes(), before)
        self.assertFalse((self.root.runs / broken / "half").exists())
        self.assertEqual([item["exit_reason"] for item in self.root.record(broken)["attempt_history"]], ["interrupted", "completed"])
        self.assertEqual(self.run_with({})["done_now"], 0)

    def test_the_agent_sees_its_skills_and_no_arm_name(self) -> None:
        plan = make_plan(self.root, ["screen-landing"])
        self.run_with({})
        for arm, expected in (("none", False), ("new", True)):
            project = self.root.runs / slot_id(plan, "screen-landing", arm) / "project"
            self.assertEqual((project / ".claude/skills/omh-show-reel/SKILL.md").is_file(), expected)
            relative = project.relative_to(self.root.path).as_posix()
            self.assertFalse(any(word in relative for word in ("none", "current", "new", "strong", "cheap", "landing")))

    def test_a_second_runner_and_a_live_plan_with_fake_endings_are_refused(self) -> None:
        plan = make_plan(self.root, ["screen-landing"])
        with control.only_runner(self.root), self.assertRaisesRegex(BenchError, "another"):
            self.run_with({})
        write_json(self.root.plan_file, {**plan, "live": True})
        with mock.patch.object(executors, "confinement"), mock.patch.object(executors, "refuse_billing"), self.assertRaisesRegex(BenchError, "fake"):
            self.run_with({"x": "good"})

    def test_everything_the_agent_started_ends_with_it(self) -> None:
        make_plan(self.root, ["screen-landing"], seconds=1)
        started = time.monotonic()
        outcome = control.run_slot(self.root, self.root.plan(), self.root.plan()["slots"][0], threading.Event(), behaviour="slow")
        self.assertEqual(outcome["exit_reason"], "timeout")
        self.assertLess(time.monotonic() - started, 20)


@unittest.skipUnless(FFMPEG, "ffmpeg and ffprobe required")
class FilmTests(ScratchCase):
    def finish(self, behaviours: dict[str, str], *, checkers: list | None = None) -> dict:
        plan = make_plan(self.root, ["film-korean-short"], checkers=checkers)
        by_slot = {slot_id(plan, "film-korean-short", arm): name for arm, name in behaviours.items()}
        control.run_plan(self.root, behaviours=by_slot)
        collect.collect_all(self.root)
        return plan

    def result(self, plan: dict, arm: str) -> dict:
        return self.root.result(slot_id(plan, "film-korean-short", arm))

    def test_corrupt_and_missing_films_lose_with_their_reason(self) -> None:
        plan = self.finish({"new": "corrupt", "current": "none"})
        self.assertEqual(self.result(plan, "new")["loss_reason"], "unplayable_film")
        self.assertEqual(self.result(plan, "current")["loss_reason"], "no_artifact (completed)")
        self.assertTrue(self.result(plan, "none")["usable"])
        rows = {tuple(row["comparison"]): row for row in report.pair_rows(self.root, plan) if row["tier"] == "strong"}
        self.assertEqual(rows["new", "none"]["winner"], "none")
        self.assertIn("unplayable", rows["new", "none"]["reason"])
        self.assertEqual(rows["new", "current"]["winner"], "tie")

    def test_shape_and_sound_are_checked_against_the_request(self) -> None:
        plan = self.finish({"new": "wrong_ratio", "current": "silent"})
        codes = lambda arm: {item["code"] for item in self.result(plan, arm)["findings"] if item["severity"] == "critical"}
        self.assertEqual((codes("new"), codes("current"), codes("none")), ({"wrong_aspect"}, {"missing_audio"}, set()))

    def test_the_real_film_checker_finds_a_black_film(self) -> None:
        config = [item for item in load_object(checks.CHECKERS_FILE)["checkers"] if item["id"] == "qa_check"]
        shutil.copytree(REPO / "src/skills/show_reel_toolkit/scripts", self.root.checkers / "src/skills/show_reel_toolkit/scripts")
        plan = self.finish({"new": "black"}, checkers=config)
        self.assertIn("all_black", {item["code"] for item in self.result(plan, "new")["findings"]})
        self.assertNotIn("all_black", {item["code"] for item in self.result(plan, "none")["findings"]})
        self.assertEqual(self.result(plan, "none")["unmeasured"], [])

    def test_a_name_in_the_metadata_is_recorded_and_gone_from_the_judged_copy(self) -> None:
        plan = self.finish({"new": "leak_meta"})
        slot = slot_id(plan, "film-korean-short", "new")
        self.assertEqual(set(self.result(plan, "new")["leaks"]["hidden"]), {"omh-show-reel", "visual-ab"})
        for name in ("blind.mp4", "sheet.png", "still-1.png"):
            data = (self.root.collected / slot / name).read_bytes()
            self.assertFalse(b"omh-show-reel" in data or b"visual-ab" in data, name)
        self.assertIsNone(judging.settled(self.root, next(pair for pair in judging.pairs(plan) if pair["first"] == slot)))

    def test_owner_page_hides_the_key_and_takes_each_choice_once(self) -> None:
        plan = self.finish({})
        built = judging.build_owner_page(self.root)
        self.assertEqual((built["pairs_shown"], built["cards"]), (2, 4))
        text = (self.root.owner_page / "index.html").read_text(encoding="utf-8")
        data = json.loads(text.split("const DATA = ", 1)[1].split(";\n", 1)[0])
        for slot in plan["slots"]:
            self.assertNotIn(slot["id"], text)
        self.assertFalse(any(f'"{word}"' in text for word in ("new", "current", "strong", "cheap")))
        self.assertEqual({path.name for path in self.root.owner_page.iterdir()}, {"index.html", "media"})
        with self.assertRaisesRegex(BenchError, "already exists"):
            judging.build_owner_page(self.root)

        key = {row["card"]: row for row in load_object(self.root.judging / "owner-key.json")["cards"]}
        news = {slot["id"] for slot in plan["slots"] if slot["arm"] == "new"}
        choice = lambda card: "left" if key[card["card"]]["left"] in news else "right"
        rows = [{"card": card["card"], "choice": choice(card), "problems": {"left": [], "right": []}, "watched": {"left": 1, "right": 1}, "note": ""} for card in data["cards"]]
        saved = self.scratch / "film-choices.json"
        write = lambda choices, page=data["page"]: write_json(saved, {"schema_version": "omh_visual_ab_owner_choices/v1", "page": page, "choices": choices})

        write(rows, page="other")
        with self.assertRaisesRegex(BenchError, "not saved by"):
            judging.import_choices(self.root, saved)
        write([*rows, rows[0]])
        with self.assertRaisesRegex(BenchError, "judged twice"):
            judging.import_choices(self.root, saved)
        write(rows[:1])
        self.assertEqual(judging.import_choices(self.root, saved)["recorded"], 1)
        write(rows)
        self.assertEqual(judging.import_choices(self.root, saved)["new"], 3)
        changed = copy.deepcopy(rows)
        changed[0]["choice"] = "tie"
        write(changed)
        with self.assertRaisesRegex(BenchError, "differ"):
            judging.import_choices(self.root, saved)

        won = [row for row in report.pair_rows(self.root, plan) if row["comparison"] == ["new", "current"]]
        self.assertEqual([(row["winner"], row["decided_by"]) for row in won], [("new", "owner")] * 2)

    def test_screens_are_pictured_and_their_failures_named(self) -> None:
        plan = make_plan(self.root, ["screen-landing", "screen-small-edit"])
        plan["tools"]["browser"] = fake_browser(self.scratch / "browser")
        write_json(self.root.plan_file, plan)
        landing = {arm: slot_id(plan, "screen-landing", arm) for arm in ("none", "current", "new")}
        edits = {arm: slot_id(plan, "screen-small-edit", arm) for arm in ("none", "new")}
        control.run_plan(self.root, behaviours={landing["current"]: "black", landing["new"]: "leak_visible", edits["none"]: "none"})
        collect.collect_all(self.root)
        self.assertTrue(self.root.result(landing["none"])["usable"])
        self.assertEqual(set(self.root.result(landing["none"])["pictures"]), set(collect.SCREENS))
        self.assertEqual(self.root.result(landing["current"])["loss_reason"], "blank_page")
        self.assertEqual(self.root.result(landing["new"])["leaks"]["visible"], ["omh-frontend"])
        self.assertEqual(self.root.result(edits["none"])["loss_reason"], "input_unchanged")
        self.assertIn("excess_change", {item["code"] for item in self.root.result(edits["new"])["findings"]})

    def test_a_sound_track_without_sound_is_missing_sound(self) -> None:
        tools = executors.Tools(shutil.which("ffmpeg"), shutil.which("ffprobe"))
        expect = next(task for task in tasks.load() if task["id"] == "film-korean-short")["expect"]
        found = {}
        for name, source in (("empty", "anullsrc=d=20"), ("under", "sine=d=20,volume=-37dB"), ("over", "sine=d=20,volume=-27dB")):
            film = self.scratch / f"{name}.mp4"
            subprocess.run([tools.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=270x480:r=10:d=20", "-f", "lavfi", "-i", source,
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(film)], check=True)
            facts = checks.probe_film(film, tools)
            found[name] = [(item["code"], item["severity"]) for item in checks.expected_film(facts, expect)]
            self.assertEqual(checks.expected_film(facts, {**expect, "audio": "optional"}), [])
        self.assertEqual(found, {"empty": [("missing_audio", "critical")], "under": [("missing_audio", "critical")], "over": []})

    def test_the_owner_sees_a_new_film_whose_rival_failed(self) -> None:
        plan = self.finish({"current": "none"})
        built = judging.build_owner_page(self.root)
        self.assertEqual((built["pairs_shown"], built["shown_alone"], built["cards"]), (1, 1, 3))
        data = json.loads((self.root.owner_page / "index.html").read_text(encoding="utf-8").split("const DATA = ", 1)[1].split(";\n", 1)[0])
        single = next(card for card in data["cards"] if "right" not in card)
        new = slot_id(plan, "film-korean-short", "new")
        row = lambda: next(item for item in report.slot_rows(self.root, plan) if item["id"] == new)
        self.assertFalse(row()["viewed"])
        saved = self.scratch / "film-choices.json"
        for choice, refused in (("left", True), ("seen", False)):
            write_json(saved, {"schema_version": "omh_visual_ab_owner_choices/v1", "page": data["page"], "choices": [
                {"card": single["card"], "choice": choice, "problems": {"left": ["cut_text"]}, "watched": {"left": 1}, "note": ""}]})
            if refused:
                with self.assertRaisesRegex(BenchError, "unknown card or choice"):
                    judging.import_choices(self.root, saved)
        self.assertEqual(judging.import_choices(self.root, saved)["chosen_before_watching_to_the_end"], 0)
        self.assertTrue(row()["viewed"])
        self.assertIn("owner: cut_text", row()["critical"])

    def test_the_reference_clip_is_as_described(self) -> None:
        task = next(task for task in tasks.load() if task["id"] == "film-remake")
        tasks.build_inputs(task, self.scratch / "inputs", baseline_ref="unused", ffmpeg=shutil.which("ffmpeg"))
        facts = checks.probe_film(self.scratch / "inputs/inputs/reference.mp4", executors.Tools(shutil.which("ffmpeg"), shutil.which("ffprobe")))
        self.assertEqual((facts["seconds"], facts["width"], facts["height"], facts["fps"], facts["audio_codec"]), (8.0, 1280, 720, 30.0, "aac"))
        self.assertEqual(checks.expected_film(facts, task["expect"]), [])


class CheckTests(ScratchCase):
    CHECKER = {"id": "c", "rules": [{"number": "a.total", "above": 1, "code": "too_many", "severity": "critical"},
                                    {"list": "rows", "where": {"status": "HOLD"}, "code": "name", "unmeasured": True},
                                    {"list": "rows", "where": {"status": "BAD"}, "code": "name", "severity": {"x": "critical", "default": "defect"}}]}

    def test_rules_at_and_over_the_limit(self) -> None:
        rows = [{"status": "BAD", "name": "x"}, {"status": "BAD", "name": "y"}, {"status": "HOLD", "name": "z"}, {"status": "PASS", "name": "p"}]
        findings, unmeasured = checks.apply_rules(self.CHECKER, {"a": {"total": 1}, "rows": rows})
        self.assertEqual([(item["code"], item["severity"]) for item in findings], [("x", "critical"), ("y", "defect")])
        self.assertEqual(len(unmeasured), 1)
        self.assertEqual(checks.apply_rules(self.CHECKER, {"a": {"total": 2}, "rows": []})[0][0]["code"], "too_many")

    def test_only_a_measured_fact_may_be_critical_on_a_checkers_word(self) -> None:
        config = load_object(checks.CHECKERS_FILE)
        rated = {(item["id"], code): value for item in config["checkers"] for rule in item["rules"] if isinstance(rule.get("severity"), dict) for code, value in rule["severity"].items()}
        self.assertEqual({key for key, value in rated.items() if value == "critical"}, {("qa_check", "all_black")})
        page = next(item for item in config["checkers"] if item["id"] == "page_check")
        page["rules"][0]["severity"]["clipped_text"] = "critical"
        self.assertTrue(any("clipped_text" in text for text in checks.problems(config)))

    def test_a_missing_measurement_is_not_a_clean_one(self) -> None:
        self.assertEqual(checks.apply_rules(self.CHECKER, {})[0], [])
        self.assertEqual(len(checks.apply_rules(self.CHECKER, {})[1]), 3)

    def test_a_checker_may_print_its_report_or_write_it(self) -> None:
        body = "import json,pathlib,sys\nout=pathlib.Path(sys.argv[1])\nout.mkdir()\n(out/'r.json').write_text(json.dumps({'rows':[{'name':'x'}]}))\nprint('{}')\n"
        (self.scratch / "tool.py").write_text(body, encoding="utf-8")
        checker = {"id": "c", "kind": "screen", "script": "tool.py", "python": "runner", "args": ["{out}"], "ok_exit_codes": [0],
                   "rules": [{"list": "rows", "code": "name", "severity": {"default": "defect"}}]}
        ask = lambda **change: checks.run_checkers("screen", self.scratch / "a.html", snapshot_dir=self.scratch, config=[{**checker, **change}],
                                                   tools=executors.Tools("ffmpeg", "ffprobe"))[:2]
        self.assertEqual([item["code"] for item in ask(report="{out}/r.json")[0]], ["x"])
        (self.scratch / "tool.py").write_text(body.replace("{'name':'x'}", "{'name':'x','crop':'c/1.png'}").replace("out.mkdir()", "(out/'c').mkdir(parents=True);(out/'c/1.png').write_bytes(b'p')"), encoding="utf-8")
        rated = {**checker, "report": "{out}/r.json", "rules": [{"list": "rows", "code": "name", "severity": {"default": "suspect"}}]}
        [kept], _, _ = checks.run_checkers("screen", self.scratch / "a.html", snapshot_dir=self.scratch, config=[rated], tools=executors.Tools("ffmpeg", "ffprobe"), keep=self.scratch / "kept")
        self.assertEqual((self.scratch / "kept" / kept["detail"]["crop"]).read_bytes(), b"p")
        (self.scratch / "tool.py").write_text(body, encoding="utf-8")
        for change in ({}, {"report": "{out}/absent.json"}, {"report": "{out}/r.json", "ok_exit_codes": [5]}):
            findings, unmeasured = ask(**change)
            self.assertEqual((findings, len(unmeasured)), ([], 1), change)

    @posix_only
    def test_the_page_checkers_python_may_be_a_command_of_several_words(self) -> None:
        (self.scratch / "tool.py").write_text("import json,os\nprint(json.dumps({'rows':[{'name':os.environ['WORD']}]}))", encoding="utf-8")
        checker = {"id": "c", "kind": "screen", "script": "tool.py", "python": "checker", "args": [], "ok_exit_codes": [0],
                   "rules": [{"list": "rows", "code": "name", "severity": {"default": "defect"}}]}
        for command in (f"/usr/bin/env WORD=x {shlex.quote(sys.executable)}",):
            findings, unmeasured, _ = checks.run_checkers("screen", self.scratch / "a.html", snapshot_dir=self.scratch, config=[checker],
                                                          tools=executors.Tools("ffmpeg", "ffprobe", checker_python=command))
            self.assertEqual(([item["code"] for item in findings], unmeasured), (["x"], []))
        checks.refuse_without_playwright(f"{shlex.quote(sys.executable)} -c pass")
        for command in (f"{shlex.quote(sys.executable)} -I -S", str(self.scratch / "absent")):
            with self.assertRaisesRegex(BenchError, "Playwright"):
                checks.refuse_without_playwright(command)

    def test_page_check_rows_become_findings(self) -> None:
        checker = next(item for item in load_object(checks.CHECKERS_FILE)["checkers"] if item["id"] == "page_check")
        rows = [{"check": "clipped_text", "run": "phone-light"}, {"check": "low_contrast", "run": "phone-light"}]
        self.assertEqual([(item["code"], item["severity"]) for item in checks.apply_rules(checker, {"findings": rows})[0]],
                         [("clipped_text", "suspect"), ("low_contrast", "defect")])

    @unittest.skipUnless(find_spec("playwright"), "Playwright required: uv run --offline --with playwright python -m unittest ...")
    def test_the_real_page_checkers_measure_everything_their_rules_name(self) -> None:
        recorded = checks.snapshot(self.scratch / "copy")
        good = "<!doctype html><html lang=en><meta name=viewport content='width=device-width'><title>t</title><h1>Orders</h1>"
        found = {}
        for name, extra in (("clean", ""), ("broken", "<button style='height:20px'>Go</button><div style='width:900px'>wide</div>")):
            page = self.scratch / f"{name}.html"
            page.write_text(good + extra, encoding="utf-8")
            findings, unmeasured, _ = checks.run_checkers("screen", page, snapshot_dir=self.scratch / "copy", config=recorded["config"], tools=executors.Tools("ffmpeg", "ffprobe"))
            self.assertEqual(unmeasured, [])
            found[name] = {(item["source"], item["code"]) for item in findings}
        self.assertEqual(found["clean"], set())
        self.assertLessEqual({("phone_check", "phone_horizontal_overflow"), ("phone_check", "small_touch_targets"), ("page_check", "horizontal_overflow")}, found["broken"])

    @posix_only
    def test_a_suspicion_without_a_crop_gets_a_tall_picture_of_its_screen(self) -> None:
        page = self.scratch / "page.html"
        page.write_text("<p>x</p>", encoding="utf-8")
        tools = executors.Tools("ffmpeg", "ffprobe", browser=fake_browser(self.scratch / "browser"))
        cut = {"code": "clipped_text", "severity": "suspect", "source": "page_check"}
        items = [{**cut, "detail": {"crop": "page_check-01.png", "worst_in": "tablet-dark"}}, {**cut, "detail": {"crop": None, "worst_in": "tablet-dark"}},
                 {"code": "phone_horizontal_overflow", "severity": "suspect", "source": "phone_check", "detail": 40}, {**cut, "severity": "defect", "detail": {}}]
        collect.show_suspects(items, page, self.scratch, tools)
        self.assertEqual([item.get("evidence") for item in items], ["evidence/page_check-01.png", "evidence/tablet.png", "evidence/phone.png", None])
        size = lambda name: tuple(int.from_bytes((self.scratch / "evidence" / name).read_bytes()[at:at + 4], "big") for at in (16, 20))
        self.assertEqual((size("tablet.png"), size("phone.png")), ((820, 3000), (390, 3000)))

    @posix_only
    def test_a_browser_that_ignores_the_asked_size_is_refused(self) -> None:
        page = self.scratch / "page.html"
        page.write_text("<p>x</p>", encoding="utf-8")
        with self.assertRaisesRegex(BenchError, "500x844.*390x844"):
            collect.picture_screen(page, self.scratch, executors.Tools("ffmpeg", "ffprobe", browser=fake_browser(self.scratch / "wide", narrowest=500)))
        self.assertFalse((self.scratch / "phone.png").exists())
        made = collect.picture_screen(page, self.scratch, executors.Tools("ffmpeg", "ffprobe", browser=fake_browser(self.scratch / "right")))
        self.assertEqual(set(made), set(collect.SCREENS))

    def test_a_checker_changed_after_the_plan_is_refused(self) -> None:
        folder = self.scratch / "checkers/scripts"
        folder.mkdir(parents=True)
        (folder / "a.py").write_text("1", encoding="utf-8")
        recorded = {"folders": {"scripts": tree_digest(folder)}}
        checks.verify_snapshot(self.scratch / "checkers", recorded)
        (folder / "a.py").write_text("2", encoding="utf-8")
        with self.assertRaisesRegex(BenchError, "changed after the plan"):
            checks.verify_snapshot(self.scratch / "checkers", recorded)

    def test_edit_size_counts_only_what_changed(self) -> None:
        before, after = self.scratch / "before", self.scratch / "after"
        shutil.copytree(LANE / "fixtures/pricing-page", before)
        shutil.copytree(before, after)
        names = ["index.html", "style.css"]
        self.assertEqual(checks.edit_size(before, after, names)["changed_lines"], 0)
        page = after / "index.html"
        page.write_text(page.read_text(encoding="utf-8").replace('href="#team">Start free', 'href="#team">Talk to us'), encoding="utf-8")
        self.assertEqual(checks.edit_size(before, after, names)["changed_lines"], 1)
        page.write_text("<h1>new</h1>", encoding="utf-8")
        (after / "extra.js").write_text("1", encoding="utf-8")
        size = checks.edit_size(before, after, names)
        self.assertGreater(size["changed_lines"], 50)
        self.assertEqual(size["added_files"], ["extra.js"])

    def test_names_are_found_in_visible_text_only_when_visible(self) -> None:
        wanted = ("omh-frontend", "visual-ab")
        page = "<style>.omh-frontend{}</style><script>'visual-ab'</script><p class='omh-frontend'>Hello</p>"
        self.assertEqual(collect.marks_in(collect.visible_text(page), wanted), [])
        self.assertEqual(collect.marks_in(collect.visible_text("<p>By omh-frontend.</p>"), wanted), ["omh-frontend"])
        self.assertEqual(collect.marks_in("omh-frontend-refactor", wanted), [])

    def test_likeness_is_one_for_equal_work_and_lower_for_other_work(self) -> None:
        other = {"palette": [0, 1], "layout": [[2, 1, 0]]}
        self.assertEqual(collect.alike(GRADIENT, GRADIENT), {"palette": 1.0, "layout": 1.0})
        self.assertEqual(collect.alike({"palette": [1, 0], "layout": GRADIENT["layout"]}, other), {"palette": 0.0, "layout": 0.0})


class JudgingTests(ScratchCase):
    def setUp(self) -> None:
        super().setUp()
        self.plan = make_plan(self.root, ["screen-landing"])
        self.pair = next(pair for pair in judging.pairs(self.plan) if pair["comparison"] == ["new", "current"] and pair["tier"] == "strong")

    def picture_everything(self) -> None:
        for slot in self.plan["slots"]:
            folder = self.root.collected / slot["id"]
            put_result(self.root, slot["id"], pictures={name: f"{name}.png" for name in collect.SCREENS})
            for name in collect.SCREENS:
                (folder / f"{name}.png").write_bytes(b"png")

    def test_the_second_pass_swaps_sides_and_disagreement_is_a_tie(self) -> None:
        first, second = (judging.sides(self.plan, self.pair, turn) for turn in (1, 2))
        self.assertEqual((first["left"], first["right"]), (second["right"], second["left"]))
        side = {turn: next(name for name, slot in given.items() if slot == self.pair["first"]) for turn, given in ((1, first), (2, second))}
        self.assertEqual(judging.verdict(self.plan, self.pair, side)["winner"], "first")
        self.assertEqual(judging.verdict(self.plan, self.pair, {1: "left", 2: "left"})["winner"], "tie")
        self.assertEqual(judging.verdict(self.plan, self.pair, {1: side[1], 2: "tie"})["winner"], "tie")
        self.assertIsNone(judging.verdict(self.plan, self.pair, {1: "left"})["winner"])

    def test_pairs_that_need_no_judge(self) -> None:
        new, current = self.pair["first"], self.pair["second"]
        self.assertEqual(judging.settled(self.root, self.pair)["state"], "waiting")
        put_result(self.root, new, usable=False)
        put_result(self.root, current)
        self.assertEqual(judging.settled(self.root, self.pair)["winner"], "second")
        put_result(self.root, new, leaks={"hidden": [], "visible": ["omh-frontend"]})
        self.assertEqual(judging.settled(self.root, self.pair)["winner"], "tie")
        put_result(self.root, new, sha="same")
        put_result(self.root, current, sha="same")
        self.assertEqual(judging.settled(self.root, self.pair)["reason"], "identical work")
        put_result(self.root, new, leaks={"hidden": ["omh-frontend"], "visible": []})
        self.assertIsNone(judging.settled(self.root, self.pair))

    def test_a_judgement_is_asked_once_and_a_side_habit_cannot_win(self) -> None:
        self.picture_everything()
        judge = executors.Model.parse("fake:judge")
        self.assertEqual(judging.judge_with_model(self.root, judge, limit=3)["asked"], 3)
        again = judging.judge_with_model(self.root, judge)
        self.assertEqual((again["asked"], again["already_answered"]), (5, 3))
        self.assertEqual({row["winner"] == "tie" for row in report.pair_rows(self.root, self.plan)}, {False})
        with self.assertRaisesRegex(BenchError, "another model"):
            judging.judge_with_model(self.root, executors.Model.parse("fake:other"))
        shutil.rmtree(self.root.judging)
        judging.judge_with_model(self.root, judge, fake_rule="left")
        self.assertEqual({row["winner"] for row in report.pair_rows(self.root, self.plan)}, {"tie"})

    def test_the_judges_folder_and_question_name_no_arm(self) -> None:
        self.picture_everything()
        names = judging._lay_out(self.root, self.plan, self.pair, judging.sides(self.plan, self.pair, 1), self.scratch / "seen")
        self.assertEqual(names, [f"{side}-{name}.png" for side in ("left", "right") for name in collect.SCREENS])
        prompt = judging.judge_prompt(self.plan["tasks"][0], names)
        for word in ("omh", "skill", "arm", self.pair["first"], self.pair["second"]):
            self.assertNotIn(word, prompt.lower().replace("charm", ""))

    def test_a_new_screen_whose_rival_failed_is_still_looked_at(self) -> None:
        self.picture_everything()
        for slot in self.plan["slots"]:
            if slot["arm"] != "new":
                put_result(self.root, slot["id"], usable=False)
        judge = executors.Model.parse("fake:judge")
        viewed = lambda: [row["viewed"] for row in report.slot_rows(self.root, self.plan) if row["arm"] == "new"]
        self.assertEqual(viewed(), [False, False])
        self.assertEqual(judging.judge_with_model(self.root, judge, limit=1)["asked"], 1)
        self.assertEqual(viewed(), [False, False])
        self.assertEqual(judging.judge_with_model(self.root, judge)["asked"], 3)
        self.assertEqual(viewed(), [True, True])
        self.assertEqual(judging.judge_with_model(self.root, judge)["asked"], 0)
        names = judging._lay_out(self.root, self.plan, self.pair, {"work": self.pair["first"]}, self.scratch / "seen")
        self.assertEqual(names, [f"work-{name}.png" for name in collect.SCREENS])
        prompt = judging.judge_prompt(self.plan["tasks"][0], names)
        self.assertNotIn('"choice"', prompt)
        self.assertEqual(judging.read_answer('{"work": {"defects": ["cut_text"], "factual_errors": []}}', "screen", ("work",))["work"]["defects"], ["cut_text"])

    def test_a_result_seen_in_another_pair_is_not_asked_about_alone(self) -> None:
        self.picture_everything()
        for slot in self.plan["slots"]:
            if slot["arm"] == "current":
                put_result(self.root, slot["id"], usable=False)
        self.assertEqual(judging.judge_with_model(self.root, executors.Model.parse("fake:judge"))["asked"], 4)
        self.assertEqual({row["viewed"] for row in report.slot_rows(self.root, self.plan) if row["arm"] == "new"}, {True})

    SUSPICION = {"code": "clipped_text", "severity": "suspect", "source": "page_check", "evidence": "phone.png", "detail": {"selector": "h1", "seen_in": ["phone-light"]}}

    def suspect_everything(self) -> None:
        self.picture_everything()
        for slot in self.plan["slots"]:
            put_result(self.root, slot["id"], pictures={name: f"{name}.png" for name in collect.SCREENS}, findings=[self.SUSPICION])

    def strong_rows(self) -> dict:
        return {row["arm"]: row for row in report.slot_rows(self.root, self.plan) if row["tier"] == "strong"}

    def test_the_owner_marks_each_suspicion_without_learning_its_arm(self) -> None:
        self.suspect_everything()
        waiting = suspects.waiting(self.root)
        self.assertEqual((len(waiting), [row["ref"] for row in waiting]), (6, sorted(row["ref"] for row in waiting)))
        for row in waiting:
            self.assertTrue(Path(row["look_at"]).is_file())
        report.build(self.root)
        listed = [json.dumps(waiting), *(path.name for path in self.root.suspects.iterdir())]
        text = " ".join(listed)
        self.assertFalse([slot["id"] for slot in self.plan["slots"] if slot["id"] in text])
        self.assertFalse(any(word in text for word in ('"new"', '"current"', "strong", "cheap")))
        for name in ("report.json", "report.md"):
            written = (self.root.path / name).read_text(encoding="utf-8")
            self.assertIn(waiting[0]["ref"], written)
            for line in written.splitlines():
                self.assertFalse("page_check: clipped_text" in line, line)
        built = load_object(self.root.path / "report.json")
        self.assertEqual({row["suspected"] for row in built["runs"]}, {report.HELD_BACK})

        by_slot = {row["slot"]: row["ref"] for row in suspects.found(self.root, self.plan)}
        mine = {arm: by_slot[row["id"]] for arm, row in self.strong_rows().items()}
        self.assertEqual(suspects.mark(self.root, [f"{mine['new']}=real", f"{mine['current']}=fine"])["open"], 4)
        built = report.build(self.root)
        self.assertEqual((built["decision"]["critical_defects"], built["decision"]["confirmed_suspects_held_back"]), ({}, 1))
        self.assertNotEqual(built["decision"]["outcome"], "not_met")
        self.assertEqual([row["critical"] for row in built["runs"]], [[]] * 6)
        self.assertEqual({row["suspected"] for row in built["runs"]}, {report.HELD_BACK})
        for name in ("report.json", "report.md"):
            self.assertNotIn("page_check: clipped_text", (self.root.path / name).read_text(encoding="utf-8"))
        suspects.mark(self.root, [f"{mine['new']}=real"])
        for words, refusal in (([f"{mine['new']}=fine"], "already"), (["nothere1=real"], "unknown"), ([f"{mine['none']}=perhaps"], "REF=real"), ([f"{mine['none']}=real", f"{mine['none']}=fine"], "twice")):
            with self.assertRaisesRegex(BenchError, refusal):
                suspects.mark(self.root, words)
        self.assertEqual(self.strong_rows()["none"]["critical"], [])
        suspects.mark(self.root, [f"{row['ref']}=fine" for row in suspects.waiting(self.root)])
        built = report.build(self.root)
        self.assertEqual({type(row["suspected"]) for row in built["runs"]}, {list})
        rows = {row["arm"]: row["critical"] for row in built["runs"] if row["tier"] == "strong"}
        self.assertEqual(rows, {"new": ["owner: page_check: clipped_text"], "current": [], "none": []})
        self.assertEqual((built["decision"]["outcome"], built["decision"]["confirmed_suspects_held_back"], len(built["decision"]["critical_defects"])), ("not_met", 0, 1))

    def test_one_overflow_seen_by_three_checkers_is_one_suspicion(self) -> None:
        slot = self.pair["first"]
        page = {"code": "horizontal_overflow", "severity": "suspect", "source": "page_check", "evidence": "evidence/page_check-01.png",
                "detail": {"crop": "page_check-01.png", "selector": "document", "seen_in": ["phone-light"], "measured": {"widest": "body > div", "overflow_px": 40}}}
        phone = {"code": "phone_horizontal_overflow", "severity": "suspect", "source": "phone_check", "evidence": "evidence/phone.png", "detail": 40}
        desktop = {**phone, "code": "desktop_horizontal_overflow", "source": "desktop_check", "evidence": "evidence/desktop.png"}
        put_result(self.root, slot, findings=[phone, desktop, page, self.SUSPICION])
        rows = suspects.found(self.root, self.plan)
        self.assertEqual(sorted((row["name"], row["evidence"]) for row in rows), [("page_check: clipped_text", "phone.png"), ("page_check: horizontal_overflow", "evidence/page_check-01.png")])
        put_result(self.root, slot, findings=[phone, desktop])
        self.assertEqual(len(suspects.found(self.root, self.plan)), 1)

    def test_a_mark_stays_with_its_finding_and_never_moves_to_another(self) -> None:
        slot = self.pair["first"]
        other = {**self.SUSPICION, "detail": {"selector": "h2", "seen_in": ["phone-light"]}}
        refs = lambda *findings, **more: {row["detail"]["selector"]: row["ref"] for row in (put_result(self.root, slot, findings=list(findings), **more), suspects.found(self.root, self.plan))[1]}
        before = refs(self.SUSPICION, other)
        self.assertEqual(len(set(before.values())), 2)
        self.assertEqual(refs(other, self.SUSPICION), before)
        self.assertEqual(refs(other), {"h2": before["h2"]})
        self.assertNotEqual(refs(other, sha="another page")["h2"], before["h2"])

    def test_two_judge_passes_settle_a_suspicion_and_a_split_leaves_it_to_the_owner(self) -> None:
        self.suspect_everything()
        judge = executors.Model.parse("fake:judge")
        self.assertEqual(judging.judge_with_model(self.root, judge)["asked"], 8 + 12)
        self.assertEqual(judging.judge_with_model(self.root, judge)["asked"], 0)
        self.assertEqual(suspects.waiting(self.root), [])
        self.assertEqual({row["state"] for row in suspects.found(self.root, self.plan)}, {"dismissed"})
        first, second = suspects.found(self.root, self.plan)[:2]
        for row, turns in ((first, (1, 2)), (second, (1,))):
            for turn in turns:
                place = self.root.judging / "model" / f"suspect-{row['ref']}-{turn}.json"
                write_json(place, {**load_object(place), "real": True})
        states = {row["ref"]: (row["state"], row["by"]) for row in suspects.found(self.root, self.plan)}
        self.assertEqual((states[first["ref"]], states[second["ref"]]), (("confirmed", "judge"), ("open", None)))
        suspects.mark(self.root, [f"{first['ref']}=fine", f"{second['ref']}=real"])
        states = {row["ref"]: (row["state"], row["by"]) for row in suspects.found(self.root, self.plan)}
        self.assertEqual((states[first["ref"]], states[second["ref"]]), (("dismissed", "owner"), ("confirmed", "owner")))
        third = suspects.found(self.root, self.plan)[2]
        for turn in (1, 2):
            place = self.root.judging / "model" / f"suspect-{third['ref']}-{turn}.json"
            write_json(place, {**load_object(place), **judging.read_mark('{"real": null, "reason": "the place is not in the picture"}')})
        self.assertEqual(suspects.found(self.root, self.plan)[2]["state"], "open")
        for text in ("real", '{"real": "yes"}', "{broken", '{"reason": "x"}'):
            with self.assertRaises(BenchError):
                judging.read_mark(text)

    def test_a_film_suspicion_gives_its_time_and_waits_for_the_owner(self) -> None:
        root = Root(self.scratch / "films")
        plan = make_plan(root, ["film-idea"])
        slot = slot_id(plan, "film-idea", "new")
        put_result(root, slot, findings=[{"code": "black_stretch", "severity": "suspect", "source": "qa_check", "detail": {"start": 72.5, "end": 74.25}}])
        (root.collected / slot / "blind.mp4").write_bytes(b"film")
        [row] = suspects.waiting(root)
        self.assertIn("1:12.50 to 1:14.25", row["where"])
        self.assertEqual(Path(row["look_at"]).name, f"{row['ref']}.mp4")
        wide = {"detail": {"selector": "document", "seen_in": ["phone-light"], "measured": {"overflow_px": 9, "widest": "body > div"}}}
        self.assertEqual(suspects.where(wide), "body > div, 9 px past the edge (phone-light)")
        self.assertEqual(judging.judge_with_model(root, executors.Model.parse("fake:judge"))["asked"], 0)

    def test_what_both_judge_passes_see_counts_in_every_arm(self) -> None:
        fact = {"code": "wrong_aspect", "severity": "critical", "source": "probe", "detail": ""}
        for slot in self.plan["slots"]:
            put_result(self.root, slot["id"])
        for pair in judging.pairs(self.plan):
            for turn in judging.PASSES:
                view = {"defects": ["cut_text"], "factual_errors": []}
                write_json(self.root.judging / "model" / f"{pair['id']}-{turn}.json", {"choice": "tie", "sides": judging.sides(self.plan, pair, turn), "left": view, "right": view})
        self.assertEqual({tuple(row["critical"]) for row in self.strong_rows().values()}, {("judge: cut_text",)})
        put_result(self.root, self.pair["first"], findings=[fact])
        self.assertIn("probe: wrong_aspect", self.strong_rows()["new"]["critical"])

    def test_a_fact_nobody_supplied_counts_only_where_facts_were_supplied(self) -> None:
        found = {task["id"]: "nobody supplied" in judging.judge_prompt(task, ["left-sheet.png"]) for task in tasks.load()}
        self.assertEqual({name for name, counted in found.items() if counted}, {"film-product", "screen-landing", "screen-data", "screen-korean-mobile"})

    def test_a_judge_that_is_not_alone_or_uses_a_key_is_refused(self) -> None:
        self.picture_everything()
        start = {"type": "system", "subtype": "init", "skills": [], "mcp_servers": [], "plugins": [], "apiKeySource": "none"}
        part = {"defects": [], "factual_errors": []}
        done = {"type": "result", "is_error": False, "result": json.dumps({"choice": "tie", "reason": "", "left": part, "right": part})}
        for change, refused in (({}, None), ({"apiKeySource": "ANTHROPIC_API_KEY"}, "API key"), ({"skills": ["omh-frontend"]}, "skills differ")):
            script = f"print({json.dumps({**start, **change})!r}); print({json.dumps(done)!r})"
            with mock.patch.object(executors, "agent_command", return_value=[sys.executable, "-c", script]), mock.patch.object(executors, "prepare_run", lambda run, *_: (run / "project").mkdir()), \
                    mock.patch.object(executors, "confined", lambda command, *_: command):
                ask = lambda: judging._ask(self.root, self.plan, self.pair, judging.sides(self.plan, self.pair, 1), executors.Model("claude", "m"),
                                           executors.Tools("ffmpeg", "ffprobe"), "steady")
                if refused:
                    with self.assertRaisesRegex(BenchError, refused):
                        ask()
                else:
                    self.assertEqual(ask()["choice"], "tie")

    def test_an_answer_out_of_form_is_refused(self) -> None:
        part = {"defects": ["cut_text", "ugly", "wrong_shape"], "factual_errors": ["since 1987"]}
        good = json.dumps({"choice": "left", "reason": "r", "left": part, "right": {"defects": [], "factual_errors": []}})
        self.assertEqual(judging.read_answer(f"Here: {good}", "screen")["left"], {"defects": ["cut_text"], "factual_errors": ["since 1987"]})
        self.assertEqual(judging.read_answer(good, "film")["left"]["defects"], ["cut_text", "wrong_shape"])
        for text in ("left", '{"choice": "A"}', '{"choice": "left"}', "{broken"):
            with self.assertRaises(BenchError):
                judging.read_answer(text, "film")


class DecisionTests(unittest.TestCase):
    PLAN = {"decision": load_object(LANE / "manifest.json")["decision"], "live": True}

    def decide(self, wins: int, *, pairs: int = 16, critical: list[str] | None = None, unmeasured: list[str] | None = None, open_pairs: int = 0,
               unseen: int = 0, usable: bool = True, suspected: tuple[str, str] | None = None) -> dict:
        winners = ["new"] * wins + ["tie"] * (pairs - wins - open_pairs) + [None] * open_pairs
        rows = [{"comparison": ["new", "current"], "repeat": 0, "winner": winner} for winner in winners]
        runs = [{"id": f"r{index}", "arm": "new", "repeat": 0, "collected": True, "critical": critical if index == 0 and critical else [], "exit_reason": "completed", "suspected": [],
                 "unmeasured": unmeasured if index == 0 and unmeasured else [], "usable": usable, "viewed": index >= unseen} for index in range(pairs)]
        if suspected:
            runs.append({**runs[-1], "id": "s", "arm": suspected[0], "suspected": [{"ref": "x", "what": "clipped_text", "state": suspected[1], "by": None}]})
            if suspected[0] == "new":
                del runs[-2]
        return report.decide(self.PLAN, rows, runs)

    def test_the_rule_at_its_edge(self) -> None:
        self.assertEqual(self.decide(12)["outcome"], "met")
        self.assertEqual(self.decide(11)["outcome"], "not_met")
        self.assertEqual(self.decide(16, critical=["probe: missing_audio"])["outcome"], "not_met")

    def test_what_was_not_measured_or_chosen_leaves_it_open(self) -> None:
        self.assertEqual(self.decide(16, unmeasured=["phone_check: absent"])["outcome"], "incomplete")
        self.assertEqual(self.decide(12, open_pairs=4)["outcome"], "incomplete")
        self.assertEqual(self.decide(12, pairs=14)["outcome"], "incomplete")

    def test_a_result_nobody_looked_at_leaves_it_open(self) -> None:
        self.assertEqual(self.decide(16, unseen=1)["outcome"], "incomplete")
        self.assertIn("1 new result(s) have not been looked at", self.decide(16, unseen=1)["unfinished"][0])
        self.assertEqual(self.decide(0, unseen=16, usable=False)["outcome"], "not_met")

    def test_a_critical_defect_settles_it_whatever_is_missing(self) -> None:
        self.assertEqual(self.decide(12, critical=["probe: missing_audio"], unmeasured=["qa_check: loudness"], open_pairs=4)["outcome"], "not_met")

    def test_an_open_suspicion_in_any_arm_leaves_it_open(self) -> None:
        for arm in ("new", "current", "none"):
            decided = self.decide(12, suspected=(arm, "open"))
            self.assertEqual((decided["outcome"], decided["open_suspects"]), ("incomplete", 1), arm)
            self.assertFalse(any(name in " ".join(decided["unfinished"]) for name in ("new", "current", "none")))
            self.assertEqual(self.decide(12, suspected=(arm, "dismissed"))["outcome"], "met", arm)

    def test_the_report_compares_no_defect_counts_between_arms(self) -> None:
        row = report.arm_rows({"arms": {arm: {"skills": []} for arm in ("none", "current", "new")}}, [])[0]
        self.assertFalse({"defects", "critical_defects"} & set(row))
        self.assertIn("checkers are scripts of the new skills", load_object(LANE / "manifest.json")["claim_boundary"])

    def test_an_empty_comparison_has_no_rate(self) -> None:
        self.assertIsNone(report.counts([], ["new", "current"])["win_rate"]["percent"])


class CommandLineTests(ScratchCase):
    def test_a_run_on_windows_is_refused_with_its_reason(self) -> None:
        with mock.patch.object(control.sys, "platform", "win32"), self.assertRaisesRegex(BenchError, "need macOS or Linux"):
            with control.only_runner(Root(self.scratch)):
                self.fail("the runner started")

    def test_validate_and_refusals(self) -> None:
        run = lambda *args: subprocess.run([sys.executable, str(LANE / "bench.py"), *args], capture_output=True, text=True, check=False,
                                           env={**os.environ, "ANTHROPIC_API_KEY": "planted"})
        self.assertEqual(run("validate").returncode, 0)
        real = run("plan", "--root", str(self.scratch / "w"), "--new", "HEAD", "--strong", "claude:a", "--cheap", "codex:b")
        if FFMPEG:
            self.assertEqual(real.returncode, 2)
            self.assertIn("ANTHROPIC_API_KEY", real.stderr)
            self.assertNotIn("planted", real.stderr)
        self.assertEqual(run("report", "--root", str(self.scratch / "w")).returncode, 2)

    def test_readme_commands_are_accepted_by_the_parser(self) -> None:
        text = (LANE / "README.md").read_text(encoding="utf-8").replace("\\\n", " ")
        lines = [shlex.split(line.split("bench.py ", 1)[1]) for line in text.splitlines() if "v1/bench.py " in line and line.startswith("python3 ")]
        self.assertEqual({line[0] for line in lines}, {"validate", "plan", "isolation", "run", "collect", "judge", "owner-page", "import-choices", "mark", "report"})
        for line in lines:
            bench.parser().parse_args(line)

    def test_fake_and_real_models_cannot_be_mixed(self) -> None:
        with mock.patch.object(control, "refuse_root"), self.assertRaisesRegex(BenchError, "all real or all fake"):
            control.write_plan(self.root, new="HEAD", baseline=None, strong=executors.Model.parse("fake:a"), cheap=executors.Model.parse("codex:b"),
                               tools=executors.Tools("ffmpeg", "ffprobe"))


if __name__ == "__main__":
    unittest.main()
