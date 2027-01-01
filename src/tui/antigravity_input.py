"""Local editor attachments. Only a subsequent submit sends ACP blocks."""
from __future__ import annotations

from base64 import b64encode
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import islice
import json
import os
from pathlib import Path
import sys

from . import clipboard
from .antigravity_media import Attachment, MEDIA_LIMIT, RESOURCE_LIMIT
from .composer import Composer
from .keys import Paste

IMAGE_LIMIT = MEDIA_LIMIT
INLINE_LIMIT = 30 * 1024 * 1024
MAX_ATTACHMENTS = 8
# Room for both inline media and the escaped Sync context and envelope.
ENVELOPE_RESERVE = 256 * 1024


@dataclass(frozen=True)
class Image:
    mime: str
    data: bytes = field(repr=False)
    kind = 'image'

    def block(self) -> dict[str, str]:
        return {"type": "image", "mimeType": self.mime, "data": b64encode(self.data).decode("ascii")}


def check_attachments(items: Iterable[Image | Attachment]) -> None:
    """Check staged snapshots in message order, before allocating any base64 blocks."""
    inline = resources = 0
    for count, item in enumerate(items, 1):
        if count > MAX_ATTACHMENTS:
            raise ValueError('At most eight attachments per message.')
        if (not isinstance(item, (Image, Attachment)) or not isinstance(item.mime, str)
                or not isinstance(item.data, bytes) or not item.data):
            raise ValueError('Invalid attachment. Choose the file again.')
        if item.kind == 'resource':
            resources += len(item.data)
            if resources > RESOURCE_LIMIT:
                raise ValueError('At most 4 MiB total for embedded files per message.')
        else:
            if len(item.data) > MEDIA_LIMIT:
                raise ValueError('Each image or audio file must be at most 20 MiB.')
            inline += len(item.data)
            if inline > INLINE_LIMIT:
                raise ValueError('At most 30 MiB of images and audio per message.')


def _staged(editor: Composer) -> tuple[Image | Attachment, ...]:
    # Editing can repeat a token. Count the occurrences Composer will actually submit.
    items = (editor.images[ch][1] for ch in editor.text if ch in editor.images)
    return tuple(islice(items, MAX_ATTACHMENTS + 1))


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
        raise ValueError("Expected a readable PNG, JPEG or WebP image (up to 20 MiB; no links).")
    item = Image(mime, data)
    check_attachments((*_staged(editor), item))
    number = 1
    while f"[Image {number}]" in editor.shown():
        number += 1
    editor.insert_image(f"[Image {number}]", item)


def submission_error(editor: Composer, *, image: bool = True, audio: bool = True, embedded: bool = True) -> str:
    items = _staged(editor) if editor.images else ()
    try:
        check_attachments(items)
    except ValueError as error:
        return f'{error} Draft kept.'
    text = editor.expanded()
    if editor.images and text.lstrip().startswith(('/', '!')):
        return "Send images with a message, not a command. Draft kept."
    if len(text) > 2**20 or (size := len(json.dumps(text))) > 2**20:
        return "Message too large. Reduce the text and try again. Draft kept."
    supported = {'image': image, 'audio': audio, 'resource': embedded}
    for item in items:
        if supported.get(item.kind) is not True:
            return 'This session cannot send one of these attachments. Draft kept.'
        # Only embedded resources need an escaping check. Inline media has a
        # separate decoded-byte budget and is encoded just once, at submission.
        if item.kind == 'resource':
            from .antigravity import MAX_FRAME

            size += len(json.dumps(item.block(), separators=(',', ':')))
            if size > MAX_FRAME - ENVELOPE_RESERVE:
                return 'Attachments too large after encoding. Draft kept.'
    return ''
