"""Write the plan, then run it: one directory per run, resumable, with hard limits."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from collections.abc import Iterator
import datetime
import hashlib
import os
from pathlib import Path
import platform
import random
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any

from . import arms, checks, collect, executors, tasks
from .base import ARMS, LANE, TIERS, BenchError, Root, load_object, refuse_root, write_once

FAKE_AGENT = Path(__file__).with_name("fake_agent.py")
#: Stops that say nothing about the work. The run is thrown away and done again.
NOBODYS_FAULT = ("usage_limit", "signed_out", "provider_error", "isolation_breach", "interrupted")
MAX_PROVIDER_FAULTS = 5  # attempts of one run that end in a provider fault before it is set aside as `blocked`


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def version(command: list[str]) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return "absent"
    return (done.stdout or done.stderr).strip().splitlines()[0][:120] if (done.stdout or done.stderr).strip() else "unknown"


def tool_versions(tools: executors.Tools, families: set[str]) -> dict[str, str]:
    found = {"python": platform.python_version(), "ffmpeg": version([tools.ffmpeg, "-version"]),
             "ffprobe": version([tools.ffprobe, "-version"]), "node": version(["node", "--version"]), "system": platform.platform()}
    if tools.browser:
        found["browser"] = version([tools.browser, "--version"])
    return found | {family: version([executors.executable(family), "--version"]) for family in families if family != "fake"}


def write_plan(root: Root, *, new: str, baseline: str | None, strong: executors.Model, cheap: executors.Model,
               tools: executors.Tools, repeats: int = 1, only: list[str] | None = None, seed: str | None = None,
               limits: dict[str, dict[str, int]] | None = None) -> dict[str, Any]:
    if root.plan_file.exists():
        raise BenchError(f"{root.path} already holds a plan; a changed plan needs a new --root")
    refuse_root(root.path)
    if tools.browser:
        collect.refuse_wrong_viewport(tools.browser)
    manifest = load_object(LANE / "manifest.json")
    baseline = baseline or manifest["baseline_ref"]
    corpus = [task for task in tasks.load() if not only or task["id"] in only]
    if only and len(corpus) != len(set(only)):
        raise BenchError("a --task name is not in tasks.json")
    models = {"strong": strong, "cheap": cheap}
    if strong == cheap:
        raise BenchError("--strong and --cheap name the same model")
    if (strong.family == "fake") != (cheap.family == "fake"):
        raise BenchError("a plan is all real or all fake; mixing them would read as evidence")
    for path in (root.skills, root.fixtures, root.checkers):
        shutil.rmtree(path, ignore_errors=True)  # left by a plan that did not finish
    tools.shared_home = list(manifest["shared_home_paths"])
    arm_records = {"none": {"source": "none", "skills": []},
                   "current": arms.materialise(baseline, manifest, _fresh(root.skills / "current")),
                   "new": arms.materialise(new, manifest, _fresh(root.skills / "new"))}
    if arm_records["current"]["tree_digest"] == arm_records["new"]["tree_digest"]:
        raise BenchError("the new skills are identical to the current ones; there is nothing to compare")
    inputs = {task["id"]: tasks.build_inputs(task, root.fixtures / task["id"], baseline_ref=manifest["baseline_ref"], ffmpeg=tools.ffmpeg)
              for task in corpus}
    # Written into the plan so the work can be repeated, and kept from the agent with the plan.
    seed = seed or secrets.token_hex(8)
    order = random.Random(seed)
    blocks = [(repeat, task["id"], tier) for repeat in range(repeats) for task in corpus for tier in TIERS]
    order.shuffle(blocks)
    slots = []
    for repeat, task_id, tier in blocks:
        names = list(ARMS)
        order.shuffle(names)  # the three arms of one block run next to each other, in no fixed order
        for arm in names:
            slot_id = hashlib.sha256(f"{seed}|{repeat}|{task_id}|{tier}|{arm}".encode()).hexdigest()[:12]
            slots.append({"id": slot_id, "arm": arm, "task": task_id, "tier": tier, "repeat": repeat})
    plan = {
        "schema_version": "omh_visual_ab_plan/v1", "created_at": now(), "seed": seed,
        "live": strong.family != "fake", "arms": arm_records, "models": {tier: model.to_payload() for tier, model in models.items()},
        "tasks": corpus, "inputs": inputs, "limits": limits or manifest["limits"], "comparisons": manifest["comparisons"],
        "decision": manifest["decision"], "claim_boundary": manifest["claim_boundary"], "checkers": checks.snapshot(root.checkers),
        "tools": {**tools.__dict__}, "tool_versions": tool_versions(tools, {model.family for model in models.values()}), "slots": slots,
    }
    write_once(root.plan_file, plan)
    return plan


def _fresh(path: Path) -> Path:
    path.mkdir(parents=True)
    return path


def summary(plan: dict[str, Any]) -> dict[str, Any]:
    kinds = {task["id"]: task["kind"] for task in plan["tasks"]}
    counts = {arm: sum(slot["arm"] == arm for slot in plan["slots"]) for arm in ARMS}
    return {
        "runs": len(plan["slots"]), "runs_per_arm": counts,
        "films": sum(kinds[slot["task"]] == "film" for slot in plan["slots"]),
        "screens": sum(kinds[slot["task"]] == "screen" for slot in plan["slots"]),
        "most_hours_at_concurrency_1": round(sum(plan["limits"][kinds[slot["task"]]]["seconds"] for slot in plan["slots"]) / 3600, 1),
        "most_counted_tokens": sum(plan["limits"][kinds[slot["task"]]]["tokens"] for slot in plan["slots"]),
        "models": plan["models"], "live": plan["live"],
        "arms": {arm: {key: record.get(key) for key in ("commit", "tree_digest", "absent")} | {"skills": len(record["skills"])}
                 for arm, record in plan["arms"].items()},
    }


@contextmanager
def only_runner(root: Root) -> Iterator[None]:
    """One `run` per root at a time; a dead one leaves nothing that needs cleaning."""
    if sys.platform == "win32":
        raise BenchError("runs need macOS or Linux: Windows has neither the file lock nor the process groups they use")
    import fcntl  # noqa: PLC0415 - not on Windows

    with (root.path / "run.lock").open("w", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BenchError("another `run` is working in this --root") from exc
        yield


def run_plan(root: Root, *, concurrency: int = 1, limit: int | None = None, behaviours: dict[str, str] | None = None,
             retry_blocked: bool = False) -> dict[str, Any]:
    plan = root.plan()
    if plan["live"]:
        executors.refuse_billing(families={model["family"] for model in plan["models"].values()})
        executors.confinement()
        if behaviours:
            raise BenchError("--fake-behaviours only works on a plan whose models are fake")
    stop = threading.Event()
    outcomes: list[dict[str, Any]] = []

    def work(slot: dict[str, Any]) -> None:
        if not stop.is_set():
            outcome = run_slot(root, plan, slot, stop, behaviour=(behaviours or {}).get(slot["id"], "good"))
            outcomes.append(outcome)
            if outcome["exit_reason"] in NOBODYS_FAULT and not outcome["final"]:
                stop.set()

    with only_runner(root), ThreadPoolExecutor(max_workers=concurrency) as pool:
        if retry_blocked:
            for name in blocked(root, plan):
                shutil.rmtree(root.runs / name)  # its attempts stay in the file beside it
        pending = [slot for slot in plan["slots"] if root.record(slot["id"]) is None]
        chosen = pending[:limit] if limit else pending
        try:
            for future in [pool.submit(work, slot) for slot in chosen]:
                future.result()
        except BaseException:
            stop.set()
            raise
    stopped = sorted({outcome["exit_reason"] for outcome in outcomes if not outcome["final"]})
    left = sum(root.record(slot["id"]) is None for slot in plan["slots"])
    return {"done_now": sum(outcome["final"] for outcome in outcomes), "left": left, "total": len(plan["slots"]),
            "blocked": blocked(root, plan), "stopped_by": stopped, "next": "run the same command again to go on" if left else "collect"}


def blocked(root: Root, plan: dict[str, Any]) -> list[str]:
    """Runs set aside after repeated provider faults. They are neither results nor losses; `run --retry-blocked` tries them again."""
    return [slot["id"] for slot in plan["slots"] if (root.record(slot["id"]) or {}).get("exit_reason") == "blocked"]


def run_slot(root: Root, plan: dict[str, Any], slot: dict[str, Any], stop: threading.Event, *, behaviour: str = "good") -> dict[str, Any]:
    task = next(item for item in plan["tasks"] if item["id"] == slot["task"])
    model = executors.Model(plan["models"][slot["tier"]]["family"], plan["models"][slot["tier"]]["model"], plan["models"][slot["tier"]]["effort"])
    tools = executors.Tools(**plan["tools"])
    run = root.runs / slot["id"]
    # The history of attempts lives beside the run directory, because every attempt starts from an empty one.
    history_file = root.runs / f"{slot['id']}.attempts.json"
    history = load_object(history_file)["attempts"] if history_file.is_file() else []
    if run.exists():  # an attempt that never reached its record: start over from nothing
        if _login_replaced(run):
            raise BenchError(_replaced_text(run))
        if history and not history[-1]["exit_reason"]:
            history[-1]["exit_reason"] = "interrupted"
        shutil.rmtree(run)
    history.append({"started_at": now(), "exit_reason": None})
    root.runs.mkdir(exist_ok=True)
    write_once(history_file, {"attempts": history})
    run.mkdir()
    skills = root.skills / slot["arm"] if slot["arm"] != "none" else None
    executors.prepare_run(run, model.family, tools, skills, root.fixtures / task["id"])
    outcome = _supervise(run, model, tools, task, plan["arms"][slot["arm"]]["skills"], plan["limits"][task["kind"]], stop, behaviour)
    history[-1] |= {"ended_at": now(), "exit_reason": outcome["exit_reason"], "seconds": outcome["seconds"], "tokens": outcome["tokens"]}
    if _login_replaced(run):
        write_once(history_file, {"attempts": history})
        raise BenchError(_replaced_text(run))
    reasons = [item["exit_reason"] for item in history]
    since = len(reasons) - reasons[::-1].index("blocked") if "blocked" in reasons else 0  # a retry starts counting again
    if outcome["exit_reason"] == "provider_error" and reasons[since:].count("provider_error") >= MAX_PROVIDER_FAULTS:
        outcome["exit_reason"] = history[-1]["exit_reason"] = "blocked"
    final = outcome["exit_reason"] not in NOBODYS_FAULT
    if final:
        write_once(run / "run.json", {
            "schema_version": "omh_visual_ab_run/v1", "id": slot["id"], **outcome, "attempts": len(history), "attempt_history": history,
            "tool_versions": plan["tool_versions"], "requested_model": model.to_payload()})
    write_once(history_file, {"attempts": history})
    if not final:
        shutil.rmtree(run)
    return {**outcome, "final": final}


def _login_replaced(run: Path) -> bool:
    """Codex can save a refreshed login over the link in the scratch home instead of through it."""
    login = run / "home/.codex/auth.json"
    return login.is_file() and not login.is_symlink()


def _replaced_text(run: Path) -> str:
    return (f"Codex saved a refreshed login at {run / 'home/.codex/auth.json'} instead of in your own file. "
            f"Run `codex login`, remove {run}, then run again")


def _supervise(run: Path, model: executors.Model, tools: executors.Tools, task: dict[str, Any], arm_skills: list[str],
               limits: dict[str, int], stop: threading.Event, behaviour: str) -> dict[str, Any]:
    project = run / "project"
    env = executors.child_environment(run, model.family, tools)
    breaches: list[str] = []
    if model.family == "fake":
        command = [sys.executable, "-I", str(FAKE_AGENT), "--kind", task["kind"], "--behaviour", behaviour, "--seed", run.name,
                   "--ffmpeg", tools.ffmpeg, "--aspect", ":".join(map(str, task["expect"].get("aspect", (16, 9))))]
    else:
        if model.family == "codex":
            breaches = executors.codex_look(run, tools, arm_skills)
        command = executors.confined(executors.agent_command(model), run, model.family, tools)
    started = time.monotonic()
    stream = executors.Stream(model.family)
    reason: str | None = "isolation_breach" if breaches else None
    returncode = None
    if reason is None:
        with (run / "stdout.jsonl").open("w", encoding="utf-8") as log, (run / "stderr.txt").open("wb") as errors:
            child = subprocess.Popen(command, cwd=project, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                                     text=True, encoding="utf-8", errors="replace", start_new_session=True)
            assert child.stdin is not None and child.stdout is not None

            def read() -> None:
                assert child.stdout is not None
                for line in child.stdout:
                    log.write(line)
                    stream.feed(line)

            reader = threading.Thread(target=read, daemon=True)
            reader.start()
            try:
                child.stdin.write(task["request"])
                child.stdin.close()
            except BrokenPipeError:
                pass  # it ended before reading the request; the exit status below says how
            checked = False
            look_again = 0.
            try:
                while child.poll() is None:
                    time.sleep(.2)
                    if model.family == "claude" and not checked and stream.start is not None:
                        checked = True
                        breaches = executors.claude_breaches(stream.start, arm_skills)
                    if model.family == "codex" and time.monotonic() > look_again:
                        look_again = time.monotonic() + 5
                        running, _ = executors.codex_session(run)
                        if running:
                            stream.messages["running"] = running
                    used = stream.tokens()["counted"]
                    if breaches:
                        reason = "isolation_breach"
                    elif stream.stop == "usage_limit" and model.family != "codex":  # Codex retries some limits, and ends by itself otherwise
                        reason = "usage_limit"
                    elif time.monotonic() - started > limits["seconds"]:
                        reason = stream.stop or "timeout"  # time spent waiting on a fault that still stands is not the agent's
                    elif used > limits["tokens"]:
                        reason = "token_limit"
                    elif stop.is_set():
                        reason = "interrupted"
                    if reason:
                        break
            finally:
                _end(child)
            reader.join(timeout=10)
            child.stdout.close()
            returncode = child.returncode
        if reason is None and model.family == "claude" and not checked:
            breaches = executors.claude_breaches(stream.start, arm_skills)
            reason = "isolation_breach" if breaches else None
        if reason is None:
            reason = stream.stop or ("completed" if returncode == 0 and stream.finished else "crashed")
    if model.family == "codex":  # its session file says what a killed run used, and which model answered
        running, stream.models = executors.codex_session(run)
        if running:
            stream.messages["running"] = running
    return {
        "exit_reason": reason, "returncode": returncode, "seconds": round(time.monotonic() - started, 1), "tokens": stream.tokens(),
        "tool_calls": stream.tool_calls, "skills_opened": sorted(stream.skills_opened), "models_seen": sorted(set(stream.models)),
        "breaches": breaches, "stderr_tail": _tail(run / "stderr.txt"),
    }


def _end(child: subprocess.Popen[str]) -> None:
    """Stop the agent and everything it left running in its session."""
    for signum, wait in ((signal.SIGTERM, 5), (signal.SIGKILL, 10)):
        try:
            os.killpg(child.pid, signum)
        except (ProcessLookupError, PermissionError):
            break
        try:
            child.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            continue
    child.wait()


def _tail(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")[-400:] if path.is_file() else ""


def isolation_check(root: Root, families: list[str]) -> dict[str, Any]:
    """Prove the isolation without a model: what each arm would load, and what it can reach."""
    executors.refuse_billing(families=families)
    plan = root.plan()
    tools = executors.Tools(**plan["tools"])
    task = plan["tasks"][0]
    report: dict[str, Any] = {}
    base = root.path / "isolation"
    shutil.rmtree(base, ignore_errors=True)
    for family in families:
        for arm in ARMS:
            run = base / secrets.token_hex(4)
            run.mkdir(parents=True)
            arm_skills = plan["arms"][arm]["skills"]
            executors.prepare_run(run, family, tools, root.skills / arm if arm != "none" else None, root.fixtures / task["id"])
            env = executors.child_environment(run, family, tools)
            # No such model exists, so the CLI prints its start record and is refused before any token is used.
            model = executors.Model(family, "no-such-model-isolation-check")
            command = executors.confined(executors.agent_command(model, prompt_only=family == "codex"), run, family, tools)
            done = subprocess.run(command, input="hello", capture_output=True, text=True, check=False, env=env, cwd=run / "project", timeout=120)
            stream = executors.Stream(family)
            if family == "claude":
                for line in done.stdout.splitlines():
                    stream.feed(line)
                breaches = executors.claude_breaches(stream.start, arm_skills)
            else:
                breaches = executors.codex_breaches(done.stdout, run, arm_skills)
            real = Path.home()
            reach = executors.reach_probe(run, family, tools, {
                "own project": run / "project", "home": real, "installed skills": real / ".claude/skills", "settings": real / ".claude/settings.json",
                "codex settings": real / ".codex/config.toml", "this repository": LANE, "the plan": root.plan_file,
                "the arms": root.skills, "other runs": base})
            leaks = [name for name, state in reach.items() if name != "own project" and state == "readable"]
            report[f"{family}/{arm}"] = {
                "ok": not breaches and not leaks and reach["own project"] == "readable", "breaches": breaches, "reach": reach,
                "skills_in_arm": len(arm_skills), "tokens": stream.tokens()["counted"], "variables": sorted(env)}
    shutil.rmtree(base, ignore_errors=True)
    return {"ok": all(item["ok"] for item in report.values()), "checks": report}
