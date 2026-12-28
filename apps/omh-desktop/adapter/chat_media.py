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
from urllib.parse import unquote

from attachments import IMAGES, MAX_FILE, MAX_TOTAL, _PRIVATE_DIRS, _PRIVATE_NAME

_UNAVAILABLE = "Image unavailable. It may have moved or be outside this conversation."
_BAD_IMAGE = "Choose a PNG, JPEG, GIF or WebP image up to 20 MiB."
_CACHE_DIRS = ("images", "cache/images", "cache/generated/images", "cache/screenshots",
               "image_cache", "browser_screenshots", "cache/documents/native-inputs", "document_cache/native-inputs")
_DATA = re.compile(r"data:image/[^;,\s]{1,80};base64,[a-zA-Z0-9+/=_-]*", re.I)
_UPLOAD = re.compile(r"""@image:(`[^`]+`|"[^"]+"|'[^']+'|\S+)|\[Image attached at: ([^\]]+)\]""")
_DOCUMENT = re.compile(r"""@file:(`[^`]+`|"[^"]+"|'[^']+'|\S+)""")
_MARKDOWN = re.compile(r"`[^`\n]*`|!\[[^\]\n]*\]\((<[^>\n]+>|[^()\n]*(?:\([^()\n]*\)[^()\n]*)*)\)")
_MARKER = re.compile(r"\[(?:image|screenshot(?: detail=(?:low|high|auto))?)\]")
_IMAGE_TYPES = ("image", "image_url", "input_image", "output_image")
_RAW_KEYS = ("image_base64", "content_base64", "b64_json", "base64_image")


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


def _read(root: Path, relative: Path, *, retained=False) -> bytes:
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
        if target.resolve(strict=True) != target or not target.is_file():
            raise ValueError(_UNAVAILABLE)
        fd = os.open(target, flags | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as f:
        stamp = os.fstat(f.fileno())
        if not stat.S_ISREG(stamp.st_mode) or (stamp.st_nlink != 1 and not retained):
            raise ValueError(_UNAVAILABLE)
        if stamp.st_size > MAX_FILE:
            raise ValueError(_BAD_IMAGE)
        return f.read(MAX_FILE + 1)


def local_image(root: Path, path: Path, *, retained=False) -> dict:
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
        data = _read(root, relative, retained=retained)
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
    if (row.get("error") or result.get("error") or result.get("success") is False or result.get("ok") is False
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
        self._refs = OrderedDict()
        self._weight = 0
        self._lock = threading.Lock()

    def images(self, sid, candidates):
        images, seen = [], set()
        for value in candidates:
            if not isinstance(value, str) or not value or value in seen:
                continue
            if value[:11].lower() == "data:image/":
                if len(value) > MAX_FILE * 4 // 3 + 100 or not _DATA.fullmatch(value):
                    continue
                name = "Image"
            elif (len(value) > 4096 or "://" in value or value.startswith(("//", "\\"))
                  or Path(value).suffix.lower() not in IMAGES or any(ord(c) < 32 for c in value)):
                continue
            else:
                name = Path(value).name
            seen.add(value)
            ref = "media-" + secrets.token_hex(16)
            with self._lock:
                self._refs[ref] = (sid, value)
                self._weight += len(value)
                while self._weight > MAX_TOTAL * 4 // 3 + 4096 or len(self._refs) > 2048:
                    self._weight -= len(self._refs.popitem(last=False)[1][1])
            images.append({"name": name, "ref": ref})
            if len(images) == 12:
                break
        return images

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
            for folder in _CACHE_DIRS:
                root = self.home / folder
                if path.is_relative_to(root):
                    return local_image(root, path, retained=root.name == "native-inputs")
        if not cwd or not isinstance(cwd, str):
            raise ValueError(_UNAVAILABLE)
        root = Path(cwd)
        return local_image(root, root / path)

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

    def project(self, sid, row, content, *, stored=None):
        """Extract only explicitly displayed image fields, never private reasoning or arbitrary stdout."""
        role = row.get("role")
        if role in ("tool", "function"):
            return self.images(sid, _tool_images(row, stored if stored is not None else content)), content
        parts = content if isinstance(content, list) else [content]
        embedded = [_part(p) for p in parts if isinstance(p, dict) and p.get("type") in _IMAGE_TYPES]
        if isinstance(row.get("images"), list):
            embedded.extend(map(_part, row["images"][:12]))
        if isinstance(content, (list, dict)):
            content = visible_text(parts)
        markers = ("@image:", "[Image attached at:", "data:image/", "[screenshot", "![")
        if not isinstance(content, str) or not any(mark in content for mark in markers):
            return self.images(sid, embedded), content

        def markdown(match):
            # The renderer handles ordinary workspace Markdown. Only a reference
            # from Hermes itself can name an image in the profile's media cache.
            raw = match[1]
            if raw:
                target = raw[1:-1] if raw.startswith("<") and raw.endswith(">") else raw
                if len(target) <= 4096 and "%" in target:
                    target = unquote(target)
                if _DATA.fullmatch(target) or (len(target) <= 4096 and Path(target).suffix.lower() in IMAGES
                        and any(Path(target).is_relative_to(self.home / folder) for folder in _CACHE_DIRS)):
                    embedded.append(target)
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
            if not fenced and role == "assistant" and "![" in line:
                line = _MARKDOWN.sub(markdown, line)
            caption.append(line)
        # Hermes can provide the same upload as both an @image line and a native vision part.
        if not paths or len(embedded) != len(paths) or not all(
                isinstance(value, str) and _DATA.fullmatch(value) for value in embedded):
            embedded = paths + embedded
        images = self.images(sid, embedded)
        if images:
            while caption and (not caption[-1].strip() or _MARKER.fullmatch(caption[-1].strip())):
                caption.pop()
            content = "\n".join(caption)
        return images, content

    def event(self, sid, event, payload):
        if event == "tool.complete":
            images, _ = self.project(sid, {**payload, "role": "tool"}, payload.get("result"))
        elif event in ("message.complete", "message.interim"):
            images, content = self.project(sid, {**payload, "role": "assistant"}, payload.get("text"))
            if images or isinstance(payload.get("text"), (dict, list)):
                payload = {**payload, "text": content}
        else:
            return scrub(payload)
        shown = scrub(payload)
        if images:
            shown["images"] = images
        else:
            shown.pop("images", None)
        return shown
