"""Prepare a wrapper session through the regular plan, executor and handoff APIs."""

from __future__ import annotations

from omh.wrapper_sessions import (
    create_or_resume_wrapper_session,
    prepare_wrapper_session_handoff,
    record_plan_decision,
    select_wrapper_session_executor,
)


def prepare_session(paths, message: str, executor: str, *, source: str = "discord") -> tuple[str, dict]:
    started = create_or_resume_wrapper_session(paths, message, source=source)
    session_id = str(started["session"]["session_id"])
    record_plan_decision(paths, session_id, "accept")
    select_wrapper_session_executor(paths, session_id, executor)
    prepared = prepare_wrapper_session_handoff(paths, session_id, message)
    return session_id, prepared
