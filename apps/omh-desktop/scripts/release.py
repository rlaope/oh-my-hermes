#!/usr/bin/env python3
"""Package both signed macOS apps and verify their release manifest using stdlib."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import re
import subprocess
import sys

ARCHES = ("arm64", "x86_64")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
COMMIT = re.compile(r"[0-9a-f]{40}")
BASE = "https://github.com/rlaope/oh-my-hermes/releases/download/omh-desktop-latest/"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(app, arch, output, commit):
    if arch not in ARCHES or not COMMIT.fullmatch(commit):
        raise ValueError("An explicit architecture and source commit are required")
    if app.name != "Oh-My-Hermes.app" or app.is_symlink():
        raise ValueError("Expected the built Oh-My-Hermes.app")
    with (app / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    version = info.get("CFBundleShortVersionString", "")
    if (info.get("CFBundleIdentifier") != "dev.ohmyhermes.desktop"
            or info.get("CFBundleExecutable") != "omh-desktop" or not VERSION.fullmatch(version)):
        raise ValueError("Unexpected app identity")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    binary = app / "Contents/MacOS/omh-desktop"
    subprocess.run(["/usr/bin/lipo", str(binary), "-verify_arch", arch], check=True)
    if not (app / "Contents/Resources/adapter/bridge.py").is_file():
        raise ValueError("The desktop adapter is missing")
    output.mkdir(parents=True, exist_ok=True)
    archive = output / f"Oh-My-Hermes-macos-{arch}.zip"
    if archive.exists():
        raise ValueError("The output archive already exists")
    subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(archive)], check=True)
    archive.with_suffix(".zip.sha256").write_text(f"{digest(archive)}  {archive.name}\n", encoding="utf-8")
    (output / f"build-{arch}.json").write_text(json.dumps({"version": version, "commit_sha": commit}) + "\n")


def manifest(output):
    versions, commits, assets = set(), set(), {}
    for arch in ARCHES:
        metadata = json.loads((output / f"build-{arch}.json").read_text())
        version, commit = metadata.get("version", ""), metadata.get("commit_sha", "")
        if not VERSION.fullmatch(version) or not COMMIT.fullmatch(commit):
            raise ValueError("Invalid build identity")
        versions.add(version)
        commits.add(commit)
        name = f"Oh-My-Hermes-macos-{arch}.zip"
        file = output / name
        actual = digest(file)
        if file.stat().st_size == 0 or file.with_suffix(".zip.sha256").read_text().strip() != f"{actual}  {name}":
            raise ValueError("Archive checksum mismatch")
        assets[arch] = {"name": name, "url": BASE + name, "sha256": actual, "size": file.stat().st_size}
    if len(versions) != 1 or len(commits) != 1:
        raise ValueError("Both architectures must come from the same version and commit")
    value = {"schema_version": "omh_desktop_release/v1", "version": versions.pop(), "commit_sha": commits.pop(), "assets": assets}
    (output / "desktop-latest.json").write_text(json.dumps(value, indent=2) + "\n")
    return value


def guard(current, candidate):
    if current.get("schema_version") != "omh_desktop_release/v1":
        raise ValueError("Current release manifest is invalid")
    for version in (current.get("version", ""), candidate.get("version", "")):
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
    package.add_argument("--output", type=Path, required=True)
    package.add_argument("--commit", required=True)
    collect = actions.add_parser("manifest")
    collect.add_argument("--output", type=Path, required=True)
    compare = actions.add_parser("guard")
    compare.add_argument("--current", type=Path, required=True)
    compare.add_argument("--candidate", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.app, args.arch, args.output, args.commit)
    elif args.action == "manifest":
        print(json.dumps(manifest(args.output)))
    else:
        guard(json.loads(args.current.read_text()), json.loads(args.candidate.read_text()))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
