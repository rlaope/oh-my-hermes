"""Pure-stdlib release channel, URL, and PEP 610 artifact selection helpers.

Separated from `omh.maintenance.release` so `omh setup` and `omh update` can
resolve release URLs without importing release-evidence, quality-demo, and
catalog modules.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

REPOSITORY_ARCHIVE_ROOT = "https://github.com/rlaope/oh-my-hermes/archive/refs"
RELEASE_ASSET_ROOT = "https://github.com/rlaope/oh-my-hermes/releases/download"
REPOSITORY_URL = "https://github.com/rlaope/oh-my-hermes"
RELEASE_CHANNELS = ("stable", "preview", "local")
# CLI spellings only: every record and URL keeps the canonical channel.
RELEASE_CHANNEL_ALIASES = {"main": "preview", "release": "stable"}

# `.github/workflows/release.yml` refuses any tag that is not `vX.Y.Z` and
# names the wheel it uploads after that version, so a stable version of this
# shape has a predictable release-asset URL. Anything else does not, and falls
# back to the repository archive rather than pointing pip at a guess.
RELEASE_WHEEL_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# Measured 2026-08-15 with `curl -sL -o /dev/null -w '%{size_download}'`: the
# v1.0.6 tag archive is 45,921,555 bytes and the main branch archive is
# 46,012,605 bytes, against 2,714,885 bytes for the published v1.0.6 wheel.
# The archive carries assets/, tests/, and site/; none of the three is needed
# to run omh, and downloading them is what made `omh update` take minutes.
RELEASE_ARCHIVE_APPROX_SIZE = "~44 MB"
RELEASE_WHEEL_APPROX_SIZE = "~2.7 MB"


def normalize_release_channel(value: str) -> str:
    """The canonical channel for a `--channel` or `--set-channel` value."""
    return RELEASE_CHANNEL_ALIASES.get(value, value)


@dataclass(frozen=True)
class ReleaseSelection:
    channel: str
    version: str
    package_url: str
    source_label: str
    artifact_kind: str = "repository-archive"


def release_tag_for(version: str) -> str:
    return version if version.startswith("v") else f"v{version}"


def release_wheel_name(release_version: str) -> str:
    return f"oh_my_hermes-{release_version}-py3-none-any.whl"


def repository_archive_url(tag: str) -> str:
    return f"{REPOSITORY_ARCHIVE_ROOT}/tags/{tag}.zip"


def package_url_for(channel: str, version: str = "", package_url: str = "") -> ReleaseSelection:
    if channel not in RELEASE_CHANNELS:
        raise ValueError(f"unsupported release channel: {channel}")
    if package_url:
        return ReleaseSelection(channel, version, package_url, "custom-url", "custom-url")
    if channel == "stable":
        if not version:
            raise ValueError("stable channel requires --version or OMH_VERSION")
        tag = release_tag_for(version)
        release_version = tag[1:]
        if RELEASE_WHEEL_VERSION_RE.fullmatch(release_version):
            wheel_url = f"{RELEASE_ASSET_ROOT}/{tag}/{release_wheel_name(release_version)}"
            return ReleaseSelection(channel, version, wheel_url, tag, "release-wheel")
        return ReleaseSelection(channel, version, repository_archive_url(tag), tag, "repository-archive")
    if channel == "preview":
        # Preview tracks branch `main`, and GitHub publishes release assets per
        # tag only, so there is no slim artifact to point at here. The branch
        # archive stays, labelled with what it costs, rather than inventing an
        # endpoint the release workflow does not produce.
        return ReleaseSelection(channel, version, f"{REPOSITORY_ARCHIVE_ROOT}/heads/main.zip", "main", "repository-archive")
    return ReleaseSelection(channel, version, "local", "local", "local")


def release_from_direct_url(record: object) -> ReleaseSelection | None:
    """The release an installed distribution came from, read from its PEP 610 record.

    pip and uv write `direct_url.json` beside the package they installed from
    a URL, naming exactly what they fetched. The curl and PowerShell
    installers, a SHA-pinned archive, and `pip`/`uv tool install git+...` all
    leave one, so `omh setup` can record the artifact that is actually
    installed instead of a channel nobody asked for.

    Only this repository's own artifact shapes are recognized, each mapped
    by what it is: a release wheel or tag archive is `stable`, the `main`
    archive or a commit is `preview` (an unreleased revision, which is what
    `omh update` on preview tracks). Anything else, a local file, a fork, a
    mirror, returns None rather than a guessed channel.
    """
    if not isinstance(record, dict):
        return None
    url = str(record.get("url") or "")
    vcs = record.get("vcs_info")
    if isinstance(vcs, dict):
        commit = str(vcs.get("commit_id") or "")
        if vcs.get("vcs") != "git" or url.removesuffix(".git") != REPOSITORY_URL or not COMMIT_SHA_RE.fullmatch(commit):
            return None
        requested = str(vcs.get("requested_revision") or "")
        if requested.startswith("v") and RELEASE_WHEEL_VERSION_RE.fullmatch(requested[1:]):
            return ReleaseSelection("stable", requested[1:], f"git+{url}@{requested}", requested, "git")
        return ReleaseSelection("preview", "", f"git+{url}@{commit}", commit, "git")
    if not isinstance(record.get("archive_info"), dict):
        return None
    tag, _, wheel = url.removeprefix(f"{RELEASE_ASSET_ROOT}/").partition("/")
    if url.startswith(f"{RELEASE_ASSET_ROOT}/") and tag.startswith("v") and wheel == release_wheel_name(tag[1:]):
        return ReleaseSelection("stable", tag[1:], url, tag, "release-wheel")
    if (
        url.startswith(f"{RELEASE_ASSET_ROOT}/main-latest/")
        and tag == "main-latest"
        and wheel.startswith("oh_my_hermes-")
        and wheel.endswith("-py3-none-any.whl")
        and "/" not in wheel
    ):
        raw_version = wheel.removeprefix("oh_my_hermes-").removesuffix("-py3-none-any.whl")
        wheel_version = raw_version if RELEASE_WHEEL_VERSION_RE.fullmatch(raw_version) else ""
        return ReleaseSelection("preview", wheel_version, url, "main", "release-wheel")
    tag = url.removeprefix(f"{REPOSITORY_ARCHIVE_ROOT}/tags/").removesuffix(".zip")
    if url == repository_archive_url(tag) and tag.startswith("v") and "/" not in tag:
        return ReleaseSelection("stable", tag[1:], url, tag, "repository-archive")
    if url == f"{REPOSITORY_ARCHIVE_ROOT}/heads/main.zip":
        return ReleaseSelection("preview", "", url, "main", "repository-archive")
    commit = url.removeprefix(f"{REPOSITORY_URL}/archive/").removesuffix(".zip")
    if url == f"{REPOSITORY_URL}/archive/{commit}.zip" and COMMIT_SHA_RE.fullmatch(commit):
        return ReleaseSelection("preview", "", url, commit, "repository-archive")
    return None


def release_artifact_note(selection: ReleaseSelection) -> str:
    """Say what the resolved artifact is and what downloading it costs."""
    if selection.artifact_kind == "release-wheel":
        return f"release wheel, {RELEASE_WHEEL_APPROX_SIZE}"
    if selection.artifact_kind == "repository-archive":
        return (
            f"full repository archive, {RELEASE_ARCHIVE_APPROX_SIZE} "
            "including assets, tests, and site; this download can take minutes"
        )
    return ""


def missing_release_asset_hint(selection: ReleaseSelection) -> str:
    """Name the fallback when a stable version has no published wheel asset.

    Releases before the wheel-publishing workflow existed carry no asset, and
    v1.0.3 through v1.0.5 carry none either. pip reports those as a bare 404
    against a URL nobody typed, so the failure has to name the archive that
    does exist for the same tag.
    """
    if selection.artifact_kind != "release-wheel":
        return ""
    tag = selection.source_label
    return (
        f"if {tag} has no published wheel asset, install from the full repository archive instead: "
        f"--package-url {repository_archive_url(tag)}"
    )
