"""Write test observations through the same runtime APIs as the callers."""

from pathlib import Path

from omh.runtime_artifacts import write_delegation, write_runtime_observation, write_wrapper_contract


def record_completed_delegation(run_dir: Path) -> None:
    write_wrapper_contract(
        run_dir,
        {
            "prompt_dispatched": True,
            "hermes_response_observed": True,
            "verification_observed": True,
            "completion_status": "completed",
        },
    )
    write_delegation(run_dir, {"requested": True, "observed": True, "result": "completed"})


def record_session_event(
    directory: Path, session_id: str, profile: str, event: str, *, status: str, **details: str,
) -> None:
    write_runtime_observation(
        directory,
        {
            "target_type": "wrapper_session",
            "target_id": session_id,
            "runtime_profile": profile,
            "event_type": event,
            "status": status,
            **details,
        },
    )
