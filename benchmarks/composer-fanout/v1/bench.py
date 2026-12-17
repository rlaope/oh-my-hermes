"""Offline paired Claude fanout composition benchmark."""

import argparse
import hashlib
import io
import json
import sys
from unittest.mock import patch

from omh.coding import fanout
from omh.coding.model_routing import model_family
from omh.coding.unit_prompt_protocol import composition_calibration_for_model
from omh.commands.coding import _read_fanout_payload

TASKS = {
    "importers": (
        "Implement independent streaming importers with malformed-record recovery and "
        "round-trip tests for CSV (csv) and XML (xml).",
        {"csv": ["src/csv.py", "tests/test_csv.py"], "xml": ["src/xml.py", "tests/test_xml.py"]},
    ),
    "controls": (
        "Implement independent accessible controls with keyboard navigation and interaction "
        "tests for a calendar (calendar), menu (menu) and slider (slider).",
        {
            "calendar": ["ui/calendar.ts", "spec/calendar.ts"],
            "menu": ["ui/menu.ts", "spec/menu.ts"],
            "slider": ["ui/slider.ts", "spec/slider.ts"],
        },
    ),
}


def export(model):
    calibration = composition_calibration_for_model(model)
    if model_family(model) != "claude" or not calibration.strip():
        raise ValueError("expected a Claude model with composer calibration")
    rows = []
    for task, (goal, scopes) in TASKS.items():
        files = ", ".join(sorted(path for paths in scopes.values() for path in paths))
        for arm, guidance in (("empty", ""), ("shipped", calibration)):
            prompt = (
                "Compose an OMH fanout split. Do not execute anything.\n"
                f"{guidance}\n{goal}\nAvailable files: {files}.\n"
                "Use the parenthesized IDs. Keep each feature with its tests. "
                "Return only a JSON array of units, each with exactly unit_id (string), "
                "file_scope (exact paths) and depends_on (array of prerequisite IDs)."
            )
            rows.append(
                dict(
                    schema_version="composer_fanout/v1",
                    model=model,
                    task=task,
                    arm=arm,
                    prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                    prompt=prompt,
                )
            )
    return rows


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def score(task, answer):
    if answer is None or isinstance(answer, str) and not answer.strip():
        return "missing"
    if not isinstance(answer, str):
        return "invalid"
    try:
        # Refuse ambiguous JSON before the CLI reader can collapse duplicate keys.
        if not isinstance(json.loads(answer, object_pairs_hook=unique_object), list):
            return "invalid"
        # Always use the stdin form. Candidate text must never select a file.
        with patch.object(sys, "stdin", io.StringIO(answer)):
            raw, plan = _read_fanout_payload("-")
        for unit in raw:
            if not isinstance(unit, dict) or set(unit) != {"unit_id", "file_scope", "depends_on"}:
                return "invalid"
            if not isinstance(unit["unit_id"], str):
                return "invalid"
            for items in (unit["file_scope"], unit["depends_on"]):
                if not isinstance(items, list) or not all(isinstance(s, str) and s.strip() for s in items):
                    return "invalid"
                if len({s.strip() for s in items}) != len(items):
                    return "invalid"
        units = [fanout._normalized_unit(unit, i) for i, unit in enumerate(raw)]
        fanout.validate_fanout_units(units)
        fanout.detect_boundary_overlaps(units)
        fanout.merge_order(units)
        fanout.require_spawn_plan(len(units), plan)
    except (ValueError, RecursionError):
        return "invalid"
    actual = {u["unit_id"]: u["file_scope"] for u in units}
    expected = {key: sorted(paths) for key, paths in TASKS[task][1].items()}
    if actual != expected or any(u["depends_on"] for u in units):
        return "scope"
    return "pass"


def replay(model, rows):
    pending = export(model)
    if not isinstance(rows, list) or len(rows) != len(pending):
        raise ValueError("expected one row per exported prompt")
    results = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("expected an exported object")
        metadata = row.copy()
        answer = metadata.pop("answer", None)
        if metadata not in pending:
            raise ValueError("duplicate or changed export row")
        pending.remove(metadata)
        del metadata["prompt"]
        results.append(dict(metadata, status=score(metadata["task"], answer)))
    return results


def demo(model):
    rows = export(model)
    good = [
        dict(unit_id=key, file_scope=paths, depends_on=[]) for key, paths in TASKS["importers"][1].items()
    ]
    rows[0]["answer"] = json.dumps(good)
    rows[1]["answer"] = json.dumps(good * 2)
    rows[2]["answer"] = rows[0]["answer"]
    return replay(model, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("export", "replay", "demo"))
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    try:
        if args.mode == "export":
            output = export(args.model)
        elif args.mode == "demo":
            output = {"source": "synthetic_demo", "results": demo(args.model)}
        else:
            rows = json.loads(sys.stdin.buffer.read().decode("utf-8"), object_pairs_hook=unique_object)
            output = {"source": "operator_replay", "results": replay(args.model, rows)}
    except (ValueError, RecursionError) as exc:
        parser.error(str(exc))
    payload = json.dumps(output, indent=2, ensure_ascii=False)
    sys.stdout.buffer.write((payload + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
