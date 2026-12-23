"""Objective checks. `checkers.json` lists them; the code here only applies the list.

A checker is a script of this repository that prints one JSON object, or writes
it into the empty place `{out}` names and says where under `report`. Its rules turn that object into findings. When the plan is written, every script is
copied with its folder and digested, and each run is checked by that copy, so a
script that changes in the middle cannot treat two arms differently.
"""

from __future__ import annotations

import difflib
from fractions import Fraction
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from .base import LANE, REPO, BenchError, load_object, tree_digest
from .executors import Tools

CHECKERS_FILE = LANE / "checkers.json"
TIMEOUT_S = 900
#: Checker findings that are a measured fact about the whole file. Everything else a checker finds is a heuristic,
#: and may at most be `suspect`: the judge or the owner has to say whether it is real.
FACTS = ("all_black",)
SEVERITIES = ("critical", "suspect", "defect")
SILENT_PEAK_DB = -50  # a track whose loudest sample is below this cannot be heard at a normal volume


def problems(config: dict[str, Any]) -> list[str]:
    errors = [] if config.get("schema_version") == "omh_visual_ab_checkers/v1" else ["unexpected checkers schema_version"]
    names = [item.get("id") for item in config.get("checkers", ())]
    if len(set(names)) != len(names):
        errors.append("checker ids repeat")
    for item in config.get("checkers", ()):
        name = item.get("id")
        if item.get("kind") not in ("film", "screen") or item.get("python") not in ("runner", "checker"):
            errors.append(f"{name}: kind or python is unknown")
        if not (REPO / str(item.get("script"))).is_file():
            errors.append(f"{name}: {item.get('script')} does not exist")
        for rule in item.get("rules", ()):
            if ("list" in rule) == ("number" in rule) or "code" not in rule or not ("severity" in rule or rule.get("unmeasured")):
                errors.append(f"{name}: a rule needs a list or a number, a code, and a severity or unmeasured")
                continue
            given = rule.get("severity", {})
            for code, severity in (given if isinstance(given, dict) else {rule["code"]: given}).items():
                if severity not in SEVERITIES or (severity == "critical" and code not in FACTS):
                    errors.append(f"{name}: {code} may not be {severity!r}; only a measured fact ({', '.join(FACTS)}) is critical on a checker's word")
    return errors


def snapshot(target: Path) -> dict[str, Any]:
    """Copy each checker's folder and record what was copied."""
    config = load_object(CHECKERS_FILE)
    errors = problems(config)
    if errors:
        raise BenchError("; ".join(errors))
    digests = {}
    for folder in sorted({str(Path(item["script"]).parent) for item in config["checkers"]}):
        place = target / folder
        shutil.copytree(REPO / folder, place, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules"))
        digests[folder] = tree_digest(place)
    return {"config": config["checkers"], "folders": digests}


def verify_snapshot(target: Path, recorded: dict[str, Any]) -> None:
    for folder, value in recorded["folders"].items():
        if tree_digest(target / folder) != value:
            raise BenchError(f"the checker copy under {target / folder} changed after the plan; results would not be comparable")


def refuse_without_playwright(python: str) -> None:
    """Found before any model works: the tools are fixed in the plan, and a page nobody can check leaves the decision open for good."""
    try:
        done = subprocess.run([*shlex.split(python), "-c", "import playwright"], capture_output=True, check=False, timeout=120)
        good = done.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        good = False
    if not good:
        raise BenchError(f"--checker-python ({python}) cannot import Playwright, which the page checkers need")


def _lookup(value: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def apply_rules(checker: dict[str, Any], report: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Findings and unmeasured items from one checker's report. A missing field is unmeasured, not clean."""
    findings, unmeasured = [], []
    taken: set[int] = set()
    for rule in checker["rules"]:
        if "number" in rule:
            value = _lookup(report, rule["number"])
            if not isinstance(value, (int, float)):
                unmeasured.append(f"{checker['id']}: {rule['number']}")
            elif value > rule["above"]:
                findings.append({"code": rule["code"], "severity": rule["severity"], "source": checker["id"], "detail": value})
            continue
        rows = _lookup(report, rule["list"])
        if not isinstance(rows, list):
            unmeasured.append(f"{checker['id']}: {rule['list']}")
            continue
        for index, row in enumerate(rows):
            if index in taken or any(row.get(key) != wanted for key, wanted in rule.get("where", {}).items()):
                continue
            if "where" in rule:
                taken.add(index)
            code = str(row.get(rule["code"], "unnamed"))
            if rule.get("unmeasured"):
                unmeasured.append(f"{checker['id']}: {code} ({str(row.get('reason', ''))[:120]})")
            else:
                findings.append({"code": code, "severity": rule["severity"].get(code, rule["severity"]["default"]), "source": checker["id"],
                                 "detail": {key: item for key, item in row.items() if key not in ("status", rule["code"])}})
    return findings, unmeasured


def run_checkers(kind: str, artifact: Path, *, snapshot_dir: Path, config: list[dict[str, Any]], tools: Tools,
                 has_audio: bool = False, keep: Path | None = None) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Run each checker of this kind. The crop of a suspect goes to `keep`, because the checker's own folder does not last."""
    values = {"artifact": str(artifact), "ffmpeg": tools.ffmpeg, "ffprobe": tools.ffprobe, "browser": tools.browser or "",
              "audio_mode": "narration+bed/SFX" if has_audio else "muted"}
    findings: list[dict[str, Any]] = []
    unmeasured: list[str] = []
    raw = {}
    for checker in config:
        if checker["kind"] != kind:
            continue
        python = shlex.split(tools.checker_python) if checker["python"] == "checker" else [sys.executable]
        with tempfile.TemporaryDirectory() as scratch:
            filled = {**values, "out": str(Path(scratch).resolve() / "out")}
            command = [*python, "-B", str(snapshot_dir / checker["script"]), *(part.format(**filled) for part in checker["args"])]
            try:
                done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=TIMEOUT_S)
                problem = done.stderr.strip()[-200:] or f"exit {done.returncode}"
                report = None
                if done.returncode in checker["ok_exit_codes"]:
                    report = json.loads(Path(checker["report"].format(**filled)).read_text(encoding="utf-8") if "report" in checker else done.stdout)
            except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
                report, problem = None, str(exc)[:200]
            if not isinstance(report, dict):
                unmeasured.append(f"{checker['id']}: {problem}")
                continue
            raw[checker["id"]] = report
            found, missing = apply_rules(checker, report)
            findings += found
            unmeasured += missing
            for item in found:
                if keep and item["severity"] == "suspect" and isinstance(item["detail"], dict) and item["detail"].get("crop"):
                    keep.mkdir(exist_ok=True)
                    crop = Path(filled["out"]) / item["detail"]["crop"]
                    item["detail"]["crop"] = f"{checker['id']}-{crop.name}"
                    shutil.copyfile(crop, keep / item["detail"]["crop"])
    return findings, unmeasured, raw


def probe_film(path: Path, tools: Tools) -> dict[str, Any] | None:
    """Facts about a film, or None when it cannot be decoded to its end."""
    done = subprocess.run([tools.ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], capture_output=True, text=True, check=False)
    try:
        data = json.loads(done.stdout) if done.returncode == 0 else {}
        video = next(stream for stream in data.get("streams", ()) if stream["codec_type"] == "video")
        seconds = float(data["format"]["duration"])
        rate = float(Fraction(video["avg_frame_rate"]))
    except (ValueError, KeyError, StopIteration, ZeroDivisionError):
        return None
    decoded = subprocess.run([tools.ffmpeg, "-v", "error", "-xerror", "-nostdin", "-i", str(path), "-f", "null", "-"], capture_output=True, check=False)
    if decoded.returncode or seconds <= 0:
        return None
    width, height = video["width"], video["height"]
    turned = any(abs(int(item.get("rotation", 0))) % 180 == 90 for item in video.get("side_data_list", ()))
    if turned:
        width, height = height, width
    audio = next((stream for stream in data["streams"] if stream["codec_type"] == "audio"), None)
    peak = None
    if audio:
        level = subprocess.run([tools.ffmpeg, "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True, check=False)
        found = re.search(r"max_volume: (-?[\d.]+) dB", level.stderr)
        peak = float(found[1]) if found else None
    return {"seconds": round(seconds, 3), "width": width, "height": height, "fps": round(rate, 3), "video_codec": video["codec_name"],
            "pixel_format": video.get("pix_fmt"), "audio_codec": audio["codec_name"] if audio else None, "audio_peak_db": peak, "bytes": path.stat().st_size}


def expected_film(facts: dict[str, Any], expect: dict[str, Any]) -> list[dict[str, Any]]:
    found = []
    wide, high = expect["aspect"]
    if abs(facts["width"] / facts["height"] / (wide / high) - 1) > .02:
        found.append({"code": "wrong_aspect", "severity": "critical", "detail": f"{facts['width']}x{facts['height']}, asked for {wide}:{high}"})
    if expect["audio"] == "required" and not facts["audio_codec"]:
        found.append({"code": "missing_audio", "severity": "critical", "detail": "the request asked for sound"})
    elif expect["audio"] == "required" and (facts["audio_peak_db"] is None or facts["audio_peak_db"] < SILENT_PEAK_DB):
        found.append({"code": "missing_audio", "severity": "critical", "detail": f"the sound track is silent (peak {facts['audio_peak_db']} dB)"})
    low, top = expect["seconds"]
    if not low <= facts["seconds"] <= top:
        found.append({"code": "wrong_length", "severity": "defect", "detail": f"{facts['seconds']} s, expected {low} to {top}"})
    return [{**item, "source": "probe"} for item in found]


def edit_size(before: Path, after: Path, names: list[str]) -> dict[str, Any]:
    """Lines changed in the supplied files, and files that were not there before."""
    changed = 0
    gone = []
    for name in names:
        if not (after / name).is_file():
            gone.append(name)
            continue
        old, new = ((root / name).read_text(encoding="utf-8", errors="replace").splitlines() for root in (before, after))
        changed += sum(max(b - a, d - c) for tag, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if tag != "equal")
    added = sorted(path.relative_to(after).as_posix() for path in after.rglob("*") if path.is_file() and path.relative_to(after).as_posix() not in names)
    return {"changed_lines": changed, "added_files": added[:20], "removed_files": gone}
