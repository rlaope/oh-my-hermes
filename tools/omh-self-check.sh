#!/usr/bin/env bash
# Hermes script-only cron entry point. Install in the selected profile's scripts directory.
set -euo pipefail
exec omh quality-evidence self-check --seed "$(date -u +%Y%m%d)" --trials 64 \
  --local-signals --record --alerts-only
