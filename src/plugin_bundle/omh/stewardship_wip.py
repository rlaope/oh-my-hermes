"""Unfinished-work (WIP) detection for `stewardship: on`.

Plain, read-only scans of Hermes and OMH local records inside the existing
`omh-goals` stewardship look. Never spawns processes, never calls the network,
and never mutates work directly: each finding files one evidence-keyed diagnosis
card whose completion wakes the owner to take a safe local step or name what it
waits on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import card_contract, pr_delivery, runtime_paths, stewardship, todo_store

logger = logging.getLogger(__name__)

DAY = 86400
WIP_WINDOW = 14 * DAY
CARD_STOPPED = 1800
CARD_WAIT_HUMAN = DAY
_MAX_TODO_BYTES = 512 * 1024
_TAIL_CHARS = 700

_LOCAL_SOURCES = ("local", "tui", "desktop", "cli", "gui")
_PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)")
_PR_SHORT = re.compile(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(\d+)\b")
_LOCAL_SID = re.compile(r"\blocal-[0-9a-f]{8,}\b")

# Personal-life cues beyond stewardship._PERSONAL (English and Portuguese).
_PERSONAL_EXTRA = re.compile(
    r"(?i)\b(?:relationship|dating|romantic|breakup|prescription|symptom|dentist|orthodont\w*"
    r"|my (?:daughter|son|child|family)|minha (?:filha|m[ãa]e|fam[íi]lia)|meu (?:filho|pai)"
    r"|pronto atendimento|relacionamento)\b"
)
# Explicit pause or deferral made by the person stands.
_USER_PAUSE = re.compile(
    r"(?i)\b(?:pause (?:this|it|here|for now)|paused by (?:user|the person)|put (?:this|it) on hold"
    r"|on hold for now|leave (?:this|it) for later|stop here|don't touch|do not touch|let's stop"
    r"|deixa pra depois|pausa nisso|parei por aqui|deixou pra retomar"
    r"|retomar (?:depois|mais tarde|no ano que vem|semana que vem))\b"
)
_CLOSED = re.compile(
    r"(?i)\b(?:nothing (?:is )?left(?: on my side)?|nothing new to add|no upgrade is needed"
    r"|sent and checked|all done|tudo certo|nada pendente|n[ãa]o precisa reenviar"
    r"|completed cleanly|work is complete|issue is resolved)\b"
)
_INTERRUPTED = re.compile(
    r"(?i)gateway shutting down: this turn was interrupted|interrupted by gateway shutdown|turn was interrupted"
)
_OPEN_ACTION = re.compile(
    r"(?i)\b(?:open step|next step|remaining steps?|pr[oó]ximo passo|still open(?! (?:the|a|an|it|in|on)\b)|still needs?|left to do|unfinished"
    r"|not yet (?:done|finished|verified|tested|merged|shipped|released|pushed|checked)"
    r"|haven'?t checked|still untested|waiting (?:on|for) (?:your|you|approval|acceptance|decision)"
    r"|awaiting (?:your|acceptance|approval|decision)|say [\"'][^\"']+[\"'] and i(?:'ll| will)"
    r"|want me to|pendente|falta (?:fazer|rodar|verificar|enviar|aprovar)|blocked on|needs? action"
    r"|i(?:'ll| will) then|once ci is green)\b"
)
_PR_ACTION = re.compile(
    r"(?i)\b(?:failing ci|red ci|ci fail\w*|checks? failed|changes requested|review comment|review feedback"
    r"|merge conflict|needs? rebase|haven'?t checked ci|check ci|failing log|needs? a maintainer"
    r"|awaiting review|review decision|not merged|draft pr|needs? action|still open)\b"
)
_PR_DONE = re.compile(
    r"(?i)\b(?:pr(?: #\d+)? (?:is |was )?(?:merged|closed)|merged upstream|merged to main|merged into main"
    r"|closed without merging)\b"
)
_MERGED = re.compile(r"(?i)\b(?:merged|merge commit|merged upstream|merged to main|merged into main)\b")
_UNRELEASED = re.compile(
    r"(?i)\b(?:not yet released|unreleased|no release includes|awaiting release|pending release"
    r"|needs? (?:a )?release|release pending|cut (?:a )?release|not yet deployed|pending deploy"
    r"|not yet published)\b"
)
_RELEASED_DONE = re.compile(
    r"(?i)\b(?:is live on|released in v?\d|published (?:v?\d|release)|deployed to prod(?:uction)?"
    r"|release (?:is )?(?:live|out|published|complete))\b"
)

Finding = tuple[str, str, str, str, stewardship.Owner | None]


@dataclass
class LiveBoard:
    open_cards: list[sqlite3.Row] = field(default_factory=list)
    active_sessions: set[str] = field(default_factory=set)
    active_prs: set[str] = field(default_factory=set)
    active_wip_prefixes: set[str] = field(default_factory=set)
    active_parent_ids: set[str] = field(default_factory=set)
    active_release_blob: str = ""
    bot_chat: str = ""


def _safe_json(raw: object) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None


def _iso_ts(value: object) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _norm_pr(repo: str, number: str | int) -> str:
    clean = repo.strip().lower()
    if clean.startswith("github.com/"):
        clean = clean[len("github.com/"):]
    return f"{clean}#{int(number)}"


def _pr_refs(text: str) -> list[tuple[str, str]]:
    """Return [(normalized_slug, display_url)] for GitHub PR references in text."""
    seen: set[str] = set()
    found: list[tuple[str, str]] = []
    for match in _PR_URL.finditer(text):
        slug = _norm_pr(match.group(1), match.group(2))
        if slug not in seen:
            seen.add(slug)
            found.append((slug, match.group(0)))
    for match in _PR_SHORT.finditer(text):
        slug = _norm_pr(match.group(1), match.group(2))
        if slug not in seen:
            seen.add(slug)
            found.append((slug, f"https://github.com/{match.group(1)}/pull/{match.group(2)}"))
    return found


def _tail(text: str, limit: int = _TAIL_CHARS) -> str:
    stripped = text.strip()
    return stripped[-limit:] if len(stripped) > limit else stripped


def _is_personal(text: str) -> bool:
    return bool(stewardship._PERSONAL.search(text) or _PERSONAL_EXTRA.search(text))


def _table_cols(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    except sqlite3.Error:
        return set()


def _omh_home(home: Path) -> Path | None:
    try:
        return runtime_paths.plugin_home()
    except (runtime_paths.RuntimeBindingError, OSError, ValueError):
        candidate = home / "omh"
        return candidate if candidate.is_dir() else None


def _profile_digest(home: Path) -> str:
    try:
        return hashlib.sha256(str(home.resolve()).encode("utf-8")).hexdigest()[:16]
    except OSError:
        return hashlib.sha256(str(home).encode("utf-8")).hexdigest()[:16]


def _live_board(conn: Any, home: Path) -> LiveBoard:
    main = stewardship.bot(home)
    board = LiveBoard(bot_chat=main[1] if main else "")
    task_cols = _table_cols(conn, "tasks")
    if not task_cols:
        return board
    rows = conn.execute("SELECT * FROM tasks WHERE status NOT IN ('done', 'archived')").fetchall()
    board.open_cards = list(rows)
    has_subs = bool(_table_cols(conn, "kanban_notify_subs"))
    has_runs = bool(_table_cols(conn, "task_runs"))
    has_links = bool(_table_cols(conn, "task_links"))
    if has_links:
        for link in conn.execute(
            "SELECT l.parent_id FROM task_links l JOIN tasks c ON c.id = l.child_id "
            "WHERE c.status NOT IN ('done', 'archived')"
        ).fetchall():
            if link["parent_id"]:
                board.active_parent_ids.add(str(link["parent_id"]))
    release_chunks: list[str] = []
    for card in rows:
        key = str(card["idempotency_key"] or "")
        if key.startswith(stewardship.PREFIX + "wip:"):
            parts = key.split(":", 4)
            if len(parts) >= 4:
                board.active_wip_prefixes.add(f"{stewardship.PREFIX}wip:{parts[2]}:{parts[3]}:")
            continue
        if stewardship.is_diagnosis_key(key):
            continue
        if "session_id" in task_cols and card["session_id"]:
            board.active_sessions.add(str(card["session_id"]))
        body = str(card["body"] or "")
        title = str(card["title"] or "")
        for match in _LOCAL_SID.finditer(body):
            board.active_sessions.add(match.group(0))
        if has_subs:
            for sub in conn.execute("SELECT chat_id FROM kanban_notify_subs WHERE task_id = ?", (card["id"],)).fetchall():
                cid = str(sub["chat_id"] or "")
                if cid and cid != board.bot_chat:
                    board.active_sessions.add(cid)
        contract = str(card["completion_contract"] or "") if "completion_contract" in task_cols else ""
        meta_blob = ""
        if has_runs:
            run = conn.execute(
                "SELECT metadata, summary FROM task_runs WHERE task_id = ? ORDER BY id DESC LIMIT 1", (card["id"],)
            ).fetchone()
            if run:
                meta_blob = f"{run['metadata'] or ''}\n{run['summary'] or ''}"
        blob = f"{contract}\n{title}\n{body}\n{meta_blob}"
        for slug, _ in _pr_refs(blob):
            board.active_prs.add(slug)
        if re.search(r"(?i)\b(?:release|deploy|publish|ship)\b", title):
            release_chunks.append(f"{title}\n{body[:300]}")
    board.active_release_blob = "\n".join(release_chunks).lower()
    return board


def _session_platform_is_local(row: sqlite3.Row) -> bool:
    if "origin_json" not in row.keys() or not row["origin_json"]:
        return True
    origin = _safe_json(row["origin_json"])
    if not isinstance(origin, dict):
        return True
    platform = str(origin.get("platform") or "").strip().lower()
    return not platform or platform == "local"


def _candidate_sessions(home: Path, now: float, board: LiveBoard) -> list[sqlite3.Row]:
    """Non-archived local/desktop/tui/cli/gui sessions idle > 1 day (within WIP_WINDOW), without /goal or a live card."""
    cols = stewardship._session_cols(home)
    if not cols or "id" not in cols or "source" not in cols or "last_activity_at" not in cols:
        return []
    where = [
        "source IN ('local', 'tui', 'desktop', 'cli', 'gui')",
        "last_activity_at BETWEEN ? AND ?",
    ]
    if "archived" in cols:
        where.append("COALESCE(archived, 0) = 0")
    if "hidden" in cols:
        where.append("COALESCE(hidden, 0) = 0")
    rows = stewardship._rows(
        home,
        f"SELECT * FROM sessions WHERE {' AND '.join(where)} ORDER BY last_activity_at DESC LIMIT 80",
        now - WIP_WINDOW,
        now - DAY,
    )
    if not rows:
        return []
    has_parent = "parent_session_id" in cols
    has_title = "title" in cols
    meta_rows = stewardship._rows(home, "SELECT key, value FROM state_meta WHERE key LIKE 'goal:%'")
    goal_states: dict[str, str] = {}
    for m in meta_rows:
        sid = str(m["key"])[5:]
        parsed = _safe_json(m["value"])
        if isinstance(parsed, dict):
            goal_states[sid] = str(parsed.get("status") or "").lower()
    kept: list[sqlite3.Row] = []
    for row in rows:
        sid = str(row["id"])
        if not sid or sid == board.bot_chat or sid in board.active_sessions:
            continue
        if has_title and str(row["title"] or "").strip() == "Bot Chat":
            continue
        if not _session_platform_is_local(row):
            continue
        local_chat = stewardship._local(row) if "session_key" in cols and "origin_json" in cols else ""
        if local_chat and (local_chat == board.bot_chat or local_chat in board.active_sessions):
            continue
        # Active/paused goals are handled by _goals (or paused by the person); stopped goals stay stopped.
        if goal_states.get(sid) in ("active", "paused", "stopped"):
            continue
        if has_parent and stewardship._rows(
            home,
            "SELECT 1 FROM sessions WHERE parent_session_id = ? AND source != 'subagent' LIMIT 1",
            sid,
        ):
            continue
        kept.append(row)
    return kept


def _session_messages(home: Path, sid: str) -> list[sqlite3.Row]:
    return stewardship._rows(
        home,
        "SELECT id, role, content, tool_calls FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT 25",
        sid,
    )


def _omh_open_todo(omh_home: Path | None, home: Path, sid: str) -> tuple[str, bool]:
    """Return (summary_of_open_items, deferred_by_user) from OMH's per-session todo store."""
    if omh_home is None:
        return "", False
    try:
        directory = todo_store.todo_session_dir(omh_home)
        if not directory.is_dir() or directory.is_symlink():
            return "", False
        path = todo_store.todo_path(omh_home, sid)
        if path.parent != directory or path.is_symlink() or not path.is_file():
            return "", False
        if path.stat().st_size > _MAX_TODO_BYTES:
            return "", False
        record = todo_store._read_todo_record(path)
    except (OSError, ValueError, RuntimeError, todo_store.TodoStoreError):
        return "", False
    if not isinstance(record, dict) or str(record.get("session_ref") or "") != sid:
        return "", False
    digest = record.get("profile_digest")
    if isinstance(digest, str) and digest and digest != _profile_digest(home):
        return "", False
    if record.get("deferred_reason"):
        return "", True
    items = record.get("items")
    if isinstance(items, list):
        open_items = [
            str(item.get("text") or "").strip()
            for item in items
            if isinstance(item, dict) and str(item.get("state") or "").lower() not in ("done", "completed", "cancelled")
        ]
        open_items = [text for text in open_items if text]
        if open_items:
            return f"{len(open_items)} open OMH todo(s): {open_items[0][:120]}", False
    if str(record.get("plan_stage") or "") == "awaiting_acceptance":
        return "plan awaiting acceptance", False
    return "", False


def _hermes_open_todos(home: Path, sid: str) -> str:
    rows = stewardship._rows(
        home,
        "SELECT content FROM messages WHERE session_id = ? AND role = 'tool' AND content LIKE '%\"todos\"%' "
        "ORDER BY id DESC LIMIT 1",
        sid,
    )
    if not rows:
        return ""
    parsed = _safe_json(rows[0]["content"])
    todos = parsed.get("todos") if isinstance(parsed, dict) else None
    if not isinstance(todos, list):
        return ""
    open_items = [
        str(item.get("content") or item.get("text") or "").strip()
        for item in todos
        if isinstance(item, dict) and str(item.get("status") or "").lower() in ("pending", "in_progress")
    ]
    open_items = [text for text in open_items if text]
    return f"{len(open_items)} open todo item(s): {open_items[0][:120]}" if open_items else ""


def _session_context(home: Path, row: sqlite3.Row) -> tuple[list[sqlite3.Row], list[str], str] | None:
    """Return (msgs_desc, real_user_texts, title) or None when empty, personal, or user-paused."""
    sid = str(row["id"])
    msgs = _session_messages(home, sid)
    if not msgs:
        return None
    user_texts = [
        str(m["content"] or "").strip()
        for m in msgs
        if m["role"] == "user"
        and str(m["content"] or "").strip()
        and "[INTERNAL NOTIFICATION" not in str(m["content"] or "")
        and not str(m["content"] or "").lstrip().startswith("[kanban]")
    ]
    if not user_texts:
        return None
    title = str(row["title"] or "") if "title" in row.keys() else ""
    if _is_personal("\n".join([title, *user_texts[:6]])):
        return None
    last_text = str(msgs[0]["content"] or "")
    if _USER_PAUSE.search(user_texts[0]) or _USER_PAUSE.search(_tail(last_text)):
        return None
    return msgs, user_texts, title


def _has_incomplete_parent(conn: Any, task_id: str) -> bool:
    if not _table_cols(conn, "task_links"):
        return False
    return bool(
        conn.execute(
            "SELECT 1 FROM task_links l JOIN tasks p ON p.id = l.parent_id "
            "WHERE l.child_id = ? AND p.status != 'done' LIMIT 1",
            (task_id,),
        ).fetchone()
    )


def _stopped_cards(conn: Any, home: Path, now: float, board: LiveBoard) -> list[Finding]:
    """Non-goal, non-stewardship cards stopped with nobody working on them."""
    found: list[Finding] = []
    task_cols = _table_cols(conn, "tasks")
    has_events = bool(_table_cols(conn, "task_events"))
    has_runs = bool(_table_cols(conn, "task_runs"))
    has_subs = bool(_table_cols(conn, "kanban_notify_subs"))
    has_comments = bool(_table_cols(conn, "task_comments"))
    for card in board.open_cards:
        try:
            tid = str(card["id"])
            status = str(card["status"] or "")
            if status in ("running", "done", "archived"):
                continue
            key = str(card["idempotency_key"] or "")
            if stewardship.is_diagnosis_key(key):
                continue
            if f"{stewardship.PREFIX}wip:card:{tid}:" in board.active_wip_prefixes:
                continue
            if card_contract.goal(conn, tid, str(card["body"] or "")):
                continue
            if has_runs and conn.execute(
                "SELECT 1 FROM task_runs WHERE task_id = ? AND ended_at IS NULL LIMIT 1", (tid,)
            ).fetchone():
                continue
            last_ev = (
                conn.execute(
                    "SELECT id, kind, created_at, payload FROM task_events WHERE task_id = ? ORDER BY id DESC LIMIT 1",
                    (tid,),
                ).fetchone()
                if has_events
                else None
            )
            created_at = float(card["created_at"] or 0)
            last_at = float(last_ev["created_at"]) if last_ev and last_ev["created_at"] is not None else created_at
            idle_s = now - last_at
            if idle_s < CARD_STOPPED:
                continue
            block_kind = str(card["block_kind"] or "") if "block_kind" in task_cols else ""
            assignee = str(card["assignee"] or "").strip() if "assignee" in task_cols else ""
            if block_kind == "user_paused":
                continue
            if has_comments:
                latest_user_comment = conn.execute(
                    "SELECT body FROM task_comments WHERE task_id = ? AND author IN ('user', 'human', 'person') "
                    "ORDER BY id DESC LIMIT 1",
                    (tid,),
                ).fetchone()
                if latest_user_comment and _USER_PAUSE.search(str(latest_user_comment["body"] or "")):
                    continue
            why = ""
            if status in ("blocked", "failed", "triage"):
                if block_kind == "dependency" and _has_incomplete_parent(conn, tid):
                    continue
                runs = (
                    conn.execute("SELECT COUNT(*) FROM task_runs WHERE task_id = ?", (tid,)).fetchone()[0]
                    if has_runs
                    else 0
                )
                subs = (
                    conn.execute("SELECT COUNT(*) FROM kanban_notify_subs WHERE task_id = ?", (tid,)).fetchone()[0]
                    if has_subs
                    else 0
                )
                ev_kind = str(last_ev["kind"] or "") if last_ev else ""
                # A comment after the park does not lift it: read the latest state event.
                gate = (
                    conn.execute(
                        "SELECT kind, payload FROM task_events WHERE task_id = ? AND kind != 'commented' ORDER BY id DESC LIMIT 1",
                        (tid,),
                    ).fetchone()
                    if has_events
                    else None
                )
                initial_human_gate = status == "blocked" and runs == 0 and gate is not None and gate["kind"] == "blocked" and "initial_status" in str(gate["payload"] or "")
                waiting_human_input = status == "blocked" and block_kind == "needs_input" and subs > 0
                if (initial_human_gate or waiting_human_input) and idle_s < CARD_WAIT_HUMAN:
                    continue
                why = f"status={status}, last_event={ev_kind or 'none'}, idle={int(idle_s // 3600)}h, subscribers={subs}"
            elif status in ("todo", "ready"):
                if not assignee:
                    why = f"status={status} with no assignee for {int(idle_s // 60)}m"
                elif status == "todo" and idle_s >= DAY and not _has_incomplete_parent(conn, tid):
                    why = f"status=todo with no open parent for {int(idle_s // 3600)}h"
                else:
                    continue
            elif status == "scheduled":
                sched = card["scheduled_until"] if "scheduled_until" in task_cols else None
                if isinstance(sched, (int, float)) and sched > 0 and now - float(sched) >= CARD_STOPPED:
                    why = f"scheduled wake overdue by {int((now - float(sched)) // 60)}m"
                else:
                    continue
            else:
                continue
            # A note on the card is not a new state: it must not file a second card.
            state_ev = (
                conn.execute(
                    "SELECT id FROM task_events WHERE task_id = ? AND kind != 'commented' ORDER BY id DESC LIMIT 1", (tid,)
                ).fetchone()
                if has_events
                else None
            )
            ev_id = int(state_ev["id"]) if state_ev else 0
            evidence = hashlib.sha256(f"{status}\n{ev_id}\n{block_kind}\n{assignee}".encode()).hexdigest()[:12]
            owner = (stewardship.bot(home, assignee) if assignee else None) or stewardship.bot(home)
            title = str(card["title"] or tid)
            found.append((
                f"wip:card:{tid}:{evidence}",
                f"Stopped card: {title}",
                f"check why card {tid} is stopped with nobody on it, verify whether it is already resolved, "
                "and name the safe local next step or the exact blocker it waits on.",
                f"card: {tid}\ntitle: {title}\nreason: {why}\nblock_kind: {block_kind or 'none'}\nassignee: {assignee or 'none'}",
                owner,
            ))
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped stopped card %s (%s)", card["id"], err)
    return found


def _recent_done_cards(conn: Any, now: float) -> list[sqlite3.Row]:
    task_cols = _table_cols(conn, "tasks")
    if not task_cols or "completed_at" not in task_cols:
        return []
    has_runs = bool(_table_cols(conn, "task_runs"))
    if has_runs:
        return list(conn.execute(
            "SELECT t.*, r.summary AS run_summary, r.metadata AS run_metadata "
            "FROM tasks t LEFT JOIN task_runs r ON r.id = (SELECT MAX(id) FROM task_runs WHERE task_id = t.id) "
            "WHERE t.status = 'done' AND t.completed_at BETWEEN ? AND ? ORDER BY t.completed_at DESC LIMIT 60",
            (now - WIP_WINDOW, now),
        ).fetchall())
    return list(conn.execute(
        "SELECT * FROM tasks WHERE status = 'done' AND completed_at BETWEEN ? AND ? ORDER BY completed_at DESC LIMIT 60",
        (now - WIP_WINDOW, now),
    ).fetchall())


def _done_card_text(card: sqlite3.Row) -> tuple[str, dict[str, Any]]:
    keys = set(card.keys())
    meta = _safe_json(card["run_metadata"]) if "run_metadata" in keys else None
    meta_dict = meta if isinstance(meta, dict) else {}
    parts = [
        str(card["title"] or ""),
        str(card["result"] or "") if "result" in keys else "",
        str(card["run_summary"] or "") if "run_summary" in keys else "",
    ]
    return "\n".join(p for p in parts if p), meta_dict


def _unreleased_merges(
    conn: Any,
    home: Path,
    now: float,
    board: LiveBoard,
    sessions: list[sqlite3.Row],
    claimed_sessions: set[str],
) -> list[Finding]:
    """Merged work whose local records show it is still not released."""
    found: list[Finding] = []
    seen_slugs: set[str] = set()
    owner = stewardship.bot(home)
    done_cards = _recent_done_cards(conn, now)

    # Track PRs/repos already released by a newer done card.
    released_refs: set[str] = set()
    for card in done_cards:
        if stewardship.is_diagnosis_key(card["idempotency_key"]):
            continue
        text, meta = _done_card_text(card)
        if meta.get("released") is True or _RELEASED_DONE.search(_tail(text)):
            for slug, _ in _pr_refs(text):
                released_refs.add(slug)

    for card in done_cards:
        try:
            tid = str(card["id"])
            if stewardship.is_diagnosis_key(card["idempotency_key"]) or tid in board.active_parent_ids:
                continue
            text, meta = _done_card_text(card)
            tail = _tail(text)
            merged_meta = (meta.get("merged") is True or str(meta.get("pr_state") or "").lower() == "merged") and (
                meta.get("released") is False or meta.get("release_pending") is True
            )
            merged_text = bool(_MERGED.search(text) and _UNRELEASED.search(text) and not _RELEASED_DONE.search(tail))
            if not (merged_meta or merged_text):
                continue
            prs = _pr_refs(text)
            slug = prs[0][0] if prs else tid
            if (
                slug in seen_slugs
                or slug in released_refs
                or slug in board.active_prs
                or f"{stewardship.PREFIX}wip:release:{slug}:" in board.active_wip_prefixes
                or (slug.lower() in board.active_release_blob)
            ):
                continue
            seen_slugs.add(slug)
            label = prs[0][1] if prs else (str(card["title"] or tid))
            evidence = hashlib.sha256(f"card:{tid}\n{card['completed_at']}\n{slug}".encode()).hexdigest()[:12]
            found.append((
                f"wip:release:{slug}:{evidence}",
                f"Unreleased merge: {str(card['title'] or label)}",
                f"verify whether merged work ({label}) is still unreleased; remember releasing and deploying wait for "
                "the person — name the safe local check and exactly what release approval it waits on.",
                f"source card: {tid}\nref: {label}\nsummary: {tail[:600]}",
                owner,
            ))
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped release check for card %s (%s)", card["id"], err)

    for row in sessions:
        try:
            sid = str(row["id"])
            if sid in claimed_sessions:
                continue
            ctx = _session_context(home, row)
            if ctx is None:
                continue
            msgs, _, title = ctx
            last = msgs[0]
            if last["role"] != "assistant":
                continue
            tail = _tail(str(last["content"] or ""))
            if not (_MERGED.search(tail) and _UNRELEASED.search(tail) and not _RELEASED_DONE.search(tail)):
                continue
            recent_blob = "\n".join(str(m["content"] or "") for m in msgs[:6])
            prs = _pr_refs(recent_blob)
            slug = prs[0][0] if prs else sid
            if (
                slug in seen_slugs
                or slug in released_refs
                or slug in board.active_prs
                or f"{stewardship.PREFIX}wip:release:{slug}:" in board.active_wip_prefixes
                or (slug.lower() in board.active_release_blob)
            ):
                continue
            seen_slugs.add(slug)
            claimed_sessions.add(sid)
            label = prs[0][1] if prs else (title or sid)
            evidence = hashlib.sha256(f"session:{sid}\n{last['id']}\n{slug}".encode()).hexdigest()[:12]
            found.append((
                f"wip:release:{slug}:{evidence}",
                f"Unreleased merge: {title or label}",
                f"verify whether merged work from session {sid} ({label}) is still unreleased; remember releasing waits "
                "for the person — name the safe local check and exactly what release approval it waits on.",
                f"session: {sid}\ntitle: {title or sid}\nref: {label}\nlast message: {tail[:600]}\n"
                f"transcript: {home / 'state.db'}, table messages",
                owner,
            ))
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped release check for session %s (%s)", row["id"], err)
    return found


def _open_prs(
    conn: Any,
    home: Path,
    now: float,
    board: LiveBoard,
    sessions: list[sqlite3.Row],
    claimed_sessions: set[str],
) -> list[Finding]:
    """Open PRs needing action from OMH's PR ledger, cards, or idle local sessions."""
    found: list[Finding] = []
    seen_prs: set[str] = set()
    owner = stewardship.bot(home)
    done_cards = _recent_done_cards(conn, now)

    settled_prs: set[str] = set()
    for card in done_cards:
        if stewardship.is_diagnosis_key(card["idempotency_key"]):
            continue
        text, meta = _done_card_text(card)
        if str(meta.get("pr_state") or "").lower() in ("merged", "closed") or meta.get("merged") is True or _PR_DONE.search(_tail(text)):
            for slug, _ in _pr_refs(text):
                settled_prs.add(slug)

    def _emit_pr(slug: str, url: str, label: str, facts: str, sig: str) -> bool:
        if (
            slug in seen_prs
            or slug in settled_prs
            or slug in board.active_prs
            or f"{stewardship.PREFIX}wip:pr:{slug}:" in board.active_wip_prefixes
        ):
            return False
        seen_prs.add(slug)
        evidence = hashlib.sha256(f"{slug}\n{sig}".encode()).hexdigest()[:12]
        found.append((
            f"wip:pr:{slug}:{evidence}",
            f"Open PR needs action: {label}",
            f"check what action PR {url} needs (CI, review feedback, rebase, or maintainer wait). Remember merges and "
            "external messages wait for the person — name the safe local next step or exactly what it waits on.",
            facts,
            owner,
        ))
        return True

    # 1. OMH PR-delivery opened ledger (local JSONL written by pr_delivery.py).
    omh_home = _omh_home(home)
    if omh_home is not None:
        for row in pr_delivery._opened_rows(omh_home, home):
            try:
                url = str(row.get("url") or "").strip()
                parsed = pr_delivery.parse_pr_url(url)
                recorded_at = _iso_ts(row.get("recorded_at"))
                if parsed is None or recorded_at is None or not (now - WIP_WINDOW <= recorded_at <= now - DAY):
                    continue
                slug = _norm_pr(parsed[0], parsed[1])
                _emit_pr(
                    slug,
                    url,
                    slug,
                    f"pr: {url}\nbranch: {row.get('head_branch') or 'unknown'}\n"
                    f"session: {row.get('session_id') or 'unknown'}\nrecorded_at: {row.get('recorded_at')}",
                    f"opened:{row.get('recorded_at')}",
                )
            except stewardship.ERRORS as err:
                logger.warning("omh: stewardship skipped opened PR row (%s)", err)

    # 2. Recent done cards with an open PR still needing action.
    for card in done_cards:
        try:
            tid = str(card["id"])
            if stewardship.is_diagnosis_key(card["idempotency_key"]) or tid in board.active_parent_ids:
                continue
            text, meta = _done_card_text(card)
            tail = _tail(text)
            if _PR_DONE.search(tail):
                continue
            extra = str(meta.get("published_pr") or "")
            contract = str(card["completion_contract"] or "") if "completion_contract" in card.keys() else ""
            prs = _pr_refs(f"{extra}\n{contract}\n{text}")
            if not prs or not _PR_ACTION.search(tail):
                continue
            slug, url = prs[0]
            _emit_pr(
                slug,
                url,
                f"{slug} ({card['title'] or tid})",
                f"source card: {tid}\npr: {url}\nsummary: {tail[:600]}",
                f"card:{tid}:{card['completed_at']}",
            )
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped PR check for card %s (%s)", card["id"], err)

    # 3. Idle (>1 day) local sessions referencing an open PR needing action.
    for row in sessions:
        try:
            sid = str(row["id"])
            if sid in claimed_sessions:
                continue
            ctx = _session_context(home, row)
            if ctx is None:
                continue
            msgs, _, title = ctx
            last = msgs[0]
            if last["role"] != "assistant":
                continue
            tail = _tail(str(last["content"] or ""))
            if _PR_DONE.search(tail) or _CLOSED.search(tail):
                continue
            recent_blob = "\n".join(str(m["content"] or "") for m in msgs[:10])
            prs = _pr_refs(recent_blob)
            if not prs or not _PR_ACTION.search(tail):
                continue
            slug, url = prs[0]
            if _emit_pr(
                slug,
                url,
                f"{slug} ({title or sid})",
                f"session: {sid}\ntitle: {title or sid}\npr: {url}\nlast message: {tail[:600]}\n"
                f"transcript: {home / 'state.db'}, table messages",
                f"session:{sid}:{last['id']}",
            ):
                claimed_sessions.add(sid)
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped PR check for session %s (%s)", row["id"], err)
    return found


def _idle_sessions(
    home: Path,
    now: float,
    board: LiveBoard,
    sessions: list[sqlite3.Row],
    claimed_sessions: set[str],
) -> list[Finding]:
    """Idle (>1 day) local/desktop/tui/cli/gui sessions without `/goal` that have an open action."""
    found: list[Finding] = []
    omh_home = _omh_home(home)
    owner = stewardship.bot(home)
    for row in sessions:
        try:
            sid = str(row["id"])
            if sid in claimed_sessions or f"{stewardship.PREFIX}wip:session:{sid}:" in board.active_wip_prefixes:
                continue
            ctx = _session_context(home, row)
            if ctx is None:
                continue
            msgs, _, title = ctx
            last = msgs[0]
            last_text = str(last["content"] or "")
            tail = _tail(last_text)

            omh_todo, deferred = _omh_open_todo(omh_home, home, sid)
            if deferred:
                continue

            signal_kind = ""
            signal_detail = ""
            if omh_todo:
                signal_kind, signal_detail = "open_omh_todo", omh_todo
            elif (hermes_todo := _hermes_open_todos(home, sid)) and not _CLOSED.search(tail):
                signal_kind, signal_detail = "open_todo", hermes_todo
            elif last["role"] == "user" and "[INTERNAL NOTIFICATION" not in last_text and not last_text.lstrip().startswith("[kanban]"):
                signal_kind, signal_detail = "unanswered_user", tail[:220]
            elif last["role"] == "assistant" and _INTERRUPTED.search(last_text):
                signal_kind, signal_detail = "interrupted_turn", tail[:220]
            elif last["role"] == "assistant" and str(last["tool_calls"] or "").strip() not in ("", "[]", "null"):
                signal_kind, signal_detail = "pending_tool_call", "assistant ended with unreturned tool_calls"
            elif last["role"] == "assistant" and not _CLOSED.search(tail):
                if match := _OPEN_ACTION.search(tail):
                    signal_kind, signal_detail = "open_action", f"matched '{match.group(0)}' in closing message"
            if not signal_kind:
                continue
            idle_h = int((now - float(row["last_activity_at"])) // 3600)
            evidence = hashlib.sha256(f"{sid}\n{last['id']}\n{signal_kind}\n{signal_detail[:120]}".encode()).hexdigest()[:12]
            found.append((
                f"wip:session:{sid}:{evidence}",
                f"Unfinished session: {title or sid}",
                f"check whether session {sid} still has unfinished work ({signal_kind}), verify it is not already "
                "done or on a live card, and name the safe local next step or exactly what it waits on.",
                f"session: {sid}\nsource: {row['source']}\ntitle: {title or sid}\nidle: {idle_h}h\n"
                f"signal: {signal_kind} ({signal_detail})\nlast message: {tail[:600]}\n"
                f"transcript: {home / 'state.db'}, table messages",
                owner,
            ))
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped idle session %s (%s)", row["id"], err)
    return found


def checks(conn: Any, home: Path, now: float) -> list[tuple[str, Any]]:
    """Named, error-isolated WIP checks to run inside `stewardship._look` outside quiet hours."""
    board = _live_board(conn, home)
    sessions = _candidate_sessions(home, now, board)
    claimed_sessions: set[str] = set()
    return [
        ("stopped cards", lambda: _stopped_cards(conn, home, now, board)),
        ("unreleased merges", lambda: _unreleased_merges(conn, home, now, board, sessions, claimed_sessions)),
        ("open PRs", lambda: _open_prs(conn, home, now, board, sessions, claimed_sessions)),
        ("idle sessions", lambda: _idle_sessions(home, now, board, sessions, claimed_sessions)),
    ]