"""Offline FAQ review queue, localized audit prompts and matched 28-day comparisons."""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
if __package__:
    from .languages import LOCALES
else:
    from languages import LOCALES

LANGUAGES = tuple(LOCALES)
TOPICS = {
    "first-task": r"first (task|prompt)|getting started|첫 작업|初めて|入门|erste schritte|primeros pasos|premiers pas|primi passi|primeiros passos|первые шаги",
    "setup-check": r"install|setup|plugin|설치|플러그인|インストール|プラグイン|安装|插件|einricht|instal|configuraci[oó]n|configuraç|установ|плагин",
    "update-stale": r"updat|upgrad|outdated|업데이트|更新|升级|aktualis|actualiz|mise à jour|aggiorn|atualiz|обновлен",
    "model-usage": r"model|billing|token|cost|모델|요금|モデル|模型|费用|abrechnung|kosten|factur|factura|costo|custo|fattura|модел|расход",
    "resume-work": r"resume|checkpoint|pick up|이어받|이어서|引き継|再開|继续|恢复|fortsetzen|reanudar|reprendre|riprend|retomar|продолж|возобнов",
    "restart-check": r"restart|duplicate execution|재시작|중복 실행|再起動|重启|neustart|reinici|redémarr|riavvi|перезапуск",
    "diagnostics": r"doctor|self[- ]check|diagnos|진단|診断|诊断|selbsttest|diagnóst|диагност",
    "safe-report": r"redact|bug report|민감|버그 신고|マスク|脱敏|fehler meld|informar de un error|signaler un bug|segnalare un bug|relatar um erro|сообщить об ошибке",
}
RULES = {
    "setup-check": {"plugin_hooks"},
    "resume-work": {"resume-legacy", "resume-normalized", "resume-isolation", "memory-reopen"},
    "restart-check": {"dag-recovery", "dag-confirmation", "dag-order", "cron_duplicate", "incomplete_run"},
    "diagnostics": {"tool_loop", "missing_reply", "reply_latency", "cron_execution", "cron_delivery", "cron-delivery"},
}
METRICS = ("google_search_clicks", "google_ai_impressions", "bing_ai_citations")


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate key")
    return value


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected regular file")
    with path.open("rb") as stream:
        data = stream.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("Input too large")
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique)


def candidates(issues, rules):
    if not isinstance(issues, list) or len(issues) > 5000 or not isinstance(rules, list) or len(rules) > 100:
        raise ValueError("Invalid input")
    if any(not isinstance(r, str) or r not in set.union(*RULES.values()) for r in rules):
        raise ValueError("Unexpected rule")
    sources = read(HERE / "sources.json")
    hits = {key: set() for key in TOPICS}
    reviewed = set()
    for row in issues:
        if not isinstance(row, dict) or not {"number", "title"} <= row.keys() <= {"number", "title", "state", "kind"}:
            raise ValueError("Invalid issue record")
        number, title = row["number"], row["title"]
        if (type(number) is not int or not 0 < number < 2**40 or not isinstance(title, str)
                or not title.strip() or len(title) > 1024 or row.get("kind", "issue") not in ("issue", "pr")
                or row.get("state", "open") not in ("open", "closed")):
            raise ValueError("Invalid issue record")
        if row.get("kind") == "pr":
            continue
        reviewed.add(number)
        for key, pattern in TOPICS.items():
            if number in sources[key]["issues"] or re.search(pattern, title, re.IGNORECASE):
                hits[key].add(number)
    queue = []
    for key, numbers in hits.items():
        codes = sorted(set(rules) & RULES.get(key, set()))
        if len(numbers) >= 2 or codes:
            queue.append({"faq": key, "distinct_issues": len(numbers), "reviewed_rules": codes})
    return {"schema_version": "omh_faq_candidates/v1", "issues_reviewed": len(reviewed),
            "unmatched": len(reviewed - set.union(*hits.values())),
            "candidates": sorted(queue, key=lambda row: -row["distinct_issues"])}


def matrix(site):
    # Share the actual site's reader. Never import a module from the input directory.
    if __package__:
        from tools.render_site_locales import faq_nodes
    else:
        sys.path.insert(0, str(HERE.parent))
        from render_site_locales import faq_nodes
    rows = []
    for language in LANGUAGES:
        prefix = "" if language == "en" else language + "/"
        path = (site / prefix / "faq/index.html")
        doc, slots = faq_nodes(path.read_text(encoding="utf-8"), "/faq/")
        questions = {section.attrs["id"]: doc.text(heading) for section, heading in slots}
        if len(questions) != len(slots):
            raise ValueError("Repeated FAQ ID")
        for key in TOPICS:
            if not questions.get(key):
                raise ValueError("Missing FAQ")
            rows.append({"language": language, "faq": key, "question": questions[key],
                         "reference": f"https://omher.app/{prefix}faq/#{key}",
                         "accuracy": None, "version": None, "citation": None, "next_action": None})
    return {"schema_version": "omh_faq_matrix/v1", "checks": rows}


def template(launch):
    result = {"schema_version": "omh_faq_metrics/v1", "launch": launch.isoformat()}
    for key, offset in (("before", -28), ("after", 1)):
        start = launch + timedelta(days=offset)
        result[key] = {"start": start.isoformat(), "end": (start + timedelta(days=27)).isoformat(),
                       **{lang: dict.fromkeys(METRICS) for lang in LANGUAGES},
                       "support": {"issues_reviewed": None, "repeat_questions": None}}
    return result


def compare(data):
    if not isinstance(data, dict) or not isinstance(data.get("launch"), str):
        raise ValueError("Missing launch date")
    baseline = template(date.fromisoformat(data["launch"]))
    changes = {}
    for group in (*LANGUAGES, "support"):
        changes[group] = {}
        for metric in baseline["before"][group]:
            values = []
            for period in ("before", "after"):
                value = data[period][group][metric]
                if value is not None and (type(value) is not int or value < 0):
                    raise ValueError("Invalid count")
                baseline[period][group][metric] = value
                values.append(value)
            changes[group][metric] = None if None in values else values[1] - values[0]
    if data != baseline:
        raise ValueError("Invalid measurement windows")
    for period in ("before", "after"):
        support = data[period]["support"]
        repeat = support["repeat_questions"]
        total = support["issues_reviewed"]
        if repeat is not None and (total is None or repeat > total):
            raise ValueError("Missing or inconsistent issue denominator")
    return {"schema_version": "omh_faq_comparison/v1", "windows": baseline, "after_minus_before": changes}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    queue = commands.add_parser("candidates")
    queue.add_argument("--issues", type=Path)
    queue.add_argument("--rules", type=Path)
    commands.add_parser("matrix").add_argument("--site", type=Path, default=HERE.parents[1] / "site")
    commands.add_parser("template").add_argument("launch")
    commands.add_parser("compare").add_argument("metrics", type=Path)
    args = cli.parse_args(argv)
    try:
        if args.command == "candidates":
            if not args.issues and not args.rules:
                cli.error("Supply --issues or --rules")
            result = candidates(read(args.issues) if args.issues else [], read(args.rules) if args.rules else [])
        elif args.command == "matrix":
            result = matrix(args.site)
        elif args.command == "template":
            result = template(date.fromisoformat(args.launch))
        else:
            result = compare(read(args.metrics))
    except (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError):
        cli.error("Check the input schema, date range and generated FAQ files.")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
