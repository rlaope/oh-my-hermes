"""Unfinished-work (WIP) detection for `stewardship: on`.

Plain, read-only scans of Hermes and OMH local records inside the existing
`omh-goals` stewardship look. Never spawns processes, never calls the network,
and never mutates work directly: each finding files one evidence-keyed diagnosis
card whose completion wakes the owner to take a safe local step or name what it
waits on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import card_contract, runtime_paths, stewardship, todo_store

logger = logging.getLogger(__name__)

DAY = 86400
WIP_WINDOW = 14 * DAY
CARD_STOPPED = 1800
CARD_WAIT_HUMAN = DAY
_MAX_TODO_BYTES = 512 * 1024
_TAIL_CHARS = 700
_LINEAGE = 32

_LOCAL_SOURCES = ("local", "tui", "desktop", "cli", "gui")
_PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d{1,9})(?!\d)")
_PR_SHORT = re.compile(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(\d{1,9})(?!\d)")
_BARE_PR = re.compile(r"#(\d{1,9})(?!\d)")
_CLAUSES = re.compile(r"(?<=[.;!?])\s+|\n+|,?\s+(?=(?:but|while|although|whereas)\b)")
_NOT_MERGED = re.compile(
    r"(?i)\b(?:not|never|isn'?t|wasn'?t|hasn'?t|once|before (?:it is |it'?s )?)\s*(?:(?:yet|been) )*"
    r"merged(?: upstream| to main| into main)?\b"
)
# An offer of a follow-up is not work somebody asked for.
_OFFER = re.compile(r"(?i)^\W*(?:want|would you like|do you want|should i|shall i|quer que|posso)\b")
_RESUME = re.compile(r"(?i)\b(?:resume|go ahead|carry on|continue|pick (?:it|this) (?:back )?up|retoma|pode seguir|segue)\b")
# Events that leave a card's state as it was.
_NOT_STATE = "('commented', 'edited', 'reprioritized', 'attached', 'attachment_removed', 'linked', 'unlinked')"
_LOCAL_SID = re.compile(r"\blocal-[0-9a-f]{8,}\b")

# Personal-life cues beyond stewardship._PERSONAL (English and Portuguese).
_PERSONAL_EXTRA = re.compile(
    r"(?i)\b(?:relationship|dating|romantic|breakup|prescription|symptom|dentist|orthodont\w*"
    r"|my (?:daughter|son|child|family)|minha (?:filha|m[ãa]e|fam[íi]lia)|meu (?:filho|pai)"
    r"|pronto atendimento|relacionamento|biopsy|cancer|tumou?r|chemo\w*|pregnan\w*|miscarriage|hospital"
    r"|surgery|medication|hiv|health update|bi[óo]psia|c[âa]ncer|cirurgia|rem[ée]dio|gr[áa]vid\w+)\b"
)
# Explicit pause or deferral made by the person stands.
_USER_PAUSE = re.compile(
    r"(?i)\b(?:pause (?:this|it|here|for now)|paused by (?:user|the person)|put (?:this|it) on hold"
    r"|on hold for now|leave (?:this|it) for later|stop here|(?:don't|do not) touch (?:this|it)|let's stop"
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
    r"(?i)\b(?:open step|next step|remaining steps?|pr[oó]ximo passo|(?<!was )still open(?! (?:the|a|an|it|in|on)\b)|still needs?|left to do|unfinished"
    r"|not yet (?:done|finished|verified|tested|merged|shipped|released|pushed|checked)"
    r"|haven'?t checked|still untested|waiting (?:on|for) (?:your|you|approval|acceptance|decision)"
    r"|awaiting (?:your|acceptance|approval|decision)|say [\"'][^\"']+[\"'] and i(?:'ll| will)"
    r"|pendente|falta (?:fazer|rodar|verificar|enviar|aprovar)|blocked on|needs? action"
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
        return hashlib.sha256(str(home.resolve()).encode("utf-8")).hexdigest()
    except OSError:
        return hashlib.sha256(str(home).encode("utf-8")).hexdigest()


def _unnegated(text: str) -> str:
    """Drop "not merged" and the like, so a negated merge never reads as a merge."""
    return _NOT_MERGED.sub(" ", text)


def _named_refs(clause: str, known: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Every PR this clause names, by URL, short form or bare number."""
    found = dict(_pr_refs(clause))
    for number in _BARE_PR.findall(clause):
        found.update(ref for ref in known if ref[0].rsplit("#", 1)[1] == number)
    return list(found.items())


def _refs_where(text: str, says: Any, contrary: Any) -> set[str]:
    """PRs a state applies to: those its own clause names.

    A clause naming none speaks for all of them only when nothing in the record disagrees.
    """
    known = _pr_refs(text)
    clauses = _CLAUSES.split(text)
    hits = [c for c in clauses if says(c)]
    slugs = {ref[0] for c in hits for ref in _named_refs(c, known)}
    if slugs or not hits:
        return slugs
    if len(known) == 1 or not any(contrary(c) for c in clauses):
        return {ref[0] for ref in known}
    return set()


def _says_done(clause: str) -> bool:
    return bool(_PR_DONE.search(_unnegated(clause)))


def _says_released(clause: str) -> bool:
    return bool(_RELEASED_DONE.search(clause)) and not _UNRELEASED.search(clause)


def _says_unreleased(clause: str) -> bool:
    return bool(_UNRELEASED.search(clause)) and not _NOT_MERGED.search(clause)


def _says_open(clause: str) -> bool:
    if _NOT_MERGED.search(clause):
        return True
    return bool(_PR_ACTION.search(clause)) and not _MERGED.search(_unnegated(clause))


def _acted_prs(tail: str, blob: str) -> list[tuple[str, str]]:
    """Every PR named by a clause that asks for action, never just the first one mentioned."""
    known = _pr_refs(blob)
    settled = _refs_where(tail, _says_done, _PR_ACTION.search)
    found: dict[str, str] = {}
    for clause in _CLAUSES.split(tail):
        if _PR_ACTION.search(clause) and not _OFFER.search(clause):
            for slug, url in _named_refs(clause, known) or (known if len(known) == 1 else []):
                if slug not in settled:
                    found.setdefault(slug, url)
    return list(found.items())


def _pending_release(text: str, known: list[tuple[str, str]]) -> list[tuple[str, str]] | None:
    """PRs merged and awaiting release. None: the record says so without saying which PR."""
    held = _refs_where(text, _says_released, _says_unreleased) | _refs_where(text, _says_open, _says_unreleased)
    named = _refs_where(text, _says_unreleased, lambda c: _says_released(c) or _says_open(c))
    if named:
        return [ref for ref in known if ref[0] in named - held]
    return None if not known or {ref[0] for ref in known} - held else []


def _merged_unreleased(text: str) -> bool:
    return bool(_MERGED.search(_unnegated(text))) and any(
        _UNRELEASED.search(c) and not _NOT_MERGED.search(c) for c in _CLAUSES.split(text)
    )


def _card_paused(conn: Any, task_id: str) -> bool:
    if not _table_cols(conn, "task_comments"):
        return False
    return any(
        _USER_PAUSE.search(str(note["body"] or ""))
        for note in conn.execute("SELECT body FROM task_comments WHERE task_id = ?", (task_id,)).fetchall()
    )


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


def _from_messaging(home: Path, row: sqlite3.Row) -> bool:
    """True when the chat, or any chat it branched from, lives outside the local surfaces."""
    seen: set[str] = set()
    current: sqlite3.Row | None = row
    while current is not None and len(seen) < _LINEAGE:
        if current["source"] not in (*_LOCAL_SOURCES, "subagent") or not _session_platform_is_local(current):
            return True
        parent = str(current["parent_session_id"] or "") if "parent_session_id" in current.keys() else ""
        if not parent or parent in seen:
            return False
        seen.add(parent)
        rows = stewardship._rows(home, "SELECT * FROM sessions WHERE id = ?", parent)
        current = rows[0] if rows else None
    return current is not None  # lineage too deep to prove local: leave the chat alone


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
        f"SELECT * FROM sessions WHERE {' AND '.join(where)} "
        "AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id = sessions.id AND m.role = 'user') "
        "ORDER BY last_activity_at DESC",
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
        if _from_messaging(home, row):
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
        path = todo_store.resolve_todo_record_path(omh_home, sid, hermes_home=home)
        if path.parent != directory or path.is_symlink() or not path.is_file():
            return "", False
        if path.stat().st_size > _MAX_TODO_BYTES:
            return "", False
        record = todo_store._read_todo_record(path)
    except (OSError, ValueError, RuntimeError, todo_store.TodoStoreError):
        return "", False
    lineage = todo_store.todo_session_lineage(sid, hermes_home=home)
    if not isinstance(record, dict) or str(record.get("session_ref") or "") not in lineage:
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
            return f"{len(open_items)} open OMH todo(s)", False
    if str(record.get("plan_stage") or "") == "awaiting_acceptance":
        return "plan awaiting acceptance", False
    return "", False


def _omh_todo_closed_since(home: Path, sid: str, message_id: int) -> bool:
    """Whether the newest `omh_todo` write after ``message_id`` left its plan all done.

    Read from the transcript: the store prunes a record after a day, sooner than a chat counts as idle.
    """
    rows = stewardship._rows(
        home,
        "SELECT content FROM messages WHERE session_id = ? AND role = 'tool' AND id > ? "
        "AND content LIKE '%\"omh_todo_result/v1\"%' ORDER BY id DESC",
        sid,
        message_id,
    )
    for row in rows:
        try:
            # The host may append its own guidance after the JSON result.
            result = json.JSONDecoder().raw_decode(str(row["content"]).lstrip())[0]
        except (ValueError, RecursionError):
            continue
        if not isinstance(result, dict) or result.get("schema_version") != "omh_todo_result/v1":
            continue
        # A read or a refused write changed no plan.
        if result.get("status") != "written":
            continue
        todo = result.get("todo")
        return isinstance(todo, dict) and todo.get("status") == "all_done"
    return False


def _hermes_open_todos(home: Path, sid: str) -> str:
    rows = stewardship._rows(
        home,
        "SELECT id, content FROM messages WHERE session_id = ? AND role = 'tool' AND content LIKE '%\"todos\"%' "
        "ORDER BY id DESC LIMIT 1",
        sid,
    )
    if not rows or _omh_todo_closed_since(home, sid, rows[0]["id"]):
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
    return f"{len(open_items)} open todo item(s)" if open_items else ""


def _session_context(home: Path, row: sqlite3.Row) -> tuple[list[sqlite3.Row], list[str], str] | None:
    """Return (msgs_desc, real_user_texts, title) or None when empty, personal, or user-paused."""
    sid = str(row["id"])
    msgs = _session_messages(home, sid)
    if not msgs:
        return None
    title = str(row["title"] or "") if "title" in row.keys() else ""
    said = stewardship._rows(
        home,
        "SELECT role, content FROM messages WHERE session_id = ? AND role IN ('user', 'assistant') ORDER BY id",
        sid,
    )
    user_texts: list[str] = []
    paused = False
    texts = [title]
    for message in said:
        text = str(message["content"] or "")
        if "[INTERNAL NOTIFICATION" in text or text.lstrip().startswith("[kanban]"):
            continue
        texts.append(text)
        # The person's latest pause or resume wins, however long ago it was said.
        if message["role"] == "user":
            if text.strip():
                user_texts.append(text.strip())
            if _USER_PAUSE.search(text):
                paused = True
            elif _RESUME.search(text):
                paused = False
    if not user_texts or paused or _is_personal("\n".join(texts)):
        return None
    # A deferral the person made stands for every check, not only the idle-session one.
    if _omh_open_todo(_omh_home(home), home, sid)[1]:
        return None
    if _USER_PAUSE.search(_tail(str(msgs[0]["content"] or ""))):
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
            if _card_paused(conn, tid):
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
                # A comment or an edit after the park does not lift it: read the latest state event.
                gate = (
                    conn.execute(
                        f"SELECT kind, payload FROM task_events WHERE task_id = ? AND kind NOT IN {_NOT_STATE} ORDER BY id DESC LIMIT 1",
                        (tid,),
                    ).fetchone()
                    if has_events
                    else None
                )
                initial_human_gate = status == "blocked" and runs == 0 and gate is not None and gate["kind"] == "blocked" and "initial_status" in str(gate["payload"] or "")
                waiting_human_input = status == "blocked" and block_kind == "needs_input" and subs > 0
                if gate is not None and _USER_PAUSE.search(str(gate["payload"] or "")):
                    continue
                # A subscribed question is already on a waiting card: somebody was asked.
                if waiting_human_input or (initial_human_gate and (subs > 0 or idle_s < CARD_WAIT_HUMAN)):
                    continue
                why = f"status={status}, last_event={ev_kind or 'none'}, idle={int(idle_s // 3600)}h, subscribers={subs}"
            elif status in ("todo", "ready"):
                if _has_incomplete_parent(conn, tid):
                    continue
                if not assignee:
                    why = f"status={status} with no assignee for {int(idle_s // 60)}m"
                elif status == "todo" and idle_s >= DAY:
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
            # A note or a rename is not a new state: it must not file a second card.
            state_ev = (
                conn.execute(
                    f"SELECT id FROM task_events WHERE task_id = ? AND kind NOT IN {_NOT_STATE} ORDER BY id DESC LIMIT 1", (tid,)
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
            "WHERE t.status = 'done' AND t.completed_at BETWEEN ? AND ? ORDER BY t.completed_at DESC",
            (now - WIP_WINDOW, now),
        ).fetchall())
    return list(conn.execute(
        "SELECT * FROM tasks WHERE status = 'done' AND completed_at BETWEEN ? AND ? ORDER BY completed_at DESC",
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
    context: Any,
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
        if meta.get("released") is True:
            released_refs.update(slug for slug, _ in _pr_refs(text))
        else:
            released_refs |= _refs_where(_tail(text), _says_released, _says_unreleased)

    for card in done_cards:
        try:
            tid = str(card["id"])
            if stewardship.is_diagnosis_key(card["idempotency_key"]) or tid in board.active_parent_ids:
                continue
            if _card_paused(conn, tid):
                continue
            text, meta = _done_card_text(card)
            tail = _tail(text)
            merged_meta = (meta.get("merged") is True or str(meta.get("pr_state") or "").lower() == "merged") and (
                meta.get("released") is False or meta.get("release_pending") is True
            )
            if not (merged_meta or _merged_unreleased(text)):
                continue
            refs = _pr_refs(text)
            pending = _pending_release(text, refs)
            if pending == [] and not merged_meta:
                continue
            for ref in pending or [refs[0] if len(refs) == 1 else None]:
                slug = ref[0] if ref else tid
                if (
                    slug in seen_slugs
                    or slug in released_refs
                    or slug in board.active_prs
                    or f"{stewardship.PREFIX}wip:release:{slug}:" in board.active_wip_prefixes
                    or (slug.lower() in board.active_release_blob)
                ):
                    continue
                seen_slugs.add(slug)
                label = ref[1] if ref else (str(card["title"] or tid))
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
            ctx = context(row)
            if ctx is None:
                continue
            msgs, _, title = ctx
            last = msgs[0]
            if last["role"] != "assistant":
                continue
            tail = _tail(str(last["content"] or ""))
            if not _merged_unreleased(tail):
                continue
            refs = _pr_refs("\n".join(str(m["content"] or "") for m in msgs[:6]))
            pending = _pending_release(tail, _pr_refs(tail) or refs)
            if pending == []:
                continue
            # Claimed even when already covered: it must not come back as a generic session card.
            claimed_sessions.add(sid)
            for ref in pending or [refs[0] if len(refs) == 1 else None]:
                slug = ref[0] if ref else sid
                if (
                    slug in seen_slugs
                    or slug in released_refs
                    or slug in board.active_prs
                    or f"{stewardship.PREFIX}wip:release:{slug}:" in board.active_wip_prefixes
                    or (slug.lower() in board.active_release_blob)
                ):
                    continue
                seen_slugs.add(slug)
                label = ref[1] if ref else (title or sid)
                evidence = hashlib.sha256(f"session:{sid}\n{last['id']}\n{slug}".encode()).hexdigest()[:12]
                found.append((
                    f"wip:release:{slug}:{evidence}",
                    f"Unreleased merge: {title or label}",
                    f"verify whether merged work from session {sid} ({label}) is still unreleased; remember releasing waits "
                    "for the person — name the safe local check and exactly what release approval it waits on.",
                    f"session: {sid}\nref: {label}\nread it with: session_search(session_id=\"{sid}\")",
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
    context: Any,
) -> list[Finding]:
    """Open PRs whose local cards or idle sessions show an action waiting. The forge is not read."""
    found: list[Finding] = []
    seen_prs: set[str] = set()
    owner = stewardship.bot(home)
    done_cards = _recent_done_cards(conn, now)

    settled_prs: set[str] = set()
    for card in done_cards:
        if stewardship.is_diagnosis_key(card["idempotency_key"]):
            continue
        text, meta = _done_card_text(card)
        tail = _tail(text)
        settled_prs |= _refs_where(tail, _says_done, _PR_ACTION.search)
        if str(meta.get("pr_state") or "").lower() in ("merged", "closed") or meta.get("merged") is True:
            target = {slug for slug, _ in _pr_refs(str(meta.get("published_pr") or ""))}
            settled_prs |= target or {slug for slug, _ in _pr_refs(text)} - _refs_where(
                tail, _PR_ACTION.search, _says_done
            )

    def _emit_pr(slug: str, url: str, label: str, facts: str, sig: str) -> None:
        if (
            slug in seen_prs
            or slug in settled_prs
            or slug in board.active_prs
            or f"{stewardship.PREFIX}wip:pr:{slug}:" in board.active_wip_prefixes
        ):
            return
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

    # 1. Recent done cards with an open PR still needing action.
    for card in done_cards:
        try:
            tid = str(card["id"])
            if stewardship.is_diagnosis_key(card["idempotency_key"]) or tid in board.active_parent_ids:
                continue
            # Just closed: its owner was woken with it and has not had a day to act.
            if _card_paused(conn, tid) or now - float(card["completed_at"]) < DAY:
                continue
            text, meta = _done_card_text(card)
            tail = _tail(text)
            extra = str(meta.get("published_pr") or "")
            contract = str(card["completion_contract"] or "") if "completion_contract" in card.keys() else ""
            for slug, url in _acted_prs(tail, f"{extra}\n{contract}\n{text}"):
                _emit_pr(
                    slug,
                    url,
                    f"{slug} ({card['title'] or tid})",
                    f"source card: {tid}\npr: {url}\nsummary: {tail[:600]}",
                    f"card:{tid}:{card['completed_at']}",
                )
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped PR check for card %s (%s)", card["id"], err)

    # 2. Idle (>1 day) local sessions referencing an open PR needing action.
    for row in sessions:
        try:
            sid = str(row["id"])
            if sid in claimed_sessions:
                continue
            ctx = context(row)
            if ctx is None:
                continue
            msgs, _, title = ctx
            last = msgs[0]
            if last["role"] != "assistant":
                continue
            tail = _tail(str(last["content"] or ""))
            if _CLOSED.search(tail):
                continue
            acted = _acted_prs(tail, "\n".join(str(m["content"] or "") for m in msgs[:10]))
            if not acted:
                continue
            # Claimed even when already covered: it must not come back as a generic session card.
            claimed_sessions.add(sid)
            for slug, url in acted:
                _emit_pr(
                    slug,
                    url,
                    f"{slug} ({title or sid})",
                    f"session: {sid}\npr: {url}\nread it with: session_search(session_id=\"{sid}\")",
                    f"session:{sid}:{last['id']}",
                )
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped PR check for session %s (%s)", row["id"], err)
    return found


def _idle_sessions(
    home: Path,
    now: float,
    board: LiveBoard,
    sessions: list[sqlite3.Row],
    claimed_sessions: set[str],
    context: Any,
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
            ctx = context(row)
            if ctx is None:
                continue
            msgs, _, title = ctx
            last = msgs[0]
            last_text = str(last["content"] or "")
            tail = _tail(last_text)
            # A PR this chat ends on is already on a live, waiting or diagnosis card.
            if any(
                slug in board.active_prs
                or f"{stewardship.PREFIX}wip:pr:{slug}:" in board.active_wip_prefixes
                or f"{stewardship.PREFIX}wip:release:{slug}:" in board.active_wip_prefixes
                for slug, _ in _pr_refs(tail)
            ):
                continue

            omh_todo = _omh_open_todo(omh_home, home, sid)[0]

            signal_kind = ""
            signal_detail = ""
            if omh_todo:
                signal_kind, signal_detail = "open_omh_todo", omh_todo
            elif (hermes_todo := _hermes_open_todos(home, sid)) and not _CLOSED.search(tail):
                signal_kind, signal_detail = "open_todo", hermes_todo
            elif last["role"] == "user" and "[INTERNAL NOTIFICATION" not in last_text and not last_text.lstrip().startswith("[kanban]"):
                signal_kind, signal_detail = "unanswered_user", "the last message is the person's"
            elif last["role"] == "assistant" and _INTERRUPTED.search(last_text):
                signal_kind, signal_detail = "interrupted_turn", "the last reply says it was interrupted"
            elif last["role"] == "assistant" and str(last["tool_calls"] or "").strip() not in ("", "[]", "null"):
                signal_kind, signal_detail = "pending_tool_call", "assistant ended with unreturned tool_calls"
            elif last["role"] == "assistant" and not _CLOSED.search(tail):
                if _OPEN_ACTION.search(tail):
                    # The matched words stay in the transcript: a card never quotes the chat.
                    signal_kind, signal_detail = "open_action", "the closing message leaves a step open"
            if not signal_kind:
                continue
            idle_h = int((now - float(row["last_activity_at"])) // 3600)
            evidence = hashlib.sha256(f"{sid}\n{last['id']}\n{signal_kind}\n{signal_detail[:120]}".encode()).hexdigest()[:12]
            found.append((
                f"wip:session:{sid}:{evidence}",
                f"Unfinished session: {title or sid}",
                f"check whether session {sid} still has unfinished work ({signal_kind}), verify it is not already "
                "done or on a live card, and name the safe local next step or exactly what it waits on. Read the chat's last "
                "turns first and write the report as soon as they answer this; name what you did not read.",
                f"session: {sid}\nsource: {row['source']}\ntitle: {title or sid}\nidle: {idle_h}h\n"
                f"signal: {signal_kind} ({signal_detail})\n"
                f"read it with: session_search(session_id=\"{sid}\")",
                owner,
            ))
        except stewardship.ERRORS as err:
            logger.warning("omh: stewardship skipped idle session %s (%s)", row["id"], err)
    return found


def checks(conn: Any, home: Path, now: float) -> list[tuple[str, Any]]:
    """Named, error-isolated WIP checks to run inside `stewardship._look` outside quiet hours."""
    board = _live_board(conn, home)
    sessions = _candidate_sessions(home, now, board)
    # A chat with an open session card gets no second card under another name.
    session_prefix = f"{stewardship.PREFIX}wip:session:"
    claimed_sessions = {p[len(session_prefix):-1] for p in board.active_wip_prefixes if p.startswith(session_prefix)}
    read: dict[str, Any] = {}

    def context(row: sqlite3.Row) -> tuple[list[sqlite3.Row], list[str], str] | None:
        sid = str(row["id"])
        if sid not in read:
            read[sid] = _session_context(home, row)
        return read[sid]

    return [
        ("stopped cards", lambda: _stopped_cards(conn, home, now, board)),
        ("unreleased merges", lambda: _unreleased_merges(conn, home, now, board, sessions, claimed_sessions, context)),
        ("open PRs", lambda: _open_prs(conn, home, now, board, sessions, claimed_sessions, context)),
        ("idle sessions", lambda: _idle_sessions(home, now, board, sessions, claimed_sessions, context)),
    ]