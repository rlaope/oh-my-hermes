"""Remember verified subject approvals without retaining a copy of the fact.

A missing review cannot authorize replay. It also must not undo a newer
decision. A matching local fingerprint can only withhold an earlier value
while the newer record is still present. An interrupted capture has no such
evidence. The key and value contain no cleartext IDs, subjects or content.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from .memory_governance import canonical_payload_digest, stable_artifact_identity
from .memory_recall_support import record_subject
from .awareness_delivery import _awareness_delivery_lock
from .memory_store_io import atomic_write_json, guard_store_write, read_json_object_result, recall_operation_states


_SCHEMA = "project_memory_subject_reviews/v1"
_HEX = re.compile(r"[a-f0-9]{64}")
_FIELDS = ("schema_version", "record_id", "scope", "identity", "perspective", "subject", "approved_at")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def has_subject_review(record: dict[str, Any], reviews: Mapping[str, dict[str, object]] | None) -> bool:
    """Require the exact approved revision, independent of expiry and attention."""
    admission = record.get("admission")
    if not isinstance(admission, dict) or admission.get("state") not in ("approved_manual", "approved_auto_safe"):
        return False
    review_id = admission.get("review_id")
    if not reviews or not isinstance(review_id, str) or not review_id:
        return False
    review = reviews.get(review_id)
    if not isinstance(review, dict) or review.get("review_id") != review_id:
        return False
    if "decision" in review and review["decision"] not in ("approved_manual", "approved_auto_safe"):
        return False
    revision = record.get("revision")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        return False
    try:
        return (
            review.get("artifact_identity") == stable_artifact_identity(record)
            and admission.get("payload_digest") == review.get("payload_digest") == canonical_payload_digest(record)
        )
    except (TypeError, ValueError, RecursionError):
        return False


def _read(path: Path) -> dict[str, list[str]]:
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        return {}
    data, _ = read_json_object_result(path)
    if not data or data.get("schema_version") != _SCHEMA or not isinstance(data.get("records"), dict):
        return {}
    return {
        key: value for key, value in data["records"].items()
        if _HEX.fullmatch(key) and isinstance(value, list) and len(value) == 2
        and all(isinstance(part, str) and _HEX.fullmatch(part) for part in value)
    }


def subject_review_guards(
    home: Path,
    records: Sequence[dict[str, Any]],
    reviews: Mapping[str, dict[str, object]],
    *,
    write_cache: bool,
) -> list[dict[str, Any]]:
    """Return lens-checkable metadata only for previously verified missing reviews.

    Bind the approval timestamp, perspective and subject explicitly. The
    governance digest alone does not cover them. Never infer approval from
    the record, its candidate status, index inventory or another home's file.
    """
    path = home / "memory" / "subject-reviews.json"
    known = None
    updates: dict[str, list[str]] = {}
    guards = []
    for record in records:
        if not record_subject(record):
            continue
        admission = record.get("admission")
        if not isinstance(admission, dict):
            continue
        rid = record.get("record_id")
        review_id = admission.get("review_id")
        if not isinstance(rid, str) or not rid or not isinstance(review_id, str) or not review_id:
            continue
        if known is None:
            known = _read(path)
        key = hashlib.sha256(rid.encode("utf-8", "surrogatepass")).hexdigest()
        previous = known.get(key)
        review = reviews.get(review_id)
        # A matching immutable review was already recorded. The selector
        # still verifies eligibility. This shortcut grants no authority.
        if previous and review and previous[0] == review.get("payload_digest") == admission.get("payload_digest"):
            try:
                if review.get("artifact_identity") == stable_artifact_identity(record):
                    continue
            except (TypeError, ValueError):
                continue
        if not previous and (not write_cache or not review):
            continue
        metadata = {key: record[key] for key in _FIELDS if key in record}
        try:
            digest = canonical_payload_digest(record)
            fingerprint = _digest([metadata, review_id, admission.get("state"), digest])
        except (TypeError, ValueError, RecursionError):
            continue
        if has_subject_review(record, reviews):
            operation = record.get("operation_id")
            if operation and (
                not isinstance(operation, str)
                or recall_operation_states(home, [record]).get(operation) != "completed"
            ):
                continue
            if write_cache:
                updates[key] = [digest, fingerprint]
        elif previous == [digest, fingerprint]:
            guards.append(metadata)
    if updates:
        # Merge under a separate lock. Approval already owns the index lock.
        try:
            guard_store_write(path)
            with _awareness_delivery_lock(path, timeout_seconds=0.1):
                current = _read(path)
                # A later approval may have completed since this scan.
                # Never replace its evidence with an older snapshot.
                for key, value in updates.items():
                    if current.get(key) == (known or {}).get(key):
                        current[key] = value
                atomic_write_json(path, {"schema_version": _SCHEMA, "records": current})
        except OSError:
            # Derived metadata is optional on a read-only or busy store.
            # Never grant a review or disrupt a valid capture when unavailable.
            pass
    return guards
