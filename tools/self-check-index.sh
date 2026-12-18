#!/usr/bin/env bash
# Operator-only read. Supply the resulting JSON to --issue-index. Titles stay local.
set -euo pipefail
gh api -X GET repos/rlaope/oh-my-hermes/issues -f state=all -f sort=updated -f direction=desc -F per_page=100 \
  --jq '[.[] | {number, title, state, kind: (if .pull_request then "pr" else "issue" end)}]'
