"""What a checker suspects to be critical, until a judge or the owner says whether it is.

Every arm's suspects are listed together under random names, so marking one does not
tell whose it is. Nothing here writes or prints a run id, an arm or a model.
"""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any

from .base import BenchError, Root, digest, load_object, write_once

WORDS = {"clipped_text": "text cut off", "horizontal_overflow": "page wider than the screen", "phone_horizontal_overflow": "page wider than a phone",
         "desktop_horizontal_overflow": "page wider than a desktop window", "black_stretch": "a black stretch", "audio_length": "sound and picture end at different times"}
ANSWERS = {"real": True, "fine": False}


def _marks(root: Root) -> dict[str, bool]:
    place = root.judging / "suspects.json"
    return load_object(place)["marks"] if place.is_file() else {}


def _judged(root: Root, ref: str) -> bool | None:
    """What both judge passes say, or None while one is missing, they disagree or they cannot tell."""
    places = [root.judging / "model" / f"suspect-{ref}-{turn}.json" for turn in (1, 2)]
    answers = {load_object(place)["real"] for place in places if place.is_file()} if all(place.is_file() for place in places) else set()
    return answers.pop() if len(answers) == 1 else None


def _groups(findings: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """One group per defect to mark. Several checkers measure the same overflow, so all of a result's overflows are one; the finding with a crop leads."""
    groups: dict[Any, list[dict[str, Any]]] = {}
    for index, item in enumerate(findings):
        if item["severity"] == "suspect":
            groups.setdefault("overflow" if item["code"].endswith("horizontal_overflow") else index, []).append(item)
    has_crop = lambda item: isinstance(item["detail"], dict) and bool(item["detail"].get("crop"))
    return [sorted(group, key=lambda item: (not has_crop(item), item["source"], item["code"])) for group in groups.values()]


def found(root: Root, plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Every suspect of the results the decision reads, in an order that says nothing, with its state. The owner's word goes before the judge's."""
    marks = _marks(root)
    tasks = {task["id"]: task for task in plan["tasks"]}
    rows: dict[str, dict[str, Any]] = {}
    for slot in plan["slots"]:
        result = root.result(slot["id"]) if slot["repeat"] == 0 else None
        for group in _groups(result["findings"]) if result and result["usable"] else ():
            item = group[0]
            work = result["artifact"].get("tree_digest") or result["artifact"]["sha256"]
            # Named after what was found in which file, never after its place in a list, so a mark cannot come to mean another finding.
            ref = digest([plan["seed"], "suspect", slot["id"], work, [[one["source"], one["code"], one["detail"]] for one in group]])[:8]
            by, real = ("owner", marks[ref]) if ref in marks else ("judge", _judged(root, ref))
            rows[ref] = {"ref": ref, "slot": slot["id"], "task": tasks[slot["task"]], "name": f"{item['source']}: {item['code']}", "code": item["code"], "detail": item["detail"], "evidence": item.get("evidence", "blind.mp4"),
                         "state": "open" if real is None else "confirmed" if real else "dismissed", "by": None if real is None else by}
    return sorted(rows.values(), key=lambda row: row["ref"])


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:05.2f}"


def where(row: dict[str, Any]) -> str:
    detail = row["detail"]
    if not isinstance(detail, dict):
        return f"{detail} px past the edge"
    if "start" in detail:
        return f"{_clock(detail['start'])} to {_clock(detail['end'])}"
    if "audio_end" in detail:
        return f"the sound ends at {_clock(detail['audio_end'])}, the picture at {_clock(detail['video_end'])}"
    measured = detail.get("measured") or {}
    place = f"{measured['widest']}, {measured.get('overflow_px')} px past the edge" if measured.get("widest") else detail.get("selector")
    return f"{place} ({', '.join(detail.get('seen_in') or ())})"


def evidence(root: Root, row: dict[str, Any]) -> Path:
    """The picture `collect` named for it; for a film, the film itself."""
    return root.collected / row["slot"] / row["evidence"]


def waiting(root: Root) -> list[dict[str, str]]:
    """The open suspects as anyone may see them, each with a copy of its picture or film under its random name."""
    rows = []
    for row in found(root, root.plan()):
        if row["state"] != "open":
            continue
        source = evidence(root, row)
        place = root.suspects / f"{row['ref']}{source.suffix}"
        if not place.is_file():
            root.suspects.mkdir(exist_ok=True)
            shutil.copyfile(source, place)
        rows.append({"ref": row["ref"], "what": WORDS.get(row["code"], row["code"]), "where": where(row), "look_at": str(place), "request": row["task"]["request"]})
    return rows


def mark(root: Root, words: list[str]) -> dict[str, Any]:
    """Take the owner's word, as REF=real or REF=fine. All of them are recorded, or none."""
    known = {row["ref"] for row in found(root, root.plan())}
    before = _marks(root)
    given: dict[str, bool] = {}
    for word in words:
        ref, _, answer = word.partition("=")
        if answer not in ANSWERS:
            raise BenchError(f"{word!r} is not REF=real or REF=fine")
        if ref not in known:
            raise BenchError(f"unknown suspect {ref!r}; `mark` without a REF lists them")
        if ref in given:
            raise BenchError(f"{ref} is marked twice")
        if before.get(ref, ANSWERS[answer]) != ANSWERS[answer]:
            raise BenchError(f"{ref} is already marked the other way; to change it, edit {root.judging / 'suspects.json'}")
        given[ref] = ANSWERS[answer]
    if given:
        root.judging.mkdir(exist_ok=True)
        write_once(root.judging / "suspects.json", {"schema_version": "omh_visual_ab_suspects/v1", "marks": {**before, **given}})
    left = waiting(root)
    return {"marked": len({**before, **given}), "open": len(left), "suspects": left}
