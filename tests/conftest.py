"""Activate the private per-run temp directory for every pytest run."""

from __future__ import annotations

import _run_temp  # noqa: F401  (private temp directory for this run)
