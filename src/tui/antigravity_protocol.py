"""Display-only projections of ACP advertisements and Antigravity extensions."""
from __future__ import annotations

import re

from .antigravity_events import display_text


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def native_meta(frame: dict) -> dict:
    return _object(_object(frame.get("_meta")).get("antigravity"))


def advertised_extensions(caps: dict) -> tuple[str, ...]:
    """Only flags. These do not describe the session, a tool decision or a completed turn."""
    meta = native_meta(caps)
    flags = (("tier reporting", meta.get("tier")), ("system prompt append", _object(meta.get("systemPrompt")).get("append")),
             ("auto-review", meta.get("autoReview")), ("turn usage", meta.get("turnUsage")))
    return tuple(label for label, flag in flags if flag is True)


def service_tier(tier: object) -> str:
    # Only the short human name in a session payload, not the ID, upgrade URI or capability bit.
    name = _object(tier).get("name")
    if (isinstance(name, str) and re.fullmatch(r"[\w][\w .+()-]{0,63}", name)
            and name == display_text(name, 64)):
        return name.strip()
    return ""


def command_catalog(value: object) -> tuple[list[str], dict[str, str]]:
    """Never turn a cleaned or truncated name into an executable command."""
    commands: dict[str, str] = {}
    for row in value[:512] if isinstance(value, list) else ():
        name = _object(row).get("name")
        if (not isinstance(name, str) or not 0 < len(name) <= 96 or not name.isprintable()
                or "/" in name or any(c.isspace() for c in name) or display_text(name, 96) != name):
            continue
        description = display_text(row.get("description"), 160).strip()
        hint = display_text(_object(row.get("input")).get("hint"), 80).strip()
        detail = " · ".join(part for part in (description, f"Input: {hint}" if hint else "") if part)
        if name in commands and detail != commands[name]:
            detail = ""  # duplicate names with competing suggestions have no reliable hint
        commands[name] = detail
    return list(commands), {name: hint for name, hint in commands.items() if hint}


_REVIEW = {"approved": "approved", "allow": "approved", "denied": "denied", "deny": "denied",
           "escalated": "escalated", "escalate": "escalated", "pending": "pending", "skipped": "skipped"}


def auto_review(*frames: dict) -> str:
    """Closed display vocabulary only. A capability, free-form rationale or title is not a verdict."""
    labels = set()
    for frame in frames:
        raw = native_meta(frame).get("autoReview")
        if isinstance(raw, dict):
            if raw.get("escalated") is True:
                labels.add("escalated")
            values = (raw.get("decision"), raw.get("status"), raw.get("outcome"))
        else:
            values = (raw,)
        for value in values:
            if isinstance(value, str) and len(value) <= 16 and (label := _REVIEW.get(value.lower())):
                labels.add(label)
    return "auto-review: " + labels.pop() if len(labels) == 1 else ""


def limit_hint(error: dict, *, compact: bool, named: bool) -> str:
    """Recognize bounded diagnostics, but never print the peer's text, URLs or error data."""
    data = _object(error.get("data"))
    fields = [error.get("message"), *(data.get(key) for key in ("code", "status", "reason", "type"))]
    clues = [part[:1024].lower().replace("_", " ").replace("-", " ") for part in fields if isinstance(part, str)]
    context = ("context length", "context window", "context limit", "prompt too long", "input token limit",
               "too many input tokens", "maximum input tokens")
    if any(phrase in clue for phrase in context for clue in clues):
        action = "use /compact" if compact else "start a new chat with /new"
        return f"Context limit reached. Shorten the prompt, remove attachments or {action}."
    quota = ("quota exceeded", "quota exhausted", "insufficient quota", "quota limit", "resource exhausted",
             "rate limit", "too many requests", "usage limit reached")
    if (error.get("code") == 429 or data.get("code") == 429
            or any(phrase in clue for phrase in quota for clue in clues)):
        action = "Check this account's quota in Antigravity" if named else "Check /usage quota"
        return f"Quota or rate limit reached. {action} or wait before trying again."
    return ""
