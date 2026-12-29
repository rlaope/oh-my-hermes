"""Workflow artifact engines and Hermes-facing workflow contracts."""


def _execution_claim_keys() -> frozenset[str]:
    """Keys that would turn a non-execution record into a claim that work ran."""
    return frozenset(
        {
            "applied",
            "attempted",
            "completed",
            "dispatched",
            "effect_applied",
            "enforced",
            "executed",
            "execution",
            "execution_result",
            "exit_code",
            "external_ref",
            "host_applied",
            "observed",
            "observed_at",
            "observed_result",
            "outcome",
            "performed",
            "ran",
            "result",
            "status",
            "succeeded",
            "success",
        }
    )
