"""Fresh-process probe for tui_perf.py's warmup case, using the test host and temporary homes."""

import json
import os
import sys
import time
from unittest.mock import patch


def measure(delay_ms: int) -> dict[str, float]:
    # The parent points PYTHONPATH at the checkout being measured and its tests.
    from test_plugin_import_warmup import _Context, bundle

    context = _Context()
    with patch.object(bundle, "_admit_host", return_value=None):
        start = time.perf_counter()
        bundle.register(context)
        registered = time.perf_counter()
    if delay_ms:
        time.sleep(delay_ms / 1000)
    call = time.perf_counter()
    result = context.hooks["pre_llm_call"](
        user_message="fix the flaky test in tests/test_cli.py and open a PR",
        session_id="perf", turn_id="t1", platform="tui", is_first_turn=True,
        omh_home=os.environ["OMH_HOME"], hermes_home=os.environ["HERMES_HOME"],
    )
    end = time.perf_counter()
    return {"register_ms": (registered - start) * 1000, "first_call_ms": (end - call) * 1000,
            "total_ms": (end - start) * 1000, "context_bytes": len((result or {}).get("context", "").encode())}


if __name__ == "__main__":
    print(json.dumps(measure(int(sys.argv[1]))))
