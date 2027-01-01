"""Session-bound image references. No network loads, shared cache or new on-disk copies."""

from __future__ import annotations

import base64
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time
from urllib.parse import unquote

from attachments import IMAGES, MAX_FILE, MAX_TOTAL, MAX_VIDEO, VIDEOS, _PRIVATE_DIRS, _PRIVATE_NAME

_UNAVAILABLE = "Image unavailable. It may have moved or be outside this conversation."
_VIDEO_UNAVAILABLE = "Video unavailable. It may have moved or be outside this conversation."
_BAD_IMAGE = "Choose a PNG, JPEG, GIF or WebP image up to 20 MiB."
_BAD_VIDEO = "Choose an MP4, MOV, M4V or WebM video up to 512 MiB."
_CACHE_DIRS = ("images", "cache/images", "cache/generated/images", "cache/screenshots",
               "image_cache", "browser_screenshots", "cache/documents/native-inputs", "document_cache/native-inputs")
_VIDEO_CACHE_DIRS = ("videos", "cache/videos", "cache/generated/videos", "cache/media")
_USER_DELIVERABLE_DIRS = ("Downloads", "Desktop", "Movies", "Pictures", "Documents")
_DATA = re.compile(r"data:image/[^;,\s]{1,80};base64,[a-zA-Z0-9+/=_-]*", re.I)
_UPLOAD = re.compile(r"""@image:(`[^`]+`|"[^"]+"|'[^']+'|\S+)|\[Image attached at: ([^\]]+)\]""")
_DOCUMENT = re.compile(r"""@file:(`[^`]+`|"[^"]+"|'[^']+'|\S+)""")
_MARKDOWN = re.compile(r"`[^`\n]*`|!\[[^\]\n]*\]\((<[^>\n]+>|[^()\n]*(?:\([^()\n]*\)[^()\n]*)*)\)")
_FILE_LINK = re.compile(r"\[[^\]\n]*\]\(file://(/[^)\s]+)\)")
_MEDIA_LINE = re.compile(r"^[ \t]*MEDIA:[ \t]*(.+?)[ \t]*$")
_STANDALONE_PATH = re.compile(r"""^[ \t]*(`[^`\n]+`|"[^"\n]+"|'[^'\n]+'|(?:/|[A-Za-z]:[\\/])\S+)[ \t]*$""")
_ABS_LOCAL = re.compile(r"^(?:/|~/|[A-Za-z]:[\\/])")
_MARKER = re.compile(r"\[(?:image|screenshot(?: detail=(?:low|high|auto))?)\]")
_IMAGE_TYPES = ("image", "image_url", "input_image", "output_image")
_RAW_KEYS = ("image_base64", "content_base64", "b64_json", "base64_image")
_BROWSER_FILES = re.compile(r"(?:^|[/\\])(?:browser-harness[/\\]tmp|cache[/\\]browser-use[/\\]workspace)[/\\]", re.I)


def _user_media_roots() -> tuple[Path, ...]:
    home = Path.home()
    roots = []
    for name in _USER_DELIVERABLE_DIRS:
        candidate = home / name
        if candidate.is_dir():
            roots.append(candidate)
    return tuple(roots)


def _normalize_local_ref(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "`\"'":
        value = value[1:-1].strip()
    if value.startswith("~/"):
        value = str(Path.home() / value[2:])
    return value


def _video_mime(suffix: str, head: bytes) -> str | None:
    if suffix in (".mp4", ".m4v") and head[4:8] == b"ftyp":
        return "video/mp4"
    if suffix == ".mov" and head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"):
        return "video/quicktime"
    if suffix == ".webm" and head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    return None


def _open_nofollow(root: Path, relative: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
        directory = os.open(root.anchor, flags | os.O_DIRECTORY)
        try:
            for part in (root / relative).parts[1:-1]:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                os.close(directory)
                directory = child
            return os.open(relative.name, flags, dir_fd=directory)
        finally:
            os.close(directory)
    target = root / relative
    reparse = 0x0400
    cursor = root
    for part in (None, *relative.parts):
        if part is not None:
            cursor = cursor / part
        meta = os.lstat(cursor)
        if stat.S_ISLNK(meta.st_mode) or bool(getattr(meta, "st_file_attributes", 0) & reparse):
            raise ValueError(_UNAVAILABLE)
    if not target.is_file():
        raise ValueError(_UNAVAILABLE)
    return os.open(target, flags | getattr(os, "O_BINARY", 0))


def local_video(root: Path, path: Path) -> dict:
    if (not root.is_absolute() or root == Path(root.anchor) or root == Path.home()
            or ".." in root.parts or not path.is_relative_to(root)):
        raise ValueError(_VIDEO_UNAVAILABLE)
    relative = path.relative_to(root)
    suffix = relative.suffix.lower()
    if (suffix not in VIDEOS or any(
            part.startswith(".") or part.casefold() in _PRIVATE_DIRS or ":" in part
            or any(ord(c) < 32 for c in part) for part in relative.parts)
            or _PRIVATE_NAME.search(path.name)):
        raise ValueError(_VIDEO_UNAVAILABLE)
    try:
        fd = _open_nofollow(root, relative)
        with os.fdopen(fd, "rb") as f:
            stamp = os.fstat(f.fileno())
            if not stat.S_ISREG(stamp.st_mode) or stamp.st_nlink != 1:
                raise ValueError(_VIDEO_UNAVAILABLE)
            if not 0 < stamp.st_size <= MAX_VIDEO:
                raise ValueError(_BAD_VIDEO)
            head = f.read(16)
            mime = _video_mime(suffix, head)
            if not mime:
                raise ValueError(_BAD_VIDEO)
            return {
                "name": path.name,
                "size": stamp.st_size,
                "mime": mime,
                "_video_grant": {
                    "path": str(root / relative),
                    "mime": mime,
                    "size": stamp.st_size,
                },
            }
    except (OSError, RuntimeError, OverflowError):
        raise ValueError(_VIDEO_UNAVAILABLE) from None


def _source(data: bytes, name: str) -> dict:
    if not 0 < len(data) <= MAX_FILE:
        raise ValueError(_BAD_IMAGE)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    elif data.startswith((b"GIF87a", b"GIF89a")):
        kind = "gif"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        kind = "webp"
    else:
        raise ValueError(_BAD_IMAGE)
    return {"name": name or f"Image.{kind}", "size": len(data),
            "src": f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")}


def _fingerprint(stamp):
    return stamp.st_dev, stamp.st_ino, stamp.st_size, stamp.st_mtime_ns, stamp.st_ctime_ns


def _read(root: Path, relative: Path, *, retained=False, capture_window=None, expected=None) -> bytes:
    """Open every component without following links, including the final file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
        directory = os.open(root.anchor, flags | os.O_DIRECTORY)
        try:
            for part in (root / relative).parts[1:-1]:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(relative.name, flags, dir_fd=directory)
        finally:
            os.close(directory)
    else:
        target = root / relative
        reparse = 0x0400
        cursor = root
        for part in (None, *relative.parts):
            if part is not None:
                cursor = cursor / part
            meta = os.lstat(cursor)
            if stat.S_ISLNK(meta.st_mode) or bool(getattr(meta, "st_file_attributes", 0) & reparse):
                raise ValueError(_UNAVAILABLE)
        if not target.is_file():
            raise ValueError(_UNAVAILABLE)
        fd = os.open(target, flags | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as f:
        stamp = os.fstat(f.fileno())
        if expected is not None and _fingerprint(stamp) != expected:
            raise ValueError(_UNAVAILABLE)
        if not stat.S_ISREG(stamp.st_mode) or (stamp.st_nlink != 1 and not retained):
            raise ValueError(_UNAVAILABLE)
        if stamp.st_size > MAX_FILE:
            raise ValueError(_BAD_IMAGE)
        if capture_window is not None and (
                not capture_window[0] <= stamp.st_mtime_ns <= capture_window[1]
                or (hasattr(os, "getuid") and stamp.st_uid != os.getuid())):
            raise ValueError(_UNAVAILABLE)
        # Bound allocation to this image, with one extra byte to detect growth.
        data = f.read(stamp.st_size + 1)
        after = os.fstat(f.fileno())
        if (after.st_nlink != stamp.st_nlink or len(data) != stamp.st_size or after.st_size != stamp.st_size
                or after.st_mtime_ns != stamp.st_mtime_ns or after.st_ctime_ns != stamp.st_ctime_ns):
            raise ValueError(_UNAVAILABLE)
        return data


def local_image(root: Path, path: Path, *, retained=False, capture_window=None, expected=None) -> dict:
    if (not root.is_absolute() or root == Path(root.anchor) or root == Path.home()
            or ".." in root.parts or not path.is_relative_to(root)):
        raise ValueError(_UNAVAILABLE)
    relative = path.relative_to(root)
    if (relative.suffix.lower() not in IMAGES or any(
            part.startswith(".") or part.casefold() in _PRIVATE_DIRS or ":" in part
            or any(ord(c) < 32 for c in part) for part in relative.parts)
            or _PRIVATE_NAME.search(path.name)):
        raise ValueError(_UNAVAILABLE)
    try:
        # Hermes 1.1.2 links retained native inputs to friendly attachment names.
        # Their SHA256 path still binds the exact bytes returned below. Other
        # workspace and cache images must remain single-link files.
        data = _read(root, relative, retained=retained, capture_window=capture_window, expected=expected)
        if retained and (len(relative.parts) != 2
                or hashlib.sha256(data).hexdigest() != relative.parent.name):
            raise ValueError(_UNAVAILABLE)
        return _source(data, path.name)
    except (OSError, RuntimeError, OverflowError):
        raise ValueError(_UNAVAILABLE) from None


def scrub(value):
    """Never repeat inline media in tool output, expanded logs or the conversation JSON."""
    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")) and ("base64" in value or '"b64_json"' in value):
            # Older peers serialize structured tool output and arguments to JSON text.
            try:
                payload = json.loads(value)
            except (ValueError, RecursionError):
                pass
            else:
                return json.dumps(scrub(payload), ensure_ascii=False)
        return _DATA.sub("[Image]", value)
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, dict):
        return {k: "[Image]" if k in _RAW_KEYS or (k == "data" and value.get("type") == "base64")
                else scrub(v) for k, v in value.items()}
    return value


def _object(value):
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            pass
    return value if isinstance(value, dict) else {}


def visible_text(parts):
    return "\n".join(p if isinstance(p, str) else p["text"] for p in parts
                     if isinstance(p, str) or (isinstance(p, dict) and isinstance(p.get("text"), str)
                     and p.get("type") in (None, "text", "input_text", "output_text", "markdown")))


def _part(part):
    if isinstance(part, str):
        return part
    if not isinstance(part, dict):
        return None
    source = part.get("source")
    if isinstance(source, dict) and source.get("type") == "base64" and isinstance(source.get("data"), str):
        return f"data:{source.get('media_type')};base64," + source["data"]
    image = part.get("image_url") or part.get("url") or part.get("path") or part.get("image_path")
    return image.get("url") if isinstance(image, dict) else image


def _tool_images(row, result):
    args = _object(row.get("args"))
    result = {"content": result} if isinstance(result, list) else _object(result)
    name = row.get("name") or row.get("tool_name")
    if name == "tool_call":
        calls = args.get("calls")
        args = _object(calls[0]) if isinstance(calls, list) and len(calls) == 1 else args
        name, args = args.get("name"), _object(args.get("arguments") or args.get("args"))
    if (row.get("error") or row.get("is_error") or result.get("error")
            or result.get("success") is False or result.get("ok") is False
            or result.get("isError") or result.get("is_error")
            or result.get("approved") is False or result.get("user_consent") is False
            or (result.get("status") or row.get("status")) in
            ("error", "failed", "blocked", "cancelled", "interrupted", "denied", "refused")
            or result.get("exit_code") not in (None, 0)):
        return
    # A multimodal result may also name the file it came from. Show the bytes the
    # tool returned once, even if they represent only a crop of that source.
    parts = result.get("content")
    if isinstance(parts, list):
        embedded = [_part(p) for p in parts if isinstance(p, dict) and p.get("type") in _IMAGE_TYPES]
        inline = [value for value in embedded if isinstance(value, str) and _DATA.fullmatch(value)]
        if inline:
            yield from inline
            return
        yield from embedded
    screenshot = result.get("screenshot_path")
    if name == "browser_exec" and isinstance(screenshot, str) and _BROWSER_FILES.search(screenshot):
        # Only the matching live capture is eligible, never a second path.
        yield screenshot
        return
    for source in (row, result, _object(result.get("meta"))):
        yield source.get("image_path")
        yield source.get("screenshot_path")
        for key in ("images", "image_paths"):
            if isinstance(source.get(key), list):
                yield from map(_part, source[key][:12])
    if name == "vision_analyze":
        yield _part(args)
    elif name in ("view_image", "read_image", "open_image"):
        yield args.get("path") or args.get("file_path")
    elif name == "image_generate":
        yield result.get("host_image") or result.get("image") or result.get("image_data")


def _viewed(row, result):
    """A tool argument or compact reference alone never grants profile scratch access."""
    name = row.get("name") or row.get("tool_name")
    if name == "tool_call":
        args = _object(row.get("args"))
        calls = args.get("calls")
        args = _object(calls[0]) if isinstance(calls, list) and len(calls) == 1 else args
        name = args.get("name")
    if name not in ("vision_analyze", "view_image", "read_image", "open_image"):
        return False
    data = _object(result)
    return (data.get("success") is True or data.get("ok") is True or
            isinstance(result, str) and result.startswith(
                "Image loaded into your context — you can see it natively now."))


def _expanded_documents(expansion, receipts):
    """Only collapse complete Hermes file blocks in the exact order of the staged references."""
    blocks = expansion.split("\n")
    index = 0
    for ref in receipts:
        if index >= len(blocks):
            return False
        label = re.escape(ref)
        if re.fullmatch(rf"📄 {label} \([0-9]+ tokens\)", blocks[index]):
            if index + 1 >= len(blocks) or not re.fullmatch(r"```[a-zA-Z0-9_+.-]*", blocks[index + 1]):
                return False
            try:
                index = blocks.index("```", index + 2)
            except ValueError:
                return False
        elif not re.fullmatch(rf"📎 {label} \(.+\) — (?:binary file, not inlined as text|too large to inline "
                              r"safely)\. It is available on disk at `.+`\. Use .+", blocks[index]):
            return False
        index += 1
        if index < len(blocks):
            if blocks[index]:
                return False
            index += 1
    return index == len(blocks)


class Media:
    """Per connection. Only opaque handles cross the transcript for embedded data and upload paths."""

    def __init__(self, home):
        self.home = Path(home)
        self._browser = {}
        self._refs = OrderedDict()
        self._video_refs = OrderedDict()
        self._weight = 0
        self._lock = threading.Lock()

    def _capture(self, sid, event, payload):
        """Accept a path only for a successful live call in this session's own workspace.

        Hermes' default browser-harness shot.png is shared across the profile.
        A second gateway can overwrite it without any event on this connection.
        Only embedded bytes are safe for that location, even on a live call.
        """
        if event in ("message.start", "message.complete", "error", "session.replay_gap"):
            self._browser.pop(sid, None)
        if event not in ("tool.start", "tool.complete") or payload.get("name") != "browser_exec":
            return None
        tool = payload.get("tool_id") or payload.get("tool_call_id")
        session = _object(payload.get("args")).get("session") or ""
        key = (payload.get("admission_id"), tool, session)
        replay = payload.get("replay") or payload.get("replayed")
        if event == "tool.start":
            # Overlapping calls can target the same file. Wait for the next turn.
            self._browser[sid] = (key, time.time_ns()) if tool and sid not in self._browser and not replay else None
            return None
        start = self._browser.get(sid)
        if not start:
            return None
        del self._browser[sid]
        if (replay or start[0] != key or not isinstance(sid, str)
                or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,79}", sid)):
            return None
        # Hermes sanitizes and truncates workspace names. Do not guess a
        # session identity when that conversion could have lost information.
        root = self.home / "cache/browser-use/workspace" / sid
        result = _object(payload.get("result"))
        path = result.get("screenshot_path")
        if (result.get("workspace") != str(root) or not isinstance(path, str) or len(path) > 4096
                or payload.get("image_path") != path or Path(path).parent != root
                or (result.get("session") or "") != session or result.get("success") is not True
                or result.get("exit_code") != 0 or payload.get("status") in
                ("cancelled", "canceled", "failed", "error", "interrupted", "blocked")):
            return None
        # Bound capture time on both sides, even if the app was suspended
        # and received the completion after a later write to the same path.
        elapsed = payload.get("duration_s")
        if type(elapsed) not in (int, float) or not 0 < elapsed <= 86400:
            return None
        end = min(time.time_ns(), start[1] + int(elapsed * 1_000_000_000))
        return root, Path(path), (start[1], end)

    def images(self, sid, candidates, *, viewed=False, deliverable=False):
        images, seen = [], set()
        for value in candidates:
            if not isinstance(value, str) or not value or value in seen:
                continue
            if value[:11].lower() == "data:image/":
                if len(value) > MAX_FILE * 4 // 3 + 100 or not _DATA.fullmatch(value):
                    continue
                name = "Image"
            elif (len(value) > 4096 or _BROWSER_FILES.search(value) or "://" in value or value.startswith(("//", "\\"))
                  or Path(value).suffix.lower() not in IMAGES or any(ord(c) < 32 for c in value)):
                continue
            else:
                name = Path(value).name
            stamp = None
            if viewed and Path(value).is_absolute() and Path(value).is_relative_to(self.home / "cache/scratch"):
                # A completed image-view receipt permits this exact file only.
                # Recheck its identity at the descriptor before returning any bytes.
                try:
                    stamp = _fingerprint(Path(value).lstat())
                except OSError:
                    pass
            seen.add(value)
            ref = "media-" + secrets.token_hex(16)
            with self._lock:
                self._refs[ref] = (sid, value, stamp, deliverable)
                self._weight += len(value)
                while self._weight > MAX_TOTAL * 4 // 3 + 4096 or len(self._refs) > 2048:
                    self._weight -= len(self._refs.popitem(last=False)[1][1])
            images.append({"name": name, "ref": ref})
            if len(images) == 12:
                break
        return images

    def videos(self, sid, candidates, *, deliverable=False):
        videos, seen = [], set()
        for value in candidates:
            if not isinstance(value, str) or not value or value in seen:
                continue
            if (len(value) > 4096 or _BROWSER_FILES.search(value) or "://" in value or value.startswith(("//", "\\"))
                    or Path(value).suffix.lower() not in VIDEOS or any(ord(c) < 32 for c in value)):
                continue
            seen.add(value)
            ref = "video-" + secrets.token_hex(16)
            with self._lock:
                self._video_refs[ref] = (sid, value, deliverable)
                while len(self._video_refs) > 512:
                    self._video_refs.popitem(last=False)
            videos.append({"name": Path(value).name, "ref": ref})
            if len(videos) == 12:
                break
        return videos

    def read(self, sid, ref, cwd=None, *, cache=True):
        with self._lock:
            saved = self._refs.get(ref)
            if saved:
                if saved[0] != sid:
                    raise ValueError(_UNAVAILABLE)
                self._refs.move_to_end(ref)
                ref = saved[1]
        if saved and ref[:11].lower() == "data:image/":
            try:
                data = base64.b64decode(ref.split(",", 1)[1], validate=True)
            except ValueError:
                raise ValueError(_BAD_IMAGE) from None
            return _source(data, "")
        if not ref or len(ref) > 4096 or "://" in ref or ref.startswith(("//", "\\")):
            raise ValueError(_UNAVAILABLE)
        path = Path(ref)
        if sys.platform == "darwin" and path.is_absolute() and path.parts[1:2] in (("var",), ("tmp",)):
            path = Path("/private", *path.parts[1:])
        if saved and cache and path.is_absolute():
            scratch = self.home / "cache/scratch"
            if saved[2] is not None and path.is_relative_to(scratch):
                return local_image(scratch, path, expected=saved[2])
            for folder in _CACHE_DIRS:
                root = self.home / folder
                if path.is_relative_to(root):
                    return local_image(root, path, retained=root.name == "native-inputs")
            if len(saved) > 3 and saved[3]:
                for root in _user_media_roots():
                    if path.is_relative_to(root):
                        return local_image(root, path)
        if not cwd or not isinstance(cwd, str):
            raise ValueError(_UNAVAILABLE)
        root = Path(cwd)
        if _BROWSER_FILES.search(str(root / path)):
            raise ValueError(_UNAVAILABLE)
        return local_image(root, root / path)

    def read_video(self, sid, ref, cwd=None, *, cache=True):
        with self._lock:
            saved = self._video_refs.get(ref)
            if saved:
                if saved[0] != sid:
                    raise ValueError(_VIDEO_UNAVAILABLE)
                self._video_refs.move_to_end(ref)
                ref = saved[1]
        if not ref or len(ref) > 4096 or "://" in ref or ref.startswith(("//", "\\")):
            raise ValueError(_VIDEO_UNAVAILABLE)
        path = Path(ref)
        if sys.platform == "darwin" and path.is_absolute() and path.parts[1:2] in (("var",), ("tmp",)):
            path = Path("/private", *path.parts[1:])
        if saved and cache and path.is_absolute():
            for folder in (*_VIDEO_CACHE_DIRS, *_CACHE_DIRS):
                root = self.home / folder
                if path.is_relative_to(root):
                    return local_video(root, path)
            if saved[2]:
                for root in _user_media_roots():
                    if path.is_relative_to(root):
                        return local_video(root, path)
        if not cwd or not isinstance(cwd, str):
            raise ValueError(_VIDEO_UNAVAILABLE)
        root = Path(cwd)
        if _BROWSER_FILES.search(str(root / path)):
            raise ValueError(_VIDEO_UNAVAILABLE)
        return local_video(root, root / path)

    def documents(self, caption):
        """Recognize Hermes' appended upload receipts. Preserve typed in-project references."""
        if "@file:" not in caption:
            return [], caption
        head, marker, expansion = caption.rpartition("\n\n--- Attached Context ---\n\n")
        lines = (head if marker else caption).split("\n")
        receipts, documents = [], []
        while lines and len(documents) < 12 and (match := _DOCUMENT.fullmatch(lines[-1])):
            path = match[1]
            if path[0] in "`'\"" and path.endswith(path[0]):
                path = path[1:-1]
            target = Path(path)
            if target.parent not in (self.home / "attachments", Path(".hermes/attachments")):
                break
            documents.append(target.name)
            receipts.append(lines.pop())
        if not documents or sum(line.lstrip().startswith(("```", "~~~")) for line in lines) % 2:
            return [], caption
        if marker and not _expanded_documents(expansion, receipts[::-1]):
            return [], caption
        return documents[::-1], "\n".join(lines)

    def project_videos(self, sid, row, content, *, stored=None):
        """Extract assistant-delivered video paths (MEDIA: lines, markdown links, standalone deliverable lines)."""
        role = row.get("role")
        if role != "assistant":
            return [], content
        if isinstance(content, (list, dict)):
            content = visible_text(content if isinstance(content, list) else [content])
        if not isinstance(content, str) or not any(ext in content.lower() for ext in VIDEOS):
            return [], content

        found, kept, fenced = [], [], False

        def md_video(match):
            raw = match[1]
            if not raw:
                return match[0]
            target = raw[1:-1] if raw.startswith("<") and raw.endswith(">") else raw
            if target.lower().startswith("file://"):
                target = unquote(target[7:])
            elif len(target) <= 4096 and "%" in target:
                target = unquote(target)
            target = _normalize_local_ref(target)
            if len(target) <= 4096 and "://" not in target and Path(target).suffix.lower() in VIDEOS:
                found.append(target)
                return ""
            return match[0]

        for line in content.split("\n"):
            stripped = line.strip()
            if stripped.startswith(("```", "~~~")):
                fenced = not fenced
                kept.append(line)
                continue
            if not fenced:
                if m := _MEDIA_LINE.match(line):
                    p = _normalize_local_ref(m.group(1))
                    if _ABS_LOCAL.match(p) and Path(p).suffix.lower() in VIDEOS:
                        found.append(p)
                        continue
                if "![" in line:
                    line = _MARKDOWN.sub(md_video, line)
                if "file://" in line:
                    for fm in _FILE_LINK.finditer(line):
                        p = _normalize_local_ref(unquote(fm.group(1)))
                        if _ABS_LOCAL.match(p) and Path(p).suffix.lower() in VIDEOS:
                            found.append(p)
                if sm := _STANDALONE_PATH.match(line):
                    p = _normalize_local_ref(sm.group(1))
                    if _ABS_LOCAL.match(p) and Path(p).suffix.lower() in VIDEOS:
                        found.append(p)
            kept.append(line)

        videos = self.videos(sid, found, deliverable=True)
        if videos:
            content = "\n".join(kept).strip()
        return videos, content

    def project(self, sid, row, content, *, stored=None):
        """Extract only explicitly displayed image fields, never private reasoning or arbitrary stdout."""
        role = row.get("role")
        if role in ("tool", "function"):
            result = stored if stored is not None else content
            return self.images(sid, _tool_images(row, result), viewed=_viewed(row, result)), content
        parts = content if isinstance(content, list) else [content]
        embedded = [_part(p) for p in parts if isinstance(p, dict) and p.get("type") in _IMAGE_TYPES]
        if isinstance(row.get("images"), list):
            embedded.extend(map(_part, row["images"][:12]))
        if isinstance(content, (list, dict)):
            content = visible_text(parts)
        has_deliverable = role == "assistant" and isinstance(content, str) and (
            "MEDIA:" in content or any(ext in content.lower() for ext in IMAGES)
        )
        markers = ("@image:", "[Image attached at:", "data:image/", "[screenshot", "![")
        if not isinstance(content, str) or (not any(mark in content for mark in markers) and not has_deliverable):
            return self.images(sid, embedded), content

        deliverable_paths = []
        user_roots = _user_media_roots() if role == "assistant" else ()

        def _is_user_deliverable_image(target: str) -> bool:
            if not target or len(target) > 4096 or "://" in target:
                return False
            p = Path(target)
            if not p.is_absolute() or p.suffix.lower() not in IMAGES:
                return False
            return any(p.is_relative_to(r) for r in user_roots)

        def markdown(match):
            # The renderer handles ordinary workspace Markdown. Only a reference
            # from Hermes itself can name an image in the profile's media cache
            # or an explicit deliverable under the user's media folders.
            raw = match[1]
            if raw:
                target = raw[1:-1] if raw.startswith("<") and raw.endswith(">") else raw
                if target.lower().startswith("file://"):
                    target = unquote(target[7:])
                elif len(target) <= 4096 and "%" in target:
                    target = unquote(target)
                target = _normalize_local_ref(target)
                if _DATA.fullmatch(target) or (len(target) <= 4096 and Path(target).suffix.lower() in IMAGES
                        and any(Path(target).is_relative_to(self.home / folder) for folder in _CACHE_DIRS)):
                    embedded.append(target)
                    return ""
                if _is_user_deliverable_image(target):
                    deliverable_paths.append(target)
                    return ""
            return match[0]

        caption, paths, fenced = [], [], False
        for line in content.split("\n"):
            value = line.strip()
            if value.startswith(("```", "~~~")):
                fenced = not fenced
            if not fenced and role == "user" and (match := _UPLOAD.fullmatch(value)):
                path = match[1] or match[2]
                if path[0] in "`'\"" and path.endswith(path[0]):
                    path = path[1:-1]
                if Path(path).suffix.lower() in IMAGES and "://" not in path:
                    paths.append(path)
                    continue
            if not fenced and _DATA.fullmatch(value):
                embedded.append(value)
                continue
            if not fenced and role == "assistant":
                if m := _MEDIA_LINE.match(line):
                    p = _normalize_local_ref(m.group(1))
                    if _ABS_LOCAL.match(p) and Path(p).suffix.lower() in IMAGES:
                        deliverable_paths.append(p)
                        continue
                if "![" in line:
                    line = _MARKDOWN.sub(markdown, line)
                if sm := _STANDALONE_PATH.match(line):
                    p = _normalize_local_ref(sm.group(1))
                    if _is_user_deliverable_image(p):
                        deliverable_paths.append(p)
            caption.append(line)
        # Hermes can provide the same upload as both an @image line and a native vision part.
        if not paths or len(embedded) != len(paths) or not all(
                isinstance(value, str) and _DATA.fullmatch(value) for value in embedded):
            embedded = paths + embedded
        images = self.images(sid, embedded)
        if deliverable_paths and len(images) < 12:
            images.extend(self.images(sid, deliverable_paths, deliverable=True)[:12 - len(images)])
        if images:
            while caption and (not caption[-1].strip() or _MARKER.fullmatch(caption[-1].strip())):
                caption.pop()
            content = "\n".join(caption)
        return images, content

    def event(self, sid, event, payload):
        capture = self._capture(sid, event, payload)
        videos = []
        if event == "tool.complete":
            candidates = _tool_images(payload, payload.get("result"))
            if capture:
                # Freeze the bytes at completion in the existing bounded,
                # per-session reference store. Inline results still take priority.
                root, path, window = capture
                candidates = list(candidates)
                if candidates == [str(path)]:
                    try:
                        candidates = [local_image(root, path, capture_window=window)["src"]]
                    except ValueError:
                        candidates = []
            images = self.images(sid, candidates, viewed=_viewed(payload, payload.get("result")))
        elif event in ("message.complete", "message.interim"):
            images, content = self.project(sid, {**payload, "role": "assistant"}, payload.get("text"))
            videos, content = self.project_videos(sid, {**payload, "role": "assistant"}, content)
            if videos or images or isinstance(payload.get("text"), (dict, list)):
                payload = {**payload, "text": content}
        else:
            return scrub(payload)
        shown = scrub(payload)
        if images:
            shown["images"] = images
        else:
            shown.pop("images", None)
        if videos:
            shown["videos"] = videos
        else:
            shown.pop("videos", None)
        return shown
