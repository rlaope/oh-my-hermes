"""Read the interpreter from a packaged Hermes launcher without executing it."""

from pathlib import Path, PureWindowsPath
import re
import shlex
import sys


def _windows_python(name, data):
    """Hermes' distlib EXE header or command fallback, including paths with spaces."""
    if name.endswith(".exe"):
        import io
        import zipfile
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                prefix = data[:archive.infolist()[0].header_offset]
        except (zipfile.BadZipFile, IndexError, OSError):
            return None
        start = prefix.find(b"#!", prefix.rfind(b"\0") + 1)
        line = prefix[start + 2:].rstrip(b"\r\n") if start != -1 else b""
        if not line.endswith(b" -I") or b"\n" in line or b"\r" in line:
            return None
        value = line[:-3].decode("utf-8").strip('"')
    else:
        rows = data.decode("utf-8-sig").splitlines()
        if not rows or rows[0].strip().lower() != "@echo off":
            return None
        command = next((row.strip() for row in rows[1:] if row.strip()), "")
        match = re.match(r"""(?:"([^"]+)"|(\S+))\s+-I\s+-c(?:\s|$)""", command)
        if not match:
            return None
        value = match[1] or match[2]
    path = PureWindowsPath(value)
    if path.is_absolute() and re.fullmatch(r"python(?:3(?:\.\d+)?t?)?\.exe", path.name, re.I):
        return value
    return None


def packaged_python(source):
    if sys.platform == "win32":
        for folder in (source / ".hermes/bin", source.parent / "bin"):
            for name in ("hermes.exe", "hermes.cmd"):
                launcher = folder / name
                try:
                    if not launcher.is_file() or launcher.stat().st_size > 1024 * 1024:
                        continue
                    with launcher.open("rb") as stream:
                        python = _windows_python(name, stream.read(1024 * 1024))
                    if python and Path(python).is_file():
                        return Path(python)
                except (OSError, ValueError):
                    continue
        return None
    launcher = source / ".hermes/bin/hermes"
    try:
        if not launcher.is_file():
            return None
        with launcher.open("rb") as stream:
            header = stream.read(8192).decode("utf-8")
        line = next(row[5:] for row in header.splitlines() if row.startswith("exec "))
        lexer = shlex.shlex(line, posix=True)
        lexer.whitespace_split = True
        path = Path(next(lexer))
        if path.is_absolute() and re.fullmatch(r"python(?:3(?:\.\d+)?t?)?", path.name):
            return path
    except (OSError, ValueError, StopIteration):
        pass
    return None
