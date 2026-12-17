"""Score one frozen, locally adjudicated cohort with no network or model.

    uv run python tools/score_self_check.py cases.json

    {"schema_version":"omh_self_check_cases/v1","cases":[
      {"id":"case-1","scope":"novel","verdict":"confirmed",
       "observed_at":"2026-12-17T01:00:00Z","human_reported_at":null,
       "reproduced_at":"2026-12-17T01:02:00Z","review_seconds":45}]}

Include human-only defects too. Use a unique id per case and one confirmed
row per defect. Label extra candidate reports duplicate. Scope is novel or
historical. Verdict is confirmed, rejected, duplicate, unknown, environment
or unstable. Use UTC Z timestamps or null for missing evidence. At least one
first observation (self-check or human) is required. Review time is an
integer number of seconds or null.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
from statistics import median

from omh.plugin_bundle.omh.iso_datetime import strict_fromisoformat

_FIELDS = {"id", "scope", "verdict", "observed_at", "human_reported_at", "reproduced_at", "review_seconds"}
_VERDICTS = ("confirmed", "rejected", "duplicate", "unknown", "environment", "unstable")


def _time(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z", value):
        raise ValueError("Expected a UTC timestamp")
    return strict_fromisoformat(value)


def score(data: dict) -> dict:
    if (not isinstance(data, dict) or set(data) != {"schema_version", "cases"}
            or data["schema_version"] != "omh_self_check_cases/v1" or not isinstance(data["cases"], list)):
        raise ValueError("Expected an adjudicated cohort")
    seen, review, delays = set(), [], []
    outcomes = Counter(dict.fromkeys(_VERDICTS, 0))
    candidate = Counter(dict.fromkeys(_VERDICTS, 0))
    discovery = dict(confirmed_novel=0, before_human=0, tied_or_later=0, human_only=0, no_human_report=0)
    historical = dict(confirmed=0, reproduced=0)
    for case in data["cases"]:
        if (not isinstance(case, dict) or set(case) != _FIELDS or case["scope"] not in ("novel", "historical")
                or case["verdict"] not in _VERDICTS or not isinstance(case["id"], str)
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", case["id"]) or case["id"] in seen):
            raise ValueError("Invalid or repeated case")
        seen.add(case["id"])
        observed, human, reproduced = (_time(case[key]) for key in ("observed_at", "human_reported_at", "reproduced_at"))
        first = min((t for t in (observed, human) if t is not None), default=None)
        if first is None or (reproduced is not None and reproduced < first):
            raise ValueError("Invalid evidence chronology")
        seconds = case["review_seconds"]
        if seconds is not None:
            if type(seconds) is not int or not 0 <= seconds < 2**63:
                raise ValueError("Invalid review time")
            review.append(seconds)
        verdict = case["verdict"]
        outcomes[verdict] += 1
        if case["scope"] == "historical":
            if verdict == "confirmed":
                historical["confirmed"] += 1
                historical["reproduced"] += int(reproduced is not None)
            continue
        if observed is not None:
            candidate[verdict] += 1
        if verdict != "confirmed":
            continue
        discovery["confirmed_novel"] += 1
        if human is None:
            discovery["no_human_report"] += 1
        elif observed is None:
            discovery["human_only"] += 1
        else:
            discovery["before_human" if observed < human else "tied_or_later"] += 1
        if reproduced is not None:
            delays.append((reproduced - first).total_seconds())
    return {
        "schema_version": "omh_self_check_score/v1", "cases": len(seen), "verdicts": dict(outcomes),
        "discovery": discovery, "historical": historical,
        "novel_candidates": {"observed": candidate.total(), "verdicts": dict(candidate)},
        "novel_confirmed_first_signal_to_reproduction_seconds": {
            "measured": len(delays), "median": median(delays) if delays else None,
        },
        "review_seconds": {"measured": len(review), "total": sum(review) if review else None},
    }


def _unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("Duplicate field")
    return row


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cohort", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.cohort.is_symlink() or not args.cohort.is_file():
            raise ValueError("Expected a regular file")
        with args.cohort.open("rb") as file:
            data = file.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("Cohort exceeds size bound")
        result = score(json.loads(data.decode("utf-8"), object_pairs_hook=_unique))
    except (ValueError, OSError, RecursionError, OverflowError):
        parser.error("Invalid or unreadable self-check cohort. See --help for the schema.")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
