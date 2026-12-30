"""Fresh run bindings and explicit signals for executor progress tests."""

from omh.executor_progress import build_progress_binding, build_safe_progress_signal, write_progress_binding
from omh.paths import OmhPaths


def build_run_binding(run_id: str, profile: str, **details) -> dict:
    return build_progress_binding(
        target_type="run",
        target_id=run_id,
        executor_profile=profile,
        **details,
    )


def write_run_binding(paths: OmhPaths, run_id: str, profile: str, **details) -> dict:
    return write_progress_binding(paths, build_run_binding(run_id, profile, **details))


def explicit_signal(profile: str, event_type: str, summary: str, **details) -> dict:
    return build_safe_progress_signal(
        executor_profile=profile,
        explicit_event_type=event_type,
        explicit_summary=summary,
        **details,
    )
