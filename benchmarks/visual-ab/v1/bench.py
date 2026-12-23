#!/usr/bin/env python3
"""Compare finished films and screens made with no skill, the current skills and the new ones."""

from __future__ import annotations

import argparse
from pathlib import Path
import shlex
import shutil
import sys

LANE = Path(__file__).resolve().parent
sys.path.insert(0, str(LANE))

from visual_ab import checks, collect, control, executors, judging, report, suspects, tasks  # noqa: E402
from visual_ab.base import BenchError, Root, load_object, show  # noqa: E402


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="Check the tasks and the checker list. Runs nothing else.")

    plan = sub.add_parser("plan", help="Fix the arms, inputs, checkers, models and order. Calls no model.")
    plan.add_argument("--root", type=Path, required=True, help="A new directory outside this repository and your home, with a plain name.")
    plan.add_argument("--new", required=True, help="The new skills: a git ref of this repository, or a path to a checkout or a generated pack.")
    plan.add_argument("--baseline", help="Git ref of the current skills (default: the manifest's).")
    plan.add_argument("--strong", required=True, metavar="FAMILY:MODEL[@EFFORT]", help="claude:..., codex:... or fake:...")
    plan.add_argument("--cheap", required=True, metavar="FAMILY:MODEL[@EFFORT]")
    plan.add_argument("--task", action="append", help="Only this task; repeatable. The decision rule needs all eight.")
    plan.add_argument("--repeats", type=int, default=1)
    plan.add_argument("--seed", help="Repeat an earlier plan's order and ids.")
    plan.add_argument("--film-seconds", type=int)
    plan.add_argument("--film-tokens", type=int)
    plan.add_argument("--screen-seconds", type=int)
    plan.add_argument("--screen-tokens", type=int)
    plan.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
    plan.add_argument("--ffprobe", default=shutil.which("ffprobe") or "ffprobe")
    plan.add_argument("--browser", help="chrome-headless-shell every arm and every screenshot uses. Full Chromium is refused: it cannot be 390 px wide.")
    plan.add_argument("--node-modules", type=Path, help="A node_modules directory every arm can read, for example one with puppeteer-core.")
    plan.add_argument("--checker-python", default=shlex.quote(sys.executable), help="Command that starts a Python with Playwright, for the page checkers. May be several words.")

    for name, text in (("isolation", "Prove what each arm loads and can reach. Uses no tokens."), ("run", "Run what is pending. Repeat the command to go on."),
                       ("collect", "Check and picture every finished run."), ("judge", "Ask a model about each open pair, twice, and about each new screen whose pair needed no choice and each suspected defect on a screen."),
                       ("owner-page", "Build the page where the owner compares the films."), ("import-choices", "Take the file the owner's page saved."),
                       ("mark", "List the suspected defects nobody has settled, or settle some with REF=real or REF=fine."),
                       ("report", "Write report.json and report.md, and print the decision.")):
        command = sub.add_parser(name, help=text)
        command.add_argument("--root", type=Path, required=True)
        if name == "isolation":
            command.add_argument("--family", action="append", choices=executors.REAL)
        if name == "run":
            command.add_argument("--concurrency", type=int, default=1)
            command.add_argument("--limit", type=int, help="Stop after this many runs.")
            command.add_argument("--retry-blocked", action="store_true", help="Also try the runs again that were set aside after repeated provider faults.")
            command.add_argument("--fake-behaviours", type=Path, help="JSON object of run id to behaviour, for tests of the runner.")
        if name == "judge":
            command.add_argument("--judge", required=True, metavar="FAMILY:MODEL[@EFFORT]")
            command.add_argument("--limit", type=int, help="Ask at most this many questions.")
            command.add_argument("--fake-rule", choices=("steady", "left"), default="steady")
        if name == "owner-page":
            command.add_argument("--comparison", action="append", metavar="FIRST:SECOND", help="Default: the decision's pair, new:current.")
            command.add_argument("--rounds", type=int, choices=(1, 2), default=2, help="2 shows every pair again with the sides swapped.")
        if name == "import-choices":
            command.add_argument("file", type=Path)
        if name == "mark":
            command.add_argument("words", nargs="*", metavar="REF=real|REF=fine")
    return cli


def make_plan(args: argparse.Namespace) -> dict[str, object]:
    if min(args.repeats, *(value for value in (args.film_seconds, args.film_tokens, args.screen_seconds, args.screen_tokens) if value is not None), 1) < 1:
        raise BenchError("repeats and limits must be at least 1")
    limits = load_object(LANE / "manifest.json")["limits"]
    for kind in ("film", "screen"):
        for unit in ("seconds", "tokens"):
            given = getattr(args, f"{kind}_{unit}")
            limits[kind][unit] = given if given is not None else limits[kind][unit]
    found = {name: shutil.which(getattr(args, name)) for name in ("ffmpeg", "ffprobe")}
    if None in found.values():
        raise BenchError("FFmpeg and ffprobe are needed")
    if args.browser and not Path(args.browser).is_file():
        raise BenchError("--browser is not a file")
    if args.node_modules and not args.node_modules.is_dir():
        raise BenchError("--node-modules is not a directory")
    strong, cheap = executors.Model.parse(args.strong), executors.Model.parse(args.cheap)
    if strong.family != "fake" or cheap.family != "fake":
        executors.refuse_billing(families={strong.family, cheap.family})
        checks.refuse_without_playwright(args.checker_python)
        if not args.browser:
            raise BenchError("a real plan needs --browser: agents have to see their work and screens have to be captured")
    tools = executors.Tools(ffmpeg=found["ffmpeg"], ffprobe=found["ffprobe"], browser=str(Path(args.browser).resolve()) if args.browser else None,
                            node_modules=str(args.node_modules.resolve()) if args.node_modules else None, checker_python=args.checker_python)
    plan = control.write_plan(Root(args.root), new=args.new, baseline=args.baseline, strong=strong, cheap=cheap, tools=tools, repeats=args.repeats,
                              only=args.task, seed=args.seed, limits=limits)
    return control.summary(plan)


def run_command(args: argparse.Namespace) -> int:
    if args.command == "validate":
        errors = tasks.problems(load_object(tasks.TASKS_FILE)) + checks.problems(load_object(checks.CHECKERS_FILE))
        show({"valid": not errors, "errors": errors})
        return 1 if errors else 0
    if args.command == "plan":
        show(make_plan(args))
        return 0
    root = Root(args.root)
    if args.command == "isolation":
        plan = root.plan()
        used = {model["family"] for model in plan["models"].values()} & set(executors.REAL)
        proof = control.isolation_check(root, args.family or sorted(used) or list(executors.REAL))
        show(proof)
        return 0 if proof["ok"] else 1
    if args.command == "run":
        if args.concurrency < 1:
            raise BenchError("--concurrency is at least 1")
        outcome = control.run_plan(root, concurrency=args.concurrency, limit=args.limit,
                                   behaviours=load_object(args.fake_behaviours) if args.fake_behaviours else None,
                                   retry_blocked=args.retry_blocked)
        show(outcome)
        return 3 if outcome["stopped_by"] else 0
    if args.command == "collect":
        show(collect.collect_all(root))
    elif args.command == "judge":
        show(judging.judge_with_model(root, executors.Model.parse(args.judge), limit=args.limit, fake_rule=args.fake_rule))
    elif args.command == "owner-page":
        wanted = [text.split(":") for text in args.comparison] if args.comparison else None
        if wanted and any(item not in root.plan()["comparisons"] for item in wanted):
            raise BenchError("--comparison must be one of the plan's comparisons")
        show(judging.build_owner_page(root, wanted, args.rounds))
    elif args.command == "import-choices":
        show(judging.import_choices(root, args.file))
    elif args.command == "mark":
        show(suspects.mark(root, args.words))
    else:
        built = report.build(root)
        show({"decision": built["decision"], "comparisons": built["comparisons"], "files": [str(root.path / "report.json"), str(root.path / "report.md")]})
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return run_command(args)
    except BenchError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
