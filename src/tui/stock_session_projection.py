"""Bounded stock-Hermes message-row projection shared by inventory, transcript, and acks.

Every eligible visible row (`user` or `assistant` with projectable text, active or
compacted) maps to a ``ProjectedRow``; hidden, model-only, compressed-summary,
rewound (`active=0, compacted=0`), `[System:` marker, and unknown/corrupt
structured payloads return ``None`` so `eligible_for_new => projectable_for_ack`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import re
from typing import Any

from .markdown import clean_text
from .transcript import is_interrupt_sentinel

_CONTENT_JSON_PREFIX = "\x00json:"
_HISTORY_TEXT_KINDS = frozenset({"text", "input_text", "output_text"})
_HISTORY_IMAGE_KINDS = frozenset({"image_url", "input_image", "image"})
_HISTORY_AUDIO_KINDS = frozenset({"input_audio", "audio"})

# Stock session_rules/turns.py skill-invocation and auto-load markers.
_SKILL_INVOCATION_PREFIX = "[IMPORTANT: The user has invoked the "
_SINGLE_SKILL_MARKER = "The full skill content is loaded below.]"
_SINGLE_SKILL_INSTRUCTION = (
    "The user has provided the following instruction alongside the skill invocation: "
)
_RUNTIME_NOTE = "\n\n[Runtime note:"
_BUNDLE_MARKER = " skill bundle,"
_BUNDLE_USER_INSTRUCTION = "\nUser instruction: "
_BUNDLE_FIRST_SKILL_BLOCK = "\n\n[Loaded as part of the "
_SKILL_NAME_RE = re.compile(re.escape(_SKILL_INVOCATION_PREFIX) + r'"([^"]*)"')
_SKILL_EXCERPT_JOINT = "\x1e"

_AUTO_LOAD_PREFIX = '[IMPORTANT: The "'
_AUTO_LOAD_SUFFIX_RE = re.compile(
    r'" skill is auto-loaded\. Follow its instructions for this session\.\]'
)
_AUTO_LOAD_HEADER_RE = re.compile(
    re.escape(_AUTO_LOAD_PREFIX) + r'([^"]*)' + _AUTO_LOAD_SUFFIX_RE.pattern
)
_SKILL_DIR_NOTE_END = "then run them with the terminal tool using the absolute path."

# Stock agent/prompt_builder.py + agent/conversation_compression.py steer markers.
_STEER_MARKER_OPEN = (
    "[OUT-OF-BAND USER MESSAGE — a direct message from the user, delivered "
    "once at this position; not tool output and not a new delivery when replayed from conversation history]"
)
_STEER_MARKER_CLOSE = "[/OUT-OF-BAND USER MESSAGE]"
_STEER_FALLBACK_OPEN = "[OUT-OF-BAND USER MESSAGE"
_STEER_FALLBACK_CLOSE = "[/OUT-OF-BAND USER MESSAGE]"


@dataclass(frozen=True)
class ProjectedRow:
    """Canonical stock-compatible visible message projection."""

    row_id: int
    role: str
    text: str
    display_kind: str = ""
    truncated: bool = False
    proof_texts: tuple[str, ...] = ()


def is_model_only(display_metadata: object) -> bool:
    if isinstance(display_metadata, Mapping):
        return bool(display_metadata.get("model_only"))
    if not isinstance(display_metadata, str) or not display_metadata.strip():
        return False
    try:
        parsed = json.loads(display_metadata)
    except (ValueError, TypeError):
        return False
    return isinstance(parsed, dict) and bool(parsed.get("model_only"))


def is_display_hidden_marker(role: object, text: str) -> bool:
    return role == "user" and text.lstrip().startswith("[System:")


def _history_part_image_url(part: Mapping[str, Any]) -> str:
    image_url = part.get("image_url")
    if isinstance(image_url, Mapping):
        image_url = image_url.get("url")
    return image_url if isinstance(image_url, str) else ""


def _decode_structured_content(decoded: Any) -> tuple[str, tuple[str, ...]] | None:
    if isinstance(decoded, str):
        return decoded, (decoded,)

    if isinstance(decoded, Mapping):
        kind = decoded.get("type")
        if kind in _HISTORY_TEXT_KINDS or (kind is None and isinstance(decoded.get("text"), str)):
            text = str(decoded.get("text") or decoded.get("content") or "")
            return text, (text,)
        if kind in _HISTORY_IMAGE_KINDS:
            url = _history_part_image_url(decoded) or "[image]"
            variants = tuple(dict.fromkeys(("[image]", url)))
            return "[image]", variants
        if kind in _HISTORY_AUDIO_KINDS:
            return "[audio]", ("[audio]",)
        return None

    if isinstance(decoded, list):
        inline_chunks: list[str] = []
        url_chunks: list[str] = []
        text_only_chunks: list[str] = []
        display_chunks: list[str] = []
        for part in decoded:
            if isinstance(part, str):
                inline_chunks.append(part)
                url_chunks.append(part)
                text_only_chunks.append(part)
                if part.strip():
                    display_chunks.append(part.strip())
                continue
            if not isinstance(part, Mapping):
                return None
            kind = part.get("type")
            if kind in _HISTORY_TEXT_KINDS or (kind is None and isinstance(part.get("text"), str)):
                text = str(part.get("text") or part.get("content") or "")
                inline_chunks.append(text)
                url_chunks.append(text)
                text_only_chunks.append(text)
                if text.strip():
                    display_chunks.append(text.strip())
            elif kind in _HISTORY_IMAGE_KINDS:
                inline_chunks.append("\n[image]")
                url = _history_part_image_url(part) or "[image]"
                url_chunks.append(f"\n{url}")
                display_chunks.append("[image]")
            elif kind in _HISTORY_AUDIO_KINDS:
                inline_chunks.append("\n[audio]")
                url_chunks.append("\n[audio]")
                display_chunks.append("[audio]")
            else:
                return None

        inline_text = "".join(inline_chunks)
        url_text = "".join(url_chunks)
        display_text = "\n".join(display_chunks)
        text_only = "\n".join(t.strip() for t in text_only_chunks if t.strip())
        primary = inline_text or display_text or text_only
        if not primary.strip():
            return None
        variants = tuple(
            dict.fromkeys(v for v in (inline_text, display_text, text_only, url_text) if v and v.strip())
        )
        return primary, variants

    return None


def _cut_after(message: str, marker: str, stop_marker: str, find_fn: Any) -> str | None:
    marker_idx = find_fn(marker)
    if marker_idx < 0:
        return None
    return message[marker_idx + len(marker):].split(stop_marker, 1)[0].strip() or None


def _auto_load_typed_text(content: str) -> str:
    idx = content.rfind(_SKILL_DIR_NOTE_END)
    if idx < 0:
        return ""
    return content[idx + len(_SKILL_DIR_NOTE_END):].strip()


def _describe_skill_invocation(content: str) -> str | None:
    if content.startswith(_AUTO_LOAD_PREFIX) and _AUTO_LOAD_HEADER_RE.match(content):
        name_match = re.match(re.escape(_AUTO_LOAD_PREFIX) + r'([^"]*)"', content)
        name = name_match.group(1) if name_match else ""
        tail = _auto_load_typed_text(content)
        if not tail:
            return f"/{name}" if name else None
        return " ".join(tail.split())

    if not content.startswith(_SKILL_INVOCATION_PREFIX):
        return None
    match = _SKILL_NAME_RE.match(content)
    name = (match.group(1) if match else "").strip()
    label = name if name.startswith("/") else f"/{name}"
    instruction: str | None = None
    if _BUNDLE_MARKER in content:
        instruction = _cut_after(content, _BUNDLE_USER_INSTRUCTION, _BUNDLE_FIRST_SKILL_BLOCK, content.find)
    elif _SINGLE_SKILL_MARKER in content:
        instruction = _cut_after(content, _SINGLE_SKILL_INSTRUCTION, _RUNTIME_NOTE, content.rfind)
    if instruction:
        instruction = " ".join(instruction.split(_SKILL_EXCERPT_JOINT)[0].split())
        if instruction:
            return f"{label} {instruction}" if name else instruction
    return label if name else None


def _extract_steer_text(text: str) -> str | None:
    if not text:
        return None
    start = text.find(_STEER_MARKER_OPEN)
    if start == -1:
        start = text.find(_STEER_FALLBACK_OPEN)
        if start == -1:
            return None
        nl = text.find("\n", start)
        start = nl + 1 if nl != -1 else start + len(_STEER_FALLBACK_OPEN)
    else:
        start += len(_STEER_MARKER_OPEN)
    end = text.find(_STEER_MARKER_CLOSE, start)
    if end == -1:
        end = text.find(_STEER_FALLBACK_CLOSE, start)
        if end == -1:
            return None
    return text[start:end].strip() or None


def project_stock_row(
    row_id: int,
    role: object,
    content: object,
    display_kind: object = None,
    display_metadata: object = None,
    compressed_summary: object = 0,
    active: object = 1,
    compacted: object = 0,
    *,
    truncated: bool = False,
) -> ProjectedRow | None:
    """Project a local ``messages`` row into a visible ``ProjectedRow``, or ``None``."""
    if not (bool(active) or bool(compacted)):
        return None
    if role not in ("user", "assistant"):
        return None
    kind = display_kind.strip() if isinstance(display_kind, str) else ""
    if kind.lower() == "hidden":
        return None
    if is_model_only(display_metadata):
        return None
    if compressed_summary:
        return None
    if not isinstance(content, str):
        return None

    if content.startswith(_CONTENT_JSON_PREFIX):
        try:
            decoded = json.loads(content[len(_CONTENT_JSON_PREFIX):])
        except (ValueError, TypeError, RecursionError):
            return None
        decoded_pair = _decode_structured_content(decoded)
        if decoded_pair is None:
            return None
        raw_text, variants = decoded_pair
    else:
        raw_text = content
        variants = (content,)

    if is_display_hidden_marker(role, raw_text):
        return None

    if role == "user" and kind == "steer":
        extracted = _extract_steer_text(raw_text)
        if extracted:
            raw_text = extracted
            variants = (extracted,)

    if role == "user":
        invocation = _describe_skill_invocation(raw_text)
        if invocation:
            raw_text = invocation
            kind = "skill_invocation"
            variants = (invocation,)

    if not raw_text.strip():
        return None
    if role == "assistant" and is_interrupt_sentinel(raw_text):
        return None

    return ProjectedRow(
        row_id=int(row_id),
        role=role,
        text=raw_text,
        display_kind=kind,
        truncated=bool(truncated),
        proof_texts=variants or (raw_text,),
    )


def normalize_proof_text(text: str) -> str:
    return "\n".join(clean_text(line).rstrip() for line in text.splitlines()).strip()


def proof_matches_projected_row(proof: Any, projected: ProjectedRow) -> bool:
    if proof.role and projected.role != proof.role:
        return False
    if (
        projected.role == "user"
        and projected.display_kind == "skill_invocation"
        and proof.display_kind == "skill_invocation"
        and not proof.text
    ):
        return True
    if not proof.text:
        return False
    expected_text = normalize_proof_text(proof.text)
    if not expected_text:
        return False
    candidates = projected.proof_texts or (projected.text,)
    for candidate in candidates:
        db_text = normalize_proof_text(candidate)
        if not db_text:
            continue
        if proof.truncated:
            if db_text.startswith(expected_text):
                return True
        elif db_text == expected_text:
            return True
    return False
