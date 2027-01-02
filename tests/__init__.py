"""Local test package so cross-module test fixtures resolve consistently."""

from . import _run_temp  # noqa: F401  (private temp directory for this run)
