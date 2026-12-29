"""Selected-node evidence for /dag: a static A2UI Basic Catalog v1 snapshot."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from typing import Any

from ..plugin_bundle.omh import runtime_paths
# Shared with the Desktop run page, which cannot import the TUI.
from ..plugin_bundle.omh.handoff_text import HANDOFF_BYTES, inert_links as _inert_links
from ..system.secure_regular_file import SecureFileError, open_regular_read, read_bounded
from .escapes import strip_escapes
from .markdown import clean_text, render_markdown
from .style import Line, Span
from .theme import Theme

# A2UI commit 5ff1b05f02d39f969b52a942e78e864ef3ac01fa, catalogs/basic/v1/catalog.json.
CATALOG = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"
VERSION = "1.0"
_NODE = re.compile(r"d:([a-z0-9][a-z0-9-]{0,31}):([a-z0-9][a-z0-9-]{0,31})")
_CRITERION_STATUSES = frozenset({"met", "unmet", "unobserved"})
_LEDGER_PRUNED_TEXT = "Unavailable (ledger pruned >24h)"
_DIFF_UNAVAILABLE_TEXT = "Diff unavailable · no attempt revision endpoints recorded"
_ORDER = ("title", "status", "divider", "handoff")


@dataclass(frozen=True)
class DeclaredCriterion:
    """One run-declared acceptance criterion from the authenticated `omh_dag/v1` record."""

    id: str
    text: str


@dataclass(frozen=True)
class StepEvidence:
    """Exact, attempt-scoped evidence read from the authenticated DAG run record."""

    owner_session_id: str
    run_id: str
    node_id: str
    attempt_count: int
    attempt_n: int
    outcome: str
    reason: str
    token: str
    handoff_checked: bool | None
    handoff_unread: str
    observed_ids: tuple[str, ...] = field(default=(), kw_only=True)
    behavior_ids: tuple[str, ...] = field(default=(), kw_only=True)
    declared_criteria: tuple[DeclaredCriterion, ...]
    attempt_criteria: tuple[tuple[str, str], ...]
    receipt_status: str
    handoff: str
    workspace: str = ""


def selected_node(
    payload: object,
    selected: str,
    *,
    allow_settled: bool = False,
) -> Mapping[str, Any] | None:
    """Return the selected node only when it belongs to an exact session DAG view."""
    graph = payload.get("delegation_graph") if isinstance(payload, Mapping) else None
    if not isinstance(graph, Mapping) or graph.get("scope") != "session":
        return None
    status = graph.get("status")
    if status != "active" and not (allow_settled and status == "settled"):
        return None
    match = _NODE.fullmatch(selected)
    nodes = graph.get("nodes")
    if match is None or not isinstance(nodes, (list, tuple)):
        return None
    if graph.get("dag_run") and match[1] != graph.get("dag_run"):
        return None
    return next((node for node in nodes if isinstance(node, Mapping) and node.get("id") == selected
                 and node.get("dag_node") == match[2] and not node.get("outside_dag")), None)


def _read_authenticated_record(
    home: str | Path | None,
    stored: str,
    selected: str,
    *,
    owner_session_id: str = "",
    hermes_home: str | Path | None = None,
) -> tuple[Path, str, str, str, dict[str, Any], dict[str, Any]] | None:
    """Authenticate segment ownership and read the exact `omh_dag/v1` record and node row."""
    match = _NODE.fullmatch(selected)
    if not stored or match is None:
        return None
    run, node = match.groups()
    target = owner_session_id or stored
    # On demand: `dag_pager` imports this module with the TUI, and the TUI keeps the plugin's runtime
    # readers out of a session until they are used (`HudReaderImportTests`).
    from ..plugin_bundle.omh import dag_run

    try:
        if target != stored:
            if not hermes_home:
                return None
            from ..plugin_bundle.omh.delegation_graph import graph_segments

            if target not in graph_segments(Path(hermes_home).expanduser(), stored):
                return None
        root = Path(home).expanduser() if home else runtime_paths.default_omh_home()
        with open_regular_read(dag_run.record_path(root, target, run)) as fd:
            record = json.loads(read_bounded(fd, dag_run.MAX_RECORD_BYTES))
    except (OSError, ValueError, RecursionError, SecureFileError):
        return None
    if (not isinstance(record, dict) or record.get("schema_version") != dag_run.DAG_SCHEMA_VERSION
            or record.get("run") != run or record.get("session_id") != target or record.get("handoff_root")):
        return None
    nodes = record.get("nodes")
    if not isinstance(nodes, list):
        return None
    matches = [row for row in nodes if isinstance(row, dict) and row.get("id") == node]
    if len(matches) != 1:
        return None
    return root, target, run, node, record, matches[0]


def _read_regular_handoff(root: Path, target: str, run: str, node: str) -> str:
    """Read and sanitize the bounded local handoff file for an already authenticated node."""
    from ..plugin_bundle.omh import dag_run

    try:
        with open_regular_read(dag_run.handoff_path(root, target, run, node)) as fd:
            raw = os.read(fd, HANDOFF_BYTES + 1)
    except (OSError, ValueError, RecursionError, SecureFileError):
        return ""
    text = strip_escapes(raw[:HANDOFF_BYTES].decode("utf-8", errors="replace"))
    text = "\n".join(clean_text(line) for line in text.split("\n")).strip()
    return text + "\n\n[Handoff preview clipped]" if len(raw) > HANDOFF_BYTES else text


def read_handoff(
    home: str | Path | None,
    stored: str,
    selected: str,
    *,
    owner_session_id: str = "",
    hermes_home: str | Path | None = None,
) -> str:
    """Read one exact local handoff from the authenticated owning segment, never a foreign ledger or remote backend."""
    loaded = _read_authenticated_record(
        home, stored, selected, owner_session_id=owner_session_id, hermes_home=hermes_home,
    )
    if loaded is None:
        return ""
    root, target, run, node, _record, _row = loaded
    return _read_regular_handoff(root, target, run, node)


def read_step_evidence(
    home: str | Path | None,
    stored: str,
    selected: str,
    *,
    owner_session_id: str = "",
    hermes_home: str | Path | None = None,
) -> StepEvidence | None:
    """Read exact attempt-scoped step evidence for `selected` from the authenticated `omh_dag/v1` record."""
    loaded = _read_authenticated_record(
        home, stored, selected, owner_session_id=owner_session_id, hermes_home=hermes_home,
    )
    if loaded is None:
        return None
    root, target, run, node, record, row = loaded

    from ..plugin_bundle.omh.dag_run import checked_status

    checks = {}
    declared: list[DeclaredCriterion] = []
    raw_criteria = record.get("criteria")
    if isinstance(raw_criteria, list):
        for item in raw_criteria:
            if isinstance(item, Mapping):
                cid = item.get("id")
                if isinstance(cid, str) and cid:
                    ctext = clean_text(str(item.get("text") or "")).strip()
                    declared.append(DeclaredCriterion(id=cid, text=ctext))
                    if isinstance(item.get("check"), str) and item["check"]:
                        checks[cid] = item

    raw_attempts = row.get("attempts")
    if isinstance(raw_attempts, list):
        attempt_count = len(raw_attempts)
        latest = raw_attempts[-1] if raw_attempts else None
    else:
        attempt_count = 0
        latest = None

    attempt_n = 0
    outcome = ""
    reason = ""
    token = ""
    handoff_checked: bool | None = None
    handoff_unread = ""
    attempt_criteria: list[tuple[str, str]] = []
    workspace = ""
    if isinstance(latest, Mapping):
        from ..plugin_bundle.omh import dag_workspace

        if (not record.get("kanban_dispatch") and latest.get("outcome") and latest["outcome"] != "carried"
                and latest.get("lane") != "fanout"):
            workspace = dag_workspace.describe(dag_workspace.view(latest))
        n_val = latest.get("n")
        attempt_n = n_val if isinstance(n_val, int) and not isinstance(n_val, bool) and n_val >= 1 else 0
        valid_n = attempt_n >= 1
        outcome = str(latest.get("outcome") or "")
        reason = clean_text(str(latest.get("reason") or "")).strip()
        tok_val = latest.get("token")
        token = tok_val.strip() if isinstance(tok_val, str) and tok_val.strip() else ""
        hc_val = latest.get("handoff_checked")
        if isinstance(hc_val, bool):
            handoff_checked = hc_val
        handoff_unread = clean_text(str(latest.get("handoff_unread") or "")).strip()
        if valid_n and token:
            declared_ids = {crit.id for crit in declared}
            raw_att_crit = latest.get("criteria")
            if isinstance(raw_att_crit, Mapping):
                for cid, cstatus in raw_att_crit.items():
                    if isinstance(cid, str) and cid in declared_ids and isinstance(cstatus, str) and cstatus in _CRITERION_STATUSES:
                        if cid in checks:
                            cstatus = checked_status(checks[cid], latest, cstatus)
                        attempt_criteria.append((cid, cstatus))

    observed = tuple(cid for cid, status in attempt_criteria if cid in checks and status == "met")
    behavior = tuple(cid for cid, item in checks.items() if item.get("control"))
    if behavior:
        statuses = dict(attempt_criteria)
        declared.sort(key=lambda item: statuses.get(item.id) == "met")
    handoff = _read_regular_handoff(root, target, run, node)
    return StepEvidence(
        owner_session_id=target,
        run_id=run,
        node_id=node,
        workspace=workspace,
        attempt_count=attempt_count,
        attempt_n=attempt_n,
        outcome=outcome,
        reason=reason,
        token=token,
        handoff_checked=handoff_checked,
        handoff_unread=handoff_unread,
        declared_criteria=tuple(declared),
        attempt_criteria=tuple(attempt_criteria),
        receipt_status="observed" if observed else "not_emitted",
        observed_ids=observed,
        behavior_ids=behavior,
        handoff=handoff,
    )


def _safe_field(text: object, limit: int = 160) -> str:
    return " ".join(_inert_links(clean_text(text[:limit])).split()) if isinstance(text, str) else ""


def evidence(
    node: Mapping[str, Any],
    handoff: str,
    step: StepEvidence | None = None,
) -> tuple[dict[str, Any], str]:
    """One-shot catalog envelope and Markdown from the same selected-node data."""
    title = f"# Evidence · {_safe_field(node.get('title')) or 'DAG node'}"
    status_word = _safe_field(node.get("status")) or _safe_field(node.get("state")) or "unknown"
    role = _safe_field(node.get("role"))
    status_parts = [f"Status: {status_word}"]
    if role:
        status_parts.append(f"Role: {role}")
    if step is not None:
        owner_s = _safe_field(step.owner_session_id, 64)
        run_s = _safe_field(step.run_id, 40)
        node_s = _safe_field(step.node_id, 40)
        status_parts.append(f"{owner_s} / {run_s} / {node_s}")
        if step.attempt_n >= 1:
            status_parts.append(f"Attempt {step.attempt_n}")
        elif step.attempt_count > 0:
            status_parts.append("Attempt unavailable")
        else:
            status_parts.append("Attempt 0")
        status_parts.append("Receipts: observed at settle" if step.observed_ids else "Receipts: Unverified (not emitted)")
    status = " · ".join(status_parts)

    sections: list[str] = ["## Worker lifecycle"]
    state_word = _safe_field(node.get("state")) or "unknown"
    state_line = f"{state_word} ({status_word})" if status_word != state_word else state_word
    if step is not None:
        sections.append(
            f"- Identity: owner={_safe_field(step.owner_session_id, 64)} · "
            f"run={_safe_field(step.run_id, 40)} · node={_safe_field(step.node_id, 40)}"
        )
        sections.append(f"- State: {state_line}" + (f" · Role: {role}" if role else ""))
        if step.attempt_count == 0:
            attempt_line = "Attempt 0 (not handed out)"
        elif step.attempt_n < 1:
            attempt_line = f"Attempt unavailable of {step.attempt_count} (malformed latest attempt)"
        else:
            attempt_line = f"Attempt {step.attempt_n}"
            if step.attempt_count > 1 or step.attempt_count != step.attempt_n:
                attempt_line += f" of {step.attempt_count}"
        if step.outcome:
            attempt_line += f" · outcome={_safe_field(step.outcome, 40)}"
        if step.reason:
            attempt_line += f" · reason={_safe_field(step.reason, 200)}"
        sections.append(f"- Attempt: {attempt_line}")
        if step.workspace:
            sections.append(f"- {_safe_field(step.workspace, 1024)}")
    else:
        owner_g = _safe_field(node.get("owner_session_id"), 64)
        run_g = _safe_field(node.get("dag_run"), 40)
        node_g = _safe_field(node.get("dag_node") or node.get("id"), 80) or "unknown"
        if owner_g or run_g:
            sections.append(f"- Identity: owner={owner_g or 'current'} · run={run_g or 'unknown'} · node={node_g}")
        sections.append(f"- State: {state_line}" + (f" · Role: {role}" if role else ""))
    if bool(node.get("ledger_pruned")) or node.get("child_telemetry") == _LEDGER_PRUNED_TEXT:
        sections.append(f"- Child telemetry: {_LEDGER_PRUNED_TEXT}")
    unchecked = (step is not None and step.handoff_checked is False) or node.get("handoff_checked") is False
    if unchecked:
        unread_note = f" ({_safe_field(step.handoff_unread, 120)})" if step is not None and step.handoff_unread else ""
        sections.append(
            f"- Handoff warning: handoff_checked: false — settled without verified handoff read{unread_note}"
        )
    sections.append(f"- Diff: {_DIFF_UNAVAILABLE_TEXT}")

    sections.extend([
        "",
        "## Attempt-bound criteria",
        "Evidence recorded at settle" if step and step.observed_ids else
        "Attempt criteria (self-reported attempt prose, not structured receipt proof):",
    ])
    if step is None or step.attempt_n < 1 or not step.token:
        sections.append("- Not recorded for this attempt")
    else:
        crit_map = dict(step.attempt_criteria)
        token_label = f"#{_safe_field(step.token, 32)}"
        if step.declared_criteria:
            for crit in step.declared_criteria[:12]:
                cid = _safe_field(crit.id, 40)
                ctext = _safe_field(crit.text, 240)
                if cid in crit_map:
                    label = ""
                    if cid in step.behavior_ids:
                        label = (" · reproduced → fixed at settle · control passed"
                                 if cid in step.observed_ids else " · behavior unverified")
                    elif step.observed_ids:
                        label = " observed" if cid in step.observed_ids else " reported"
                    sections.append(f"- {cid}: {crit_map[cid]}{label} ({token_label}) — {ctext}")
                else:
                    sections.append(f"- {cid}: Not recorded for this attempt ({token_label}) — {ctext}")
        else:
            sections.append("- Not recorded for this attempt")

    sections.extend([
        "",
        "## Structured receipts",
        "- Passing checks observed at settle for " + ", ".join(_safe_field(cid, 40) for cid in step.observed_ids)
        if step and step.observed_ids else "- Unavailable / Not emitted · Unverified",
    ])

    sections.extend([
        "",
        "## Handoff",
        "Node-level mutable handoff (not bound to an attempt; may be from an earlier attempt):",
        "",
        _inert_links(handoff) or "No readable local handoff for this session and node.",
    ])
    body = "\n".join(sections)
    records = [
        {"id": "root", "component": "Card", "child": "body"},
        {"id": "body", "component": "Column", "children": list(_ORDER)},
        {"id": "title", "component": "Text", "text": title, "variant": "body"},
        {"id": "status", "component": "Text", "text": status, "variant": "caption"},
        {"id": "divider", "component": "Divider", "axis": "horizontal"},
        {"id": "handoff", "component": "Text", "text": body, "variant": "body"},
    ]
    return {"version": VERSION, "createSurface": {
        "surfaceId": "dag-evidence", "catalogId": CATALOG, "components": records,
    }}, f"{title}\n\n{status}\n\n{body}"


def _parts(message: Mapping[str, Any]) -> list[Mapping[str, Any]] | None:
    """Validate the whole static profile before dereferencing any record."""
    if set(message) != {"version", "createSurface"} or message["version"] != VERSION:
        return None
    surface = message["createSurface"]
    if (not isinstance(surface, Mapping) or set(surface) != {"surfaceId", "catalogId", "components"}
            or surface["surfaceId"] != "dag-evidence" or surface["catalogId"] != CATALOG):
        return None
    records = surface["components"]
    if not isinstance(records, list) or len(records) != 6:
        return None
    by_id = {}
    for record in records:
        if not isinstance(record, Mapping) or not isinstance(key := record.get("id"), str) or key in by_id:
            return None
        by_id[key] = record
    if (by_id.get("root") != {"id": "root", "component": "Card", "child": "body"}
            or by_id.get("body") != {"id": "body", "component": "Column", "children": list(_ORDER)}):
        return None
    children = [by_id.get(key, {}) for key in by_id["body"]["children"]]
    for key, child in zip(_ORDER, children):
        if key == "divider":
            if child != {"id": "divider", "component": "Divider", "axis": "horizontal"}:
                return None
        elif (set(child) != {"id", "component", "text", "variant"} or child["component"] != "Text"
              or child["variant"] != ("caption" if key == "status" else "body")
              or not isinstance(child["text"], str) or len(child["text"]) > HANDOFF_BYTES * 4):
            return None
    return children


def evidence_lines(message: Mapping[str, Any], fallback: str, width: int, theme: Theme) -> list[Line]:
    """Render approved Basic Catalog records or the equivalent inert Markdown."""
    children = _parts(message)
    if children is None:
        return [(Span("Basic Catalog unavailable · Markdown", theme.muted),), *render_markdown(fallback, width, theme)]
    rows: list[Line] = []
    for child in children:
        if child["component"] == "Divider":
            rows.append((Span("─" * width, theme.rule),))
        else:
            rows.extend(render_markdown(child["text"], width, theme))
    return rows
