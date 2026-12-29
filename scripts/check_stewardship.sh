#!/bin/sh
# The stewardship tests against a built wheel and the local Hermes.
set -eu
cd "$(dirname "$0")/.."
hermes="${HERMES_ROOT:-$HOME/.hermes/hermes-agent}"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
uv build --wheel -q -o "$out"
exec uv run python tools/run_hermes_tests.py --hermes-root "$hermes" --hermes-python "$hermes/.venv/bin/python" \
  --omh-wheel "$out"/*.whl test_cron_repair test_stewardship
