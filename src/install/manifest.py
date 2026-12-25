from __future__ import annotations

from ..skill_pack import builtin_skill_templates
from ..skills.catalog import omh_skill_display_name, omh_skill_install_path

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any

from ..version import __version__
from ..hashutil import sha256_file
from ..local_store import atomic_write_json, read_json_object, utc_now
from .guidance_projection import catalog_revision


@dataclass(frozen=True)
class SkillRecord:
    name: str
    path: str
    sha256: str
    source: str


def new_manifest(source: str, skills_dir: Path, records: list[SkillRecord]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "package": "oh-my-hermes",
        "version": __version__,
        "source": source,
        "installed_at": utc_now(),
        "skills_dir": str(skills_dir),
        # What the projection was rendered from, not just which release wrote
        # it. A version string cannot distinguish two builds of the same
        # release with different catalog data, and per-file checksums detect
        # drift without naming what drifted. See `install.guidance_projection`.
        "catalog_revision": catalog_revision(),
        "skills": [record.__dict__ for record in sorted(records, key=lambda item: item.name)],
    }


def read_manifest(path: Path) -> dict[str, Any] | None:
    return read_json_object(path)


def write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    atomic_write_json(path, manifest)


# The category directory `omh ops rules-import` writes under the skills dir.
# The managed manifest must not record it: recording would mark every imported
# skill as a managed artifact, and the next update's orphan pruning (imported
# names are never in the catalog) would delete what the user just imported.
# Provenance for these lives in the separate skills-import manifest instead.
IMPORTED_SKILLS_DIR_NAME = "imported"


def _scan_skill_files(skills_dir: Path) -> list[tuple[Path, str]]:
    """Fast `os.scandir` walk for `SKILL.md` files, skipping the top-level `imported` directory."""
    found: list[tuple[Path, str]] = []

    def walk(directory: Path, rel_prefix: str, *, is_root: bool) -> None:
        try:
            with os.scandir(directory) as entries:
                items = list(entries)
        except OSError:
            return
        for entry in items:
            name = entry.name
            if is_root and name == IMPORTED_SKILLS_DIR_NAME:
                continue
            rel = f"{rel_prefix}/{name}" if rel_prefix else name
            if entry.is_dir(follow_symlinks=True):
                walk(Path(entry.path), rel, is_root=False)
            elif name == "SKILL.md" and entry.is_file(follow_symlinks=True):
                found.append((Path(entry.path), rel))

    walk(skills_dir, "", is_root=True)
    found.sort(key=lambda item: item[1])
    return found


def skill_records(
    skills_dir: Path,
    source: str,
    *,
    templates: Iterable[Any] | None = None,
    known_hashes: Mapping[str, str] | None = None,
    digest_cache: dict[Path, str] | None = None,
) -> list[SkillRecord]:
    records: list[SkillRecord] = []
    if not skills_dir.exists():
        return records
    catalog_templates = list(builtin_skill_templates() if templates is None else templates)
    # `name` stays canonical and `path` carries the real directory. The two
    # diverged when installs moved to display-labelled directories, and callers
    # compare `name` against the catalog (CORE_PROFILE_SKILLS, capability ids),
    # so recording the label there made every lookup miss.
    canonical_by_directory = {
        omh_skill_display_name(template.name): template.name for template in catalog_templates
    }
    # A directory that is spelled in another letter case than the one an
    # install renders, yet IS that directory (a case-insensitive filesystem,
    # after someone renamed it), is recorded as the skill it holds, at the
    # path the install renders. Recorded by its on-disk spelling it became a
    # skill the catalog does not ship, and the orphan pruner deleted the
    # directory the same install had just rendered into.
    render_by_folded_path = {
        omh_skill_install_path(template.name).casefold(): (template.name, omh_skill_install_path(template.name))
        for template in catalog_templates
    }
    hashes = known_hashes or {}
    for skill_file, rel_posix in _scan_skill_files(skills_dir):
        directory = skill_file.parent.name
        parent_posix = rel_posix.rsplit("/", 1)[0] if "/" in rel_posix else ""
        name, path = canonical_by_directory.get(directory, directory), rel_posix
        rendered = render_by_folded_path.get(parent_posix.casefold())
        if (
            rendered is not None
            and parent_posix != rendered[1]
            and same_directory(skills_dir / rendered[1], skill_file.parent)
        ):
            name, path = rendered[0], f"{rendered[1]}/SKILL.md"
        digest = hashes.get(path)
        if digest is None:
            if digest_cache is not None:
                digest = digest_cache.get(skill_file)
                if digest is None:
                    digest = sha256_file(skill_file)
                    digest_cache[skill_file] = digest
            else:
                digest = sha256_file(skill_file)
        records.append(SkillRecord(name=name, path=path, sha256=digest, source=source))
    return records


def same_directory(first: Path, second: Path) -> bool:
    """Whether two paths are one directory on disk, however each is spelled; False when either cannot be read."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def local_modifications(
    manifest: dict[str, Any] | None,
    skills_dir: Path,
    *,
    incoming: dict[str, str] | None = None,
    digest_cache: dict[Path, str] | None = None,
) -> list[str]:
    """Managed files whose bytes differ from what the manifest recorded.

    `incoming` maps a SKILL.md record path to the sha256 of the bytes the
    install about to run writes there. A file already holding exactly those
    bytes loses nothing to the install, so it is not a modification even when
    an older release recorded another hash (#2300). Support files keep the
    manifest-only rule.
    """
    if not manifest:
        return []
    incoming = incoming or {}
    modified: list[str] = []
    for record in manifest.get("skills", []):
        rel = record.get("path")
        expected = record.get("sha256")
        if not rel or not expected:
            continue
        path = skills_dir / rel
        if not path.exists():
            modified.append(str(rel))
            continue
        if digest_cache is not None and path in digest_cache:
            observed = digest_cache[path]
        else:
            observed = sha256_file(path)
            if digest_cache is not None:
                digest_cache[path] = observed
        if observed != expected and observed != incoming.get(str(rel)):
            modified.append(str(rel))
    from .support_materialization import support_records, support_path

    for relative, expected in support_records(manifest).items():
        path = support_path(skills_dir, relative)
        # Missing support is safe repair, not user-authored modification.
        if path.is_file():
            if digest_cache is not None and path in digest_cache:
                observed = digest_cache[path]
            else:
                observed = sha256_file(path)
                if digest_cache is not None:
                    digest_cache[path] = observed
            if observed != expected:
                modified.append(relative)
    return modified
