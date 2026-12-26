"""Localized end-of-run summary from observed host accounting.

The owner's contract for a finished ultrawork run is a closing block like::

    소요 시간: 2,741초
    토큰 사용량: 4,849,639
    사용 모델: gpt-5.6-sol, glm-5.2-ultrafast

with the numbers coming from Hermes' own session accounting in
``state.db`` — never estimated by the model, which cannot know its own
token usage. The tool reads the calling session's row plus its
``delegate_task`` children (one level, matched via ``parent_session_id``)
read-only, and renders the lines in the requested language.

The payload also carries ``cost_receipt`` (``cost_receipt.py``), the answer to
"how much did this work cost?": a wider scope (compression continuations,
nested delegates, fanout units) with observed cost kept apart from unpriced
usage and missing records.
"""
from __future__ import annotations

from .. import runtime_paths

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .. import dag_run
from ..host_observation import OBSERVATION_SCHEMA, attach_public_observation, observe_plugin_tool_call
from ..cost_receipt import build_cost_receipt
from ..delegation_graph import ROUTE_TASKS, closing_usage, graph_segments, run_usage_text
from ..delegation_ledger import read_ledger
from ..sqlite_readonly import connect_readonly

RUN_SUMMARY_CLAIM_BOUNDARY = (
    "Observed host accounting from state.db (session row plus direct "
    "delegate_task children). Token totals are input+output tokens as Hermes "
    "recorded them; this is not billing-exact provider evidence."
)

# Labels only — numbers are always rendered with thousands separators. The
# elapsed placeholder carries its own unit suffix (see _ELAPSED_UNITS) so an
# unmeasured elapsed time can render the bare word "unknown" instead of
# "unknowns" / "unknown초".
_SUMMARY_LABELS: dict[str, tuple[str, str, str]] = {
    "en": ("Elapsed time: {elapsed}", "Tokens used: {tokens}", "Models used: {models}"),
    "ko": ("소요 시간: {elapsed}", "토큰 사용량: {tokens}", "사용 모델: {models}"),
    "ja": ("所要時間: {elapsed}", "トークン使用量: {tokens}", "使用モデル: {models}"),
    "zh": ("耗时: {elapsed}", "Token 使用量: {tokens}", "使用模型: {models}"),
}

_MODEL_LABELS = {
    "en": {"main": "Main models", "auxiliary": "Auxiliary models",
           "unknown": "Models used (role unknown)", "session_bound": "Session models (usage unknown)"},
    "ko": {"main": "주 모델", "auxiliary": "보조 모델",
           "unknown": "사용 모델(역할 미상)", "session_bound": "세션 모델(사용 여부 미상)"},
    "ja": {"main": "メインモデル", "auxiliary": "補助モデル",
           "unknown": "使用モデル（役割不明）", "session_bound": "セッションモデル（使用状況不明）"},
    "zh": {"main": "主模型", "auxiliary": "辅助模型",
           "unknown": "使用模型（用途未知）", "session_bound": "会话模型（使用情况未知）"},
}

# Unit suffix appended to a *measured* elapsed value only. Left in English
# ("unknown") when the value is unmeasured, matching the sentinel word used
# elsewhere in OMH's status renderers (e.g. `src/coding/status_board.py`).
_ELAPSED_UNITS: dict[str, str] = {"en": "s", "ko": "초", "ja": "秒", "zh": "秒"}
# The closing line of a conversation whose newest dag-ulw run is finished: its goal verdict (`dag_run.shown_verdict`),
# the English word in every language, as `unknown` is.
_GOAL_LABELS: dict[str, str] = {
    "en": "Goal check (DAG {run}): {verdict}", "ko": "목표 검증 (DAG {run}): {verdict}",
    "ja": "目標の検証 (DAG {run}): {verdict}", "zh": "目标验证 (DAG {run}): {verdict}",
}
# The line before it: what the run's children used, as Hermes recorded it (`delegation_graph.run_usage_text`).
_DAG_USAGE_LABELS: dict[str, str] = {
    "en": "DAG usage ({run}): {figures}", "ko": "DAG 사용량 ({run}): {figures}",
    "ja": "DAG の使用量 ({run}): {figures}", "zh": "DAG 用量 ({run}): {figures}",
}
# The cache line after the tokens line: the share of input read from the prompt cache. Percent is an integer, tokens
# are the cache-read count, rendered with thousands separators like every other number here.
_CACHE_LABELS: dict[str, str] = {
    "en": "Prompt cache: {percent}% of input read from cache ({tokens} tokens)",
    "ko": "프롬프트 캐시: 입력의 {percent}%를 캐시에서 읽음 ({tokens} 토큰)",
    "ja": "プロンプトキャッシュ: 入力の{percent}%をキャッシュから読み込み ({tokens} トークン)",
    "zh": "提示缓存: 输入的{percent}%从缓存读取 ({tokens} Token)",
}
_ELAPSED_UNKNOWN: str = "unknown"

OMH_RUN_SUMMARY_SCHEMA = {
    "name": "omh_run_summary",
    "description": (
        "Run summary and cost receipt from Hermes' own accounting. Render "
        "the localized end-of-run summary (elapsed seconds and token usage) — "
        "the calling session plus its delegate_task children. Call it once "
        "when a workflow run (e.g. ulw-work) completes, pass the language the "
        "conversation is in, and print summary_text verbatim as the closing "
        "lines. Never estimate these numbers yourself. When the user asks what "
        "this work cost, relay cost_receipt.text: observed cost, unpriced "
        "usage and missing records stay apart."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "language": {
                "type": "string",
                "enum": sorted(_SUMMARY_LABELS),
                "description": (
                    "Language for the summary labels (explicit caller choice; "
                    "defaults to en)."
                ),
            },
            "session_id": {
                "type": "string",
                "description": (
                    "Optional session id override; defaults to the calling "
                    "session the host reports."
                ),
            },
            "hermes_home": {
                "type": "string",
                "description": "Standalone operator use only. Native Hermes calls reject it; omit.",
            },
            "observation": OBSERVATION_SCHEMA,
        },
    },
}


def _default_hermes_home() -> Path:
    return runtime_paths.default_hermes_home()


def _model_usage(connection: sqlite3.Connection, ids: list[str]) -> list[dict[str, str]]:
    """Keep the first occurrence of each model per session and role, across providers and tasks."""
    columns = {row[1] for row in connection.execute('PRAGMA table_info("session_model_usage")')}
    if not {"session_id", "model"} <= columns:
        return []
    task_column = "task" if "task" in columns else "NULL"
    status_column = "cost_status" if "cost_status" in columns else "NULL"
    order = "first_seen, " if "first_seen" in columns else ""
    marks = ",".join("?" for _ in ids)
    seen: set[tuple[str, str, str]] = set()
    usage = []
    for sid, model, task, cost_status in connection.execute(
        f"SELECT session_id, model, {task_column}, {status_column} FROM session_model_usage "
        f"WHERE session_id IN ({marks}) ORDER BY {order}session_id, model", ids
    ):
        if not isinstance(model, str) or not model:
            continue
        # Match delegation_graph._auxiliary_usage: per-turn routes count in the session
        # totals, and only the main loop records cost_status. A missing task is not ''.
        if not isinstance(task, str):
            role = "unknown"
        elif not task or task in ROUTE_TASKS or cost_status is not None:
            role = "main"
        else:
            role = "auxiliary"
        key = (sid, model, role)
        if key not in seen:
            seen.add(key)
            usage.append({"session_id": str(sid), "model": model, "role": role})
    return usage


def _rows(
    state_db: Path, session_id: str
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[dict[str, str]]]:
    try:
        connection = connect_readonly(state_db, timeout=0.25)
    except sqlite3.Error:
        return None, [], []
    try:
        connection.row_factory = sqlite3.Row
        columns = (
            "id, model, started_at, ended_at, input_tokens, output_tokens, "
            "cache_read_tokens, reasoning_tokens, api_call_count, "
            "actual_cost_usd, estimated_cost_usd"
        )
        session = connection.execute(
            f"SELECT {columns} FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        children = connection.execute(
            f"SELECT {columns} FROM sessions WHERE parent_session_id = ?", (session_id,)
        ).fetchall()
        try:
            usage = _model_usage(connection, [session_id, *(row["id"] for row in children)])
        except sqlite3.Error:
            usage = []
        return dict(session) if session else None, [dict(row) for row in children], usage
    except sqlite3.Error:
        return None, [], []
    finally:
        connection.close()


def _dag_goal(omh_home: Path, hermes_home: Path, session_id: str) -> tuple[dict[str, Any], str] | None:
    """The conversation's newest dag-ulw run with its goal verdict once it is finished, and what a person reads of it; else None. Read-only.

    The verdict is the record's own (`dag_run.goal_verdict`): the outcomes
    the parent settled and the handoff reads, never the model's words.
    """
    segments = graph_segments(hermes_home, session_id)
    runs = [item for segment in segments for item in dag_run.session_runs(omh_home, segment)]
    if not runs:
        return None
    record = max(runs, key=lambda item: float(item[0].get("updated_at") or 0.0))[0]
    derived = dag_run.derive(record, [], time.time())
    state = dag_run.run_state(record, derived)
    if state not in dag_run.FINISHED_STATES:
        return None
    verdict, reasons = dag_run.goal_verdict(record, derived)
    view = dag_run.criteria_view(record, derived)
    goal = {"run": record["run"], "name": record["name"], "state": state, "verdict": verdict, "reasons": reasons,
            "claim_boundary": dag_run.VERDICT_CLAIM_BOUNDARY}
    children = [child for segment in segments for child in (read_ledger(omh_home, segment) or {}).get("children", [])]
    usage = closing_usage(hermes_home, record, children)
    if usage is not None:
        goal["usage"] = usage
    return goal, " · ".join([dag_run.shown_verdict(verdict, view), *([dag_run.criteria_count(view)] if view else [])])


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _optional_number(value: Any) -> float | None:
    """Like `_number`, but preserves "never recorded" as `None`.

    `started_at` is the one field in this row that can genuinely be absent
    (a session row without a start time was never observed starting).
    Collapsing that into `0.0` — as `_number` deliberately does for token and
    cost columns, which really do default to zero — would make an unmeasured
    elapsed time indistinguishable from a run that took no time at all.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def omh_run_summary_handler(args: dict[str, Any], **kwargs) -> str:
    if error := runtime_paths.tool_home_error(args):
        return json.dumps(error, ensure_ascii=False, sort_keys=True)
    observation = observe_plugin_tool_call("omh_run_summary", args, kwargs)
    language = str(args.get("language", "") or "en").strip().lower()
    if language not in _SUMMARY_LABELS:
        language = "en"
    session_id = str(args.get("session_id", "") or "") or str(kwargs.get("session_id", "") or "")
    home = runtime_paths.plugin_home(args.get("hermes_home"), hermes=True)

    payload: dict[str, Any] = {
        "schema_version": "omh_run_summary/v1",
        "language": language,
        "claim_boundary": RUN_SUMMARY_CLAIM_BOUNDARY,
    }
    if not session_id:
        payload["status"] = "no_session"
        payload["error"] = (
            "the host did not supply a session id and none was passed; "
            "run summaries need the session's accounting row"
        )
        return json.dumps(attach_public_observation(payload, observation), ensure_ascii=False, sort_keys=True)

    # Metadata only; built beside the summary so a cost question and the
    # closing lines read the same accounting.
    payload["cost_receipt"] = build_cost_receipt(
        hermes_home=home,
        omh_home=runtime_paths.plugin_home(args.get("omh_home")),
        session_id=session_id,
    )
    session, children, usage = _rows(home / "state.db", session_id)
    if session is None:
        payload["status"] = "not_observed"
        payload["error"] = f"no session row observed for {session_id!r}"
        return json.dumps(attach_public_observation(payload, observation), ensure_ascii=False, sort_keys=True)

    started = _optional_number(session.get("started_at"))
    ended_raw = _optional_number(session.get("ended_at"))
    ended = ended_raw if ended_raw is not None else time.time()
    # A session row with no recorded start time never observed starting: an
    # honest "unknown" beats a fabricated 0s that would read as a run that
    # took no time at all.
    elapsed: int | None = max(0, int(round(ended - started))) if started is not None else None
    scope = [session, *children]
    input_tokens = int(sum(_number(row.get("input_tokens")) for row in scope))
    output_tokens = int(sum(_number(row.get("output_tokens")) for row in scope))
    cache_read = int(sum(_number(row.get("cache_read_tokens")) for row in scope))
    reasoning = int(sum(_number(row.get("reasoning_tokens")) for row in scope))
    tokens_used = input_tokens + output_tokens
    # Hermes' canonical usage keeps `input_tokens` as the uncached bucket: on the Anthropic shape it is the uncached
    # input reported directly, and on the Codex/Chat shapes the cache buckets are subtracted back out
    # (agent/usage_pricing.py:667-673; CanonicalUsage.prompt_tokens at :77 sums input + cache_read + cache_write).
    # So the prompt total, and the denominator of the cached share, is input + cache_read.
    # The share is taken from the unrounded ratio and rounded half up once per output: rounding the three-decimal
    # field again would print 50.51% as 50% (round-half-even on 50.5). A session whose prompt was read wholly from
    # cache (no uncached input) still shows its line, at 100%.
    prompt_total = input_tokens + cache_read
    # A negative count is malformed accounting: show nothing rather than 101% or a division by zero.
    cache_ratio: float | None = cache_read / prompt_total if cache_read > 0 and input_tokens >= 0 else None
    cache_read_share: float | None = round(cache_ratio, 3) if cache_ratio is not None else None
    cost = sum(
        _number(row.get("actual_cost_usd")) or _number(row.get("estimated_cost_usd"))
        for row in scope
    )
    elapsed_text = f"{elapsed:,}{_ELAPSED_UNITS[language]}" if elapsed is not None else _ELAPSED_UNKNOWN
    elapsed_line, tokens_line, models_line = _SUMMARY_LABELS[language]
    lines = [
        elapsed_line.format(elapsed=elapsed_text),
        tokens_line.format(tokens=f"{tokens_used:,}"),
    ]
    if cache_ratio is not None:
        lines.append(
            _CACHE_LABELS[language].format(
                # Half up in integers: a float 100 * 5750 / 10000 lands a hair under 57.5 and would print 57%.
                percent=(200 * cache_read + prompt_total) // (2 * prompt_total),
                tokens=f"{cache_read:,}",
            )
        )
    # Keep the v1 flat index in first-seen order. Only session counters feed tokens_used.
    labels = _MODEL_LABELS[language]
    if usage:
        models = list(dict.fromkeys(row["model"] for row in usage))
        by_role = {
            role: list(dict.fromkeys(row["model"] for row in usage if row["role"] == role))
            for role in ("main", "auxiliary", "unknown")
        }
        model_scope = "unknown" if by_role["unknown"] else "all_observed"
        if not by_role["auxiliary"] and not by_role["unknown"]:
            lines.append(models_line.format(models=", ".join(models)))
        else:
            for role, names in by_role.items():
                if names:
                    lines.append(f"{labels[role]}: {', '.join(names)}")
    else:
        # A session binding alone does not prove which model served a call.
        models = list(dict.fromkeys(str(row["model"]) for row in scope if row["model"]))
        model_scope = "session_bound" if models else "unknown"
        if models:
            lines.append(f"{labels['session_bound']}: {', '.join(models)}")
    found = _dag_goal(runtime_paths.plugin_home(args.get("omh_home")), home, session_id)
    if found is not None:
        goal, shown = found
        payload["dag_goal"] = goal
        if "usage" in goal:
            lines.append(_DAG_USAGE_LABELS[language].format(run=goal["name"], figures=run_usage_text(goal["usage"])))
        lines.append(_GOAL_LABELS[language].format(run=goal["name"], verdict=shown))
    payload.update(
        {
            "status": "observed",
            "session_id": session_id,
            "elapsed_seconds": elapsed,
            "tokens_used": tokens_used,
            "models_used": models,
            "models_used_scope": model_scope,
            "model_usage": usage,
            "breakdown": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_tokens": cache_read,
                "cache_read_share": cache_read_share,
                "reasoning_tokens": reasoning,
                "api_calls": int(sum(_number(row.get("api_call_count")) for row in scope)),
                "cost_usd": round(cost, 4),
                "subagent_sessions": len(children),
            },
            "summary_text": "\n".join(lines),
        }
    )
    return json.dumps(attach_public_observation(payload, observation), ensure_ascii=False, sort_keys=True)
