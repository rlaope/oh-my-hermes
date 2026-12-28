#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
exec pnpm e2e 'fast-mode.spec.ts'
