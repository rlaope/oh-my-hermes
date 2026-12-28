"""Closed UTF-8 companion resources: a separate kind, never imports/execution."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
from importlib.resources import files
import json
from pathlib import Path
import re


@dataclass(frozen=True)
class SkillSupportTemplate:
    skill_name: str
    relative_path: str
    content: str
    kind: str = "support"


_SUPPORT_COMPONENT = re.compile(r"[A-Za-z0-9._-]+")
_SUPPORT_SUFFIXES = (".md", ".json", ".html", ".css", ".js", ".mjs", ".py", ".swift", ".sh")
_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(1, 10))}
)


def validate_support_path(relative: str) -> str:
    if not isinstance(relative, str) or len(relative) > 240:
        raise ValueError("invalid support path")
    parts = relative.split("/")
    if len(parts) < 2 or parts[0] != "toolkit":
        raise ValueError("support must be under toolkit/")
    for part in parts:
        if not _SUPPORT_COMPONENT.fullmatch(part) or part in (".", "..") or part.endswith(".") or part.partition(".")[0].upper() in _WINDOWS_RESERVED:
            raise ValueError(f"unsafe support path: {relative!r}")
    name = parts[-1]
    # Leading dots have version-specific pathlib suffix rules.
    if name.startswith("."):
        name = Path(name).suffix
    if name != "LICENSE.upstream" and not name.endswith(_SUPPORT_SUFFIXES):
        raise ValueError("support is restricted to declared UTF-8 text types")
    return relative


def validate_support_templates(templates):
    seen = set()
    for template in templates:
        validate_support_path(template.relative_path)
        if not re.fullmatch(r"[a-z][a-z0-9-]*", template.skill_name) or template.kind != "support":
            raise ValueError("invalid support identity/kind")
        key = (template.skill_name.casefold(), template.relative_path.casefold())
        if key in seen:
            raise ValueError("duplicate/casefold support collision")
        seen.add(key)
        if not isinstance(template.content, str) or "\x00" in template.content or len(template.content.encode("utf-8")) > 1_048_576:
            raise ValueError("support content must be bounded UTF-8 text without NUL")
    return templates


def checked_support_path(root: Path, relative: str) -> Path:
    validate_support_path(relative)
    root = root.absolute()
    candidate = root / relative
    # The root's own parent and every component below it, as the Agent Skills
    # writer checks; the user's layout above that is theirs.
    parents = candidate.parents[:len(relative.split("/"))]
    for path in (root.parent, root, *parents, candidate):
        if path.is_symlink():
            raise ValueError(f"support refuses symlink component: {path}")
        if path.exists() and path != candidate and not path.is_dir():
            raise ValueError(f"support parent is not a directory: {path}")
    if candidate.exists() and not candidate.is_file():
        raise ValueError(f"support destination is not a file: {candidate}")
    return candidate


def build_original_toolkit_provenance(
    toolkit_dir: str, resources: tuple[str, ...], *, schema: str, package_files=None
) -> dict[str, object]:
    """Generate hashes for reviewed original resources; this does not write them."""
    root = (package_files or files)("omh.skills").joinpath(toolkit_dir)
    entries = {}
    for relative in resources:
        if relative == "upstream-manifest.json":
            continue
        sha256 = hashlib.sha256(root.joinpath(relative).read_bytes()).hexdigest()
        entries[relative] = {
            "local_sha256": sha256,
            "source_sha256": sha256,
            "source_path": f"src/skills/{toolkit_dir}/{relative}",
            "classification": "original_omh",
            "upstream": [],
            "license": "MIT",
            "copyright": "Copyright (c) 2026 oh-my-hermes contributors",
            "modification_notice": "Original OMH helper, synthetic example or guidance; no upstream source copied.",
        }
    return {
        "schema": schema,
        "repository": "https://github.com/rlaope/oh-my-hermes",
        "revision": None,
        "revision_note": "Original uncommitted resources identified by content hashes; not attributed to an upstream revision.",
        "license": "MIT",
        "self_hash": "excluded; outer distribution inventories hash this manifest",
        "files": entries,
    }


def load_toolkit_support_templates(
    skill_name: str,
    toolkit_dir: str,
    resources: tuple[str, ...],
    *,
    label: str,
    prefix: str = "toolkit/",
    normalize_crlf: bool = False,
    provenance_schema: str | None = None,
    provenance_label: str | None = None,
    package_files=None,
) -> list[SkillSupportTemplate]:
    root = (package_files or files)("omh.skills").joinpath(toolkit_dir)
    texts: dict[str, str] = {}
    for relative in resources:
        with root.joinpath(relative).open("rb") as stream:
            raw = stream.read(1_048_577)
        if len(raw) > 1_048_576:
            raise ValueError(f"{label} toolkit resource exceeds size limit")
        text = raw.decode("utf-8")
        texts[relative] = text.replace("\r\n", "\n") if normalize_crlf else text
    if provenance_schema is not None:
        plabel = provenance_label or label
        provenance = json.loads(texts["upstream-manifest.json"])
        expected = set(resources) - {"upstream-manifest.json"}
        if (
            not isinstance(provenance, dict)
            or provenance.get("schema") != provenance_schema
            or not isinstance(provenance.get("files"), dict)
            or set(provenance["files"]) != expected
        ):
            raise ValueError(f"invalid closed {plabel} provenance inventory")
        for relative in expected:
            entry = provenance["files"][relative]
            if (
                not isinstance(entry, dict)
                or hashlib.sha256(texts[relative].encode("utf-8")).hexdigest() != entry.get("local_sha256")
            ):
                raise ValueError(f"{plabel} provenance digest mismatch: {relative}")
    return validate_support_templates(
        [SkillSupportTemplate(skill_name, prefix + relative, texts[relative]) for relative in resources]
    )


def builtin_skill_support_templates():
    from .show_reel_support import show_reel_support_templates
    from .geospatial_analysis_skill import geospatial_analysis_support_templates
    from .sprite_forge_skill import sprite_forge_support_templates
    from .biomedical_evidence_skill import biomedical_evidence_support_templates
    from .molecular_docking_skill import molecular_docking_support_templates
    from .ai_job_search_skill import ai_job_search_support_templates
    from .frontend_support import frontend_toolkit_support_templates
    from .channel_watch_support import channel_watch_support_templates
    from .verification_gate_support import verification_gate_support_templates
    from .pr_watch_support import pr_watch_support_templates
    from .monitor_watch_support import monitor_watch_support_templates
    from .data_share_review_support import data_share_review_support_templates
    from .commit_pr_authoring_support import commit_pr_authoring_support_templates
    from .inference_serving_support import inference_serving_support_templates
    from .heretic_support import heretic_support_templates

    return validate_support_templates([
        *show_reel_support_templates(),
        *geospatial_analysis_support_templates(),
        *sprite_forge_support_templates(),
        *biomedical_evidence_support_templates(),
        *molecular_docking_support_templates(),
        *ai_job_search_support_templates(),
        *frontend_toolkit_support_templates(),
        *channel_watch_support_templates(),
        *verification_gate_support_templates(),
        *pr_watch_support_templates(),
        *monitor_watch_support_templates(),
        *data_share_review_support_templates(),
        *commit_pr_authoring_support_templates(),
        *inference_serving_support_templates(),
        *heretic_support_templates(),
    ])


@lru_cache(maxsize=1)
def builtin_support_owners():
    """Finite reviewed owners, derived from the authoritative support inventory."""
    return frozenset(t.skill_name for t in builtin_skill_support_templates())

def agent_skill_support_templates():
    from dataclasses import replace
    from .catalog import omh_skill_display_name
    from .catalog_portable import PORTABLE_SUPPORT_PATHS

    return [replace(t, skill_name=omh_skill_display_name(t.skill_name)) for t in builtin_skill_support_templates()
            if f"{t.skill_name}/{t.relative_path}" in PORTABLE_SUPPORT_PATHS]
