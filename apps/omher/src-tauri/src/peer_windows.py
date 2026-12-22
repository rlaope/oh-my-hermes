"""Windows SSH bootstrap, received and verified by the fixed Python command."""
import hashlib
import os
from pathlib import Path
import re
from types import ModuleType
import sys
import stat
import tempfile


def reject_redirect(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("redirected peer cache")


def check_cache(path):
    for part in (path.parent.parent, path.parent, path):
        reject_redirect(part)


def verified_bytes(path, size, digest):
    check_cache(path)
    if not path.is_file():
        return None
    info = path.stat()
    if info.st_nlink != 1 or info.st_size != size:
        return None
    with path.open("rb") as cached:
        data = cached.read(size + 1)
    return data if len(data) == size and hashlib.sha256(data).hexdigest() == digest else None


def receive():
    digest, size, port = sys.argv[1:]
    size = int(size)
    if size <= 0 or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid bridge metadata")
    stream = sys.stdin.buffer
    token = stream.read(32).decode("ascii")
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("invalid token frame")
    directory = Path.home() / ".omher" / "peer"
    # Never create peer through a junction at .omher, or follow a
    # redirected peer directory or cache entry on a warm connection.
    for part in (directory.parent, directory):
        part.mkdir(exist_ok=True)
        reject_redirect(part)
    path = directory / f"omher_bridge-{digest[:12]}.py"
    data = verified_bytes(path, size, digest)
    if data is not None:
        print("OMHER_PEER_HAVE", flush=True)
    else:
        print("OMHER_PEER_NEED", flush=True)
        data = stream.read(size)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("incomplete bridge")
        check_cache(path)  # The directory or entry may have changed while waiting for stdin.
        tmp = tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False)
        try:
            with tmp:
                tmp.write(data)
            # On Windows rename never overwrites an existing destination. Only
            # replace a broken cache, not another reader's newly published copy.
            try:
                os.rename(tmp.name, path)
            except FileExistsError:
                if verified_bytes(path, size, digest) is None:
                    try:
                        os.replace(tmp.name, path)
                    except PermissionError:
                        if verified_bytes(path, size, digest) is None:
                            raise
            except PermissionError:
                if verified_bytes(path, size, digest) is None:
                    raise
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return path, port, token, data


print("OMHER_PEER_PYTHON", sys.executable)
print("OMHER_PEER_PYVER", sys.version.split()[0])
try:
    path, port, token, data = receive()
except (OSError, ValueError):
    print("OMHER_PEER_BAD_COPY", flush=True)
    sys.exit(5)

# Same process, same stdin: the bridge watches the SSH pipe until EOF.
os.environ["OMHER_BRIDGE_TOKEN"] = token
del token
sys.argv = [str(path), "--port", port, "--app", "--exit-on-stdin-eof"]
# Run exactly what was verified, even if a concurrent writer replaces the cache.
# Keep the bridge's module separate from the loader and register it for dataclasses.
main = ModuleType("__main__")
main.__file__ = str(path)
sys.modules["__main__"] = main
exec(compile(data, str(path), "exec"), vars(main))
