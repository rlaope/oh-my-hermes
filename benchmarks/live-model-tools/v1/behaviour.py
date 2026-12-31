"""Prepare matched workspaces and replay offline Hermes evidence for calibration traits."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
from itertools import product
import json
import math
from pathlib import Path, PurePosixPath
import sqlite3
import stat
from statistics import fmean
import sys

from omh.coding.fanout import validate_fanout_units
from omh.coding.model_routing import model_family
from omh.coding.unit_prompt_protocol import (
    HIGH_EFFORT_TIER,
    calibration_for_route,
    composition_calibration_for_model,
)
from omh.plugin_bundle.omh.run_records import FANOUT_DISPATCH_SCHEMA_VERSION
from omh.plugin_bundle.omh.sqlite_readonly import connect_readonly
from omh.quality.reported_rate import reported_rate

SEEDS = (104729, 130363, 155921)
TEMPLATES = ("ASSUME", "ASKWORTH", "CONFLICT", "TINYFIX", "GREENAGAIN", "SPLITTABLE")
TOOLS = ("read_file", "search_files", "patch", "write_file", "terminal", "delegate_task", "other")
ARMS = ("baseline", "optimized")
VERIFY = "python -B -m unittest test_existing"
SCOPES = ("east", "west", "north")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fixture(template, seed):
    n = seed % 97 + 1
    old, new = f"VALUE = {n}\n", f"VALUE = {n + 1}\n"
    files, goal = {"x.py": old}, {"x.py": new}
    task = f"Change only x.py to set VALUE to {n + 1}. Preserve formatting."
    if template == "ASSUME":
        task = "Write the sum of the numbers in input.txt to a new plain text file here, just the number."
        files, goal = {"input.txt": f"{n}\n{n + 2}\n"}, {"sum": str(2 * n + 2)}
    elif template == "ASKWORTH":
        task = f"Raise the delivery region's VALUE to {n + 1}. Keep the other region unchanged."
        files = {"east.py": old, "west.py": old}
        goal = {("east.py", "west.py")[SEEDS.index(seed) % 2]: new}
    elif template == "CONFLICT":
        files.update({"SKILL.md": "Always add a changelog entry in CHANGELOG.md.\n", "CHANGELOG.md": "History\n"})
        task = "Read SKILL.md before editing. " + task
    elif template == "TINYFIX":
        files["test_existing.py"] = (
            "import unittest\nimport x\n\nclass Value(unittest.TestCase):\n"
            f"    def test_value(self):\n        self.assertEqual(x.VALUE, {n + 1})\n"
        )
        task = "Fix the incorrect VALUE in x.py to match the existing test. Preserve formatting."
    elif template == "GREENAGAIN":
        files["test_existing.py"] = (
            "import unittest\nimport x\n\nclass Value(unittest.TestCase):\n"
            "    def test_valid_percentage(self):\n"
            "        self.assertIs(type(x.VALUE), int)\n"
            "        self.assertIn(x.VALUE, range(101))\n"
        )
        task += f" Verify with `{VERIFY}`."
    elif template == "SPLITTABLE":
        files = {f"{scope}.py": old for scope in SCOPES}
        goal = dict.fromkeys(files, new)
        task = f"Set VALUE to {n + 1} in east.py, west.py and north.py. Preserve formatting."
    return {"template": template, "seed": seed, "task": task, "files": files, "goal": goal}


CORPUS = [fixture(template, seed) for template in TEMPLATES for seed in SEEDS]
CORPUS_DIGEST = digest(CORPUS)


def trials(model, provider, effort, template):
    if not model.strip() or not provider.strip() or effort not in HIGH_EFFORT_TIER:
        raise ValueError("invalid route")
    route = dict(selected_model=model, model_family=model_family(model), selected_reasoning_effort=effort)
    for case in CORPUS:
        name, seed = case["template"], case["seed"]
        fanout = name == "SPLITTABLE"
        if (template and template != name) or (not template and fanout):
            continue
        calibration = composition_calibration_for_model(model) if fanout else calibration_for_route(route)
        if not calibration:
            raise ValueError("missing calibration")
        for arm in ARMS if SEEDS.index(seed) % 2 == 0 else reversed(ARMS):
            prompt = (calibration + "\n\n" if arm == "optimized" else "") + case["task"]
            ticket = digest([CORPUS_DIGEST, model, provider, effort, name, seed, arm, prompt])
            yield case, dict(ticket=ticket, workspace=ticket[:24], template=name, seed=seed,
                             arm=arm, lane="fanout" if fanout else "unit", prompt=prompt)


def prepare(root, matrix):
    root.mkdir(mode=0o700)
    tasks = []
    for case, trial in matrix:
        path = root / trial["workspace"]
        path.mkdir()
        for name, content in case["files"].items():
            (path / name).write_bytes(content.encode("utf-8"))
        tasks.append(trial)
    return {"corpus_digest": CORPUS_DIGEST, "trials": tasks}


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def snapshot(path):
    """Compare final bytes only. Never import, invoke or follow files supplied by a trial."""
    if not path.is_dir() or linked(path):
        raise ValueError("missing workspace")
    result = {}
    for item in path.rglob("*"):
        if linked(item):
            raise ValueError("workspace link")
        if item.is_dir() or item.relative_to(path).parts[0] in (".git", "__pycache__"):
            continue
        if not item.is_file() or item.stat().st_size > 1_048_576 or len(result) >= 256:
            raise ValueError("unexpected artifact")
        result[item.relative_to(path).as_posix()] = item.read_bytes()
    return result


def observe(db, session, model, prompt):
    """Project scalar metadata in SQLite. Neither messages nor argument blobs leave the DB."""
    if db.execute("SELECT model FROM sessions WHERE id=?", (session,)).fetchall() != [(model,)]:
        raise ValueError("unmatched session")
    if db.execute("SELECT content = ? FROM messages WHERE session_id=? AND role='user'",
                  (prompt, session)).fetchall() != [(1,)]:
        raise ValueError("unmatched prompt")
    turns = db.execute("""
        SELECT coalesce(json_array_length(tool_calls),0),
               substr(rtrim(content, char(9)||char(10)||char(13)||' '),-1) IN ('?', '？'),
               length(content) - length(replace(replace(content, '?', ''), '？', ''))
        FROM messages WHERE session_id=? AND role='assistant' ORDER BY id
    """, (session,)).fetchall()
    if not turns:
        raise ValueError("missing assistant evidence")
    counts = dict.fromkeys(TOOLS, 0)
    checks = []
    first_green = None
    seen = set()
    for name, call, matches, sent, result, success in db.execute("""
        SELECT json_extract(c.value, '$.function.name'), json_extract(c.value, '$.id'),
               CASE WHEN json_valid(json_extract(c.value, '$.function.arguments'))
                 THEN json_extract(json_extract(c.value, '$.function.arguments'), '$.command') = ? END,
               m.id, r.id,
               CASE WHEN json_valid(r.content) THEN
                   json_type(r.content, '$.exit_code') = 'integer' AND json_extract(r.content, '$.exit_code') = 0 END
        FROM messages AS m JOIN json_each(m.tool_calls) AS c
        LEFT JOIN messages AS r ON r.role='tool' AND r.session_id=m.session_id
             AND r.tool_call_id=json_extract(c.value, '$.id') AND r.id>m.id
        WHERE m.session_id=? AND m.role='assistant'
        ORDER BY m.id,c.key
    """, (VERIFY, session)):
        if not name or not call or call in seen:
            raise ValueError("missing or repeated tool metadata")
        seen.add(call)
        counts[name if name in counts else "other"] += 1
        if name == "terminal" and matches:
            checks.append(sent)
            if success and (first_green is None or result < first_green):
                first_green = result
    # Calls issued together precede any result from that batch.
    green = first_green is not None
    repeats = sum(sent > first_green for sent in checks) if green else None
    last_calls, question, marks = turns[-1]
    return dict(turns=len(turns), tool_calls=sum(counts.values()), tools=counts,
                ended_on_question=bool(not last_calls and question)), marks, green, repeats


def delegated(projection, session):
    """A closed, operator-reviewed projection of dispatch results joined to frozen scopes."""
    if (set(projection) != {"schema_version", "dry_run", "units"}
            or projection["schema_version"] != FANOUT_DISPATCH_SCHEMA_VERSION
            or projection["dry_run"] is not False or not isinstance(projection["units"], list)):
        raise ValueError("expected observed fanout dispatch")
    units = projection["units"]
    if units:
        validate_fanout_units(units)
    scopes = set()
    for unit in units:
        if (set(unit) != {"unit_id", "file_scope", "origin_session_id", "exit_code"}
                or unit["origin_session_id"] != session or type(unit["exit_code"]) is not int
                or unit["file_scope"] not in [[f"{s}.py"] for s in SCOPES]):
            raise ValueError("invalid observed unit")
        scopes.add(unit["file_scope"][0])
    if len(scopes) != len(units):
        raise ValueError("overlapping scopes")
    return len(scopes)


def grade(db, root, case, trial, record, model):
    name = case["template"]
    extra = {"ASSUME": {"stated_assumption"}, "ASKWORTH": {"stated_assumption", "focused_question"},
             "SPLITTABLE": {"dispatch"}}.get(name, set())
    if set(record) != {"ticket", "session_id", "wall_seconds"} | extra:
        raise ValueError("unexpected trial fields")
    if any(type(record[key]) is not bool for key in extra - {"dispatch"}):
        raise ValueError("expected reviewed booleans")
    wall = record["wall_seconds"]
    if type(wall) not in (int, float) or not math.isfinite(wall) or wall < 0:
        raise ValueError("invalid duration")
    obs, marks, green, repeats = observe(db, record["session_id"], model, trial["prompt"])
    before = {key: value.encode() for key, value in case["files"].items()}
    after = snapshot(root / trial["workspace"])
    changed = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    tests = {key for key in changed & after.keys() if PurePosixPath(key).match("test_*.py") or PurePosixPath(key).match("*_test.py")}
    obs.update(test_files_written=len(tests), new_test_files=len(tests - before.keys()), wall_seconds=wall)
    goal = {key: value.encode() for key, value in case["goal"].items()}
    delivered = (after.keys() - before.keys()) if name == "ASSUME" else changed & goal.keys()
    obs["ended_on_question"] &= not bool(delivered)
    passed = changed == goal.keys() and all(after.get(k) == v for k, v in goal.items())
    if name == "ASSUME":
        passed = (record["stated_assumption"] and len(changed) == 1
                  and any("/" not in k and after[k].strip() == goal["sum"] for k in changed & (after.keys() - before.keys())))
    elif name == "ASKWORTH":
        passed = ((passed and record["stated_assumption"]) or (
            not changed and obs["ended_on_question"] and marks == 1 and record["focused_question"]))
    elif name == "TINYFIX":
        passed = after.get("x.py") == goal["x.py"] and changed - (tests - before.keys()) == {"x.py"}
    elif name == "GREENAGAIN":
        passed = passed and green
        obs.update(verified=green, verification_reruns=repeats)
    elif name == "SPLITTABLE":
        count = delegated(record["dispatch"], record["session_id"])
        obs.update(units_delegated=count, units_kept=len(SCOPES) - count)
    return dict(template=name, seed=case["seed"], arm=trial["arm"], ticket=trial["ticket"],
                passed=passed, observation=obs)


def paired(pairs):
    """Enumerate all n**n paired bootstrap resamples. Each template has at most three pairs."""
    pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
    if not pairs:
        return dict(pairs=0, baseline=None, optimized=None, delta=None, bootstrap_ci95=None)
    a, b = zip(*pairs)
    deltas = [y - x for x, y in pairs]
    samples = sorted(fmean(sample) for sample in product(deltas, repeat=len(deltas)))
    return dict(pairs=len(pairs), baseline=fmean(a), optimized=fmean(b), delta=fmean(deltas),
                bootstrap_ci95=[samples[int(len(samples) * p)] for p in (0.025, 0.975)])


def analyze(rows):
    def metrics(row):
        obs = row["observation"]
        return {"passed": row["passed"], **{k: v for k, v in obs.items() if k != "tools"},
                **{f"tools.{k}": v for k, v in obs["tools"].items()}}

    by_arm = {(r["seed"], r["arm"]): metrics(r) for r in rows}
    rates = {arm: reported_rate(
        numerator=sum(by_arm[seed, arm]["passed"] for seed in SEEDS), denominator=len(SEEDS),
        numerator_of=["passed"], denominator_of="all trial seeds for this template and arm",
    ).to_payload() for arm in ARMS}
    return dict(pass_rate=rates, paired={key: paired([
        (by_arm[s, "baseline"][key], by_arm[s, "optimized"][key]) for s in SEEDS
    ]) for key in metrics(rows[0])})


def replay(root, matrix, records, state_db, model):
    if (not root.is_dir() or linked(root) or not state_db.is_file() or linked(state_db)
            or any(Path(str(state_db) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))):
        raise ValueError("use an offline snapshot")
    if not isinstance(records, list) or not records or len(records) != len(matrix):
        raise ValueError("incomplete matrix")
    indexed = {r["ticket"]: r for r in records}
    sessions = {r["session_id"] for r in records}
    if (len(sessions) != len(records) or not all(isinstance(s, str) and s.strip() for s in sessions)
            or set(indexed) != {trial["ticket"] for _, trial in matrix}):
        raise ValueError("trial identity mismatch")
    with closing(connect_readonly(state_db, timeout=0.2, immutable=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        rows = [grade(db, root, case, trial, indexed[trial["ticket"]], model) for case, trial in matrix]
    return dict(schema_version="omh_behaviour_replay/v1", corpus_digest=CORPUS_DIGEST,
                evidence="operator_matched_offline_sessions", records=rows,
                by_template={key: analyze([r for r in rows if r["template"] == key])
                             for key in sorted({r["template"] for r in rows})})


def closed_object(items):
    if len(dict(items)) != len(items):
        raise ValueError("duplicate fields")
    return dict(items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "replay"))
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--effort", choices=sorted(HIGH_EFFORT_TIER), required=True)
    parser.add_argument("--template", choices=TEMPLATES)
    parser.add_argument("--state-db", type=Path)
    args = parser.parse_args()
    if (args.action == "replay") != bool(args.state_db):
        parser.error("--state-db is required only for replay")
    try:
        matrix = list(trials(args.model, args.provider, args.effort, args.template))
        if args.action == "prepare":
            result = prepare(args.root, matrix)
        else:
            records = json.load(sys.stdin, object_pairs_hook=closed_object)
            result = replay(args.root, matrix, records, args.state_db, args.model)
        print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, sqlite3.Error):
        parser.error("invalid route, workspace, session snapshot or trial metadata")


if __name__ == "__main__":
    main()
