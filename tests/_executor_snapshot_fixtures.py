"""Build independent, time-pinned snapshots for delegation and fanout tests."""

from omh.coding.executor_capability_snapshots import build_executor_capability_snapshot


def observed_codex_snapshot(capability: str, evidence_ref: str, *, surface: str = "local_cli") -> dict:
    return build_executor_capability_snapshot(
        executor="codex",
        capabilities={
            capability: {
                "status": "host_observed",
                "scope": {"surface": surface},
                "evidence_ref": evidence_ref,
                "observed_at": "2026-08-13T12:00:00Z",
            }
        },
        recorded_at="2026-08-13T12:01:00Z",
    )


def unknown_patch_snapshot(executor: str) -> dict:
    return build_executor_capability_snapshot(
        executor=executor,
        capabilities={"edit_format_patch": {"status": "unknown"}},
        recorded_at="2026-08-13T12:01:00Z",
    )
