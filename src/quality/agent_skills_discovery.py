"""Agent Skills host evidence: five stages per host and scope, fail-closed receipts.

Evidence layer for the host-adapter surface (#1525). For every host in
``HOST_ADAPTERS`` and both scopes it records five stages -- installed,
discovered, nominated, loaded, executed -- and never infers one stage from
another. A receipt binds what it saw to the host version, the operating
system, the scan path, the pack inventory's ``source_digest``, and the pack
``catalog_revision``. ``parse_receipt`` raises on a receipt that fails any check
it makes (field set, enumerations, host-version agreement, stage order and
reasons, credential-like text) instead of passing it; it cannot check free-text
details against the disk.

OMH observes ``installed`` itself, with no subprocess: it reads the host's
scan path under the project root (repo scope) or under the home it is given
(user scope) and compares every file with its host's pack inventory
(``agent-skills/.omh-agent-skills-manifest.json``, or Claude Code's own
``.claude/agent-skills/.omh-agent-skills-manifest.json``). OMH writes nothing
there. Only on explicit opt-in, OMH lists Codex or opencode repo skills with
``codex app-server`` (skills/list) or
``opencode debug skill`` in a network-denied disposable project containing
the matching pack's skill definitions and a fresh HOME. That probe observes ``discovered`` only; ``nominated``,
``loaded`` and ``executed`` stay ``not_observed`` with
``no_probe_for_this_stage``, and a row with no probe carries the host's
``probe_unsupported`` reason. Neither reason is a claim that the host cannot
discover Agent Skills. OMH makes no model call and starts no host session.

The host version uses the readiness module's approved
``<cli> --version`` probe, and only for a CLI in that probe's set. Together
with the discovery probe above, that is every host process this module causes.
With --probe-codex only requested hosts are versioned, and Codex runs
inside the fence. Otherwise this runs the
probe for every such CLI on PATH, where readiness ran pi only for
pi-family-runtime and opencode only when neither pi nor its distribution host
was on PATH. Any other host's version is recorded as not observed, with the
reason.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
from typing import Final

from ..install.agent_skills_projection import _checked_path, agent_skill_files, agent_skills_manifest
from ..plugin_bundle.omh._governance_safety import contains_credential_like_material
from ..skills.host_adapters import (
    HOST_ADAPTERS, host_adapter, host_adapter_manifest, host_pack_files, source_digest as pack_source_digest,
)
from ..system.hashutil import sha256_file


RECEIPT_SCHEMA_VERSION: Final = "omh_agent_skills_discovery/v1"
EVIDENCE_SCHEMA_VERSION: Final = "omh_agent_skills_evidence/v1"
ADAPTER_SCHEMA_VERSION: Final = "omh_host_adapter/v1"
STAGES: Final = ("installed", "discovered", "nominated", "loaded", "executed")
HOSTS: Final = tuple(sorted(adapter.host for adapter in HOST_ADAPTERS))
SCOPES: Final = ("repo", "user")
OUTCOMES: Final = ("observed", "not_observed", "hold")
# Why `installed` has the outcome it has, as a closed vocabulary so a reader
# never parses `detail` to tell an unreadable path from an edited pack.
INSTALLED_REASONS: Final[Mapping[str, str]] = {
    "match": "observed",
    "absent": "not_observed",
    "partial": "hold",
    "modified": "hold",
    "symlink": "hold",
    "unreadable": "hold",
}
LATER_STAGE_REASON: Final = "probe_unsupported"
# Why the stages after `discovered` stay not_observed on a row whose discovery
# probe ran: that probe observes discovery only.
LATER_STAGE_PROBED_REASON: Final = "no_probe_for_this_stage"
# Why `discovered` has the outcome it has, the same closed vocabulary as
# `INSTALLED_REASONS`. NOT_PROBED_REASONS distinguishes the no-work cases.
DISCOVERED_REASONS: Final[Mapping[str, str]] = {
    "listed": "observed",
    "probe_disabled": "not_observed",
    "probe_setup_failed": "hold",
    "absent": "not_observed",
    "pack_not_installed": "not_observed",
    "executable_missing": "not_observed",
    "host_version_unobserved": "not_observed",
    "version_probe_failed": "hold",
    "partial": "hold",
    "location_outside_scan_path": "hold",
    "probe_failed": "hold",
    "output_unrecognized": "hold",
}
# The `discovered` reasons that mean the probe did not run, so it created nothing.
NOT_PROBED_REASONS: Final = (
    "probe_disabled", "probe_setup_failed", "pack_not_installed", "executable_missing", "host_version_unobserved",
    "version_probe_failed",
)
# The `discovered` reasons that mean the probe ran but could not observe:
# the same class as an unreadable scan path, named in `unobserved_probes`.
UNOBSERVED_PROBE_REASONS: Final = ("probe_setup_failed", "probe_failed", "output_unrecognized", "version_probe_failed")
OPERATING_SYSTEMS: Final = ("darwin", "linux", "other", "windows")
TRANSFORMS: Final = ("copy-only",)
# What observed the stages after `installed`. `none` means nothing did; each
# other value lands with the first probe that emits it, never ahead of it.
DISCOVERY_MECHANISMS: Final = ("none", "opencode_debug_skill", "codex_app_server_skills_list")
# The one (host, scope) each mechanism belongs to: the descriptors offer it
# only there, and a receipt that names it on any other host or scope is
# rejected.
DISCOVERY_MECHANISM_HOST_SCOPE: Final[Mapping[str, tuple[str, str]]] = {
    "codex_app_server_skills_list": ("codex", "repo"),
    "opencode_debug_skill": ("opencode", "repo"),
}
DISCOVERY_MECHANISM_FOR: Final[Mapping[tuple[str, str], str]] = {
    bound: mechanism for mechanism, bound in DISCOVERY_MECHANISM_HOST_SCOPE.items()
}
# What the probe created and removed itself: its temporary home and the XDG
# roots under it. `nothing_created` stays for rows where no probe ran.
CLEANUP_RESULTS: Final = ("nothing_created", "probe_temp_roots_removed", "probe_temp_roots_left")
HOST_VERSION_STATUSES: Final = (
    "observed",
    "no_approved_probe",
    "not_requested",
    "executable_missing",
    "probe_failed",
    "output_unrecognized",
)
MAX_TEXT: Final = 240
OBSERVED_CLAIM_BOUNDARY: Final = (
    "OMH read each host scan path and compared its bytes with the pack inventory, writing nothing there. "
    "It started no host session and made no model call. It ran `<cli> --version` for a CLI in the readiness "
    "probe's set (with --probe-codex, requested hosts only). Only --probe-codex or --probe-opencode "
    "can observe `discovered`, in an isolated project containing the "
    "matching repo skill definitions. It does not test local configuration, extra skills or precedence. "
    "`nominated`, `loaded` and `executed` stay not_observed and are never inferred from an earlier stage. A "
    "receipt holds only for the host version, OS, scan path, source digest and catalog revision it recorded."
)
STORED_CLAIM_BOUNDARY: Final = (
    "OMH read no scan path: it validated stored receipts and compared them with the current pack and the host "
    "versions observed now, through `<cli> --version` only, for a CLI in the readiness probe's set. It "
    "started no discovery probe or host session and made no model call. A stored receipt is evidence from the run "
    "that recorded it, not from this one."
)

# Why no stage after `installed` is probed, per host, for a row with no probe.
# None of these is a claim that the host cannot discover Agent Skills.
PROBE_UNSUPPORTED: Final[Mapping[str, str]] = {
    "claude": (
        "OMH has verified no credential-free, non-interactive command that lists discovered skills; a "
        "model session (claude -p) could list them but needs provider credentials, and OMH does not start one"
    ),
    "codex": "Codex skills/list is probed only in a disposable repo, never for a user installation",
    "opencode": (
        "OMH has verified a credential-free discovery command only for opencode's repo scope (`opencode debug "
        "skill`); in user scope opencode still resolves and writes into the real home, so OMH probes nothing "
        "after `installed` there"
    ),
    "cursor": "OMH has verified no credential-free, non-interactive command that lists discovered skills",
    "openclaw": "OMH has verified no credential-free, non-interactive command that lists discovered skills",
    "pi": "OMH has verified no credential-free, non-interactive command that lists discovered skills",
    "antigravity": "OMH has verified no credential-free, non-interactive command that lists discovered skills",
}
# Why the stages after `discovered` are not probed on a row that has a probe.
PROBE_UNSUPPORTED_AFTER_PROBE: Final[Mapping[str, str]] = {
    "codex": "Codex skills/list does not observe nomination, loading or execution",
    "opencode": (
        "no credential-free, non-interactive command observes nomination, loading or execution after "
        "`opencode debug skill`"
    ),
}


def discovery_mechanism_for(host: str, scope: str) -> str:
    """The discovery probe this host and scope has, or `none`."""
    return DISCOVERY_MECHANISM_FOR.get((host, scope), "none")


def probe_unsupported_for(host: str, scope: str) -> str:
    """Why this row's stages after its highest probed one are not probed."""
    if discovery_mechanism_for(host, scope) != "none":
        return PROBE_UNSUPPORTED_AFTER_PROBE[host]
    return PROBE_UNSUPPORTED[host]

RECEIPT_KEYS: Final = frozenset(
    {
        "schema_version",
        "host",
        "scope",
        "os",
        "target_path",
        "adapter_schema_version",
        "transform",
        "source_digest",
        "catalog_revision",
        "host_version",
        "host_version_status",
        "version_command",
        "discovery_mechanism",
        "credential_required",
        "probe_unsupported",
        "started_at",
        "ended_at",
        "cleanup",
        "stages",
    }
)
STAGE_KEYS: Final = frozenset({"stage", "outcome", "reason", "detail"})

_HEX_64: Final = re.compile(r"[0-9a-f]{64}")
_VERSION: Final = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}(?:[-+][0-9A-Za-z.-]{1,32})?")
_STAMP_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"
_STAMP: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


class DiscoveryEvidenceError(ValueError):
    """Raised when a descriptor or receipt violates the evidence contract."""


def _member(value: object, allowed: Iterable[str], *, field: str) -> str:
    if not isinstance(value, str) or value not in tuple(allowed):
        raise DiscoveryEvidenceError(f"invalid {field}: {value!r}")
    return value


def _text(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DiscoveryEvidenceError(f"missing {field}")
    if len(value) > MAX_TEXT:
        raise DiscoveryEvidenceError(f"{field} too long")
    if contains_credential_like_material(value):
        raise DiscoveryEvidenceError(f"{field} carries credential-like material")
    return value


def _digest(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not _HEX_64.fullmatch(value):
        raise DiscoveryEvidenceError(f"invalid {field}")
    return value


def _relative_path(value: object, *, field: str) -> str:
    text = _text(value, field=field)
    path = PurePosixPath(text)
    if path.is_absolute() or "\\" in text or ":" in text or any(part in ("", ".", "..") for part in text.split("/")):
        raise DiscoveryEvidenceError(f"{field} must be a relative POSIX path")
    return text


def _stamp(value: object, *, field: str) -> datetime:
    if not isinstance(value, str) or not _STAMP.fullmatch(value):
        raise DiscoveryEvidenceError(f"invalid {field}")
    try:
        return datetime.strptime(value, _STAMP_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise DiscoveryEvidenceError(f"invalid {field}") from exc


def _version_probed() -> frozenset[str]:
    from ..coding.executor_readiness import version_probed_agent_clis

    return version_probed_agent_clis()


@dataclass(frozen=True, slots=True)
class ProbeDescriptor:
    """Checked-in description of what OMH may observe for one host and scope.

    Host, scan path and transform come from ``HOST_ADAPTERS``; nothing here
    re-types them. ``probe_descriptors`` sets ``version_command`` only for a
    CLI in the readiness probe's ``--version`` set, and ``parse_receipt``
    rejects a version probe for any other host. ``credential_required`` is
    OMH's conservative assumption, not an observation: OMH has verified no
    credential-free listing command outside Codex and opencode repo scope.
    ``probe_unsupported`` explains the remaining unprobed stages.
    """

    host: str
    scope: str
    target_path: str
    transform: str
    version_command: tuple[str, ...] | None
    discovery_mechanism: str
    credential_required: bool
    probe_unsupported: str

    def __post_init__(self) -> None:
        _member(self.host, HOSTS, field="host")
        _member(self.scope, SCOPES, field="scope")
        _relative_path(self.target_path, field="target_path")
        _member(self.transform, TRANSFORMS, field="transform")
        _member(self.discovery_mechanism, DISCOVERY_MECHANISMS, field="discovery_mechanism")
        bound = DISCOVERY_MECHANISM_HOST_SCOPE.get(self.discovery_mechanism)
        if bound is not None and bound != (self.host, self.scope):
            raise DiscoveryEvidenceError(
                f"discovery_mechanism {self.discovery_mechanism!r} belongs to {bound[0]}/{bound[1]} only"
            )
        if self.version_command is not None and self.version_command != (self.host, "--version"):
            raise DiscoveryEvidenceError(f"version command must be `{self.host} --version`")
        if type(self.credential_required) is not bool:
            raise DiscoveryEvidenceError("credential_required must be a bool")
        _text(self.probe_unsupported, field="probe_unsupported")


def probe_descriptors(version_probed: Iterable[str] | None = None) -> tuple[ProbeDescriptor, ...]:
    """One descriptor per host and scope, derived from ``HOST_ADAPTERS``, sorted."""
    probed = _version_probed() if version_probed is None else frozenset(version_probed)
    descriptors = []
    for adapter in sorted(HOST_ADAPTERS, key=lambda item: item.host):
        for scope in SCOPES:
            mechanism = discovery_mechanism_for(adapter.host, scope)
            descriptors.append(
                ProbeDescriptor(
                    host=adapter.host,
                    scope=scope,
                    target_path=adapter.repo_path if scope == "repo" else adapter.user_path,
                    transform=adapter.transform,
                    version_command=(adapter.host, "--version") if adapter.host in probed else None,
                    discovery_mechanism=mechanism,
                    credential_required=mechanism == "none",
                    probe_unsupported=probe_unsupported_for(adapter.host, scope),
                )
            )
    return tuple(descriptors)


@dataclass(frozen=True, slots=True)
class StageRecord:
    stage: str
    outcome: str
    reason: str
    detail: str

    def to_json(self) -> dict[str, str]:
        return {"stage": self.stage, "outcome": self.outcome, "reason": self.reason, "detail": self.detail}


@dataclass(frozen=True, slots=True)
class ProbeReceipt:
    """One host and scope, bound to host version and source digest.

    The dataclass validates nothing itself; ``parse_receipt`` is the only
    validation, so construct receipts through it.
    """

    host: str
    scope: str
    os: str
    target_path: str
    adapter_schema_version: str
    transform: str
    source_digest: str
    catalog_revision: str
    host_version: str | None
    host_version_status: str
    version_command: tuple[str, ...]
    discovery_mechanism: str
    credential_required: bool
    probe_unsupported: str
    started_at: str
    ended_at: str
    cleanup: str
    stages: tuple[StageRecord, ...]

    def stage(self, name: str) -> StageRecord:
        for record in self.stages:
            if record.stage == name:
                return record
        raise DiscoveryEvidenceError(f"receipt missing stage: {name}")

    def highest_observed_stage(self) -> str | None:
        for record in reversed(self.stages):
            if record.outcome == "observed":
                return record.stage
        return None

    def to_json(self) -> dict[str, object]:
        return {
            "schema_version": RECEIPT_SCHEMA_VERSION,
            "host": self.host,
            "scope": self.scope,
            "os": self.os,
            "target_path": self.target_path,
            "adapter_schema_version": self.adapter_schema_version,
            "transform": self.transform,
            "source_digest": self.source_digest,
            "catalog_revision": self.catalog_revision,
            "host_version": self.host_version,
            "host_version_status": self.host_version_status,
            "version_command": list(self.version_command),
            "discovery_mechanism": self.discovery_mechanism,
            "credential_required": self.credential_required,
            "probe_unsupported": self.probe_unsupported,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "cleanup": self.cleanup,
            "stages": [record.to_json() for record in self.stages],
        }


def _parse_stages(value: object, *, discovery_mechanism: str) -> tuple[StageRecord, ...]:
    if not isinstance(value, list) or len(value) != len(STAGES):
        raise DiscoveryEvidenceError("a receipt records exactly the five stages")
    stages: list[StageRecord] = []
    for expected, item in zip(STAGES, value):
        if not isinstance(item, Mapping) or set(item) != STAGE_KEYS:
            raise DiscoveryEvidenceError("invalid stage record")
        if item["stage"] != expected:
            raise DiscoveryEvidenceError(f"stages out of order: expected {expected}, got {item['stage']!r}")
        stages.append(
            StageRecord(
                stage=expected,
                outcome=_member(item["outcome"], OUTCOMES, field=f"{expected} outcome"),
                reason=_text(item["reason"], field=f"{expected} reason"),
                detail=_text(item["detail"], field=f"{expected} detail"),
            )
        )
    installed = stages[0]
    if INSTALLED_REASONS.get(installed.reason) != installed.outcome:
        raise DiscoveryEvidenceError(f"installed reason {installed.reason!r} does not fit outcome {installed.outcome!r}")
    if discovery_mechanism == "none":
        for record in stages[1:]:
            if record.outcome != "not_observed":
                raise DiscoveryEvidenceError(f"{record.stage} cannot be {record.outcome} without a probe that observes it")
            if record.reason != LATER_STAGE_REASON:
                raise DiscoveryEvidenceError(f"{record.stage} reason must be {LATER_STAGE_REASON}")
    else:
        discovered = stages[1]
        if DISCOVERED_REASONS.get(discovered.reason) != discovered.outcome:
            raise DiscoveryEvidenceError(
                f"discovered reason {discovered.reason!r} does not fit outcome {discovered.outcome!r} "
                f"for {discovery_mechanism}"
            )
        for record in stages[2:]:
            if record.outcome != "not_observed":
                raise DiscoveryEvidenceError(f"{record.stage} cannot be {record.outcome} without a probe that observes it")
            if record.reason != LATER_STAGE_PROBED_REASON:
                raise DiscoveryEvidenceError(f"{record.stage} reason must be {LATER_STAGE_PROBED_REASON}")
    return tuple(stages)


def parse_receipt(payload: object) -> ProbeReceipt:
    """Fail-closed receipt parser: a receipt that fails any check below raises, never passes.

    It does not compare free-text ``detail`` or ``probe_unsupported`` with the
    disk or the descriptor table, so a hand-written receipt can still say
    something no run observed; only receipts this module builds are vouched for.
    """
    if not isinstance(payload, Mapping):
        raise DiscoveryEvidenceError("receipt must be an object")
    if set(payload) != RECEIPT_KEYS:
        raise DiscoveryEvidenceError(f"receipt fields differ: {sorted(set(payload) ^ RECEIPT_KEYS)}")
    if payload["schema_version"] != RECEIPT_SCHEMA_VERSION:
        raise DiscoveryEvidenceError("wrong receipt schema")
    if payload["adapter_schema_version"] != ADAPTER_SCHEMA_VERSION:
        raise DiscoveryEvidenceError("wrong adapter schema")
    host = _member(payload["host"], HOSTS, field="host")
    status = _member(payload["host_version_status"], HOST_VERSION_STATUSES, field="host_version_status")
    if (status == "no_approved_probe") == (host in _version_probed()):
        raise DiscoveryEvidenceError(
            f"host_version_status {status} contradicts the approved version probe set for {host}"
        )
    version = payload["host_version"]
    if status == "observed":
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise DiscoveryEvidenceError("an observed host version must be a version token")
    elif version is not None:
        raise DiscoveryEvidenceError(f"host_version must be null when its status is {status}")
    command = payload["version_command"]
    expected_command = [] if status in ("no_approved_probe", "not_requested") else [host, "--version"]
    if command != expected_command:
        raise DiscoveryEvidenceError(f"version_command must be {expected_command} when its status is {status}")
    if type(payload["credential_required"]) is not bool:
        raise DiscoveryEvidenceError("credential_required must be a bool")
    started = _stamp(payload["started_at"], field="started_at")
    ended = _stamp(payload["ended_at"], field="ended_at")
    if ended < started:
        raise DiscoveryEvidenceError("ended_at precedes started_at")
    mechanism = _member(payload["discovery_mechanism"], DISCOVERY_MECHANISMS, field="discovery_mechanism")
    scope = _member(payload["scope"], SCOPES, field="scope")
    bound = DISCOVERY_MECHANISM_HOST_SCOPE.get(mechanism)
    if bound is not None and bound != (host, scope):
        raise DiscoveryEvidenceError(
            f"discovery_mechanism {mechanism!r} belongs to {bound[0]}/{bound[1]} only, not {host}/{scope}"
        )
    cleanup = _member(payload["cleanup"], CLEANUP_RESULTS, field="cleanup")
    stages = _parse_stages(payload["stages"], discovery_mechanism=mechanism)
    discovered = stages[1]
    if mechanism != "none":
        if payload["credential_required"] or payload["target_path"] != host_adapter(host).repo_path:
            raise DiscoveryEvidenceError("the discovery probe requires its credential-free repo scan path")
        if discovered.reason != "probe_disabled":
            if (discovered.reason == "pack_not_installed") != (stages[0].outcome != "observed"):
                raise DiscoveryEvidenceError("discovery reason contradicts the installed pack")
            version_failed = host == "codex" and status in ("probe_failed", "output_unrecognized")
            expected_reason = "version_probe_failed" if version_failed else "host_version_unobserved"
            if discovered.reason == "version_probe_failed" and not version_failed:
                raise DiscoveryEvidenceError("version_probe_failed requires a failed Codex version check")
            if discovered.reason != "pack_not_installed" and (
                (discovered.reason == expected_reason) != (status != "observed") or status == "not_requested"
            ):
                raise DiscoveryEvidenceError("discovery reason contradicts the host version")
    if mechanism == "none" and cleanup != "nothing_created":
        raise DiscoveryEvidenceError("cleanup must be nothing_created without a discovery probe")
    if cleanup == "probe_temp_roots_left" and (discovered.outcome, discovered.reason) != ("hold", "probe_failed"):
        raise DiscoveryEvidenceError("cleanup probe_temp_roots_left requires discovered hold / probe_failed")
    if cleanup == "probe_temp_roots_removed" and discovered.reason in NOT_PROBED_REASONS:
        raise DiscoveryEvidenceError(f"cleanup {cleanup} contradicts discovered reason {discovered.reason!r}")
    if cleanup == "nothing_created" and mechanism != "none" and discovered.reason not in NOT_PROBED_REASONS:
        raise DiscoveryEvidenceError(f"cleanup {cleanup} contradicts discovered reason {discovered.reason!r}")
    return ProbeReceipt(
        host=host,
        scope=scope,
        os=_member(payload["os"], OPERATING_SYSTEMS, field="os"),
        target_path=_relative_path(payload["target_path"], field="target_path"),
        adapter_schema_version=ADAPTER_SCHEMA_VERSION,
        transform=_member(payload["transform"], TRANSFORMS, field="transform"),
        source_digest=_digest(payload["source_digest"], field="source_digest"),
        catalog_revision=_digest(payload["catalog_revision"], field="catalog_revision"),
        host_version=version,
        host_version_status=status,
        version_command=tuple(command),
        discovery_mechanism=mechanism,
        credential_required=payload["credential_required"],
        probe_unsupported=_text(payload["probe_unsupported"], field="probe_unsupported"),
        started_at=payload["started_at"],
        ended_at=payload["ended_at"],
        cleanup=cleanup,
        stages=stages,
    )


def _kind(path: Path) -> str:
    """``absent``, ``dir``, ``file`` or ``other``; any other ``OSError`` propagates.

    ``Path.is_dir`` and ``Path.is_file`` return False on any ``OSError`` on
    Python 3.14, which would report an unreadable path as an absent one;
    3.11 to 3.13 raise. Stat explicitly so every version behaves the same.
    """
    try:
        mode = path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return "absent"
    if stat.S_ISDIR(mode):
        return "dir"
    return "file" if stat.S_ISREG(mode) else "other"


def _installed_stage(root: Path, target_path: str, expected: Mapping[str, str]) -> StageRecord:
    """Compare the scan path's bytes with the pack inventory; read-only.

    Files beside the pack, including ones a newer pack retired, are not
    checked: ``match`` means every pack file is present and byte-identical.
    """
    target = root.absolute().joinpath(*PurePosixPath(target_path).parts)
    total = len(expected)
    unreadable = StageRecord("installed", "hold", "unreadable", f"scan path unreadable at {target_path}")
    try:
        # The installers' own rule: no symlink anywhere from the scan path's
        # parent down to a file, since a symlink could point the host
        # elsewhere. Manifest paths are OMH's own, so the unsafe-path refusal
        # that shares this ValueError cannot fire here.
        paths = [(_checked_path(target, relative), digest) for relative, digest in sorted(expected.items())]
    except ValueError:
        return StageRecord(
            "installed",
            "hold",
            "symlink",
            f"symlink in the scan path at {target_path}; the installers refuse to write through one",
        )
    except OSError:
        return unreadable
    try:
        if _kind(target) != "dir":
            return StageRecord("installed", "not_observed", "absent", f"no scan directory at {target_path}")
        missing = differ = 0
        for path, digest in paths:
            if _kind(path) != "file":
                missing += 1
            elif sha256_file(path) != digest:
                differ += 1
    except OSError:
        return unreadable
    if missing == total:
        return StageRecord(
            "installed", "not_observed", "absent", f"none of the {total} pack files are present at {target_path}"
        )
    if missing or differ:
        return StageRecord(
            "installed",
            "hold",
            "partial" if missing else "modified",
            f"{total - missing - differ} of {total} pack files match at {target_path}; {missing} missing, {differ} differ",
        )
    return StageRecord(
        "installed", "observed", "match", f"all {total} pack files match the pack inventory at {target_path}"
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _os_name() -> str:
    # `sys.platform`, not `platform.system()`: on Windows with Python 3.11 the
    # latter shells out to `ver`.
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    return "linux" if sys.platform.startswith("linux") else "other"


InstalledRead = tuple[StageRecord, datetime, datetime]


def read_installed(
    root: Path, target_path: str, files: Mapping[str, str], clock: Callable[[], datetime] = _utc_now
) -> InstalledRead:
    """The ``installed`` stage under ``root`` against the pack inventory's ``files``.

    Returned with the window that bracketed the read.
    """
    started = clock().astimezone(timezone.utc)
    installed = _installed_stage(root, target_path, files)
    # A wall-clock step backwards between the two reads must not void the run.
    ended = max(clock().astimezone(timezone.utc), started)
    return installed, started, ended


def observe_receipt(
    descriptor: ProbeDescriptor,
    *,
    root: Path,
    adapter_manifest: Mapping[str, object],
    inventory: Mapping[str, object],
    host_version: tuple[str, str | None],
    clock: Callable[[], datetime] = _utc_now,
    read: InstalledRead | None = None,
    discovery: DiscoveryProbeResult | None = None,
) -> ProbeReceipt:
    """A parsed receipt for ``read``, or for a fresh read under ``root`` when none is given.

    Hosts that share a scan path pass the one read, so every receipt's window
    is the window that bracketed the read it reports. ``discovery`` is the
    result of this row's discovery probe, or None when the row has none.
    """
    if read is None:
        files = inventory["files"]
        if not isinstance(files, Mapping):
            raise DiscoveryEvidenceError("pack inventory has no file digests")
        read = read_installed(root, descriptor.target_path, files, clock)
    installed, started, ended = read
    status, version = host_version
    if discovery is None:
        later = [
            StageRecord(stage, "not_observed", LATER_STAGE_REASON, "no OMH probe observes this stage")
            for stage in STAGES[1:]
        ]
        cleanup = "nothing_created"
    else:
        later = [
            discovery.stage,
            *(
                StageRecord(stage, "not_observed", LATER_STAGE_PROBED_REASON, "no OMH probe observes this stage")
                for stage in STAGES[2:]
            ),
        ]
        cleanup = discovery.cleanup
    payload = {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "host": descriptor.host,
        "scope": descriptor.scope,
        "os": _os_name(),
        "target_path": descriptor.target_path,
        "adapter_schema_version": adapter_manifest["schema_version"],
        "transform": adapter_manifest["transform"],
        "source_digest": inventory["source_digest"],
        "catalog_revision": inventory["catalog_revision"],
        "host_version": version,
        "host_version_status": status,
        "version_command": [] if status == "not_requested" else list(descriptor.version_command or ()),
        "discovery_mechanism": descriptor.discovery_mechanism,
        "credential_required": descriptor.credential_required,
        "probe_unsupported": descriptor.probe_unsupported,
        "started_at": started.strftime(_STAMP_FORMAT),
        "ended_at": ended.strftime(_STAMP_FORMAT),
        "cleanup": cleanup,
        "stages": [record.to_json() for record in (installed, *later)],
    }
    # Built through the parser: a receipt this producer cannot make valid
    # raises here instead of being emitted.
    return parse_receipt(payload)


@dataclass(frozen=True, slots=True)
class DiscoveryProbeResult:
    """What one discovery probe observed: the ``discovered`` stage and its cleanup."""

    stage: StageRecord
    cleanup: str


def _discovered_stage(reason: str, detail: str) -> StageRecord:
    return StageRecord("discovered", DISCOVERED_REASONS[reason], reason, detail)


def _skill_names(expected: Mapping[str, str]) -> tuple[str, ...]:
    """The skill directory names of a pack inventory: every ``<name>/SKILL.md``."""
    return tuple(
        sorted({path.split("/", 1)[0] for path in expected if path.count("/") == 1 and path.endswith("/SKILL.md")})
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("non-JSON constant")


def _parse_codex_skill_list(
    stdout: bytes, *, expected: Mapping[str, str], project: Path, target_path: str, version: str,
) -> tuple[str, str]:
    """Accept only two correlated successful responses for this version and this single cwd."""
    invalid = ("output_unrecognized", "invalid Codex initialization or skills/list response")
    if stdout.count(b"\n") != 2 or not stdout.endswith(b"\n"):
        return invalid
    try:
        replies = [
            json.loads(line.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
            for line in stdout[:-1].split(b"\n")
        ]
    except (ValueError, RecursionError):
        return invalid
    for index, reply in enumerate(replies, 1):
        if (
            not isinstance(reply, dict) or set(reply) != {"id", "result"}
            or type(reply["id"]) is not int or reply["id"] != index or not isinstance(reply["result"], dict)
        ):
            return invalid
    agent = replies[0]["result"].get("userAgent")
    if not isinstance(agent, str) or agent.partition(" ")[0] not in (f"omh/{version}", f"codex_cli_rs/{version}"):
        return invalid
    if set(replies[1]["result"]) != {"data"}:
        return invalid
    data = replies[1]["result"]["data"]
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        return invalid
    batch = data[0]
    skills = batch.get("skills")
    if "error" in batch or batch.get("cwd") != str(project) or batch.get("errors") != [] or not isinstance(skills, list):
        return invalid
    names = _skill_names(expected)
    locations: dict[str, list[str]] = {}
    for skill in skills:
        if (
            not isinstance(skill, dict)
            or not all(isinstance(skill.get(key), str) and skill[key] for key in ("name", "path", "scope"))
            or type(skill.get("enabled")) is not bool
        ):
            return invalid
        name = skill["name"]
        if name in names and (skill["scope"] != "repo" or not skill["enabled"]):
            return "output_unrecognized", "expected an enabled repo entry for each listed pack skill"
        locations.setdefault(name, []).append(skill["path"])
    return _classify_locations(names, locations, project, target_path)


def _parse_opencode_skill_list(
    stdout: bytes, *, expected: Mapping[str, str], project: Path, target_path: str,
) -> tuple[str, str]:
    """``(reason, detail)`` for one ``opencode debug skill`` output.

    Only counts and ``target_path`` reach the detail; a location string from
    the host never does.
    """
    try:
        items = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return "output_unrecognized", "`opencode debug skill` output is not JSON"
    if not isinstance(items, list) or not all(
        isinstance(item, Mapping) and isinstance(item.get("name"), str) and isinstance(item.get("location"), str)
        for item in items
    ):
        return "output_unrecognized", "`opencode debug skill` output is not a list of {name, location} objects"
    locations: dict[str, list[str]] = {}
    for item in items:
        locations.setdefault(item["name"], []).append(item["location"])
    return _classify_locations(_skill_names(expected), locations, project, target_path)


def _classify_locations(
    names: tuple[str, ...], locations: Mapping[str, list[str]], project: Path, target_path: str,
) -> tuple[str, str]:
    total = len(names)
    if not total:
        return "output_unrecognized", "the pack contains no skill definitions"
    matched = outside = missing = 0
    for name in names:
        wanted = project / target_path / name / "SKILL.md"
        candidates = locations.get(name, [])
        if len(candidates) == 1 and candidates[0] == str(wanted):
            matched += 1
        elif candidates:
            outside += 1
        else:
            missing += 1
    if matched == total:
        return "listed", f"{matched} of {total} pack skills are listed at {target_path}"
    if outside:
        return "location_outside_scan_path", f"{outside} of {total} pack skills lack a unique location at {target_path}"
    if not matched:
        return "absent", f"none of the {total} pack skills is listed at {target_path}"
    return "partial", f"{matched} of {total} pack skills are listed at {target_path}; {missing} missing"


def _probe_in(
    project: Path, *, executable: str, version: str, descriptor: ProbeDescriptor, expected: Mapping[str, str],
) -> StageRecord:
    from . import opencode_skill_probe

    # The installed bytes matched these generated definitions. Never copy or
    # execute anything from the operator's tree, including project plugins.
    (project / ".git").mkdir()
    target = project / descriptor.target_path
    for name in _skill_names(expected):
        relative = f"{name}/SKILL.md"
        path = _checked_path(target, relative)
        path.parent.mkdir(parents=True)
        path.write_bytes(expected[relative].encode("utf-8"))
    codex = descriptor.host == "codex"
    label = "Codex skills/list" if codex else "`opencode debug skill`"
    listing = opencode_skill_probe.run_codex_listing if codex else opencode_skill_probe.run_listing
    try:
        status, output = listing(project, executable)
    except opencode_skill_probe.ProbeUnavailable:
        return _discovered_stage("probe_failed", f"no network-denied sandbox available for {label}")
    except OSError:
        return _discovered_stage("probe_failed", f"{label} did not complete: spawn error or timeout")
    if output.truncated:
        return _discovered_stage("output_unrecognized", f"{label} output incomplete or too large")
    if status != 0:
        return _discovered_stage("probe_failed", f"{label} exited {status}")
    if codex:
        reason, detail = _parse_codex_skill_list(
            output.data, expected=expected, project=project, target_path=descriptor.target_path, version=version,
        )
    else:
        reason, detail = _parse_opencode_skill_list(
            output.data, expected=expected, project=project, target_path=descriptor.target_path,
        )
    return _discovered_stage(reason, detail)


def _external_binary(executable: str, project_root: Path) -> bool:
    """Do not treat a checkout's executable or a relative PATH entry as a trusted host."""
    binary = Path(executable)
    try:
        root = project_root.resolve()
        return (
            binary.is_absolute()
            and not binary.is_relative_to(root)
            and not binary.resolve().is_relative_to(root)
        )
    except (OSError, RuntimeError):
        return False


def _codex_version(executable: str | None, project_root: Path) -> tuple[str, str | None]:
    """Use the listing's executable and fence even for --version."""
    from . import opencode_skill_probe

    if not executable:
        return "executable_missing", None
    if not _external_binary(executable, project_root):
        return "probe_failed", None
    try:
        with tempfile.TemporaryDirectory(prefix="omh-codex-version-", dir="/tmp") as directory:
            status, output = opencode_skill_probe.run_codex_version(Path(directory).resolve(), executable)
    except (OSError, ValueError):
        return "probe_failed", None
    if status or output.truncated:
        return "probe_failed", None
    match = re.fullmatch(rb"codex-cli ([0-9]+\.[0-9]+\.[0-9]+)\r?\n?", output.data)
    return ("observed", match[1].decode("ascii")) if match else ("output_unrecognized", None)


def _repo_discovery_probe(
    executable: str | None,
    version: str,
    descriptor: ProbeDescriptor,
    *,
    project_root: Path,
    expected: Mapping[str, str],
) -> DiscoveryProbeResult:
    """List an isolated repo layout, never run a host inside the inspected project."""
    if executable is None:
        return DiscoveryProbeResult(
            _discovered_stage("executable_missing", "host executable missing; no discovery probe ran"),
            "nothing_created",
        )
    if not _external_binary(executable, project_root):
        return DiscoveryProbeResult(
            _discovered_stage("probe_setup_failed", "refused a relative or project-local host executable"),
            "nothing_created",
        )
    try:
        root = Path(tempfile.mkdtemp(prefix="omh-discovery-probe-", dir="/tmp" if descriptor.host == "codex" else None))
    except OSError:
        return DiscoveryProbeResult(
            _discovered_stage("probe_setup_failed", "could not create the discovery directory"), "nothing_created",
        )
    cleanup = "probe_temp_roots_removed"
    try:
        stage = _probe_in(
            root.resolve(), version=version, executable=executable, descriptor=descriptor, expected=expected,
        )
    except (OSError, ValueError):
        stage = _discovered_stage("probe_failed", "probe temporary roots could not be prepared")
    finally:
        try:
            shutil.rmtree(root)
        except OSError:
            cleanup = "probe_temp_roots_left"
            stage = _discovered_stage("probe_failed", "probe temporary roots could not be removed")
    return DiscoveryProbeResult(stage, cleanup)


def _discovery_for(
    descriptor: ProbeDescriptor,
    *,
    project_root: Path,
    installed: StageRecord,
    host_version: tuple[str, str | None],
    expected: Mapping[str, str],
    enabled: bool,
    codex_executable: str | None,
    probe: Callable[..., DiscoveryProbeResult] | None,
) -> DiscoveryProbeResult:
    """The discovery result of one probed row, or a not-run result that says why."""
    if not enabled:
        return DiscoveryProbeResult(
            _discovered_stage("probe_disabled", f"use --probe-{descriptor.host} to check discovery in an isolated project"),
            "nothing_created",
        )
    if installed.outcome != "observed":
        return DiscoveryProbeResult(
            _discovered_stage(
                "pack_not_installed", "no discovery probe ran: the pack is not installed at the scan path"
            ),
            "nothing_created",
        )
    if descriptor.host == "codex" and host_version[0] in ("probe_failed", "output_unrecognized"):
        return DiscoveryProbeResult(
            _discovered_stage("version_probe_failed", "sandboxed Codex version check failed or returned invalid output"),
            "nothing_created",
        )
    if host_version[0] != "observed":
        return DiscoveryProbeResult(
            _discovered_stage(
                "host_version_unobserved", f"no discovery probe ran: host version {host_version[0]}"
            ),
            "nothing_created",
        )
    if probe is not None:
        return probe(descriptor, project_root=project_root, expected=expected)
    executable = codex_executable if descriptor.host == "codex" else shutil.which("opencode")
    return _repo_discovery_probe(executable, host_version[1], descriptor, project_root=project_root, expected=expected)


@dataclass(frozen=True, slots=True)
class CurrentPack:
    """What a receipt must still match to be current: pack, scan path, OS, host version."""

    catalog_revision: str
    source_digests: Mapping[str, str]
    target_paths: Mapping[tuple[str, str], str]
    os: str
    host_versions: Mapping[str, str | None]


@dataclass(frozen=True, slots=True)
class MatrixRow:
    host: str
    scope: str
    evidence_class: str
    highest_observed_stage: str | None
    installed: str
    installed_reason: str
    installed_detail: str | None
    host_version: str | None
    host_version_status: str
    source_digest: str | None
    catalog_revision: str | None
    observed_at: str | None
    freshness: str
    probe_unsupported: str | None

    def to_json(self) -> dict[str, object]:
        return {
            "host": self.host,
            "scope": self.scope,
            "evidence_class": self.evidence_class,
            "highest_observed_stage": self.highest_observed_stage,
            "installed": self.installed,
            "installed_reason": self.installed_reason,
            "installed_detail": self.installed_detail,
            "host_version": self.host_version,
            "host_version_status": self.host_version_status,
            "source_digest": self.source_digest,
            "catalog_revision": self.catalog_revision,
            "observed_at": self.observed_at,
            "freshness": self.freshness,
            "probe_unsupported": self.probe_unsupported,
        }


def _freshness(receipt: ProbeReceipt, current: CurrentPack) -> str:
    # OS is compared, but freshness does not identify the machine.
    if (
        receipt.source_digest != current.source_digests[receipt.host]
        or receipt.catalog_revision != current.catalog_revision
        or receipt.target_path != current.target_paths[(receipt.host, receipt.scope)]
        or receipt.os != current.os
    ):
        return "stale"
    now = current.host_versions.get(receipt.host)
    if receipt.host_version is None or now is None:
        return "version_unverified"
    return "current" if receipt.host_version == now else "stale"


def _evidence_class(receipt: ProbeReceipt) -> str:
    if any(record.outcome == "hold" for record in receipt.stages):
        return "hold"
    highest = receipt.highest_observed_stage()
    return f"observed_through_{highest}" if highest else "not_observed"


def summarize_receipts(
    receipts: Iterable[ProbeReceipt], *, current: CurrentPack, scopes: Iterable[str] = SCOPES
) -> tuple[MatrixRow, ...]:
    """One row per host and scope, sorted; a host and scope without a receipt is an explicit row."""
    wanted = tuple(sorted({_member(scope, SCOPES, field="scope") for scope in scopes}))
    indexed: dict[tuple[str, str], ProbeReceipt] = {}
    for receipt in receipts:
        key = (receipt.host, receipt.scope)
        if key in indexed:
            raise DiscoveryEvidenceError(f"duplicate receipt for {receipt.host} {receipt.scope}")
        indexed[key] = receipt
    rows: list[MatrixRow] = []
    for host in HOSTS:
        for scope in wanted:
            receipt = indexed.get((host, scope))
            if receipt is None:
                rows.append(
                    MatrixRow(
                        host=host,
                        scope=scope,
                        evidence_class="no_receipt",
                        highest_observed_stage=None,
                        installed="no_receipt",
                        installed_reason="no_receipt",
                        installed_detail=None,
                        host_version=None,
                        host_version_status="no_receipt",
                        source_digest=None,
                        catalog_revision=None,
                        observed_at=None,
                        freshness="no_receipt",
                        probe_unsupported=None,
                    )
                )
                continue
            installed = receipt.stage("installed")
            rows.append(
                MatrixRow(
                    host=host,
                    scope=scope,
                    evidence_class=_evidence_class(receipt),
                    highest_observed_stage=receipt.highest_observed_stage(),
                    installed=installed.outcome,
                    installed_reason=installed.reason,
                    installed_detail=installed.detail,
                    host_version=receipt.host_version,
                    host_version_status=receipt.host_version_status,
                    source_digest=receipt.source_digest,
                    catalog_revision=receipt.catalog_revision,
                    observed_at=receipt.started_at,
                    freshness=_freshness(receipt, current),
                    probe_unsupported=receipt.probe_unsupported,
                )
            )
    return tuple(rows)


def load_evidence_receipts(path: Path) -> tuple[ProbeReceipt, ...]:
    """Receipts from an earlier ``--json`` payload; one malformed entry fails the load.

    Read as bytes, so ``json`` detects UTF-8 (with or without a BOM), UTF-16,
    or UTF-32, whichever encoding the shell redirect wrote.
    """
    payload = json.loads(path.read_bytes())
    if not isinstance(payload, Mapping) or payload.get("schema_version") != EVIDENCE_SCHEMA_VERSION:
        raise DiscoveryEvidenceError(f"{path.name} is not an {EVIDENCE_SCHEMA_VERSION} payload")
    receipts = payload.get("receipts")
    if not isinstance(receipts, list):
        raise DiscoveryEvidenceError(f"{path.name} has no receipts list")
    return tuple(parse_receipt(item) for item in receipts)


def build_agent_skills_evidence(
    *,
    project_root: Path | None = None,
    user_home: Path | None = None,
    scopes: Iterable[str] = SCOPES,
    stored_receipts: Iterable[ProbeReceipt] | None = None,
    version_probe: Callable[[str], tuple[str, str | None]] | None = None,
    probe_opencode: bool = False,
    probe_codex: bool = False,
    discovery_probe: Callable[..., DiscoveryProbeResult] | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, object]:
    """The host evidence matrix, observed now or read from stored receipts.

    Without ``stored_receipts`` it observes ``installed`` for every host in
    each scope (repo under ``project_root``, user under ``user_home``; both
    required). Each isolated repo probe requires its own opt-in.
    With them it reads no scan path and reports how each stored receipt
    compares with the current pack and the host version observed now.
    """
    wanted = tuple(sorted({_member(scope, SCOPES, field="scope") for scope in scopes}))
    observing = stored_receipts is None
    if probe_codex and (not observing or "repo" not in wanted):
        raise DiscoveryEvidenceError("--probe-codex requires a live repo scan")
    if probe_opencode and (not observing or "repo" not in wanted):
        raise DiscoveryEvidenceError("--probe-opencode requires a live repo scan")
    if observing:
        if project_root is None or user_home is None:
            raise DiscoveryEvidenceError("observing scan paths needs both a project root and a user home")
        # A mistyped root would otherwise report every pack as absent.
        for label, root in (("project root", project_root), ("user home", user_home)):
            if _kind(root) != "dir":
                raise DiscoveryEvidenceError(f"{label} is not a directory: {root}")
    # Ignore profile shims and relative PATH entries for the isolated Codex probe.
    codex_executable = shutil.which("codex", path="/usr/bin:/bin") if probe_codex else None
    if version_probe is None:
        from ..coding.executor_readiness import agent_cli_version

        def version_probe(host: str) -> tuple[str, str | None]:
            if probe_codex:
                if host == "codex":
                    return _codex_version(codex_executable, project_root)
                if host != "opencode" or not probe_opencode:
                    return "not_requested", None
            # Apply the same project-local refusal before the pre-existing
            # version check. Waiting until discovery would already run it.
            if host in ("codex", "opencode") and project_root is not None:
                executable = shutil.which(host)
                if executable and not _external_binary(executable, project_root):
                    return "probe_failed", None
            return agent_cli_version(host)
    files = agent_skill_files()
    # One inventory per pack: the six `.agents` hosts copy the portable pack,
    # Claude Code its own copy (`host_pack_files`), so the digest a receipt
    # binds is its host's pack's. `catalog_revision` stays the portable
    # pack's, the one catalog both copies are generated from.
    receipt = agent_skills_manifest(files)
    catalog_revision = receipt["catalog_revision"]
    host_files = {host: agent_skills_manifest(host_pack_files(host, files))["files"] for host in HOSTS}
    inventories = {
        host: {**receipt, "files": host_files[host], "source_digest": pack_source_digest(host_files[host])}
        for host in HOSTS
    }
    manifests = {host: host_adapter_manifest(host, files) for host in HOSTS}
    all_descriptors = probe_descriptors()
    probed = {descriptor.host for descriptor in all_descriptors if descriptor.version_command}
    versions = {host: version_probe(host) if host in probed else ("no_approved_probe", None) for host in HOSTS}
    descriptors = tuple(descriptor for descriptor in all_descriptors if descriptor.scope in wanted)
    current = CurrentPack(
        catalog_revision=catalog_revision,
        source_digests={host: inventories[host]["source_digest"] for host in HOSTS},
        target_paths={(descriptor.host, descriptor.scope): descriptor.target_path for descriptor in descriptors},
        os=_os_name(),
        host_versions={host: version for host, (_status, version) in versions.items()},
    )
    if observing:
        # The live roots were validated before the version checks.
        assert project_root is not None and user_home is not None
        # Hosts that share a scan path read the same pack bytes once, and
        # every receipt for that path carries that read's window.
        reads: dict[tuple[str, str, str], InstalledRead] = {}
        receipts_list = []
        for descriptor in descriptors:
            root = project_root if descriptor.scope == "repo" else user_home
            key = (descriptor.scope, descriptor.target_path, inventories[descriptor.host]["source_digest"])
            if key not in reads:
                reads[key] = read_installed(root, descriptor.target_path, host_files[descriptor.host], clock)
            discovery = None
            if descriptor.discovery_mechanism != "none":
                discovery = _discovery_for(
                    descriptor,
                    project_root=project_root,
                    installed=reads[key][0],
                    host_version=versions[descriptor.host],
                    expected=host_pack_files(descriptor.host, files),
                    enabled=probe_codex if descriptor.host == "codex" else probe_opencode,
                    codex_executable=codex_executable,
                    probe=discovery_probe,
                )
            read = reads[key]
            if discovery and discovery.stage.reason not in NOT_PROBED_REASONS:
                read = (read[0], read[1], max(read[2], clock().astimezone(timezone.utc)))
            receipts_list.append(
                observe_receipt(
                    descriptor,
                    root=root,
                    adapter_manifest=manifests[descriptor.host],
                    inventory=inventories[descriptor.host],
                    host_version=versions[descriptor.host],
                    read=read,
                    discovery=discovery,
                )
            )
        receipts = tuple(receipts_list)
    else:
        receipts = tuple(receipt for receipt in stored_receipts if receipt.scope in wanted)
    matrix = summarize_receipts(receipts, current=current, scopes=wanted)
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "receipt_source": "observed" if observing else "stored",
        "scopes": list(wanted),
        "current": {
            "catalog_revision": catalog_revision,
            "os": current.os,
            "hosts": {
                host: {
                    "source_digest": inventories[host]["source_digest"],
                    "host_version": versions[host][1],
                    "host_version_status": versions[host][0],
                }
                for host in HOSTS
            },
        },
        # Scan paths this run could not read; empty with stored receipts,
        # whose reads happened in the run that recorded them.
        "unread_scan_paths": [
            {"host": row.host, "scope": row.scope}
            for row in matrix
            if observing and row.installed_reason == "unreadable"
        ],
        # Discovery requests this run could not complete, including setup failures.
        "unobserved_probes": [
            {"host": receipt.host, "scope": receipt.scope, "reason": receipt.stage("discovered").reason}
            for receipt in receipts
            if observing
            and receipt.discovery_mechanism != "none"
            and receipt.stage("discovered").reason in UNOBSERVED_PROBE_REASONS
        ],
        "receipts": [receipt.to_json() for receipt in receipts],
        "matrix": [row.to_json() for row in matrix],
        "claim_boundary": OBSERVED_CLAIM_BOUNDARY if observing else STORED_CLAIM_BOUNDARY,
    }


def format_agent_skills_evidence(payload: Mapping[str, object]) -> str:
    """Plain-text matrix: one line per host and scope, then the boundary."""
    current = payload["current"]
    revision = current["catalog_revision"] if isinstance(current, Mapping) else ""
    lines = [
        f"Agent Skills host evidence ({payload['receipt_source']} receipts), pack catalog revision {str(revision)[:12]}",
    ]
    matrix, receipts = payload["matrix"], payload["receipts"]
    if not isinstance(matrix, list) or not isinstance(receipts, list):
        raise DiscoveryEvidenceError("evidence matrix and receipts must be lists")
    for row in matrix:
        version = row["host_version"] or f"not observed ({row['host_version_status']})"
        lines.append(
            f"  {row['host']:<9} {row['scope']:<5} {row['evidence_class']:<26} "
            f"host version {version}; freshness {row['freshness']}"
        )
        lines.append(f"  {'':<15} installed: {row['installed_detail'] or 'no receipt for this host and scope'}")
    for receipt in receipts:
        if receipt["discovery_mechanism"] != "none":
            stage = receipt["stages"][1]
            lines.append(f"  {receipt['host']} {receipt['scope']} discovery ({stage['reason']}): {stage['detail']}")
    lines.append(
        "Discovered, nominated, loaded, executed: not observed for every row without a discovery probe "
        "(probe_unsupported); --json carries each row's reason."
    )
    lines.append(f"Boundary: {payload['claim_boundary']}")
    return "\n".join(lines)
