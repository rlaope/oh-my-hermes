"""The chat side of a paired phone's SSH command: join the omher that runs on this computer.

omher opens the Unix socket `~/.omher/phone/chat.sock` while its "Phone app" setting is on. The first line names the
phone, taken from its key line in `~/.ssh/authorized_keys`. After it, bytes are copied both ways unchanged: omher
treats every connection there as a phone and decides what it may do. No network connection is opened here.
"""

from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path

_CHUNK = 64 * 1024
CONNECT_SECONDS = 5.0


def chat_socket(home: Path) -> Path:
    return home / ".omher" / "phone" / "chat.sock"


def _write_all(descriptor: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(descriptor, view):]


def join_omher(*, home: Path, phone: str, name: str, stdin: int, stdout: int) -> bool:
    """Copy between the phone and omher until one side ends. False when omher is not open for phones."""
    if not hasattr(socket, "AF_UNIX"):
        return False
    link = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with link:
        link.settimeout(CONNECT_SECONDS)
        try:
            link.connect(str(chat_socket(home)))
            link.sendall(json.dumps({"phone": phone, "name": name}).encode("utf-8") + b"\n")
        except OSError:
            return False
        link.settimeout(None)

        def from_phone() -> None:
            try:
                while data := os.read(stdin, _CHUNK):
                    link.sendall(data)
            except OSError:
                pass
            try:
                link.shutdown(socket.SHUT_RDWR)  # the phone is gone: omher drops only this client
            except OSError:
                pass

        threading.Thread(target=from_phone, daemon=True).start()
        try:
            while data := link.recv(_CHUNK):
                _write_all(stdout, data)
        except OSError:
            pass
    return True
