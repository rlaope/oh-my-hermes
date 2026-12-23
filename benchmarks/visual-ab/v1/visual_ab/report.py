"""Counts, the raw table, and the decision rule applied without judgement."""

from __future__ import annotations

from itertools import combinations
from pathlib import Path
from statistics import median
from typing import Any

from . import collect, judging, suspects
from .base import ARMS, Root, load_object, reported_rate, write_json


HELD_BACK = "held back until every suspect is marked"


def pair_rows(root: Root, plan: dict[str, Any]) -> list[dict[str, Any]]:
    owner, rounds = judging.owner_choices(root)
    rows = []
    for pair in judging.pairs(plan):
        settled = judging.settled(root, pair)
        model = judging.model_judgements(root, pair["id"])
        provisional = settled or judging.verdict(plan, pair, {turn: item["choice"] for turn, item in model.items()})
        if settled:
            final, by = settled, "no judge needed"
        elif pair["kind"] == "screen":
            final, by = provisional, "model"
        elif pair["id"] in owner:
            final, by = judging.verdict(plan, pair, {turn: item["choice"] for turn, item in owner[pair["id"]].items()}, judging.PASSES[:rounds]), "owner"
        else:
            final, by = {"winner": None, "state": "pending", "reason": "not on the owner's page"}, "owner"
        names = {"first": pair["comparison"][0], "second": pair["comparison"][1], "tie": "tie", None: None}
        rows.append({**pair, "winner": names[final["winner"]], "state": final["state"], "reason": final["reason"], "decided_by": by,
                     "provisional": names[provisional["winner"]], "provisional_reason": provisional["reason"]})
    return rows


def slot_rows(root: Root, plan: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per run: what happened, what it cost, what is wrong with the result."""
    seen: dict[str, dict[str, Any]] = {}
    kind_of = {task["id"]: task["kind"] for task in plan["tasks"]}
    kinds = {slot["id"]: kind_of[slot["task"]] for slot in plan["slots"]}
    owner, _ = judging.owner_choices(root)
    empty = lambda: {"confirmed": [], "once": [], "facts": [], "owner": [], "viewed": False}
    asked = [(pair["id"], pair) for pair in judging.pairs(plan)] + [(f"alone-{slot['id']}", {"id": None, "first": slot["id"]}) for slot in plan["slots"]]
    for name, pair in asked:
        model = judging.model_judgements(root, name)
        for slot in (pair[side] for side in ("first", "second") if side in pair):
            notes = seen.setdefault(slot, empty())
            views = [next(item[side] for side, shown in item["sides"].items() if shown == slot) for item in model.values()]
            defects = [set(view["defects"]) | ({"wrong_fact"} if view["factual_errors"] else set()) for view in views]
            both = set.intersection(*defects) if len(defects) == 2 else set()
            notes["confirmed"] += sorted(both)
            notes["once"] += sorted(set().union(*defects) - both)
            notes["facts"] += [text for view in views for text in view["factual_errors"]]
            watched = [item["problems"][side] for item in owner.get(pair["id"], {}).values() for side, shown in item["sides"].items() if shown == slot]
            notes["owner"] += [code for codes in watched for code in codes]
            # The eye that counts: a model for screens, twice as everywhere, and the owner for films.
            notes["viewed"] |= bool(watched) if kinds[slot] == "film" else len(views) == len(judging.PASSES)
    suspected: dict[str, list[dict[str, Any]]] = {}
    for item in suspects.found(root, plan):
        suspected.setdefault(item["slot"], []).append({"ref": item["ref"], "what": item["name"], "state": item["state"], "by": item["by"]})
    rows = []
    for slot in plan["slots"]:
        record, result = root.record(slot["id"]) or {}, root.result(slot["id"])
        notes = seen.get(slot["id"], empty())
        findings = (result or {}).get("findings", [])
        critical = [f"{item['source']}: {item['code']}" for item in findings if item["severity"] == "critical"]
        critical += [f"judge: {code}" for code in sorted(set(notes["confirmed"]))] + [f"owner: {code}" for code in sorted(set(notes["owner"]))]
        mine = suspected.get(slot["id"], [])
        if result and result["loss_reason"]:
            critical.append(f"unusable: {result['loss_reason']}")
        attempts = root.runs / f"{slot['id']}.attempts.json"
        rows.append({
            **slot, "exit_reason": record.get("exit_reason"), "seconds": record.get("seconds"), "tokens": record.get("tokens"), "attempts": len(load_object(attempts)["attempts"]) if attempts.is_file() else 0,
            "skills_opened": record.get("skills_opened"), "collected": result is not None, "viewed": notes["viewed"], "usable": (result or {}).get("usable"), "loss_reason": (result or {}).get("loss_reason"),
            "artifact_sha256": ((result or {}).get("artifact") or {}).get("sha256"), "critical": critical,
            "suspected": mine,
            "defects": sorted({f"{item['source']}: {item['code']}" for item in findings if item["severity"] == "defect"}),
            "seen_by_judge_once": sorted(set(notes["once"])), "factual_errors": sorted(set(notes["facts"])),
            "unmeasured": (result or {}).get("unmeasured", []), "arm_named_in_work": (result or {}).get("leaks")})
    return rows


def confirmed(row: dict[str, Any]) -> list[str]:
    return sorted({f"{item['by']}: {item['what']}" for item in row["suspected"] if item["state"] == "confirmed"})


def counts(rows: list[dict[str, Any]], comparison: list[str]) -> dict[str, Any]:
    first, second = comparison
    mine = [row for row in rows if row["comparison"] == comparison]
    decided = [row for row in mine if row["winner"]]
    wins = sum(row["winner"] == first for row in decided)
    return {"comparison": comparison, "pairs": len(mine), f"{first}_wins": wins, f"{second}_wins": sum(row["winner"] == second for row in decided),
            "ties": sum(row["winner"] == "tie" for row in decided), "open": len(mine) - len(decided),
            "win_rate": reported_rate(numerator=wins, denominator=len(decided), numerator_of=(f"{first}_wins",), denominator_of="decided_pairs_ties_included",
                                      excluded=("open_pairs",)).to_payload()}


def decide(plan: dict[str, Any], pairs: list[dict[str, Any]], runs: list[dict[str, Any]]) -> dict[str, Any]:
    """The plan's rule, applied to the first repeat only: enough wins, and no critical defect in the new arm."""
    rule = plan["decision"]
    new = rule["comparison"][0]
    mine = [row for row in pairs if row["comparison"] == rule["comparison"] and row["repeat"] == 0]
    work = [row for row in runs if row["arm"] == new and row["repeat"] == 0]
    wins = sum(row["winner"] == new for row in mine)
    # Every arm counts, and the arm is not said: otherwise the list would tell the owner whose work they are marking.
    waiting = sum(item["state"] == "open" for row in runs for item in row["suspected"])
    # For the same reason a confirmed suspect decides nothing until the last one is marked.
    held = sum(len(confirmed(row)) for row in runs) if waiting else 0
    critical = {row["id"]: found for row in work if (found := row["critical"] + ([] if waiting else confirmed(row)))}
    unmeasured = {row["id"]: row["unmeasured"] for row in work if row["unmeasured"]}
    unfinished = []
    if waiting:
        unfinished.append(f"{waiting} suspected defect(s) are neither confirmed nor dismissed; `mark` lists them")
    if held:
        unfinished.append(f"{held} confirmed one(s), in any arm, are held back until then")
    if len(mine) != rule["pairs"]:
        unfinished.append(f"the plan holds {len(mine)} pairs, the rule needs {rule['pairs']}")
    if any(not row["winner"] for row in mine):
        unfinished.append(f"{sum(not row['winner'] for row in mine)} pair(s) have no final choice yet")
    blocked = sum(row["exit_reason"] == "blocked" for row in work)
    if blocked:
        unfinished.append(f"{blocked} run(s) are blocked by provider faults; `run --retry-blocked` tries them again")
    missing = sum(not row["collected"] for row in work) - blocked
    if missing:
        unfinished.append(f"{missing} run(s) are not collected")
    if unmeasured:
        unfinished.append(f"{len(unmeasured)} result(s) have a check that did not run, so zero critical defects is not shown")
    unseen = sum(bool(row["usable"]) and not row["viewed"] for row in work)
    if unseen:
        unfinished.append(f"{unseen} new result(s) have not been looked at for critical defects")
    if sum(map(len, critical.values())) > rule["critical_defects_allowed"]:
        outcome = "not_met"  # nothing still missing can take a critical defect back
    elif unfinished:
        outcome = "incomplete"
    else:
        outcome = "met" if wins >= rule["wins_needed"] else "not_met"
    return {"outcome": outcome, "wins": wins, "wins_needed": rule["wins_needed"], "pairs": len(mine), "critical_defects": critical, "open_suspects": waiting, "confirmed_suspects_held_back": held,
            "unmeasured": unmeasured, "unfinished": unfinished, "evidence": "live" if plan["live"] else "fake executor: this is not evidence"}


def similarity(root: Root, plan: dict[str, Any]) -> list[dict[str, Any]]:
    """How much one arm's results for different requests look alike. Tasks that ask for a copy are left out."""
    open_tasks = {task["id"] for task in plan["tasks"] if task["similarity"]}
    rows = []
    for arm in ARMS:
        for kind in ("film", "screen"):
            held = []
            for slot in plan["slots"]:
                result = root.result(slot["id"])
                if slot["arm"] == arm and slot["task"] in open_tasks and result and result["kind"] == kind and result["look"]:
                    held.append((slot["task"], result["look"]))
            values = [collect.alike(a, b) for (task_a, a), (task_b, b) in combinations(held, 2) if task_a != task_b]
            rows.append({"arm": arm, "kind": kind, "results": len(held), "pairs_compared": len(values),
                         **{name: round(sum(value[name] for value in values) / len(values), 3) if values else None for name in ("palette", "layout")}})
    return rows


def arm_rows(plan: dict[str, Any], runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for arm in ARMS:
        every = [row for row in runs if row["arm"] == arm]
        mine = [row for row in every if row["exit_reason"] not in (None, "blocked")]
        spent = [row["tokens"] for row in mine]
        reasons: dict[str, int] = {}
        for row in mine:
            reasons[row["exit_reason"]] = reasons.get(row["exit_reason"], 0) + 1
        rows.append({
            "arm": arm, "runs": len(mine), "attempts": sum(row["attempts"] for row in every), "blocked": sum(row["exit_reason"] == "blocked" for row in every), "exit_reasons": reasons, "unusable": sum(bool(row["loss_reason"]) for row in mine),
            "results_with_a_confirmed_factual_error": sum(any(item.endswith(": wrong_fact") for item in row["critical"]) for row in mine), "median_seconds": median([row["seconds"] for row in mine]) if mine else None,
            "median_counted_tokens": median([item["counted"] for item in spent]) if spent else None, "total_counted_tokens": sum(item["counted"] for item in spent),
            "total_cache_read": sum(item["cache_read"] for item in spent), "runs_that_opened_a_skill": sum(bool(row["skills_opened"]) for row in mine) if plan["arms"][arm]["skills"] else None})
    return rows


def build(root: Root) -> dict[str, Any]:
    plan = root.plan()
    pairs, runs = pair_rows(root, plan), slot_rows(root, plan)
    decision, waiting = decide(plan, pairs, runs), suspects.waiting(root)
    for row in runs:
        if waiting:
            row["suspected"] = HELD_BACK
        else:
            row["critical"] = row["critical"] + confirmed(row)
    by_task = [{"task": task["id"], "tier": tier, **{" vs ".join(pair): next((row["winner"] or row["state"] for row in pairs if row["comparison"] == pair and row["task"] == task["id"]
                and row["tier"] == tier and row["repeat"] == 0), None) for pair in plan["comparisons"]}} for task in plan["tasks"] for tier in ("strong", "cheap")]
    report = {
        "schema_version": "omh_visual_ab_report/v1", "live": plan["live"], "decision": decision, "open_suspects": waiting, "comparisons": [counts(pairs, pair) for pair in plan["comparisons"]],
        "sample": {"runs_planned": len(plan["slots"]), "runs_finished": sum(row["exit_reason"] not in (None, "blocked") for row in runs), "results_per_arm_task_and_model": 1 + max(slot["repeat"] for slot in plan["slots"]),
                   "note": "One task's difference is not an effect."},
        "arms": arm_rows(plan, runs), "similarity": similarity(root, plan), "by_task": by_task, "pairs": pairs, "runs": runs,
        "setup": {"models": plan["models"], "tool_versions": plan["tool_versions"], "arms": {arm: {key: value for key, value in record.items() if key != "skills"} for arm, record in plan["arms"].items()},
                  "checkers": plan["checkers"]["folders"], "limits": plan["limits"]},
        "claim_boundary": plan["claim_boundary"]}
    write_json(root.path / "report.json", report)
    (root.path / "report.md").write_text(render(report), encoding="utf-8")
    return report


def _table(head: list[str], rows: list[list[Any]]) -> str:
    clean = lambda value: "" if value is None else str(value).replace("|", "\\|").replace("\n", " ")
    return "\n".join(["| " + " | ".join(head) + " |", "|" + " --- |" * len(head), *("| " + " | ".join(map(clean, row)) + " |" for row in rows)])


def render(report: dict[str, Any]) -> str:
    decision = report["decision"]
    sample = report["sample"]
    parts = ["# Visual A/B report", ""]
    if not report["live"]:
        parts += ["**Made with the fake executor. It shows that the runner works and says nothing about any skill.**", ""]
    parts += [
        f"Decision rule: **{decision['outcome']}**. The new skills won {decision['wins']} of {decision['pairs']} pairs against the current ones "
        f"({decision['wins_needed']} needed); {sum(map(len, decision['critical_defects'].values()))} critical defect(s) in their results (0 allowed).",
        *(f"- Unfinished: {text}" for text in decision["unfinished"]), "",
        *(["## Suspected defects to mark", "", "From all arms, in random order. Look at each and mark it: `bench.py mark --root ROOT REF=real REF=fine`.", "",
           _table(["Ref", "What", "Where", "Look at"], [[row["ref"], row["what"], row["where"], f"[{Path(row['look_at']).name}](suspects/{Path(row['look_at']).name})"] for row in report["open_suspects"]]), ""]
          if report["open_suspects"] else []),
        f"Sample: {sample['runs_finished']} of {sample['runs_planned']} runs finished, {sample['results_per_arm_task_and_model']} result(s) per arm, task and model. {sample['note']}", "",
        report["claim_boundary"], "", "## Comparisons", "",
        _table(["Pair", "Pairs", "First wins", "Second wins", "Ties", "Open"], [[" vs ".join(row["comparison"]), row["pairs"], row[f"{row['comparison'][0]}_wins"],
               row[f"{row['comparison'][1]}_wins"], row["ties"], row["open"]] for row in report["comparisons"]]), "", "## By task", "",
        _table(list(report["by_task"][0]), [list(row.values()) for row in report["by_task"]]), "", "## Arms", "",
        "Tokens are input, cache writes and output; cache reads are listed apart in `report.json`. A factual error is confirmed when both judge passes saw one, or the owner marked it. An unusable result counts as a critical defect. "
        "Checker findings are listed per run below and not added up per arm: the checkers are scripts of the new skills, so a count would favour the arm that can run them itself.", "",
        _table(["Arm", "Runs", "Attempts", "Blocked", "Exit reasons", "Unusable", "Confirmed factual errors", "Median s", "Median tokens", "Opened a skill"],
               [[row["arm"], row["runs"], row["attempts"], row["blocked"], ", ".join(f"{name} {count}" for name, count in row["exit_reasons"].items()), row["unusable"],
                 row["results_with_a_confirmed_factual_error"], row["median_seconds"], row["median_counted_tokens"], row["runs_that_opened_a_skill"]] for row in report["arms"]]), "", "## Likeness inside one arm", "",
        "Mean over results for different requests: shared palette, and correlation of the brightness layout. 1 is the same look. A rough measure, for comparing arms only.", "",
        _table(["Arm", "Kind", "Results", "Pairs", "Palette", "Layout"], [list(row.values()) for row in report["similarity"]]), "", "## Raw pairs", "",
        _table(["Task", "Model", "Repeat", "Pair", "Winner", "Decided by", "Reason", "Provisional"], [[row["task"], row["tier"], row["repeat"], " vs ".join(row["comparison"]),
               row["winner"] or row["state"], row["decided_by"], row["reason"], row["provisional"]] for row in report["pairs"]]), "", "## Raw runs", "",
        _table(["Run", "Arm", "Task", "Model", "Exit", "Seconds", "Tokens", "Attempts", "Loss", "Critical", "Suspected", "Defects", "Not measured"], [[row["id"], row["arm"], row["task"], row["tier"], row["exit_reason"],
               row["seconds"], (row["tokens"] or {}).get("counted"), row["attempts"], row["loss_reason"], "; ".join(row["critical"]), (row["suspected"] if isinstance(row["suspected"], str) else "; ".join(f"{item['what']} ({item['state']})" for item in row["suspected"])), "; ".join(row["defects"]), "; ".join(row["unmeasured"])] for row in report["runs"]]), ""]
    return "\n".join(parts)
