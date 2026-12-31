"""Explicit macOS desktop installation. Also bundled with Desktop, stdlib only."""
from __future__ import annotations

from contextlib import contextmanager
import errno
import hashlib
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
import zipfile

APP_NAME = "Oh-My-Hermes.app"
DOWNLOAD_PAGE = "https://omher.app/#desktop"
BUNDLE_ID = "dev.ohmyhermes.desktop"
RELEASE_ROOT = "https://github.com/rlaope/oh-my-hermes/releases/download/omh-desktop-latest/"
RELEASE_HOSTS = frozenset({"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"})
MAX_ARCHIVE = 512 * 1024 * 1024
MAX_EXPANDED = 2 * 1024 * 1024 * 1024


class DesktopInstallError(RuntimeError):
    """The existing installation remains recoverable when installation fails."""


def _trusted_url(url: str) -> bool:
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname in RELEASE_HOSTS and p.port in (None, 443) and not p.username and not p.password


class _ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _trusted_url(newurl):
            raise DesktopInstallError("Desktop download redirected outside the release hosts.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def release_url() -> str:
    architecture = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x86_64", "amd64": "x86_64"}.get(platform.machine().lower())
    if platform.system() != "Darwin" or architecture is None:
        raise DesktopInstallError(
            "The CLI installer supports Apple Silicon and Intel Macs. "
            f"For Windows and Linux packages, visit {DOWNLOAD_PAGE}"
        )
    return RELEASE_ROOT + f"Oh-My-Hermes-macos-{architecture}.zip"


def _download(url: str, path: Path, limit: int) -> None:
    if not _trusted_url(url):
        raise DesktopInstallError("Invalid desktop release URL.")
    opener = build_opener(ProxyHandler({}), HTTPSHandler(), _ReleaseRedirect())
    started = time.monotonic()
    try:
        with opener.open(Request(url, headers={"User-Agent": "omh-desktop-installer"}), timeout=30) as response, path.open("xb") as out:
            total = 0
            while block := response.read(min(1024 * 1024, limit - total + 1)):
                total += len(block)
                if total > limit or time.monotonic() - started > 600:
                    raise DesktopInstallError("Desktop download exceeded its size or time limit.")
                out.write(block)
    except (URLError, OSError) as exc:
        raise DesktopInstallError("Desktop release download failed. Check your connection and retry. The release may not be published yet.") from exc


def _checksum(archive: Path, expected: str | None, *, sidecar_base: Path | None = None) -> None:
    if expected is None:
        base = sidecar_base or archive
        sidecar = base.with_name(base.name + ".sha256")
        if not sidecar.is_file() or sidecar.is_symlink() or sidecar.stat().st_size > 4096:
            raise DesktopInstallError("Provide --sha256 or a matching .zip.sha256 file.")
        lines = sidecar.read_text(encoding="ascii").strip().splitlines()
        if len(lines) != 1:
            raise DesktopInstallError("Expected one SHA256 checksum.")
        fields = lines[0].split()
        if len(fields) > 2 or not fields or (len(fields) == 2 and fields[1].lstrip("*") != base.name):
            raise DesktopInstallError("The checksum must name the selected archive.")
        expected = fields[0]
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise DesktopInstallError("Expected a 64-character SHA256 checksum.")
    with archive.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected.lower():
        raise DesktopInstallError("Desktop archive checksum does not match. Existing Desktop was not changed.")


def _stage_archive(source: Path, staged: Path) -> Path:
    with source.open("rb") as src, staged.open("xb") as dst:
        total = 0
        while block := src.read(min(1024 * 1024, MAX_ARCHIVE - total + 1)):
            total += len(block)
            if total > MAX_ARCHIVE:
                raise DesktopInstallError("Desktop archive is too large.")
            dst.write(block)
    return staged


def _has_linked_parent(path: Path, stop_at: Path) -> bool:
    cur = path
    while True:
        if cur.is_symlink():
            return True
        if cur == stop_at or cur == cur.parent:
            return False
        cur = cur.parent


def _check_link_in_bundle(path: Path, app_resolved: Path, message: str) -> None:
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as exc:
        raise DesktopInstallError(message) from exc
    try:
        os.stat(path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise DesktopInstallError(message) from exc
    if not resolved.is_relative_to(app_resolved):
        raise DesktopInstallError(message)


def _unpack(archive: Path, destination: Path) -> Path:
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if len(entries) > 50000 or sum(e.file_size for e in entries) > MAX_EXPANDED:
            raise DesktopInstallError("Desktop archive is too large.")
        names: set[str] = set()
        links = []
        extracted = 0
        for entry in entries:
            name = PurePosixPath(entry.filename)
            if name.parts and name.parts[0] == "__MACOSX":
                continue
            # ditto may place AppleDouble metadata beside each resource. These
            # are not bundle resources and would invalidate the sealed envelope.
            if name.name.startswith("._"):
                with bundle.open(entry) as stream:
                    if stream.read(4) == b"\x00\x05\x16\x07":
                        continue
            if not name.parts or name.parts[0] != APP_NAME or name.is_absolute() or ".." in name.parts or "\\" in entry.filename:
                raise DesktopInstallError("Desktop archive contains an invalid path.")
            canonical = str(name)
            if canonical in names:
                raise DesktopInstallError("Desktop archive contains duplicate paths.")
            names.add(canonical)
            mode = entry.external_attr >> 16
            target = destination.joinpath(*name.parts)
            if stat.S_ISLNK(mode):
                with bundle.open(entry) as stream:
                    raw = stream.read(4097)
                if len(raw) > 4096:
                    raise DesktopInstallError("Desktop archive contains an invalid link.")
                try:
                    link_target = raw.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise DesktopInstallError("Desktop archive contains an invalid link.") from exc
                links.append((target, link_target))
                continue
            if mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise DesktopInstallError("Desktop archive contains a special file.")
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(entry) as source, target.open("xb") as out:
                    while block := source.read(min(1024 * 1024, MAX_EXPANDED - extracted + 1)):
                        extracted += len(block)
                        if extracted > MAX_EXPANDED:
                            raise DesktopInstallError("Desktop archive is too large.")
                        out.write(block)
                target.chmod(0o755 if mode & 0o111 else 0o644)
        app = destination / APP_NAME
        app_resolved = app.resolve()
        for target, link in links:
            target.parent.mkdir(parents=True, exist_ok=True)
            if _has_linked_parent(target.parent, app) or Path(link).is_absolute():
                raise DesktopInstallError("Desktop archive links outside its app bundle.")
            _check_link_in_bundle(target.parent / link, app_resolved, "Desktop archive links outside its app bundle.")
            target.symlink_to(link)
        return app


def _metadata(app: Path) -> dict:
    if app.is_symlink() or not app.is_dir():
        raise DesktopInstallError("Desktop app must be a local directory, not a link.")
    info = app / "Contents/Info.plist"
    if info.is_symlink() or not info.is_file() or info.stat().st_size > 1024 * 1024:
        raise DesktopInstallError("Desktop bundle metadata is missing or invalid.")
    try:
        with info.open("rb") as stream:
            data = plistlib.load(stream)
    except (plistlib.InvalidFileException, ValueError) as exc:
        raise DesktopInstallError("Desktop bundle metadata is invalid.") from exc
    if not isinstance(data, dict) or data.get("CFBundleIdentifier") != BUNDLE_ID or data.get("CFBundleExecutable") != "omh-desktop":
        raise DesktopInstallError("The bundle is not Oh-My-Hermes Desktop.")
    version = data.get("CFBundleShortVersionString")
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", version):
        raise DesktopInstallError("Desktop bundle version is invalid.")
    exe = app / "Contents/MacOS/omh-desktop"
    if exe.is_symlink() or not exe.is_file() or not os.access(exe, os.X_OK):
        raise DesktopInstallError("Desktop executable is missing or not executable.")
    return {"version": version, "bundle_id": BUNDLE_ID, "path": str(app)}


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, check=False,
                              env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DesktopInstallError("Could not verify the desktop app with macOS tools.") from exc


def _validate(app: Path) -> dict:
    result = _metadata(app)
    app_resolved = app.resolve()
    for root, dirs, files in os.walk(app, followlinks=False):
        for name in dirs + files:
            item = Path(root) / name
            if item.is_symlink():
                _check_link_in_bundle(item, app_resolved, "Desktop bundle links outside itself.")
            if not item.is_symlink() and not (item.is_dir() or item.is_file()):
                raise DesktopInstallError("Desktop bundle contains a special file.")
    if _run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)]).returncode:
        raise DesktopInstallError("Desktop code signature verification failed.")
    return result


def status(*, home: Path | None = None) -> dict:
    if platform.system() != "Darwin":
        return {"schema_version": "omh_desktop_install/v1", "installed": None,
                "supported": False, "downloads": DOWNLOAD_PAGE}
    app = (home or Path.home()) / "Applications" / APP_NAME
    base = {"schema_version": "omh_desktop_install/v1", "installed": False, "path": str(app)}
    if app.exists() or app.is_symlink():
        try:
            base.update(_metadata(app), installed=True)
        except (DesktopInstallError, OSError) as exc:
            base["error"] = str(exc)
    return base


@contextmanager
def _lock(directory: Path):
    import fcntl
    path = directory / ".omh-desktop-install.lock"
    descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise DesktopInstallError("Another Desktop install is in progress. Retry when it finishes.") from exc
        yield


class _Transaction:
    def __init__(self, directory: Path):
        self.path = Path(tempfile.mkdtemp(prefix=".omh-desktop-stage-", dir=directory))
        self.preserve = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if not self.preserve:
            if exc_type is not None:
                shutil.rmtree(self.path, ignore_errors=True)
            else:
                shutil.rmtree(self.path)


def _version_key(version: str) -> tuple:
    core, _, pre = version.split("+", 1)[0].partition("-")
    suffix = tuple((0, int(x)) if x.isdigit() else (1, x) for x in pre.split("."))
    return tuple(map(int, core.split("."))), not bool(pre), suffix


def install(source: Path | None = None, sha256: str | None = None, *, allow_running: bool = False, home: Path | None = None) -> dict:
    """Install an explicitly requested app. Internal Desktop callers may stage while running."""
    url = release_url()  # Platform check applies to local installations, too.
    directory = (home or Path.home()) / "Applications"
    if directory.is_symlink():
        raise DesktopInstallError("Applications must be a local directory, not a link.")
    directory.mkdir(mode=0o755, parents=True, exist_ok=True)
    destination = directory / APP_NAME
    with _lock(directory):
        current = None
        if destination.exists() or destination.is_symlink():
            current = _metadata(destination)
        if not allow_running:
            processes = _run(["/bin/ps", "-axo", "comm="])
            if processes.returncode:
                raise DesktopInstallError("Could not check running apps. Retry after quitting Desktop.")
            if str(destination / "Contents/MacOS/omh-desktop") in {line.strip() for line in processes.stdout.splitlines()}:
                raise DesktopInstallError("Quit Oh-My-Hermes Desktop, then run this command again.")
        with _Transaction(directory) as transaction:
            stage = transaction.path
            if source is None:
                archive = stage / url.rsplit("/", 1)[1]
                _download(url + ".sha256", archive.with_name(archive.name + ".sha256"), 4096)
                _download(url, archive, MAX_ARCHIVE)
                source = archive
            else:
                source = source.expanduser().absolute()
            if source.is_symlink():
                raise DesktopInstallError("Choose a local app or archive, not a link.")
            if source.is_dir() and source.name == APP_NAME:
                if sha256:
                    raise DesktopInstallError("--sha256 applies to zip archives only.")
                _validate(source)
                candidate = stage / APP_NAME
                shutil.copytree(source, candidate, symlinks=True)
            elif source.is_file() and source.suffix == ".zip" and source.stat().st_size <= MAX_ARCHIVE:
                if source.parent == stage:
                    staged_zip = source
                else:
                    staged_zip = _stage_archive(source, stage / "staged.zip")
                _checksum(staged_zip, sha256, sidecar_base=source)
                candidate = _unpack(staged_zip, stage / "unpacked")
            else:
                raise DesktopInstallError("Choose Oh-My-Hermes.app or a desktop release .zip.")
            candidate_info = _validate(candidate)
            if current and _version_key(candidate_info["version"]) < _version_key(current["version"]):
                raise DesktopInstallError("The selected Desktop version is older than the installed app. Existing Desktop was not changed.")
            prior = stage / "previous.app"
            replaced = destination.exists()
            if replaced:
                destination.rename(prior)
            try:
                candidate.rename(destination)
                installed = _validate(destination)
            except (OSError, DesktopInstallError) as activation_error:
                try:
                    if destination.exists():
                        shutil.rmtree(destination)
                    if replaced:
                        prior.rename(destination)
                except OSError as rollback_error:
                    transaction.preserve = True
                    recovery = prior if replaced else stage
                    raise DesktopInstallError(
                        f"Desktop activation failed and rollback needs repair. Recovery files were preserved at {recovery}."
                    ) from rollback_error
                raise activation_error
            return {"schema_version": "omh_desktop_install/v1", "installed": True, "replaced": replaced,
                    "restart_required": allow_running and replaced, **installed}
