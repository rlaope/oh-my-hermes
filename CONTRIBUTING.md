# Contributing

Thanks for helping improve oh-my-hermes.

## First contribution

For your first contribution, browse the [open good first issues](https://github.com/rlaope/oh-my-hermes/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22good%20first%20issue%22), read the [pull request checklist](#pull-request-checklist), and follow the [required commit sign-off instructions](#sign-your-commits-required).

## Development Setup

For Python development, use Python 3.11 or newer and [install uv](https://docs.astral.sh/uv/getting-started/installation/). Run the following commands from the repository root. For desktop app contributions, follow the separate [omher desktop app setup](#working-on-the-omher-desktop-app) instead.

```sh
uv sync --group lint
PYTHONPATH=tests uv run python -m unittest discover -s tests
```

The development install uses setuptools' strict editable mode. Its auxiliary
`build/__editable__.*` tree links to the implementation files through the same
`omh` package layout as a wheel. This makes the package's inline types and
definitions readable by basedpyright without evaluating runtime import hooks.
Select the project's `.venv` interpreter in your editor; `pyrightconfig.json`
gives tests their documented `PYTHONPATH=tests` import root.

After adding, renaming, or replacing source files, refresh the linked layout:

```sh
uv sync --group lint --reinstall-package oh-my-hermes
```

Keep the auxiliary editable tree while using that environment. This matters
especially on filesystems where setuptools uses hard links instead of symbolic
links. Contributors using pip can select the same layout with
`python -m pip install -e . --config-settings editable_mode=strict`.
The `py.typed` marker exposes the existing annotations; it is not a claim that
every repository file has passed a project-wide strict type check.

Run the static-analysis gate the same way CI does, using the pinned Ruff
version declared under `[dependency-groups] lint` in `pyproject.toml` (no
globally installed `ruff` needed):

```sh
uv run --group lint ruff check src tests
```

### Performance bench

`tools/benchmarks/tui_perf.py` measures the TUI and the plugin hooks offline:
a fake byte-counting terminal, the tests' recording client and replay gateway,
temp homes, no live gateway. Cases: steady, keystroke and busy frames by
transcript size, full redraw, streaming per chunk, keystroke by composer
length, idle and busy wake-ups and bytes, plugin hook latency, and launch to
first frame.

```sh
uv run python -P tools/benchmarks/tui_perf.py [--json] [--case frame]
uv run python -P tools/benchmarks/tui_perf.py --compare ../other-checkout
```

`--compare TREE` runs the same script against TREE (base) and this checkout
(head), alternating rounds on one machine through the repo-root `omh/` shim
(`PYTHONPATH=<tree>:<tree>/tests`), and flags a time metric only beyond
`--tolerance` percent. Compare numbers taken back to back, never across
sessions. `tests/test_tui_perf_bench.py` runs every case at a tiny size so the
output schema cannot rot; it asserts counts only, never wall-clock time.

## Working on the omher desktop app

omher is the desktop app in `apps/omher`. It is MIT licensed like the rest of the
repo, and the Python setup above is not needed for it. What lives where:

- `apps/omher/src` is the React UI.
- `apps/omher/src-tauri/src` is the Rust shell (Tauri).
- `apps/omher/bridge` is the Python bridge between the UI and the Hermes gateway.
- `apps/omher/DESIGN.md` is the desktop UI design contract (tokens, solid-matte
  surface rules, brand marks, contrast floors). Read it before changing UI
  styling or themes.
- `docs/OMHER-BOUNDARY.md` lists what the app may and may not do. Its pin test is
  `tests/test_omher_boundary.py`.

To preview the UI against the mock bridge, you only need **Node** and **pnpm** —
no Rust toolchain or Hermes Agent installation is needed. From `apps/omher`,
install dependencies once, then run the mock bridge in one terminal and the UI
dev server in another:

```sh
pnpm install

# Terminal 1: mock bridge on port 5308
node e2e/mock-bridge.mjs --port 5308

# Terminal 2: UI dev server (connects to ws://127.0.0.1:5308/?token=dev)
pnpm dev
```

For the native desktop app, which starts the real bridge and needs **Rust** and
**Hermes Agent** installed in addition to Node and pnpm, run `pnpm tauri dev`
from `apps/omher`.

Before running `pnpm e2e` for the first time, install Playwright's Chromium
browser once (`pnpm exec playwright install chromium`, or
`pnpm exec playwright install chromium webkit` on macOS for
`e2e/cards-webkit.spec.ts`).

A pull request that touches `apps/omher` must pass these gates:

```sh
# from apps/omher
pnpm typecheck
pnpm test
(cd src-tauri && cargo test)
uv run -q --no-project --python 3.12 --with 'websockets>=14' --with pyyaml --with 'ruamel.yaml>=0.18' \
  python -m unittest discover -s bridge/tests
pnpm e2e

# from the repo root
PYTHONPATH=src:tests uv run -q --python 3.12 python -m unittest tests.test_omher_boundary
```

The `omher` and `omher linux` workflows run the same checks on every pull
request that touches `apps/omher`. They use no repository secrets, so a PR from
a fork runs them like any other.

A behaviour change moves code, the `docs/OMHER-BOUNDARY.md` rule and its pin test
together, in one pull request. Add or change a rule only when the app's
behaviour at that boundary changes. The full command list, including e2e shards
and release builds, is in [apps/omher/README.md](apps/omher/README.md#develop).
See the [UI–bridge protocol reference](docs/omher/api.md); after editing `src/lib/protocol.ts`, run `pnpm protocol:schema` from `apps/omher`.

## Private Identifier Guard

The repo is public, so private names (internal hosts, codenames, people,
customers) must never appear in a tracked file. CI runs
`tools/qa/identifier_guard.py` on every pull request and main push. It checks
each tracked text file against `tools/qa/identifier-denylist.sha256`, which
holds only sha256 hashes of lowercased names. File paths are checked too. A hit
prints `path:line` and the hash; a path that itself holds a name prints as
`<redacted path #n>` (entry n of `git ls-files`). A missing or empty committed
denylist exits 2 and fails the job, even with a local list.

- Add a name: `uv run python tools/qa/identifier_guard.py --hash "name"`, then
  append the printed line to the denylist. Names are one to three words; the
  space, hyphen and joined spellings all match one entry.
- Do not add a name that legitimately appears in the repo today; the guard
  would fail on the next run.
- Local check: `uv run python tools/qa/identifier_guard.py` (all tracked files)
  or `--staged`. As a pre-commit hook, put
  `uv run python tools/qa/identifier_guard.py --staged` in `.git/hooks/pre-commit`.
- Names you cannot even hash into the shared list can go, one per line, in the
  gitignored `tools/qa/identifier-denylist.local.txt`; they are hashed at runtime.

## Contribution Rules

- Keep Hermes as the runtime boundary.
- Keep installer behavior reversible and inspectable.
- Do not write workspace guidance files by default.
- Do not overwrite locally modified managed skills unless the caller passes
  `--force`.
- Add or update tests for routing, config edits, manifest behavior, and command
  output when those contracts change.
- Keep generated skill text conservative. It may guide routing, but it must not
  claim hidden control over Hermes core behavior.

## Pull Request Checklist

- The change is scoped and explained.
- Tests pass locally.
- `uv run --group lint ruff check src tests` passes locally.
- Public docs were updated when behavior changed.
- Generated docs were refreshed or `python -m omh.cli docs workflows --check`
  was run when catalog data changed.
- Release-channel impact was considered for installer, update, or packaging
  changes.
- Runtime or native capability claims are backed by artifact evidence, wrapper
  evidence, or explicit "not observed" language.
- The PR description includes risk, validation, and known gaps.
- New public strings avoid coupling the project to another agent runtime.

## Commit Messages

Use concise decision-oriented messages. Mention why the change exists, not just
what files changed.

### Sign your commits (required)

Every commit must carry a Developer Certificate of Origin sign-off. A `DCO`
check runs on each pull request and fails when any commit is missing one, so a
PR without sign-offs cannot merge.

Add it automatically with `-s`:

```sh
git commit -s -m "fix: stop the router matching bare 'plan'"
```

That appends a trailer built from your configured git identity:

```
Signed-off-by: Your Name <you@example.com>
```

The name and email must match the commit author, and `Signed-off-by:` must be
the **last** trailer in the message. If you forgot on the most recent commit:

```sh
git commit --amend -s --no-edit
```

To fix a whole branch at once:

```sh
git rebase --signoff origin/main
```

Both rewrite history, so force-push the branch afterwards
(`git push --force-with-lease`).

By signing off you certify the [Developer Certificate of
Origin](https://developercertificate.org/): that you wrote the patch or
otherwise have the right to submit it under this project's license.

### Decision trailers

Maintainer and agent commits also carry decision trailers — `Constraint`,
`Rejected`, `Confidence`, `Scope-risk`, `Directive`, `Tested`, `Not-tested` —
documented in `AGENTS.md`. They record why a change looks the way it does.
Outside contributions are welcome without them; only the sign-off is required.
Whatever else the message carries, `Signed-off-by:` stays last.

## Review and Labels

Pull requests are reviewed against [`REVIEW.md`](REVIEW.md), which defines what
counts as a blocking finding in this repository. Reading it before you open a
PR is the fastest way to avoid a round trip — most findings here are contract
drift, not ordinary bugs.

Two things catch outside contributions most often:

- **Generated files.** `skills/*/SKILL.md`, `docs/WORKFLOWS.md`,
  `docs/ROLES.md`, `examples/use-cases/g1-g10-demo-cards.json`, and
  `src/plugin_bundle/omh/tools/capability_families.json` are generated. Edit the
  source under `src/`, regenerate, and commit both. Byte-exact gates fail on a
  one-character drift.
- **Exact-count assertions.** Adding a routing case, skill, or demo card
  invalidates counts pinned in the tests. Update them in the same commit; they
  are the contract, not noise.

Labels are defined in [`.github/labels.yml`](.github/labels.yml) and applied by
the maintainer. You do not need to label your own PR.

## Test Sharding (CI)

CI splits the unit-test suite into deterministic shards per platform/version
(two for each Linux lane, four for the slower Windows lane, each lane from its
own plan over the same inventory) plus a serial quarantine that runs in its
own process after each lane's last shard, planned by
`tools/test_sharding/plan.py` and reconciled fail-closed by
`tools/test_sharding/aggregate.py`. This changes nothing for local
development: the full-suite command above
(`PYTHONPATH=tests uv run python -m unittest discover -s tests`) still runs
everything and remains the documented path.

To reproduce one CI shard locally:

```sh
python tools/test_sharding/plan.py --shards 2 \
  --durations tools/test_sharding/timings.json \
  --quarantine tools/test_sharding/quarantine.json --out /tmp/plan.json
python tools/test_sharding/run.py --plan /tmp/plan.json --lane local --shard 0 --out /tmp/result.json
python tools/test_sharding/run.py --plan /tmp/plan.json --lane local --quarantine --out /tmp/result-q.json
```

Rules that keep the plan green:

- Every discovered test is assigned exactly once. Renaming or deleting a
  test needs no shard bookkeeping; the plan is regenerated on every run.
- Tests that mutate process-wide state (signal handlers, spawned child
  processes, bound sockets, fixed ports) belong in
  `tools/test_sharding/quarantine.json`, never in the parallel shards. Each
  entry requires an `owner`, a `reason`, and an `added` date; an entry that
  matches no discovered test fails the plan, so the quarantine cannot grow
  silently or rot.
- `tools/test_sharding/timings.json` is the committed duration-history
  fallback used only to balance shards. It is performance data, never test
  or merge evidence. Successful `main` runs automatically save bounded
  immutable timing history; the next planner restores it over this fallback
  without executing test code or writing repository state.

### What gates a merge

The `aggregate` job is the gate. It depends on `test` and `test-windows`, runs
with `if: always()`, and fails unless both succeeded, so a failed, cancelled, or skipped shard cannot produce a
partial green. A green shard on its own proves only that slice ran; a green
`aggregate` is what proves the whole suite ran and reconciled.

This repository has no rulesets and no branch protection on `main` (verified
read-only on 2026-09-04), so nothing is enforced at the platform level today.
If protection is enabled later, require `aggregate` and nothing else: shard
job names change with the shard count, and the aggregate is already red
whenever any of them is.

The >=25% slowest-job speedup from issue #1294 is a target, not a result. It
is **NOT YET OBSERVED**; the unrun measurement plan that would settle it is in
[CI test sharding](docs/CI-TEST-SHARDING.md).
