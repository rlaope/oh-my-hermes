# Multi-Session Agent Contributor Invariants

Compact, single-source-of-truth checklist of repository-wide CI and
architecture invariants for coding agents (Claude Code, Codex, Hermes, Cursor,
parallel worktrees) and human contributors. Read [`AGENTS.md`](../AGENTS.md)
for product boundaries and [`CLAUDE.md`](../CLAUDE.md) for the full command and
generated-artifact map; read
[Engineering Pitfalls](ENGINEERING-PITFALLS.md) for long-form history behind
these gates.

## Fast Local Contract Gate

Run this one-line pre-push check from the repo root before pushing any PR
touching Python, schemas, or docs:

```sh
PYTHONPATH=tests uv run python -m unittest tests/test_plugin_bundle_import_scan.py tests/test_plugin_bundle_standalone.py tests/test_handoff_safety_contract_enforcement.py tests/test_reply_lint.py tests/test_per_turn_budgets.py tests/test_iso_datetime_hour_24.py tests/test_sqlite_readonly_uri.py tests/test_broad_exception_policy.py tests/test_documentation_navigation.py -q && uv run --group lint ruff check src tests tools packaging && uv run python -m omh.cli docs navigation --check && git diff --check origin/main...HEAD
```

When touching `apps/omher/`, also run `tests/test_omher_boundary.py` and the
`apps/omher/` frontend unit tests (including `apps/omher/src/i18n/literals.test.ts`).

## Core Runtime & Bundle Invariants

| Invariant | Rule | Enforcing Gate / Reference |
| --- | --- | --- |
| **Stdlib-only plugin bundle** | `src/plugin_bundle/omh/` uses Python stdlib only and never imports `omh.*` at module level (Hermes loads that directory on its own interpreter where `omh` may be absent). | `tests/test_plugin_bundle_import_scan.py`, `tests/test_plugin_bundle_standalone.py` |
| **No network client in core `src/`** | Never import `urllib.request`, `http.client`, `requests`, or `httpx` in `src/` outside the explicit owner-approved exceptions. Network integrations belong in `apps/omher/bridge/` or external hosts. | `tests/test_handoff_safety_contract_enforcement.py`, [Implementation Boundaries](IMPLEMENTATION-BOUNDARIES.md) |
| **Schema ID registry** | Every new `omh_*` schema version under `src/plugin_bundle/` or builtin tool schemas must be registered in `_SCHEMA_ID_TERMS` in `src/quality/reply_lint.py`. | `tests/test_reply_lint.py` |
| **Tool schema char ratchet** | `PLUGIN_TOOL_SCHEMA_CHAR_LIMIT` in `src/maintenance/release.py` and its paired budget check in `tests/test_ai_job_search_context_budget.py` are exact zero-slack ratchets. Keep tool descriptions concise; move ratchets only intentionally with rationale. | `tests/test_per_turn_budgets.py`, `tests/test_ai_job_search_context_budget.py` |
| **Strict ISO datetime parsing** | Never call raw `datetime.fromisoformat` directly on persisted or external timestamps. Reuse `omh.plugin_bundle.omh.iso_datetime.strict_fromisoformat` or `hermes_memory._parse_expires_at`. | `tests/test_iso_datetime_hour_24.py` |
| **SQLite read-only URI safety** | Always open read-only SQLite databases through `omh.plugin_bundle.omh.sqlite_readonly.connect_readonly` (`src/plugin_bundle/omh/sqlite_readonly.py`). Under `no_disk_writes=True`, guard `-wal`/`-shm`/`-journal` sidecars and pass `immutable=True` so zero `-shm` files are created. Never unlink an active DB on transient `sqlite3.OperationalError`; only rebuild confirmed corruption during writable paths. | `tests/test_sqlite_readonly_uri.py`, [Project Memory](MEMORY.md#architecture-map) |
| **No new broad `except Exception`** | Catch specific exceptions. Any intentional broad `except` in `src/` requires an explicit verdict in `tests/test_broad_exception_policy.py`. Check locally with `uv run --group lint ruff check --select BLE001 src`. | `tests/test_broad_exception_policy.py` |
| **Windows binary & symlink safety** | Pass `O_NOFOLLOW \| O_BINARY` (via `getattr(os, ..., 0)`) on `os.open` atomic writes, pass `newline="\n"` on text writes, and set `target_is_directory=True` when creating directory symlinks in tests. | [Engineering Pitfalls](ENGINEERING-PITFALLS.md#common-pitfalls) |
| **Docs reachability & prose hygiene** | Every new top-level `docs/*.md` page must be reachable from `README.md` or `docs/README.md` (or explicitly classified in `src/catalogs/documentation_navigation.py`). Never quote mutable counts or line numbers in prose. | `uv run python -m omh.cli docs navigation --check`, `tests/test_documentation_navigation.py` |

## `omher` Desktop Rules (`apps/omher/`)

- **Four locales, zero hardcoded UI literals**: Keep `en`, `ko`, `ja`, and `zh`
  in sync under `apps/omher/src/i18n/`; every user-facing string goes through
  i18n (`apps/omher/src/i18n/literals.test.ts`).
- **Single-line Settings row titles**: Keep Settings row titles single-line
  (`<= 22px` height / no multi-line wrapping).
- **Strict boundary rules**: Every Desktop or bridge surface widening must be
  recorded as a numbered rule in [omher Boundary](OMHER-BOUNDARY.md) and
  pinned by `tests/test_omher_boundary.py`. See
  [`apps/omher/README.md`](../apps/omher/README.md) for toolchain and release
  commands.

## Multi-Session Worktree & DCO Hygiene

- **Fresh base branch**: Always fetch and branch off fresh `origin/main` before
  the first edit (`git fetch origin && git worktree add <path> -b <branch> origin/main`).
- **Symlink `apps/omher/node_modules` in worktrees**: When working on `omher`
  inside a linked worktree, symlink `apps/omher/node_modules` from the main
  checkout instead of duplicating installs.
- **Stale editable install recovery**: If an isolated `ModuleNotFoundError`
  names `build/__editable__…`, clear `build/` and `__pycache__`, then run
  `uv sync --reinstall-package oh-my-hermes` before attributing the failure to
  code (see [Engineering Pitfalls](ENGINEERING-PITFALLS.md#common-pitfalls)).
- **DCO sign-off & Lore trailers**: Sign off every commit with `git commit -s`
  (`Signed-off-by:`) and include the Lore-style trailers defined in
  [`AGENTS.md`](../AGENTS.md#git-and-commits).
- **Zero-conflict lane separation**: Keep docs-only, core-Python, and
  `apps/omher/` work in separate branches/worktrees when running parallel
  agent sessions, and never hand-edit generated files listed in
  [`CLAUDE.md`](../CLAUDE.md#generated-artifacts-map).
