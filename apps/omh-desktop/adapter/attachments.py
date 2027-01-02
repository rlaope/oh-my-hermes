"""Preflight files explicitly selected in the native host. Hermes owns staging and expansion."""

from __future__ import annotations

import codecs
import os
from pathlib import Path
import re
import stat
import sys

MAX_FILE = 20 * 1024 * 1024
MAX_TOTAL = 2 * MAX_FILE
MAX_VIDEO = 512 * 1024 * 1024
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
VIDEOS = {".mp4", ".mov", ".webm", ".m4v"}
_OFFICE = {".docx", ".xlsx", ".pptx"}
_TEXT = frozenset("""
.txt .md .markdown .mdx .rst .csv .tsv .json .jsonl .ndjson .yaml .yml .toml .ini .xml .html .htm
.css .scss .sass .less .svg .ts .tsx .js .jsx .mjs .cjs .py .pyi .rs .go .java .kt .kts .swift
.m .mm .c .h .cpp .cc .hpp .cs .rb .php .lua .dart .scala .r .sql .sh .zsh .bash .fish .ps1
.log .diff .patch .tex .srt .vtt .graphql .gql .vue .svelte .ipynb .properties
""".split())
_PRIVATE_DIRS = {
    ".aws", ".azure", ".codex", ".git", ".gnupg", ".hermes", ".kube", ".omh", ".ssh", ".docker",
    "keychains", "keychain", "credentials", "secrets",
}
_PRIVATE_NAME = re.compile(r"(?:^|[._-])(?:id_rsa|id_ed25519|credentials?|secrets?|passwords?|tokens?|"
                           r"api[_-]?keys?|auth|private[_-]?key|env)(?:[._-]|$)", re.I)
_CREDENTIAL = re.compile(rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|\b(?:sk-(?:proj-)?|gh[pousr]_|"
                         rb"github_pat_|xox[baprs]-)[A-Za-z0-9_-]{24,}|\bAKIA[A-Z0-9]{16}\b")
_UNSUPPORTED = "Choose a supported image, PDF, Office document, audio or video file, or UTF-8 text file."
_SENSITIVE = "Private files, credentials and key material cannot be attached."


def _local(path: Path) -> Path:
    if not path.is_absolute() or ".." in path.parts or path.name.startswith("."):
        raise ValueError("Choose a visible local file.")
    if (_PRIVATE_NAME.search(path.name) or any(part.casefold() in _PRIVATE_DIRS for part in path.parts)
            or any(ord(c) < 32 or c in "$\x7f" for c in str(path)) or "\\ " in str(path)):
        raise ValueError(_SENSITIVE)
    # Finder and tempfile can return either spelling of these macOS system aliases.
    if sys.platform == "darwin" and path.parts[1:2] in (("var",), ("tmp",)):
        path = Path("/private", *path.parts[1:])
    resolved = path.resolve(strict=True)
    if sys.platform == "win32":
        if any(p.is_symlink() for p in (path, *path.parents)):
            raise ValueError("Select regular files without symbolic links.")
        same = (os.path.normcase(str(resolved)) == os.path.normcase(str(path))
                or resolved.samefile(path))
        if not same or not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("Select regular files without symbolic links.")
        return resolved
    if resolved != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Select regular files without symbolic links.")
    return path


def _check_contents(path: Path) -> None:
    suffix = path.suffix.lower()
    with path.open("rb") as stream:
        head = stream.read(16)
        if (suffix == ".png" and head.startswith(b"\x89PNG\r\n\x1a\n")
                or suffix in {".jpg", ".jpeg"} and head.startswith(b"\xff\xd8\xff")
                or suffix == ".gif" and head.startswith((b"GIF87a", b"GIF89a"))
                or suffix == ".webp" and head.startswith(b"RIFF") and head[8:12] == b"WEBP"):
            return
        if suffix in _TEXT or path.name.casefold() in {"readme", "makefile", "dockerfile", "license"}:
            decoder = codecs.getincrementaldecoder("utf-8")()
            stream.seek(0)
            previous = b""
            remaining = MAX_FILE
            while chunk := stream.read(min(remaining + 1, 65536)):
                remaining -= len(chunk)
                if remaining < 0 or b"\0" in chunk:
                    raise ValueError(_UNSUPPORTED)
                decoder.decode(chunk)
                if _CREDENTIAL.search(previous + chunk):
                    raise ValueError(_SENSITIVE)
                previous = chunk[-128:]
            decoder.decode(b"", final=True)
            return
        if suffix == ".pdf" and head.startswith(b"%PDF-"):
            return
        if suffix in _OFFICE and head.startswith(b"PK\x03\x04"):
            return
        if suffix in (".mp4", ".mov", ".m4v", ".m4a") and head[4:8] == b"ftyp":
            return
        if suffix == ".webm" and head.startswith(b"\x1a\x45\xdf\xa3"):
            return
        if suffix == ".wav" and head.startswith(b"RIFF") and head[8:12] == b"WAVE":
            return
        if suffix == ".mp3" and (head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
            return
    raise ValueError(_UNSUPPORTED)


def preflight(paths) -> list[Path]:
    if not isinstance(paths, list) or len(paths) > 12:
        raise ValueError("Attach up to 12 files.")
    accepted = []
    total = 0
    try:
        for raw in paths:
            if not isinstance(raw, str) or not raw or "\0" in raw or len(raw) > 4096:
                raise ValueError("Select a local file.")
            path = _local(Path(raw))
            size = path.stat().st_size
            total += size
            if not size or size > MAX_FILE or total > MAX_TOTAL:
                raise ValueError("Choose nonempty files up to 20 MiB each and 40 MiB combined.")
            if path in accepted:
                raise ValueError("Remove duplicate attachments.")
            accepted.append(path)
        # Hermes checks the image queue separately from @file documents at admission.
        if sum(path.suffix.lower() in IMAGES for path in accepted) > 10:
            raise ValueError("Attach up to 10 images per message.")
        for path in accepted:
            _check_contents(path)
    except UnicodeError:
        raise ValueError(_UNSUPPORTED) from None
    except (OSError, RuntimeError):
        raise ValueError("Could not open an attachment. Check that it is still available.") from None
    return accepted


def file_reference(receipt) -> str:
    """Only one reference, as generated and quoted by the installed Hermes gateway."""
    if isinstance(receipt, dict) and receipt.get("attached") is True:
        ref = receipt.get("ref_text")
        target = receipt.get("ref_path")
        if (isinstance(target, str) and 0 < len(target) <= 4096
                and not any(ord(c) < 32 for c in target)):
            for quote in ("", "`", "'", '"'):
                if not quote and any(c.isspace() for c in target) or quote and quote in target:
                    continue
                if ref == f"@file:{quote}{target}{quote}":
                    return ref
    raise ValueError("Hermes did not confirm this file. No message was sent.")
