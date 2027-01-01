"""Local editor attachments. Only a subsequent submit sends ACP blocks."""
from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys

from . import clipboard
from .composer import Composer
from .keys import Paste

# Leave room in the 8 MiB frame for base64 expansion, an optional sync quote and JSON framing.
IMAGE_LIMIT = 4 * 1024 * 1024


@dataclass(frozen=True)
class Image:
    mime: str
    data: bytes

    def block(self) -> dict[str, str]:
        return {"type": "image", "mimeType": self.mime, "data": b64encode(self.data).decode("ascii")}


def _clipboard() -> bytes | str:
    env = os.environ
    if any(env.get(key) for key in clipboard.SSH_VARIABLES) or (
            env.get("TMUX") and clipboard.tmux_client_over_ssh(env)):
        raise ValueError("Remote screen · use terminal paste or /image PATH instead.")
    reader = None
    if sys.platform.startswith("linux"):
        if env.get("WAYLAND_DISPLAY"):
            reader = ["wl-paste", "--no-newline", "--type", "image/png"]
        elif env.get("DISPLAY"):
            reader = ["xclip", "-selection", "clipboard", "-out", "-t", "image/png"]
    elif sys.platform == "darwin":
        reader = ["pngpaste", "-"]
    if reader:
        status, data = clipboard.read_bounded(reader, env, clipboard.PASTE_READ_SECONDS, IMAGE_LIMIT)
        if status == clipboard.READ_TIMED_OUT:
            raise ValueError("Clipboard timed out. Nothing pasted.")
        if status == clipboard.READ_OK and data:
            return data
    text = clipboard.clipboard_text(env, sys.platform)
    if not text:
        raise ValueError("No clipboard text or image available. Use /image PATH for a file.")
    return text


def attach(editor: Composer, cwd: Path, path: str | None, supported: bool) -> None:
    if path is None:
        data = _clipboard()
        if isinstance(data, str):
            editor.handle(Paste(data))
            return
    else:
        if not path or '\x00' in path:
            raise ValueError("Use /image PATH to attach a local file.")
        if not supported:
            raise ValueError("This agent does not advertise image prompts.")
        from .app import read_image

        data = read_image(str(cwd / os.path.expanduser(path)))
    if not supported:
        raise ValueError("This agent does not advertise image prompts.")
    if data and data.startswith(b'\x89PNG\r\n\x1a\n'):
        mime = 'image/png'
    elif data and data.startswith(b'\xff\xd8\xff'):
        mime = 'image/jpeg'
    elif data and data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        mime = 'image/webp'
    else:
        raise ValueError("Expected a readable PNG, JPEG or WebP image (up to 4 MiB; no links).")
    if len(data) + sum(len(item.data) for _, item in editor.images.values()) > IMAGE_LIMIT or len(editor.images) >= 8:
        raise ValueError("At most eight images and 4 MiB total per message.")
    number = 1
    while f"[Image {number}]" in editor.shown():
        number += 1
    editor.insert_image(f"[Image {number}]", Image(mime, data))


def submission_error(editor: Composer, *, image: bool = True, audio: bool = True, embedded: bool = True) -> str:
    text = editor.expanded()
    if editor.images and text.lstrip().startswith(('/', '!')):
        return "Send images with a message, not a command. Draft kept."
    # Pasted text can grow under JSON escaping, and editing can duplicate image tokens.
    images = [editor.images[ch][1] for ch in editor.text if ch in editor.images]
    if len(images) > 8 or sum(len(item.data) for item in images) > IMAGE_LIMIT or len(json.dumps(text)) > 2**20:
        return "Message too large. Reduce the text or images and try again. Draft kept."
    if images:
        from .antigravity import MAX_FRAME

        size = len(json.dumps(text))
        for item in images:
            block = item.block()
            if not {'image': image, 'audio': audio, 'resource': embedded}.get(block['type']):
                return 'This session cannot send one of these attachments. Draft kept.'
            size += len(json.dumps(block, separators=(',', ':')))
        # A text resource can grow considerably under JSON escaping. Allow room
        # for the bounded sync excerpt, session ID and envelope before consuming the editor.
        if size > MAX_FRAME - 256 * 1024:
            return 'Attachments too large after encoding. Draft kept.'
    return ''
