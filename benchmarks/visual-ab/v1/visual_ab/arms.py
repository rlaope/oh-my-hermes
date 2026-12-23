"""Turn an arm into a clean skill directory made of committed generated files."""

from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
from typing import Any

from .base import REPO, BenchError, file_digest, safe_relative, tree_digest

PACK_MANIFEST = ".omh-agent-skills-manifest.json"


def _git(root: Path, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    if done.returncode:
        raise BenchError(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return done.stdout


def _copy_ref(ref: str, pack_dir: str, names: list[str], target: Path) -> dict[str, Any]:
    commit = _git(REPO, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    held = {Path(line).name for line in _git(REPO, "ls-tree", "--name-only", commit, f"{pack_dir}/").decode().splitlines()}
    present = [name for name in names if name in held]
    paths = [f"{pack_dir}/{PACK_MANIFEST}", *(f"{pack_dir}/{name}" for name in present)]
    with tarfile.open(fileobj=io.BytesIO(_git(REPO, "archive", commit, *paths))) as archive:
        for member in archive.getmembers():
            relative = Path(member.name).relative_to(pack_dir) if member.name.startswith(f"{pack_dir}/") else None
            if relative is None or not member.isfile():
                continue
            data = archive.extractfile(member)
            assert data is not None
            place = target / relative
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(data.read())
            place.chmod(0o755 if member.mode & 0o100 else 0o644)
    return {"source": "git", "ref": ref, "commit": commit}


def _copy_path(source: Path, pack_dir: str, names: list[str], target: Path) -> dict[str, Any]:
    pack = source / pack_dir if (source / pack_dir).is_dir() else source
    if not (pack / PACK_MANIFEST).is_file():
        raise BenchError(f"{source} holds no generated skill pack ({PACK_MANIFEST} is missing)")
    dirty = _git(pack, "status", "--porcelain", "--", ".").decode().strip()
    if dirty:
        raise BenchError(f"{pack} has uncommitted files; an arm is made of committed files only: {dirty.splitlines()[0]}")
    for name in [PACK_MANIFEST, *(name for name in names if (pack / name).is_dir())]:
        item = pack / name
        if item.is_dir():
            shutil.copytree(item, target / name)
        else:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target / name)
    return {"source": "path", "ref": None, "commit": _git(pack, "rev-parse", "HEAD").decode().strip()}


def materialise(source: str, manifest: dict[str, Any], target: Path) -> dict[str, Any]:
    """Copy the visual skills of `source` (a git ref of this repository, or a path) into `target`.

    Every file is checked against the pack's own digest list, so a hand-edited
    or half-generated pack is refused, and the list itself is not handed to the
    agent. A skill may be absent only when the pack's own list does not have it
    either, which is what a retired skill looks like; the plan names those.
    """
    names = list(manifest["skills"])
    as_path = Path(source).expanduser()
    is_path = as_path.is_dir()
    record = (_copy_path(as_path.resolve(), manifest["pack_dir"], names, target) if is_path
              else _copy_ref(source, manifest["pack_dir"], names, target))
    listed = json.loads((target / PACK_MANIFEST).read_text(encoding="utf-8"))["files"]
    (target / PACK_MANIFEST).unlink()
    present = sorted(path.name for path in target.iterdir() if path.is_dir())
    listed_skills = {name.split("/", 1)[0] for name in listed}
    missing = [name for name in names if name not in present and (name in listed_skills or name in manifest["required_skills"])]
    if missing:
        raise BenchError(f"{source} is incomplete: {', '.join(missing)} is required or in the pack's own list, but its folder is not there")
    held = {path.relative_to(target).as_posix(): path for path in target.rglob("*") if path.is_file()}
    expected = {name: value for name, value in listed.items() if name.split("/", 1)[0] in names}
    if set(held) != set(expected):
        raise BenchError(f"{source}: files differ from the pack's own list: {sorted(set(held) ^ set(expected))[:3]}")
    for name, path in held.items():
        if not safe_relative(name) or file_digest(path) != expected[name]:
            raise BenchError(f"{source}: {name} does not match the pack's own digest; regenerate the pack")
    return {**record, "skills": present, "absent": [name for name in names if name not in present],
            "tree_digest": tree_digest(target)}
