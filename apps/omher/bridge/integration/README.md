# Prompt suggestion tests

Run from `apps/omher` after `pnpm install --frozen-lockfile` and `pnpm exec playwright install chromium`. Use three free ports for concurrent runs (`OMHER_PORT`, `OMHER_MOCK_PORT`, `OMHER_PHONE_PORT`).

The default lanes require no Hermes checkout. Install `websockets>=14`, PyYAML and `ruamel.yaml>=0.18` in a clean environment for the bridge:

```sh
python -m unittest discover -s bridge/tests -v
pnpm exec playwright test
```

The separate `stock-hermes` job in `.github/workflows/omher.yml` is mandatory. Use a fresh Python 3.14 environment and set `STOCK` to an absolute path to a clean NousResearch/hermes-agent checkout. The comparison needs the historical bridge blob in this repository (not a shallow checkout missing the commit). In a disposable shell:

```sh
set -eu
test "$(git -C "$STOCK" rev-parse HEAD)" = 4f19896848cf7d09d934ec99c12f1c2e6c7de6ec
git cat-file -e a5254bebd4941f220b0ab48f8fe612ed4e97849d:apps/omher/bridge/omher_bridge.py
python -m pip install -e "$STOCK" pyyaml
export PLAYWRIGHT_BROWSERS_PATH="$HOME/.cache/ms-playwright" # Linux default; adjust for your installation
export HOME="$(mktemp -d)"
export HERMES_HOME="$HOME/.hermes" HERMES_BASE_HOME="$HOME/.hermes" HERMES_MANAGED_DIR="$HOME/managed" OMH_HOME="$HOME/.omh"
export PYTHONPATH="$STOCK:$PWD/bridge/tests" OMHER_PROFILE_PYTHON="$(command -v python)"
python -m unittest discover -s bridge/integration -v
pnpm exec playwright test --config playwright.hermes.config.ts
```

The Python tests use real profile storage, capture and idle publication with the model sender replaced. The browser tests use the real bridge with a fixture gateway, including negative controls. The comparison runs the same UI against both bridge versions, not two packaged apps. No provider credentials or live gateway are needed. Missing Hermes or baseline objects are failures, not skips.
