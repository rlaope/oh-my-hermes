#!/usr/bin/env python3
"""Inspect native OMH Desktop bundles and assemble a verified rolling release."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

APP = Path(__file__).resolve().parents[1]
ARCHES = ("arm64", "x86_64")
# Existing macOS consumers look up assets by the architecture alone.
ASSETS = {
    **{arch: f"Oh-My-Hermes-macos-{arch}.zip" for arch in ARCHES},
    "windows-x86_64": "Oh-My-Hermes-windows-x86_64.exe",
    "linux-x86_64": "Oh-My-Hermes-linux-x86_64.AppImage",
    "linux-x86_64-deb": "Oh-My-Hermes-linux-x86_64.deb",
}
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
COMMIT = re.compile(r"[0-9a-f]{40}")
SCHEMA = "omh_desktop_release/v1"
BASE = "https://github.com/rlaope/oh-my-hermes/releases/download/omh-desktop-latest/"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def app_version():
    version = json.loads((APP / "src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["version"]
    if not VERSION.fullmatch(version):
        raise ValueError("Invalid desktop version")
    return version


def check_adapter(directory):
    """Check every bundled module, including files the bridge imports lazily."""
    for source in (APP / "adapter").glob("*.py"):
        file = directory / source.name
        if not file.is_file() or file.is_symlink() or digest(file) != digest(source):
            raise ValueError(f"Desktop adapter is missing or stale: {source.name}")


def record(file, key, version, commit):
    if not COMMIT.fullmatch(commit) or version != app_version():
        raise ValueError("Unexpected desktop source commit or version")
    # Write LF even on Windows. shasum and sha256sum can both read the sidecar.
    file.with_name(file.name + ".sha256").write_bytes(f"{digest(file)}  {file.name}\n".encode())
    metadata = {"version": version, "commit_sha": commit}
    (file.parent / f"build-{key}.json").write_text(json.dumps(metadata) + "\n", encoding="utf-8")


def inspect_app(app, arch, commit):
    if arch not in ARCHES or not COMMIT.fullmatch(commit):
        raise ValueError("An explicit architecture and source commit are required")
    if app.name != "Oh-My-Hermes.app" or app.is_symlink():
        raise ValueError("Expected the built Oh-My-Hermes.app")
    with (app / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    version = info.get("CFBundleShortVersionString", "")
    if (info.get("CFBundleIdentifier") != "dev.ohmyhermes.desktop"
            or info.get("CFBundleExecutable") != "omh-desktop" or version != app_version()):
        raise ValueError("Unexpected app identity")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    binary = app / "Contents/MacOS/omh-desktop"
    subprocess.run(["/usr/bin/lipo", str(binary), "-verify_arch", arch], check=True)
    check_adapter(app / "Contents/Resources/adapter")
    return version


def prepare(app, arch, output, commit):
    version = inspect_app(app, arch, commit)
    output.mkdir(parents=True, exist_ok=True)
    archive = output / ASSETS[arch]
    if archive.exists():
        raise ValueError("The output archive already exists")
    subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(archive)], check=True)
    record(archive, arch, version, commit)


def check_windows(root):
    # An NSIS installer can use a 32-bit bootstrapper. Check the installed payload.
    program = root / "omh-desktop.exe"
    with program.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ValueError("Invalid Windows executable")
        stream.seek(int.from_bytes(header[60:64], "little"))
        if stream.read(6) != b"PE\x00\x00\x64\x86":
            raise ValueError("Expected an x86_64 Windows executable")
    check_adapter(root / "adapter")


def check_linux(root):
    binary = root / "usr/bin/omh-desktop"
    with binary.open("rb") as stream:
        header = stream.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\x3e\x00" or not binary.stat().st_mode & 0o111:
            raise ValueError("Expected an executable x86_64 Linux application")
    # Linux uses the Tauri product name for the resources directory, which
    # need not be identical to the Cargo executable's filename.
    adapters = list(root.glob("usr/lib/*/adapter/bridge.py"))
    if len(adapters) != 1:
        raise ValueError("Expected one Linux desktop adapter")
    check_adapter(adapters[0].parent)


def collect(bundle, platform, output, commit, windows_install=None):
    """Only used on fresh CI runners. Inspect what was actually packaged."""
    version = app_version()
    if not COMMIT.fullmatch(commit):
        raise ValueError("An explicit source commit is required")
    if windows_install is not None:
        if platform != "windows" or not windows_install.is_absolute():
            raise ValueError("Expected an absolute directory for a Windows smoke test")
        # The following CI step launches this exact, inspected installation.
        # Never accept a pre-existing app that could make a broken install pass.
        windows_install.mkdir(parents=True, exist_ok=False)
    formats = {
        "windows": {"windows-x86_64": "nsis/*.exe"},
        "linux": {"linux-x86_64": "appimage/*.AppImage", "linux-x86_64-deb": "deb/*.deb"},
    }
    output.mkdir(parents=True, exist_ok=True)
    for key, pattern in formats[platform].items():
        sources = list(bundle.glob(pattern))
        if len(sources) != 1 or sources[0].is_symlink() or not sources[0].is_file():
            raise ValueError(f"Expected one regular installer matching {pattern}")
        source = sources[0].resolve()
        destination = output / ASSETS[key]
        if destination.exists() or f"_{version}_" not in source.name:
            raise ValueError(f"Unexpected build or existing destination for {key}")
        with (nullcontext(str(windows_install)) if windows_install else tempfile.TemporaryDirectory()) as tmp:
            root = Path(tmp)
            if platform == "windows":
                # Exercise the real NSIS install on the disposable Windows runner.
                # /D must be last and unquoted, including when TEMP contains spaces.
                subprocess.run([str(source), "/S", "/D=" + tmp], check=True, timeout=180)
                check_windows(root)
            elif source.suffix == ".deb":
                arch = subprocess.check_output(["dpkg-deb", "-f", source, "Architecture"], text=True).strip()
                if arch != "amd64":
                    raise ValueError("Expected an amd64 Debian package")
                subprocess.run(["dpkg-deb", "-x", source, root], check=True, timeout=180)
                check_linux(root)
            else:
                source.chmod(source.stat().st_mode | 0o100)
                subprocess.run([source, "--appimage-extract"], cwd=root, stdout=subprocess.DEVNULL, check=True, timeout=180)
                check_linux(root / "squashfs-root")
        shutil.copy2(source, destination)
        record(destination, key, version, commit)


def manifest(output, expected_commit=None, *, require_notarized=False):
    apple_team = None
    versions, commits, assets = set(), set(), {}
    for key, name in ASSETS.items():
        metadata = json.loads((output / f"build-{key}.json").read_text(encoding="utf-8"))
        version, commit = metadata.get("version", ""), metadata.get("commit_sha", "")
        if not VERSION.fullmatch(version) or not COMMIT.fullmatch(commit):
            raise ValueError("Invalid build identity")
        versions.add(version)
        commits.add(commit)
        file = output / name
        checksum = output / (name + ".sha256")
        if not file.is_file() or file.is_symlink() or not checksum.is_file() or checksum.is_symlink():
            raise ValueError(f"Missing release asset or checksum: {name}")
        actual = digest(file)
        if file.stat().st_size == 0 or checksum.read_text(encoding="utf-8").strip() != f"{actual}  {name}":
            raise ValueError(f"Archive checksum mismatch: {name}")
        if require_notarized and key in ARCHES:
            receipt = metadata.get("notarization") or {}
            team = receipt.get("team_id", "")
            if (not re.fullmatch(r"[A-Z0-9]{10}", team) or apple_team not in (None, team)
                    or receipt.get("status") != "Accepted" or receipt.get("sha256") != actual
                    or not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",
                                        receipt.get("submission_id", ""))):
                raise ValueError(f"Missing or inconsistent Apple notarization for {key}")
            apple_team = team
        assets[key] = {"name": name, "url": BASE + name, "sha256": actual, "size": file.stat().st_size}
    if len(versions) != 1 or len(commits) != 1:
        raise ValueError("All packages must come from the same version and commit")
    if expected_commit is not None and (commits != {expected_commit} or versions != {app_version()}):
        raise ValueError("Builds do not match this workflow's source commit and desktop version")
    value = {"schema_version": SCHEMA, "version": versions.pop(), "commit_sha": commits.pop(), "assets": assets}
    (output / "desktop-latest.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    return value


def guard(current, candidate):
    for data in (current, candidate):
        if data.get("schema_version") != SCHEMA:
            raise ValueError("Invalid desktop release manifest")
        version = data.get("version", "")
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            raise ValueError("Invalid release version")
    old = tuple(map(int, current["version"].split(".")))
    new = tuple(map(int, candidate["version"].split(".")))
    if new < old or (new == old and candidate != current):
        raise ValueError("Refusing to replace the current release with an older or changed same-version build")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    package = actions.add_parser("prepare")
    package.add_argument("--app", type=Path, required=True)
    package.add_argument("--arch", choices=ARCHES, required=True)
    native = actions.add_parser("collect")
    native.add_argument("--bundle", type=Path, required=True)
    native.add_argument("--platform", choices=("windows", "linux"), required=True)
    native.add_argument("--windows-install", type=Path, help="Keep the verified NSIS install for a native launch test")
    for command in (package, native):
        command.add_argument("--output", type=Path, required=True)
        command.add_argument("--commit", required=True)
    index = actions.add_parser("manifest")
    index.add_argument("--output", type=Path, required=True)
    index.add_argument("--commit")
    index.add_argument("--require-notarized", action="store_true")
    compare = actions.add_parser("guard")
    compare.add_argument("--current", type=Path, required=True)
    compare.add_argument("--candidate", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.app, args.arch, args.output, args.commit)
    elif args.action == "collect":
        collect(args.bundle, args.platform, args.output, args.commit, args.windows_install)
    elif args.action == "manifest":
        print(json.dumps(manifest(args.output, args.commit, require_notarized=args.require_notarized)))
    else:
        guard(
            json.loads(args.current.read_text(encoding="utf-8")),
            json.loads(args.candidate.read_text(encoding="utf-8")),
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
