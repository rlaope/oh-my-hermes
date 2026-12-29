#!/usr/bin/env python3
"""Sign verified Desktop artifacts on a clean, protected macOS release runner."""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import uuid

import release

# Test the same extraction path used by the CLI and embedded updater.
sys.path.insert(0, str(release.APP.parents[1] / "src/install"))
import desktop_app as installer  # noqa: E402

ENTITLEMENTS = release.APP / "src-tauri/Entitlements.plist"
KEYS = ("APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD", "APPLE_TEAM_ID", "APPLE_ID", "APPLE_PASSWORD")
PROFILE = "omh-desktop-notary"


def run(label, *command, timeout=180):
    # A CalledProcessError can include passwords from Apple's CLI arguments.
    # Never print commands, tool diagnostics or credential-bearing exceptions.
    try:
        result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL,
                                text=True, errors="replace", timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(f"{label} failed or timed out") from None
    if result.returncode:
        raise RuntimeError(f"{label} failed (exit {result.returncode})")
    return result.stdout + result.stderr if command[0] == "/usr/bin/codesign" else result.stdout


def credentials():
    values = {k: os.environ.pop(k, "") for k in KEYS}
    missing = [k for k, value in values.items() if not value.strip()]
    if missing:
        raise ValueError("Missing omh-desktop-apple environment secrets: " + ", ".join(missing))
    if not re.fullmatch(r"[A-Z0-9]{10}", values["APPLE_TEAM_ID"]):
        raise ValueError("Invalid Apple Team ID")
    return values


@contextmanager
def signing_identity(work, values):
    """Use a disposable keychain without changing the runner's default keychain."""
    security = "/usr/bin/security"
    chain = work / "release.keychain-db"
    certificate = work / "identity.p12"
    password = secrets.token_urlsafe(32)
    team = values["APPLE_TEAM_ID"]
    certificate.write_bytes(base64.b64decode(values["APPLE_CERTIFICATE"], validate=True))
    run("Create release keychain", security, "create-keychain", "-p", password, chain)
    try:
        run("Set keychain lifetime", security, "set-keychain-settings", "-lut", "7200", chain)
        run("Unlock signing keychain", security, "unlock-keychain", "-p", password, chain)
        # A P12 exported from a fresh enrollment may contain only the leaf.
        # Add Apple's intermediate as a certificate, never as a trust anchor.
        intermediate = work / "DeveloperIDG2CA.cer"
        run("Fetch Apple intermediate", "/usr/bin/curl", "--fail", "--silent", "--proto", "=https",
            "--max-time", "40", "--retry", "2", "-o", intermediate,
            "https://www.apple.com/certificateauthority/DeveloperIDG2CA.cer")
        if release.digest(intermediate) != "f16cd3c54c7f83cea4bf1a3e6a0819c8aaa8e4a1528fd144715f350643d2df3a":
            raise ValueError("Unexpected Apple Developer ID G2 intermediate")
        run("Add Apple intermediate", security, "add-certificates", "-k", chain, intermediate)
        run("Import Developer ID certificate", security, "import", certificate, "-k", chain,
            "-P", values["APPLE_CERTIFICATE_PASSWORD"], "-T", "/usr/bin/codesign")
        certificate.unlink()
        run("Allow codesign", security, "set-key-partition-list", "-S", "apple-tool:,apple:,codesign:",
            "-s", "-k", password, chain)
        listing = run("Read signing identity", security, "find-identity", "-v", "-p", "codesigning", chain)
        matches = re.findall(r'\b([A-Fa-f0-9]{40}) "Developer ID Application: .* \(' + team + r'\)"', listing)
        if len(matches) != 1:
            raise ValueError("Expected one trusted Developer ID Application identity for the configured team")
        run("Validate Apple notary account", "/usr/bin/xcrun", "notarytool", "store-credentials", PROFILE,
            "--keychain", chain, "--apple-id", values["APPLE_ID"], "--team-id", team,
            "--password", values["APPLE_PASSWORD"], "--validate")
        yield chain, matches[0]
    finally:
        run("Remove signing keychain", security, "delete-keychain", chain)


def verify_identity(app, team):
    details = run("Inspect Developer ID signature", "/usr/bin/codesign", "-dvvv", app)
    if (not re.search(r"^Authority=Developer ID Application: .+", details, re.M)
            or f"TeamIdentifier={team}" not in details.splitlines()
            or not re.search(r"^Timestamp=.+", details, re.M)
            or not re.search(r"flags=0x[0-9a-fA-F]+\([^)]*\bruntime\b", details)):
        raise ValueError("A timestamped Developer ID Application signature with hardened runtime is required")


def check_ticket(app, team):
    installer._validate(app)
    verify_identity(app, team)
    run("Verify stapled ticket", "/usr/bin/xcrun", "stapler", "validate", app)
    run("Assess Gatekeeper policy", "/usr/sbin/spctl", "--assess", "--type", "execute", "--verbose=2", app)


def notarize(archive, chain):
    result = run("Submit to Apple", "/usr/bin/xcrun", "notarytool", "submit", archive,
                 "--keychain-profile", PROFILE, "--keychain", chain, "--wait", "--timeout", "35m",
                 "--output-format", "json", "--no-progress", timeout=2400)
    data = json.loads(result)
    submission = str(uuid.UUID(data.get("id", "")))
    if data.get("status") != "Accepted":
        raise ValueError(f"Apple did not accept submission {submission}. Inspect its notarytool log.")
    print(f"Apple accepted submission {submission}", flush=True)
    return submission


def sign_arch(output, work, arch, commit, team, chain, fingerprint):
    print(f"Signing Desktop for {arch}", flush=True)
    archive = output / release.ASSETS[arch]
    app = installer._unpack(archive, work / "source")
    installer._validate(app)
    release.inspect_app(app, arch, commit)
    run("Developer ID signing", "/usr/bin/codesign", "--force", "--sign", fingerprint, "--keychain", chain,
        "--timestamp", "--options", "runtime", "--entitlements", ENTITLEMENTS, app)
    release.inspect_app(app, arch, commit)
    verify_identity(app, team)
    submission_zip = work / "submission.zip"
    run("Package for Apple", "/usr/bin/ditto", "-c", "-k", "--keepParent", app, submission_zip)
    submission = notarize(submission_zip, chain)
    run("Staple Apple ticket", "/usr/bin/xcrun", "stapler", "staple", app)
    check_ticket(app, team)

    # Rebuild the distribution ZIP after stapling. Verify both user paths
    # against its exact bytes before replacing a single staging artifact.
    staged = work / "final"
    release.prepare(app, arch, staged, commit)
    final = staged / archive.name
    run("Extract distribution ZIP", "/usr/bin/ditto", "-x", "-k", final, work / "finder")
    check_ticket(work / "finder" / installer.APP_NAME, team)
    check_ticket(installer._unpack(final, work / "updater"), team)
    metadata = staged / f"build-{arch}.json"
    record = json.loads(metadata.read_text(encoding="utf-8"))
    record["notarization"] = {"team_id": team, "status": "Accepted", "submission_id": submission,
                              "sha256": release.digest(final)}
    metadata.write_text(json.dumps(record) + "\n", encoding="utf-8")
    for file in staged.iterdir():
        file.replace(output / file.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    if (sys.platform != "darwin" or os.environ.get("GITHUB_REPOSITORY") != "rlaope/oh-my-hermes"
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or args.commit != os.environ.get("GITHUB_SHA")):
        raise ValueError("Signing is restricted to a Desktop dispatch on main")
    values = credentials()
    release.manifest(args.output, args.commit)
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix=".apple-", dir=args.output.parent) as tmp:
        root = Path(tmp).resolve()
        with signing_identity(root, values) as (chain, fingerprint):
            for arch in release.ARCHES:
                sign_arch(args.output, root / arch, arch, args.commit, values["APPLE_TEAM_ID"], chain, fingerprint)
    release.manifest(args.output, args.commit, require_notarized=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        # Keep subprocess argument lists (including any credentials) out of CI.
        print(str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
