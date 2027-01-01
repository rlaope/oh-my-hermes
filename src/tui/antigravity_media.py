"""Opt-in local Antigravity attachments. No staging, transport or durable state."""
from __future__ import annotations

from base64 import b64encode
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import islice
import os
from pathlib import Path
import re
import stat

from ..quality import working_tree_fingerprint_windows as windows
from .fuzzy import search_key

MEDIA_LIMIT = 20 * 1024 * 1024
RESOURCE_LIMIT = 4 * 1024 * 1024
_FileInfo = os.stat_result | windows.Metadata
_SKIP = {'node_modules', 'venv', '__pycache__', 'build', 'dist', 'target'}
_TEXT = {
    '.md': 'text/markdown', '.markdown': 'text/markdown', '.py': 'text/x-python',
    '.json': 'application/json', '.yaml': 'application/yaml', '.yml': 'application/yaml',
    '.toml': 'application/toml', '.xml': 'application/xml', '.csv': 'text/csv',
    '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.ts': 'text/typescript',
}
_PLAIN = frozenset('''
    .txt .rst .mdx .tex .tsv .ini .jsonl .jsonc .sql .diff .patch .sh .bash .zsh .fish .ps1 .bat
    .c .h .cc .cpp .cxx .hpp .cs .go .rs .java .kt .kts .swift .m .rb .php .r .lua .scala .dart
    .zig .hs .ex .exs .pyi .jsx .mjs .cjs .tsx .vue .svelte .scss .less .graphql .proto .gradle
'''.split())
_MEDIA = {
    '.pdf': 'application/pdf', '.mp4': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm',
    '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.flac': 'audio/flac', '.m4a': 'audio/mp4',
}
_AUDIO = frozenset(mime for mime in _MEDIA.values() if mime.startswith('audio/'))
_CREDENTIAL = re.compile(
    rb'-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----|\bBearer\s+\S|'
    rb'''(?:(?:api|private|access)[_-]?key|password|passwd|secret|token)["']?\s*[:=]\s*\S|'''
    rb'\b(?:AKIA[A-Z0-9]{16}|(?:gh[oprsu]_|github_pat_|sk-|AIza|ya29\.)[a-z0-9_-]{16,})', re.I,
)
_PRIVATE = re.compile(
    r"(?:^|[._ -])(?:credentials?|creds?|secrets?|passwords?|passwd|tokens?|auth|oauth|vault|"
    r"api[ _-]?keys?|private[ _-]?keys?|service[ _-]?account|kubeconfig|id_(?:rsa|dsa|ecdsa|ed25519)|"
    r"authorized_keys|known_hosts|env|pem|key|p12|pfx|keystore|kdbx)(?:[._ -]|$)", re.I,
)
_PRIVATE_DIRS = {'.git', '.ssh', '.aws', '.gnupg', '.kube', '.gemini', '.omh-antigravity', '.docker'}
_UNSAFE = 'Choose a visible local path without links, private files or parent traversal.'


@dataclass(frozen=True, slots=True)
class Attachment:
    """An in-memory snapshot. Only the caller decides when to form the ACP block."""

    label: str
    mime: str
    uri: str = field(repr=False)
    data: bytes = field(repr=False)

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def kind(self) -> str:
        return 'audio' if self.mime in _AUDIO else 'resource'

    def block(self) -> dict:
        resource = {'uri': self.uri, 'mimeType': self.mime}
        if self.mime in _MEDIA.values():
            encoded = b64encode(self.data).decode('ascii')
            if self.kind == 'audio':
                return {'type': 'audio', 'mimeType': self.mime, 'data': encoded}
            resource['blob'] = encoded
        else:
            resource['text'] = self.data.decode('utf-8')
        return {'type': 'resource', 'resource': resource}


def _mime(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in _PLAIN or path.name.lower() in {'makefile', 'dockerfile', 'readme', 'license'}:
        return 'text/plain'
    return _TEXT.get(ext) or _MEDIA.get(ext)


def _header_matches(mime: str, data: bytes) -> bool:
    # Container signatures, not codecs or decoders. Don't treat every ISO BMFF file as video.
    match mime:
        case 'application/pdf':
            return data.startswith(b'%PDF-')
        case 'audio/wav':
            return data.startswith(b'RIFF') and data[8:12] == b'WAVE'
        case 'audio/mpeg':
            return data.startswith(b'ID3') or (len(data) >= 4 and data[0] == 255 and data[1] & 0xe6 == 0xe2)
        case 'audio/ogg':
            return data.startswith(b'OggS')
        case 'audio/flac':
            return data.startswith(b'fLaC')
        case 'audio/mp4':
            return data[4:12] in (b'ftypM4A ', b'ftypM4B ')
        case 'video/quicktime':
            return data[4:12] == b'ftypqt  ' or data[4:8] == b'moov'
        case 'video/mp4':
            return data[4:8] == b'ftyp' and data[8:12] in (b'isom', b'iso2', b'mp41', b'mp42', b'avc1', b'M4V ')
        case 'video/webm':
            return data.startswith(b'\x1aE\xdf\xa3') and b'webm' in data[:256]
    return False


def _safe_name(name: str) -> bool:
    # Reject ambiguous names rather than presenting a different path to the person.
    return bool(name and name.isprintable() and name == name.strip() and not name.startswith('.')
                and ':' not in name and '\\' not in name and not _PRIVATE.search(name))


def _path(value: str) -> Path:
    if (not isinstance(value, str) or not value or len(value) > 4096 or not value.isprintable()
            or value.startswith(('//', '\\\\'))):
        raise ValueError(_UNSAFE)
    path = Path(value)
    if '..' in path.parts or (path.anchor and not path.is_absolute()):
        raise ValueError(_UNSAFE)
    if path.parts and path.parts[0] == '~':
        path = Path.home().joinpath(*path.parts[1:])
    return path


def _check_root(cwd: Path, root: Path) -> None:
    # A trusted workspace can itself live below a hidden parent. Check every
    # new component of an explicit grant, including absolute paths outside it.
    if (not isinstance(root, Path) or not root.is_absolute() or not _safe_name(root.name)
            or _path(str(root)) != root or root.parts[1] in {'dev', 'proc', 'sys', 'etc'}
            or any(part.casefold() in _PRIVATE_DIRS for part in root.parts)):
        raise ValueError(_UNSAFE)
    for parent in root.parents:
        if cwd.is_relative_to(parent):
            break
        if parent.name and not _safe_name(parent.name):
            raise ValueError(_UNSAFE)


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _windows_directory(path: Path) -> os.stat_result:
    # No directory-relative open; check every component, including junctions.
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or _reparse(info):
            raise ValueError(_UNSAFE)
    return info


@contextmanager
def _directory(path: Path) -> Iterator[int | None]:
    """Pin every directory without following links, including ancestors of a root."""
    if os.name == 'nt':
        _windows_directory(path)
        yield None
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for name in path.parts[1:]:
            previous = fd
            fd = os.open(name, flags, dir_fd=previous)
            os.close(previous)
        yield fd
    finally:
        os.close(fd)


def validate_root(cwd: Path, path: str) -> Path:
    """Validate an explicit extra directory; never change the working directory."""
    _check_root(cwd, cwd)
    root = cwd / _path(path)
    _check_root(cwd, root)
    try:
        if os.name == 'nt':
            # Resolve 8.3 names only after rejecting links in the supplied spelling.
            before = _windows_directory(root)
            expanded = root.resolve(strict=True)
            _check_root(cwd, expanded)
            if (not before.st_ino or not os.path.samestat(before, _windows_directory(expanded))
                    or not os.path.samestat(before, _windows_directory(root))):
                raise ValueError(_UNSAFE)
            return expanded
        with _directory(root):
            return root
    except (OSError, RuntimeError):
        raise ValueError('Choose a readable local directory without links.') from None


def _roots(roots: tuple[Path, ...]) -> tuple[Path, ...]:
    if not isinstance(roots, tuple) or not 1 <= len(roots) <= 16:
        raise ValueError('Choose one to sixteen local workspace directories.')
    for root in roots:
        _check_root(roots[0], root)
    return tuple(dict.fromkeys(roots))


def _label(roots: tuple[Path, ...], root: Path, relative: Path) -> str:
    prefix = f'{roots.index(root) + 1}: {root.name}/' if len(roots) > 1 else ''
    return prefix + relative.as_posix()


def _entry(path: Path) -> _FileInfo:
    with _directory(path.parent) as parent:
        if parent is None:
            # Windows path stat and CRT fstat can disagree on identity and timestamps.
            # Use the same no-follow handle API for the named file and the data fd.
            return windows.stat(os.fsencode(path))
        return os.stat(path.name, dir_fd=parent, follow_symlinks=False)


def _limit(mime: str) -> int:
    return MEDIA_LIMIT if mime in _AUDIO else RESOURCE_LIMIT


def _eligible(info: _FileInfo, limit: int) -> bool:
    links = info.links if isinstance(info, windows.Metadata) else info.st_nlink
    return stat.S_ISREG(info.st_mode) and not _reparse(info) and links == 1 and 0 < info.st_size <= limit


def _files(root: Path, root_count: int) -> Iterator[Path]:
    # Charge all entries (including rejected names) before filtering. Split
    # the budget so a large first workspace cannot starve the others.
    remaining = 4096 // root_count
    pending = deque([(root, 0)])
    for _ in range(128 // root_count):
        if not pending or not remaining:
            break
        directory, depth = pending.popleft()
        try:
            with _directory(directory) as fd, os.scandir(directory if fd is None else fd) as entries:
                for entry in islice(entries, remaining):
                    remaining -= 1
                    if not _safe_name(entry.name):
                        continue
                    path = directory / entry.name
                    try:
                        # Windows DirEntry.stat does not supply a usable link count.
                        info = path.lstat() if fd is None else entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(info.st_mode) and not _reparse(info):
                        if depth < 8 and entry.name.casefold() not in _SKIP:
                            pending.append((path, depth + 1))
                    elif (mime := _mime(path)) and _eligible(info, _limit(mime)):
                        yield path
        except (OSError, ValueError):
            continue  # A stale or unavailable directory is not a reason to follow another path.


def candidates(roots: tuple[Path, ...], query: str) -> list[tuple[str, str]]:
    """Match only relative names. Tab never opens a file or grants read authority."""
    roots = _roots(roots)
    if not isinstance(query, str) or len(query) > 4096 or not query.isprintable():
        raise ValueError(_UNSAFE)
    query = query.removeprefix('@').replace('\\', '/').removeprefix('./')
    if query.startswith('/') or '..' in query.split('/'):
        raise ValueError(_UNSAFE)
    needle = search_key(query)
    matches = {}
    for root in roots:
        for path in _files(root, len(roots)):
            relative = path.relative_to(root)
            key = search_key(relative.as_posix())
            if needle in key:
                matches.setdefault(path, (not key.startswith(needle), key, _label(roots, root, relative), str(path)))
    return [(label, path) for _, _, label, path in sorted(matches.values())[:100]]


def _check_same(before: _FileInfo, now: _FileInfo) -> None:
    if isinstance(before, windows.Metadata) or isinstance(now, windows.Metadata):
        same = before == now  # Includes volume, full file ID, attributes, links and creation/change times.
    else:
        same = (_eligible(now, before.st_size) and os.path.samestat(before, now) and before.st_size == now.st_size
                and before.st_mtime_ns == now.st_mtime_ns and before.st_ctime_ns == now.st_ctime_ns)
    if not same:
        raise ValueError('The selected file changed. Choose it again.')


def _snapshot(path: Path, before: _FileInfo, limit: int) -> bytes:
    if not _eligible(before, limit):
        raise ValueError(f'Choose a non-empty regular file up to {limit // (1024 * 1024)} MiB, without links.')
    with _directory(path.parent) as parent:
        if parent is None:
            observe = windows.fstat
            fd = windows.open(os.fsencode(path))
        else:
            observe = os.fstat
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, 'O_NOCTTY', 0)
            fd = os.open(path.name, flags, dir_fd=parent)
        try:
            _check_same(before, observe(fd))
            if parent is None:
                _check_same(before, _entry(path))
            data = os.read(fd, before.st_size)
            _check_same(before, observe(fd))
        finally:
            os.close(fd)
    if len(data) != before.st_size:
        raise ValueError('Incomplete file read. Choose the file again.')
    _check_same(before, _entry(path))
    return data


def _select(roots: tuple[Path, ...], request: Path) -> tuple[Path, str, _FileInfo]:
    selected = None
    for root in roots:
        path = root / request
        if not path.is_relative_to(root):
            continue
        relative = path.relative_to(root)
        if not relative.parts or not all(map(_safe_name, relative.parts)):
            raise ValueError(_UNSAFE)
        try:
            info = _entry(path)
        except FileNotFoundError:
            continue
        if selected is not None:
            raise ValueError('Ambiguous file name. Choose a file from the picker or use an absolute path.')
        selected = path, _label(roots, root, relative), info
        if request.is_absolute():
            break
    if selected is None:
        raise ValueError('Choose a file inside a workspace directory.')
    return selected


def read_attachment(roots: tuple[Path, ...], path: str, *, audio: bool, embedded: bool) -> Attachment:
    """Read one explicitly selected file; the editor owns aggregate and wire budgets."""
    roots = _roots(roots)
    request = _path(path)
    mime = _mime(request)
    if not mime:
        raise ValueError('Unsupported file type. Choose text, PDF, audio or video. Use /image for images.')
    if not isinstance(audio, bool) or not isinstance(embedded, bool):
        raise ValueError('Invalid attachment capabilities.')
    if mime in _AUDIO:
        if not audio:
            raise ValueError('This agent does not advertise audio prompts.')
    elif not embedded:
        raise ValueError('This agent does not advertise embedded resources.')
    try:
        target, label, info = _select(roots, request)
        data = _snapshot(target, info, _limit(mime))
    except OSError:
        raise ValueError('Choose a readable regular file without links.') from None
    if mime in _MEDIA.values():
        if not _header_matches(mime, data):
            raise ValueError('The media header does not match the file type.')
    else:
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Choose a UTF-8 text file.') from None
        if re.search(r'[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f-\x9f]', text):
            raise ValueError('Choose a text file without binary control characters.')
    # A media signature alone cannot rule out obvious credential material.
    if _CREDENTIAL.search(data):
        raise ValueError('The selected file appears to contain credentials.')
    return Attachment(label, mime, target.as_uri(), data)
