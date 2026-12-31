"""Bounded interactive view projection (`omh_codegraph_view/v1`) over the local codegraph.

Combines static Python/TypeScript import edges, personalized PageRank,
reverse-import test selection, working-tree changed files, and local git
co-change coupling into one deterministic payload for desktop/CLI inspection.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .cochange import compute_git_cochange, git_changed_paths
from .render import _internal_import_edges, _is_test_record, personalized_pagerank
from .scanner import build_codegraph
from .schema import (
    CLAIM_BOUNDARY,
    CODEGRAPH_CONTEXT_TRUTH_LEVEL,
    CODEGRAPH_VIEW_SCHEMA_VERSION,
)
from .selection import _is_test_module, _reverse_closure, _reverse_import_index

DEFAULT_VIEW_MAX_NODES = 480
MAX_VIEW_NODES = 1200
MAX_VIEW_EDGES = 6000
MAX_NODE_SYMBOLS = 12
MAX_NODE_IMPORTS = 40
MAX_NODE_IMPORTED_BY = 60
MAX_AFFECTED_TESTS = 8
MAX_LINE_COUNT_BYTES = 4 * 1024 * 1024


def group_for_path(rel_path: str) -> str:
    """Assign a readable package/folder cluster key for graph grouping."""
    parts = [p for p in rel_path.split("/") if p]
    if len(parts) <= 1:
        return "/"
    if parts[0] == "apps" and len(parts) >= 4 and parts[2] == "src":
        return f"apps/{parts[1]}/{parts[3]}"
    if len(parts) >= 3:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def _short_symbol_name(qualified: str) -> str:
    if "::" in qualified:
        name = qualified.rsplit("::", 1)[-1]
    elif "." in qualified:
        name = qualified.rsplit(".", 1)[-1]
    else:
        name = qualified
    # Every language but Python names a symbol `path/file.ext:name`.
    return name.rpartition(":")[2]


def _count_lines(path: Path) -> int:
    try:
        info = path.lstat()
        if info.st_size > MAX_LINE_COUNT_BYTES:
            return 0
        raw = path.read_bytes()
    except OSError:
        return 0
    if not raw:
        return 0
    return raw.count(b"\n") + (0 if raw.endswith(b"\n") else 1)


def build_codegraph_view(
    repo: str | Path,
    *,
    max_nodes: int = DEFAULT_VIEW_MAX_NODES,
    include_cochange: bool = True,
    focus_paths: list[str] | tuple[str, ...] = (),
    force: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Build a bounded `omh_codegraph_view/v1` projection for interactive codegraph inspection."""
    capped = max(1, min(int(max_nodes), MAX_VIEW_NODES))
    graph = build_codegraph(repo, force=force, use_cache=use_cache)
    return project_codegraph_view(
        graph,
        max_nodes=capped,
        include_cochange=include_cochange,
        focus_paths=focus_paths,
    )


def project_codegraph_view(
    graph: dict[str, Any],
    *,
    max_nodes: int = DEFAULT_VIEW_MAX_NODES,
    include_cochange: bool = True,
    focus_paths: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Project an already-built `omh_codegraph/v1` dict into `omh_codegraph_view/v1`."""
    capped = max(1, min(int(max_nodes), MAX_VIEW_NODES))
    repo_root = Path(str(graph["repo_root"]))
    records = {
        str(record["path"]): record
        for record in graph.get("files", [])
        if isinstance(record, dict) and isinstance(record.get("path"), str)
    }
    all_paths = sorted(records)
    scanned_set = set(all_paths)

    outgoing = _internal_import_edges(records, graph)
    incoming_sets: dict[str, set[str]] = {path: set() for path in all_paths}
    for src, targets in outgoing.items():
        for dst in targets:
            incoming_sets.setdefault(dst, set()).add(src)
    incoming = {path: sorted(srcs) for path, srcs in incoming_sets.items()}

    changed_all = git_changed_paths(repo_root)
    changed_scanned = sorted(p for p in changed_all if p in scanned_set)
    changed_set = set(changed_scanned)

    focus_set = {p for p in focus_paths if p in scanned_set}
    seeds: dict[str, float] = {}
    for p in focus_set:
        seeds[p] = 2.0
    for p in changed_set:
        seeds[p] = seeds.get(p, 0.0) + 1.5
    ranks = personalized_pagerank(all_paths, outgoing, seeds)
    max_rank = max(ranks.values(), default=0.0) or 1.0

    # Prioritized node selection:
    # 1) explicit focus & changed files
    # 2) direct neighbors of focus & changed files
    # 3) top PageRank production files (connected first)
    # 4) remaining files (including tests)
    selected: list[str] = []
    selected_set: set[str] = set()

    def _add(paths_iter: list[str]) -> None:
        for p in paths_iter:
            if len(selected) >= capped:
                return
            if p in scanned_set and p not in selected_set:
                selected.append(p)
                selected_set.add(p)

    _add(sorted(focus_set))
    _add(changed_scanned)

    hot_neighbors: set[str] = set()
    for p in (*sorted(focus_set), *changed_scanned):
        hot_neighbors.update(outgoing.get(p, ()))
        hot_neighbors.update(incoming.get(p, ()))
    _add(sorted(hot_neighbors, key=lambda p: (_is_test_record(records[p]), -ranks.get(p, 0.0), p)))

    # Order remaining files by PageRank + connection degree, production before tests.
    remaining = sorted(
        (p for p in all_paths if p not in selected_set),
        key=lambda p: (
            _is_test_record(records[p]),
            -(len(incoming.get(p, ())) > 0 or len(outgoing.get(p, ())) > 0),
            -ranks.get(p, 0.0),
            -(len(incoming.get(p, ())) + len(outgoing.get(p, ()))),
            p,
        ),
    )
    _add(remaining)

    cochange_map = compute_git_cochange(repo_root, scanned_set) if include_cochange else {}
    reverse_index = _reverse_import_index(graph, scanned_set)

    # Group counts across full repo & shown slice
    group_totals: dict[str, int] = {}
    group_shown: dict[str, int] = {}
    for p in all_paths:
        g = group_for_path(p)
        group_totals[g] = group_totals.get(g, 0) + 1
    for p in selected:
        g = group_for_path(p)
        group_shown[g] = group_shown.get(g, 0) + 1
    groups = [
        {"name": name, "shown": group_shown.get(name, 0), "total": total}
        for name, total in sorted(group_totals.items(), key=lambda item: (-group_shown.get(item[0], 0), -item[1], item[0]))
        if group_shown.get(name, 0) > 0
    ]

    nodes: list[dict[str, Any]] = []
    for path in selected:
        rec = records[path]
        imp = outgoing.get(path, [])
        imp_by = incoming.get(path, [])
        defines = [str(sym) for sym in rec.get("defines", [])]
        short_syms: list[str] = []
        seen_syms: set[str] = set()
        for sym in defines:
            short = _short_symbol_name(sym)
            if short and short not in seen_syms:
                seen_syms.add(short)
                short_syms.append(short)
            if len(short_syms) >= MAX_NODE_SYMBOLS:
                break

        # Affected tests via reverse import closure (capped for speed/payload size)
        is_test = _is_test_module(path) or _is_test_record(rec)
        if is_test:
            affected_tests = [{"path": path, "distance": 0}]
        else:
            direct_importers = set(reverse_index.get(path, ()))
            closure = _reverse_closure(reverse_index, path, direct_importers)
            affected_tests = sorted(
                (
                    {"path": tpath, "distance": int(dist)}
                    for tpath, dist in closure.items()
                    if _is_test_module(tpath)
                ),
                key=lambda item: (item["distance"], item["path"]),
            )[:MAX_AFFECTED_TESTS]

        raw_co = cochange_map.get(path, [])
        co_list = [
            {
                "path": item["path"],
                "count": int(item["count"]),
                "ratio": float(item["ratio"]),
                "changed": item["path"] in changed_set,
            }
            for item in raw_co
        ]

        nodes.append(
            {
                "path": path,
                "name": path.rsplit("/", 1)[-1],
                "group": group_for_path(path),
                "kind": str(rec.get("kind") or "python"),
                "lines": _count_lines(repo_root / path),
                "imports_count": len(imp),
                "imported_by_count": len(imp_by),
                "symbol_count": len(defines),
                "symbols": short_syms,
                "entrypoint_tags": list(rec.get("entrypoint_tags") or []),
                "is_test": is_test,
                "changed": path in changed_set,
                "rank": round(ranks.get(path, 0.0) / max_rank, 4),
                "imports": imp[:MAX_NODE_IMPORTS],
                "imported_by": imp_by[:MAX_NODE_IMPORTED_BY],
                "affected_tests": affected_tests,
                "cochange": co_list,
            }
        )

    view_edges: list[dict[str, str]] = []
    for src in selected:
        for dst in outgoing.get(src, ()):
            if dst in selected_set:
                view_edges.append({"source": src, "target": dst})
                if len(view_edges) >= MAX_VIEW_EDGES:
                    break
        if len(view_edges) >= MAX_VIEW_EDGES:
            break

    raw_stats = graph.get("stats") or {}
    return {
        "schema_version": CODEGRAPH_VIEW_SCHEMA_VERSION,
        "truth_level": CODEGRAPH_CONTEXT_TRUTH_LEVEL,
        "repo_root": str(repo_root),
        "generated_at": str(graph.get("generated_at") or ""),
        "stats": {
            "total_files": int(raw_stats.get("file_count", len(all_paths))),
            "shown_files": len(nodes),
            "python_files": int(raw_stats.get("python_file_count", 0)),
            "typescript_files": int(raw_stats.get("typescript_file_count", 0)),
            "symbol_count": int(raw_stats.get("symbol_count", 0)),
            "total_edges": int(raw_stats.get("internal_import_edge_count", 0)),
            "shown_edges": len(view_edges),
            "changed_count": len(changed_scanned),
            "group_count": len(groups),
        },
        "groups": groups,
        "nodes": nodes,
        "edges": view_edges,
        "changed_files": changed_scanned,
        "warnings": list(graph.get("warnings") or [])[:10],
        "claim_boundary": str(graph.get("claim_boundary") or CLAIM_BOUNDARY),
    }


def render_view_text(payload: dict[str, Any]) -> str:
    stats = payload["stats"]
    lines = [
        "OMH codegraph view",
        f"Repo: {payload['repo_root']}",
        (
            f"Files: {stats['shown_files']}/{stats['total_files']} shown "
            f"({stats['python_files']} Python, {stats['typescript_files']} TypeScript, "
            f"{stats['changed_count']} changed)"
        ),
        f"Edges: {stats['shown_edges']}/{stats['total_edges']} internal imports · Symbols: {stats['symbol_count']}",
        f"Groups: {stats['group_count']}",
        "Top connected files",
    ]
    ranked = sorted(
        payload.get("nodes", []),
        key=lambda n: (-int(n.get("imported_by_count", 0)), -float(n.get("rank", 0.0)), str(n.get("path", ""))),
    )[:10]
    for node in ranked:
        co = node.get("cochange") or []
        co_note = f", co-change: {co[0]['path']} ({co[0]['count']}x)" if co else ""
        lines.append(
            f"  - {node['path']} (imports {node['imports_count']}, imported by {node['imported_by_count']}{co_note})"
        )
    lines.extend(["Boundary", f"  {payload['claim_boundary']}"])
    return "\n".join(lines)
