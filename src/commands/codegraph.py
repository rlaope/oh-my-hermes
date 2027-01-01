from __future__ import annotations

import argparse
from pathlib import Path

from ..codegraph import (
    build_codegraph,
    build_handoff_context,
    codegraph_artifact_path,
    render_build_text,
    render_handoff_text,
    render_summary_text,
    render_test_selection_text,
    select_tests_for_changes,
    write_codegraph_artifact,
)
from ..codegraph.scanner import build_overview
from ..codegraph.view import DEFAULT_VIEW_MAX_NODES, build_codegraph_view, render_view_text
from ..codegraph.selection import _resolve_changed_path
from ..codegraph.uml import (
    DEFAULT_DEPTH,
    DEFAULT_MAX_INTERFACE,
    DEFAULT_MAX_NODES,
    UML_LAYOUT_ENGINES,
    UML_LEVELS,
    UML_THEMES,
    build_uml_model,
    render_plan,
    render_plantuml,
    render_uml_text,
)
from .common import _paths, _print_json, _print_requested_json, _wants_json, add_command, add_flag, add_group, command_errors


def cmd_codegraph_build(args: argparse.Namespace) -> int:
    with command_errors(OSError, ValueError):
        if not args.write and not args.force and not _wants_json(args):
            print(render_summary_text(build_overview(args.repo, omh_home=_paths(args).omh_home)))
            return 0
        graph = build_codegraph(args.repo, omh_home=_paths(args).omh_home, force=args.force)
        if args.write and not any(w.startswith("cache_guard:") for w in graph["warnings"]):
            artifact_path = codegraph_artifact_path(Path(graph["repo_root"]))
            graph["artifact_path"] = str(artifact_path)
            write_codegraph_artifact(graph)
    if not _print_requested_json(args, graph):
        print(render_build_text(graph))
    return 0


def cmd_codegraph_summary(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        summary = build_overview(args.repo, omh_home=_paths(args).omh_home)
    if not _print_requested_json(args, summary):
        print(render_summary_text(summary))
    return 0


def cmd_codegraph_status(args: argparse.Namespace) -> int:
    # Only this command reads the chat hint's own checks; a build stays free of their imports.
    from ..codegraph.status import codegraph_status, render_status_text

    paths = _paths(args)
    with command_errors(ValueError):
        status = codegraph_status(args.repo, omh_home=paths.omh_home, hermes_home=paths.hermes_home)
    if not _print_requested_json(args, status):
        print(render_status_text(status))
    return 0


def cmd_codegraph_handoff(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        graph = build_codegraph(args.repo, omh_home=_paths(args).omh_home)
        repo_root = Path(graph["repo_root"])
        changed = [str(_resolve_changed_path(repo_root, raw)["resolved_path"]) for raw in args.changed or ()]
        context = build_handoff_context(graph, task=args.task, changed_paths=changed)
    if not _print_requested_json(args, context):
        print(render_handoff_text(context))
    return 0


def cmd_codegraph_tests(args: argparse.Namespace) -> int:
    with command_errors(ValueError):
        graph = build_codegraph(args.repo, omh_home=_paths(args).omh_home)
        payload = select_tests_for_changes(graph, list(args.changed))
    if not _print_requested_json(args, payload):
        print(render_test_selection_text(payload))
    return 0


def cmd_codegraph_view(args: argparse.Namespace) -> int:
    with command_errors(OSError, ValueError):
        payload = build_codegraph_view(
            args.repo,
            max_nodes=args.max_nodes,
            include_cochange=not args.no_cochange,
            force=args.force,
        )
    if not _print_requested_json(args, payload):
        print(render_view_text(payload))
    return 0


def cmd_codegraph_uml(args: argparse.Namespace) -> int:
    with command_errors(OSError, ValueError):
        graph = build_codegraph(args.repo, omh_home=_paths(args).omh_home)
        model = build_uml_model(
            graph,
            level=args.level,
            depth=args.depth,
            focus=args.focus,
            max_nodes=args.max_nodes,
            max_interface=args.max_interface,
            include_tests=args.include_tests,
        )
        source_path = str(Path(args.output).expanduser()) if args.output else "codebase.puml"
        plan = render_plan(source_path=source_path, output_format=args.format, layout_engine=args.layout)
        source = render_plantuml(model, theme=args.theme, layout_engine=plan["layout_engine"], title=args.title)
        if args.output:
            output_path = Path(source_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(source, encoding="utf-8")
    payload = {
        "schema_version": model["schema_version"],
        "model": model,
        "plantuml": source,
        "source_path": source_path if args.output else "",
        "render_plan": plan,
        "claim_boundary": model["claim_boundary"],
    }
    if _wants_json(args):
        _print_json(payload)
    elif args.output:
        print(render_uml_text(payload))
    else:
        print(source, end="")
    return 0


def _add_codegraph_commands(sub) -> None:
    codegraph_sub = add_group(sub, "codegraph", help="Build static local codegraph artifacts for prepared coding context.")

    build = add_command(codegraph_sub, "build", cmd_codegraph_build, "Index Python, TypeScript, JavaScript, Rust, Go, Dart, C# and C/C++ locally.")
    build.add_argument("--repo", default=".", help="Repository root to scan.")
    add_flag(build, "--write", "Write .omh/codegraph/codegraph.json.")
    add_flag(
        build, "--force",
        "Re-parse every file and replace the machine-local per-file cache even when the scan "
        "looks truncated (fewer than 20%% of the cached files or symbols).",
    )
    add_flag(build, "--json", "Print the full codegraph artifact as JSON.")

    summary = add_command(codegraph_sub, "summary", cmd_codegraph_summary, "Print a compact static codegraph summary.")
    summary.add_argument("--repo", default=".", help="Repository root to scan.")
    add_flag(summary, "--json", "Print the summary payload as JSON.")

    status = add_command(
        codegraph_sub, "status", cmd_codegraph_status,
        "Show whether the index is built and up to date, where it is, and which chat hints use it. Changes nothing.",
    )
    status.add_argument("--repo", default=".", help="Repository root to check.")
    add_flag(status, "--json", "Print the status payload as JSON.")

    handoff = add_command(codegraph_sub, "handoff", cmd_codegraph_handoff, "Build compact prepared context for coding agents.")
    handoff.add_argument("--repo", default=".", help="Repository root to scan.")
    handoff.add_argument("--task", required=True, help="Task description used to rank relevant files and symbols.")
    handoff.add_argument(
        "--changed",
        nargs="+",
        default=[],
        metavar="PATH",
        help="Files already in play (repository-relative or absolute); they seed the structural ranking.",
    )
    add_flag(handoff, "--json", "Print the handoff context payload as JSON.")

    tests = add_command(
        codegraph_sub, "tests", cmd_codegraph_tests,
        "Select the test modules that import changed files, directly or transitively (static traversal).",
    )
    tests.add_argument("--repo", default=".", help="Repository root to scan; relative changed paths resolve against it.")
    tests.add_argument(
        "--changed",
        nargs="+",
        required=True,
        metavar="PATH",
        help="Changed file paths (repository-relative or absolute), for example from `git diff --name-only`.",
    )
    add_flag(tests, "--json", "Print the test selection payload as JSON.")

    uml = add_command(codegraph_sub, "uml", cmd_codegraph_uml, "Emit an interface-level, layout-hardened PlantUML diagram of the repository.")
    uml.add_argument("--repo", default=".", help="Repository root to scan.")
    uml.add_argument("--level", choices=UML_LEVELS, default="package", help="Unit granularity for boxes.")
    uml.add_argument("--depth", type=int, default=DEFAULT_DEPTH, help="Directory depth that defines a package unit.")
    uml.add_argument("--focus", default="", help="Path prefix to keep, plus its direct import neighbours.")
    uml.add_argument("--max-nodes", type=int, default=DEFAULT_MAX_NODES, help="Node cap; overflow folds into one unit.")
    uml.add_argument(
        "--max-interface", type=int, default=DEFAULT_MAX_INTERFACE, help="Public symbols listed per unit."
    )
    add_flag(uml, "--include-tests", "Keep test files as units.")
    uml.add_argument("--theme", choices=UML_THEMES, default="omh", help="Color theme for the rendered image.")
    uml.add_argument(
        "--layout", choices=UML_LAYOUT_ENGINES, default="auto", help="Layout engine; auto picks dot when present."
    )
    uml.add_argument("--format", choices=("png", "svg"), default="png", help="Target image format for the render plan.")
    uml.add_argument("--title", default="", help="Diagram title override.")
    uml.add_argument("--output", default="", help="Write the PlantUML source here instead of stdout.")
    add_flag(uml, "--json", "Print model, source, and render plan as JSON.")

    view = add_command(
        codegraph_sub,
        "view",
        cmd_codegraph_view,
        "Build a bounded interactive codegraph view payload with git co-change and affected tests.",
    )
    view.add_argument("--repo", default=".", help="Repository root to scan.")
    view.add_argument(
        "--max-nodes",
        type=int,
        default=DEFAULT_VIEW_MAX_NODES,
        help="Maximum number of prioritized files included in the view payload.",
    )
    add_flag(view, "--no-cochange", "Skip local git co-change history lookup.")
    add_flag(view, "--force", "Re-parse every file and refresh the per-file cache.")
    add_flag(view, "--json", "Print the view payload as JSON.")
