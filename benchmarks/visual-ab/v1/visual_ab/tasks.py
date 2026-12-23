"""Load the eight requests and build their input files."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from .base import LANE, REPO, BenchError, file_digest, load_object, safe_relative

TASKS_FILE = LANE / "tasks.json"
DELIVERABLE = {"film": "film.mp4", "screen": "index.html"}
#: Words that would tell the agent what is being measured.
HINTS = ("skill", "omh-", "benchmark", "graded", "judge", "a/b", "스킬", "평가", "채점")


def load(path: Path = TASKS_FILE) -> list[dict[str, Any]]:
    corpus = load_object(path)
    errors = problems(corpus)
    if errors:
        raise BenchError("; ".join(errors))
    return list(corpus["tasks"])


def problems(corpus: dict[str, Any]) -> list[str]:
    errors = []
    if corpus.get("schema_version") != "omh_visual_ab_tasks/v1":
        errors.append("unexpected tasks schema_version")
    tasks = corpus.get("tasks") or []
    ids = [task.get("id") for task in tasks]
    if len(set(ids)) != len(ids):
        errors.append("task ids repeat")
    kinds = [task.get("kind") for task in tasks]
    if (kinds.count("film"), kinds.count("screen")) != (4, 4):
        errors.append("the corpus is four films and four screens")
    for task in tasks:
        name, request = task.get("id"), str(task.get("request", ""))
        if task.get("kind") not in DELIVERABLE:
            errors.append(f"{name}: unknown kind")
            continue
        if DELIVERABLE[task["kind"]] not in request:
            errors.append(f"{name}: the request does not say where to save {DELIVERABLE[task['kind']]}")
        lowered = request.lower()
        errors += [f"{name}: the request hints at the measurement ({word!r})" for word in HINTS if word in lowered]
        for item in task.get("inputs", ()):
            if len({"git", "file", "script"} & set(item)) != 1 or not safe_relative(str(item.get("as", ""))):
                errors.append(f"{name}: an input needs one source and a relative target")
            if "git" in item and len(str(item.get("sha256", ""))) != 64:
                errors.append(f"{name}: a repository input needs its sha256")
        if not task.get("facts") and not task.get("facts_from"):
            errors.append(f"{name}: no facts to judge factual errors against")
        if not isinstance(task.get("facts_supplied"), bool):
            errors.append(f"{name}: facts_supplied says whether the person gave the facts, so that an added one is an invention")
    return errors


def build_inputs(task: dict[str, Any], target: Path, *, baseline_ref: str, ffmpeg: str) -> dict[str, str]:
    """Write the task's input files under `target` and return their digests."""
    target.mkdir(parents=True, exist_ok=True)
    digests = {}
    for item in task["inputs"]:
        place = target / item["as"]
        place.parent.mkdir(parents=True, exist_ok=True)
        if "git" in item:
            done = subprocess.run(["git", "-C", str(REPO), "show", f"{baseline_ref}:{item['git']}"], capture_output=True, check=False)
            if done.returncode:
                raise BenchError(f"cannot read {item['git']} at {baseline_ref}")
            if hashlib.sha256(done.stdout).hexdigest() != item["sha256"]:
                raise BenchError(f"{item['git']} at {baseline_ref} is not the pinned picture")
            place.write_bytes(done.stdout)
        elif "file" in item:
            shutil.copyfile(LANE / item["file"], place)
        else:
            command = [sys.executable, "-I", str(LANE / item["script"]), str(place)]
            if item["script"].endswith("make_reference.py"):
                command += ["--ffmpeg", ffmpeg]
            done = subprocess.run(command, capture_output=True, text=True, check=False)
            if done.returncode:
                raise BenchError(f"{item['script']} failed: {done.stderr.strip()[-300:]}")
        digests[item["as"]] = file_digest(place)
    return digests


def facts_text(task: dict[str, Any]) -> str:
    """The checked facts a judge compares a film or screen with."""
    lines = list(task["facts"])
    if task.get("facts_from"):
        script = next(item["script"] for item in task["inputs"] if item["as"] == task["facts_from"])
        done = subprocess.run([sys.executable, "-I", str(LANE / script), "--facts"], capture_output=True, text=True, check=True)
        lines.append("Computed from the input file: " + json.dumps(json.loads(done.stdout), ensure_ascii=False))
    return "\n".join(f"- {line}" for line in lines)
