"""Audit supplied design comparisons offline, without rating or opening artifacts.

Freeze the cases before collecting results. Group paraphrases, translations and
crops in one family. The input digest covers the brief and source assets. Use
opaque condition IDs, including target dimensions and environment in target.
Use null for missing observations. The first blind review (ab) shows before
then after, the second (ba) reverses them. See tests/fixtures/design_pairs.json.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re


CONDITIONS = ("input_sha256", "model", "toolset", "budget", "target", "seed")
CHOICES = ("first", "second", "tie", None)
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
DIGEST = re.compile(r"[a-f0-9]{64}")


def _fields(value, fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError(f"expected exactly these fields: {', '.join(fields)}")


def _token(value, pattern=IDENTIFIER):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError("expected an opaque ID or lowercase SHA-256 digest")


def _schedule(cases):
    if not isinstance(cases, list) or not cases:
        raise ValueError("declare a nonempty case list")
    scheduled = {}
    for case in cases:
        _fields(case, ("id", "family", "split", "input_sha256", "attempts", "checks"))
        _token(case["id"])
        _token(case["family"])
        _token(case["input_sha256"], DIGEST)
        if case["split"] not in ("tuning", "heldout", "control"):
            raise ValueError("invalid split")
        if type(case["attempts"]) is not int or not 1 <= case["attempts"] <= 100:
            raise ValueError("attempts must be an integer from 1 to 100")
        if not isinstance(case["checks"], list) or not case["checks"]:
            raise ValueError("declare at least one objective check")
        for check in case["checks"]:
            _token(check)
        if len(set(case["checks"])) != len(case["checks"]):
            raise ValueError("duplicate check")
        if case["id"] in scheduled:
            raise ValueError("duplicate case")
        scheduled[case["id"]] = case
    return scheduled


def _review(case, attempt, pair, issues):
    row = {"case": case["id"], "split": case["split"], "attempt": attempt,
           "issues": issues, "preference": "unresolved", "failures": {}}
    if pair is None:
        issues.append("missing_pair")
        return row
    ab, ba = pair["ab"], pair["ba"]
    if ab not in CHOICES or ba not in CHOICES:
        raise ValueError("invalid blind choice")
    for side in ("before", "after"):
        arm = pair[side]
        if arm is None:
            issues.append(f"missing:{side}")
            continue
        _fields(arm, (*CONDITIONS, "artifact_sha256", "checks"))
        for field in (*CONDITIONS, "artifact_sha256"):
            value = arm[field]
            if value in (None, "unknown", "not_observed"):
                issues.append(f"unknown:{side}:{field}")
            else:
                _token(value, DIGEST if field.endswith("_sha256") else IDENTIFIER)
        _fields(arm["checks"], case["checks"])
        row["failures"][side] = []
        for check in case["checks"]:
            value = arm["checks"][check]
            if value is None:
                issues.append(f"unchecked:{side}:{check}")
            elif type(value) is not bool:
                raise ValueError("checks must be boolean or null")
            elif not value:
                row["failures"][side].append(check)
        if arm["input_sha256"] != case["input_sha256"]:
            issues.append(f"input_drift:{side}")
    before, after = pair["before"], pair["after"]
    if before is None or after is None:
        return row
    issues.extend(f"mismatch:{key}" for key in CONDITIONS if before[key] != after[key])
    # An unmeasured criterion cannot hide a regression on another one.
    comparable = all(issue.startswith("unchecked:") for issue in issues)
    if ab is None or ba is None:
        issues.append("missing_review")
    elif (ab, ba) not in (("first", "second"), ("second", "first"), ("tie", "tie")):
        issues.append("order_disagreement")
    elif not issues:
        row["preference"] = {"first": "before", "second": "after", "tie": "tie"}[ab]
    if comparable:
        issues.extend(f"regression:{key}" for key in row["failures"]["after"] if before["checks"][key])
    return row


def audit(data):
    _fields(data, ("schema_version", "cases", "pairs"))
    if data["schema_version"] != "design_pairs/v1" or not isinstance(data["pairs"], list):
        raise ValueError("expected design_pairs/v1 with a pairs list")
    cases = _schedule(data["cases"])
    pairs = {}
    for pair in data["pairs"]:
        _fields(pair, ("case", "attempt", "before", "after", "ab", "ba"))
        name, attempt = pair["case"], pair["attempt"]
        _token(name)
        if name not in cases or type(attempt) is not int or not 1 <= attempt <= cases[name]["attempts"]:
            raise ValueError("undeclared case or attempt")
        if (name, attempt) in pairs:
            raise ValueError("duplicate attempt")
        pairs[name, attempt] = pair

    splits = {}
    for case in cases.values():
        for field in ("family", "input_sha256"):
            splits.setdefault((field, case[field]), set()).add(case["split"])
    rows = []
    for name, case in cases.items():
        leakage = [f"leakage:{field}" for field in ("family", "input_sha256")
                   if len(splits[field, case[field]]) > 1]
        for attempt in range(1, case["attempts"] + 1):
            rows.append(_review(case, attempt, pairs.get((name, attempt)), leakage.copy()))
    return {"schema_version": "design_pair_audit/v1", "scope": "caller_metadata_only", "rows": rows}


def _unique_object(items):
    obj = dict(items)
    if len(items) != len(obj):
        raise ValueError("duplicate JSON field")
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        report = audit(data)
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return int(any(row["issues"] for row in report["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
