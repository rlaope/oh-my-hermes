"""Offline match hints and draft repair briefs. No issue body, URL or title is echoed."""

from __future__ import annotations

import re
from typing import Any

from .self_check import Row

# Fields are fixed suggestions. A symptom or a similar title cannot establish cause.
_GUIDES = {
    "resume": (
        ("resume", "created_source", "work-resume", "work_resume"),
        "Inspect caller and candidate provenance in work_resume.py. Preserve exclusion of delegated, hidden and unrelated work.",
        "tests/test_work_resume.py",
    ),
    "memory": (("memory recall", "memory update"), "Check approved project memory persistence and recall after reopening the store.", "tests/test_self_check_scenarios.py"),
    "dag": (
        ("dag", "reoffer", "duplicate execution"),
        "Compare persisted attempts, parent acceptance and the derived ready set in dag_run.py before and after reload.",
        "tests/test_self_check_scenarios.py",
    ),
    "tool_loop": (("tool loop", "repeated tool"), "Check for polling or deliberate retries with agent-debug before changing retry logic.", None),
    "missing_reply": (("missing reply", "silent turn", "empty reply"), "Check turn termination and tool results against an isolated successful turn.", None),
    "reply_latency": (("latency", "slow reply"), "Time short and long sessions with the same model, platform and provider.", None),
    "cron": (("cron", "scheduled job"), "Compare scheduled instants, execution receipts and delivery outcomes using cron-proof.", "tests/test_cron_proof.py"),
    "plugin_hooks": (("plugin hook", "hook error"), "Inspect doctor plugin_hook_errors and reproduce with a disposable profile.", None),
    "incomplete_run": (("orphaned", "incomplete run"), "Check admission and terminal receipts before retrying any effect.", None),
}


def issue_index(data: Any) -> list[Row]:
    if not isinstance(data, list) or len(data) > 5000:
        raise ValueError("Expected a bounded list of issues and pull requests")
    for item in data:
        if not isinstance(item, dict) or (
            type(item.get("number")) is not int or not 0 < item["number"] < 2**40
            or item.get("state") not in ("open", "closed")
            or item.get("kind") not in ("issue", "pr")
            or not isinstance(item.get("title"), str) or len(item["title"]) > 1024
        ):
            raise ValueError("Invalid issue index entry")
    return data


def _matches(row: Row, index: list[Row], terms: tuple[str, ...]) -> list[Row]:
    matches = []
    for item in index:
        title = item["title"].casefold()
        exact = row["fingerprint"] in title
        if exact or any(re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", title) for t in terms):
            matches.append(dict(number=item["number"], kind=item["kind"], state=item["state"],
                                basis="fingerprint" if exact else "related_title"))
    matches.sort(key=lambda entry: (entry["basis"] != "fingerprint", entry["state"] != "open", -entry["number"]))
    return matches[:8]


def prepare(report: Row, index: list[Row] | None) -> None:
    report["issue_index"] = "not_supplied" if index is None else "snapshot"
    report["drafts"] = []
    for row in report["scenarios"] + report["signals"]:
        if row["status"] not in {"reproduced", "suspect", "unstable"}:
            continue
        rule = row["rule"]
        group = next(k for k in _GUIDES if rule == k or rule.startswith((k + "-", k + "_")))
        terms, next_step, test = _GUIDES[group]
        matches = _matches(row, index or [], terms)
        synthetic = row["status"] == "reproduced"
        draft = {
            "status": "prepared_not_observed", "rule": rule,
            "title": f"OMH self-check | {rule} {row['fingerprint']}",
            "evidence": row["status"], "expected": row["expected"], "actual": row["actual"],
            "next_step": next_step if row["status"] != "unstable" else "Isolate the varying result before proposing a fix.",
            "related": matches, "requires_human_approval": True,
            "disposition": "review_existing" if matches else "search_before_filing",
        }
        if synthetic:
            draft.update(
                steps=row["steps"],
                reproduce=f"omh quality-evidence self-check --seed {report['seed']} --trials {report['trials']} --json",
                regression_file=test,
                verification="Preserve the failing case as a test. Replay the original report on the candidate and run the controls.",
                pr_summary=f"Restore {rule}: expected {row['expected']}, observed {row['actual']} on OMH {report['omh_version']}.",
            )
        report["drafts"].append(draft)


def summary(report: Row, *, quiet: bool) -> str:
    lines = []
    if not quiet:
        lines.append(f"OMH {report['omh_version']} self-check: {report['synthetic_status']} "
                     f"(seed {report['seed']}, {report['trials']} trials). Field coverage: {report['field_status']}.")
    for row in report["scenarios"] + report["signals"]:
        if quiet and row["actual"] in {"no_observations", "source_missing"} and not row.get("coverage_lost"):
            continue
        if quiet and (row["status"] in {"passed", "excluded"} or row.get("occurrence") == "continuing"):
            continue
        fields = [row["status"], row["rule"], row["actual"]]
        if "occurrence" in row:
            fields.append(row["occurrence"])
        if "replay" in row:
            fields.append(row["replay"])
        lines.append(" / ".join(fields))
        if row["status"] in {"reproduced", "suspect", "unstable"}:
            draft = next(d for d in report["drafts"] if d["rule"] == row["rule"])
            lines.append("  " + draft["next_step"])
            if "reproduce" in draft:
                lines.append("  " + draft["reproduce"])
            if draft["related"]:
                lines.append("  Review possible matches: " + ", ".join(f"#{m['number']}" for m in draft["related"]))
    return "\n".join(lines)
