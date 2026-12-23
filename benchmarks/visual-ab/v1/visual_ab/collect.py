"""Take each finished run's artifact, check it, picture it, and strip what names its arm."""

from __future__ import annotations

from functools import lru_cache
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

from . import checks
from .base import ARM_MARKS, BenchError, Root, digest, file_digest, tree_digest, write_once
from .executors import Tools
from .tasks import DELIVERABLE

STILLS = 8
SCREENS = {"desktop": (1440, 900), "phone": (390, 844), "long": (1440, 3000)}
SUSPECT_WIDTHS = {"phone": 390, "tablet": 820, "desktop": 1440}
LEFT_OUT = {".claude", ".agents", ".codex", "node_modules", ".git", "inputs"}
MAX_BYTES = 500_000_000


def find_artifact(project: Path, kind: str) -> tuple[Path | None, bool]:
    """The file the request named, or the only other candidate, marked as misnamed."""
    named = project / DELIVERABLE[kind]
    if named.is_file() and not named.is_symlink():
        return named, False
    suffixes = (".mp4", ".mov", ".webm") if kind == "film" else (".html",)
    others = [path for path in project.rglob("*") if path.suffix.lower() in suffixes and path.is_file() and not path.is_symlink()
              and not LEFT_OUT & set(path.relative_to(project).parts)]
    return (others[0], True) if len(others) == 1 else (None, False)


def marks(plan: dict[str, Any]) -> tuple[str, ...]:
    names = {name for record in plan["arms"].values() for name in record["skills"]}
    return tuple(sorted({*names, *ARM_MARKS, "omh generated"}))


def marks_in(text: str, wanted: tuple[str, ...]) -> list[str]:
    lowered = text.lower()
    return [mark for mark in wanted if re.search(rf"(?<![a-z0-9-]){re.escape(mark)}(?![a-z0-9-])", lowered)]


class _Visible(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.hidden += tag in ("script", "style", "template")

    def handle_endtag(self, tag: str) -> None:
        self.hidden -= tag in ("script", "style", "template") and self.hidden > 0

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def visible_text(html: str) -> str:
    parser = _Visible()
    parser.feed(html)
    return " ".join(" ".join(parser.parts).split())


def _browse(browser: str, page: Path, *extra: str) -> subprocess.CompletedProcess[bytes]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        return subprocess.run([browser, "--headless", "--hide-scrollbars", "--virtual-time-budget=4000", "--host-resolver-rules=MAP * ~NOTFOUND",
                               f"--user-data-dir={profile}", *extra, page.as_uri()], capture_output=True, check=False, timeout=120)


@lru_cache
def refuse_wrong_viewport(browser: str) -> None:
    """Full Chromium never makes a window narrower than 500 px and takes its own bars off the height, so a phone picture would be of another page."""
    with tempfile.TemporaryDirectory() as folder:
        page = Path(folder).resolve() / "viewport.html"
        page.write_text("<!doctype html><body><!--viewport--><script>document.body.textContent = innerWidth + 'x' + innerHeight</script>", encoding="utf-8")
        for wide, high in SCREENS.values():
            got = visible_text(_browse(browser, page, f"--window-size={wide},{high}", "--dump-dom").stdout.decode("utf-8", "replace"))
            if got != f"{wide}x{high}":
                raise BenchError(f"this browser lays a page out at {got[:20] or 'no size'} when asked for {wide}x{high}; pass a chrome-headless-shell as --browser")


def picture_screen(page: Path, target: Path, tools: Tools) -> dict[str, str]:
    """Screenshots at three sizes, with the network off."""
    if not tools.browser:
        raise BenchError("collecting screens needs --browser (a Chromium executable) in the plan")
    refuse_wrong_viewport(tools.browser)
    made = {}
    for name, (wide, high) in SCREENS.items():
        shot = target / f"{name}.png"
        _browse(tools.browser, page, f"--screenshot={shot}", f"--window-size={wide},{high}")
        if shot.is_file():
            made[name] = shot.name
    return made


def show_suspects(findings: list[dict[str, Any]], page: Path, target: Path, tools: Tools) -> None:
    """Name the picture that shows each suspect: the checker's crop, or a tall picture at the width the defect was seen at when there is none."""
    for item in (item for item in findings if item["severity"] == "suspect"):
        detail = item["detail"] if isinstance(item["detail"], dict) else {}
        if detail.get("crop"):
            item["evidence"] = f"evidence/{detail['crop']}"
            continue
        seen = f"{detail.get('worst_in')} {item['code']}"
        name = next((name for name in SUSPECT_WIDTHS if name in seen), "desktop")
        shot = target / "evidence" / f"{name}.png"
        if not shot.is_file():
            shot.parent.mkdir(exist_ok=True)
            _browse(str(tools.browser), page, f"--screenshot={shot}", f"--window-size={SUSPECT_WIDTHS[name]},3000")
        item["evidence"] = f"evidence/{shot.name}"


def picture_film(film: Path, target: Path, seconds: float, tools: Tools) -> dict[str, str]:
    """Evenly spaced stills and one sheet of them."""
    made = {}
    for index in range(STILLS):
        still = target / f"still-{index + 1}.png"
        at = seconds * (index + .5) / STILLS
        subprocess.run([tools.ffmpeg, "-v", "error", "-nostdin", "-y", "-ss", f"{at:.3f}", "-i", str(film), "-frames:v", "1", "-map_metadata", "-1", str(still)], check=False)
        if still.is_file():
            made[f"still-{index + 1}"] = still.name
    subprocess.run([tools.ffmpeg, "-v", "error", "-nostdin", "-y", "-start_number", "1", "-i", str(target / "still-%d.png"), "-vf",
                    "scale=640:640:force_original_aspect_ratio=decrease,tile=4x2:padding=8", "-frames:v", "1", "-map_metadata", "-1", str(target / "sheet.png")], check=False)
    if (target / "sheet.png").is_file():
        made["sheet"] = "sheet.png"
    return made


def _pixels(picture: Path, tools: Tools, filters: str, size: int) -> bytes:
    done = subprocess.run([tools.ffmpeg, "-v", "error", "-nostdin", "-i", str(picture), "-frames:v", "1", "-vf", filters, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    if len(done.stdout) != size:
        raise BenchError(f"unexpected picture size from {picture.name}")
    return done.stdout


def one_colour(picture: Path, tools: Tools) -> bool:
    done = subprocess.run([tools.ffmpeg, "-v", "error", "-nostdin", "-i", str(picture), "-vf", "signalstats,metadata=print:file=-", "-f", "null", "-"], capture_output=True, text=True, check=True)
    low, high = (float(re.search(rf"signalstats\.{name}=(\S+)", done.stdout)[1]) for name in ("YMIN", "YMAX"))
    return high - low < 8


def look(pictures: list[Path], tools: Tools) -> dict[str, Any]:
    """A small description of colours and brightness layout, for comparing outputs of one arm."""
    bins = [0] * 512
    grids = []
    for picture in pictures:
        data = _pixels(picture, tools, "scale=16:16:flags=area", 768)
        grid = []
        for at in range(0, 768, 3):
            red, green, blue = data[at:at + 3]
            bins[(red >> 5) * 64 + (green >> 5) * 8 + (blue >> 5)] += 1
            grid.append(round(.299 * red + .587 * green + .114 * blue))
        grids.append(grid)
    return {"palette": bins, "layout": grids}


def alike(first: dict[str, Any], second: dict[str, Any]) -> dict[str, float]:
    """Shared palette (0 to 1) and correlation of the brightness layout (0 when unrelated, 1 when equal)."""
    total = sum(first["palette"]) or 1
    other = sum(second["palette"]) or 1
    palette = sum(min(a / total, b / other) for a, b in zip(first["palette"], second["palette"]))
    values = []
    for a, b in zip(first["layout"], second["layout"]):
        mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
        spread = math.sqrt(sum((x - mean_a) ** 2 for x in a) * sum((y - mean_b) ** 2 for y in b))
        values.append(max(0., sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b)) / spread) if spread else float(a == b))
    return {"palette": round(palette, 3), "layout": round(sum(values) / len(values), 3) if values else 0.}


def blind_film(source: Path, target: Path, facts: dict[str, Any], tools: Tools) -> str:
    """Copy the streams without any metadata; encode again only when a browser could not play them."""
    playable = facts["video_codec"] == "h264" and facts["pixel_format"] in ("yuv420p", "yuvj420p") and facts["audio_codec"] in (None, "aac", "mp3")
    codecs = ["-c", "copy"] if playable else ["-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "256k"]
    subprocess.run([tools.ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?", *codecs, "-map_metadata", "-1",
                    "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1", "-map_chapters", "-1", "-fflags", "+bitexact", "-movflags", "+faststart", str(target)], check=True)
    os.utime(target, (0, 0))
    return "copied" if playable else "encoded_again"


def collect_one(root: Root, plan: dict[str, Any], slot: dict[str, Any]) -> dict[str, Any]:
    task = next(item for item in plan["tasks"] if item["id"] == slot["task"])
    tools = Tools(**plan["tools"])
    kind = task["kind"]
    project = root.runs / slot["id"] / "project"
    final = root.collected / slot["id"]
    target = root.collected / f"{slot['id']}.part"
    shutil.rmtree(target, ignore_errors=True)
    shutil.rmtree(final, ignore_errors=True)  # a folder without result.json is an unfinished collect
    target.mkdir(parents=True)
    result: dict[str, Any] = {
        "schema_version": "omh_visual_ab_result/v1", "id": slot["id"], "kind": kind, "usable": False, "loss_reason": None, "findings": [],
        "unmeasured": [], "leaks": {"hidden": [], "visible": []}, "pictures": {}, "look": None, "artifact": None,
        "checkers": digest(plan["checkers"]["folders"])}
    found, misnamed = find_artifact(project, kind)
    record = root.record(slot["id"]) or {}
    if found is None:
        result["loss_reason"] = f"no_artifact ({record.get('exit_reason')})"
    elif kind == "film":
        _collect_film(result, plan, task, found, misnamed, target, root, tools)
    else:
        _collect_screen(result, plan, task, found, misnamed, target, root, tools)
    write_once(target / "result.json", result)
    target.replace(final)
    return result


def _collect_film(result: dict[str, Any], plan: dict[str, Any], task: dict[str, Any], found: Path, misnamed: bool, target: Path, root: Root, tools: Tools) -> None:
    artifact = target / f"artifact{found.suffix.lower()}"
    shutil.copyfile(found, artifact)
    result["artifact"] = {"file": artifact.name, "sha256": file_digest(artifact), "misnamed": misnamed}
    facts = checks.probe_film(artifact, tools)
    if facts is None:
        result["loss_reason"] = "unplayable_film"
        return
    result["probe"] = facts
    tags = subprocess.run([tools.ffprobe, "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(artifact)], capture_output=True, text=True, check=True).stdout
    result["leaks"]["hidden"] = marks_in(tags, marks(plan))
    result["blind_copy"] = blind_film(artifact, target / "blind.mp4", facts, tools)
    result["pictures"] = picture_film(target / "blind.mp4", target, facts["seconds"], tools)
    result["look"] = look([target / name for key, name in result["pictures"].items() if key.startswith("still-")], tools)
    findings, unmeasured, raw = checks.run_checkers("film", artifact, snapshot_dir=root.checkers, config=plan["checkers"]["config"], tools=tools,
                                                    has_audio=bool(facts["audio_codec"]))
    result["findings"] = checks.expected_film(facts, task["expect"]) + findings
    result["unmeasured"] = unmeasured
    (target / "checks.json").write_text(json.dumps(raw, indent=1), encoding="utf-8")
    result["usable"] = True


def _collect_screen(result: dict[str, Any], plan: dict[str, Any], task: dict[str, Any], found: Path, misnamed: bool, target: Path, root: Root, tools: Tools) -> None:
    project = found.parent
    site = target / "site"
    size = 0
    for path in sorted(project.rglob("*")):
        relative = path.relative_to(project)
        if LEFT_OUT & set(relative.parts) or path.is_symlink() or not path.is_file():
            continue
        size += path.stat().st_size
        if size > MAX_BYTES:
            raise BenchError(f"{result['id']}: the site is larger than {MAX_BYTES} bytes")
        place = site / relative
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, place)
    page = site / found.relative_to(project)
    result["artifact"] = {"file": page.relative_to(target).as_posix(), "sha256": file_digest(page), "tree_digest": tree_digest(site), "misnamed": misnamed}
    if task.get("before_input"):
        names = [item["as"] for item in task["inputs"]]
        before = root.fixtures / task["id"]
        result["edit"] = checks.edit_size(before, site, names)
        if not result["edit"]["changed_lines"] and not result["edit"]["removed_files"]:
            result["loss_reason"] = "input_unchanged"
            return
        if result["edit"]["changed_lines"] > task["expect"]["max_changed_lines"] or result["edit"]["added_files"] or result["edit"]["removed_files"]:
            result["findings"].append({"code": "excess_change", "severity": "defect", "source": "edit_size", "detail": result["edit"]})
    source = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in site.rglob("*") if path.suffix.lower() in (".html", ".css", ".js", ".json", ".svg", ".md", ".txt"))
    result["pictures"] = picture_screen(page, target, tools)
    if set(result["pictures"]) != set(SCREENS):
        result["loss_reason"] = "page_not_rendered"
        return
    shown = visible_text(_browse(str(tools.browser), page, "--dump-dom").stdout.decode("utf-8", "replace"))
    result["leaks"]["visible"] = marks_in(shown, marks(plan))
    result["leaks"]["hidden"] = [mark for mark in marks_in(source, marks(plan)) if mark not in result["leaks"]["visible"]]
    if one_colour(target / "desktop.png", tools):
        result["loss_reason"] = "blank_page"
        return
    result["look"] = look([target / f"{name}.png" for name in SCREENS], tools)
    findings, unmeasured, raw = checks.run_checkers("screen", page, snapshot_dir=root.checkers, config=plan["checkers"]["config"], tools=tools, keep=target / "evidence")
    show_suspects(findings, page, target, tools)
    result["findings"] += findings
    result["unmeasured"] = unmeasured
    (target / "checks.json").write_text(json.dumps(raw, indent=1), encoding="utf-8")
    result["usable"] = True


def collect_all(root: Root) -> dict[str, Any]:
    plan = root.plan()
    checks.verify_snapshot(root.checkers, plan["checkers"])
    tally = {"collected_now": 0, "already": 0, "not_run_yet": 0, "blocked": [], "losses": {}, "unmeasured": {}}
    for slot in plan["slots"]:
        record = root.record(slot["id"])
        if record is None:
            tally["not_run_yet"] += 1
            continue
        if record["exit_reason"] == "blocked":
            tally["blocked"].append(slot["id"])
            continue
        result = root.result(slot["id"])
        tally["already" if result else "collected_now"] += 1
        result = result or collect_one(root, plan, slot)
        if result["loss_reason"]:
            tally["losses"][slot["id"]] = result["loss_reason"]
        if result["unmeasured"]:
            tally["unmeasured"][slot["id"]] = result["unmeasured"]
    return tally
