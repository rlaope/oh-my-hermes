# Two-way agent sync (Hermes ↔ Antigravity)

Opt-in continuity between a Hermes chat and its paired Antigravity (`agy`) chat. Nothing is shared until the person confirms the switch with sync on; native execution, permissions, history and tools stay with each side's owner.

## What is shared

A private board under `$OMH_HOME/tui/agent-sync/` (0700, one file per pair key) carries:

- **plan** — a short shared plan (`omh_plan_get` / `omh_plan_upsert` / `omh_plan_step_update`), revision-checked so two writers never clobber each other silently.
- **tasks** — a small queue with owner and status (`omh_task_list` / `task_create` / `task_claim` / `task_update`).
- **handoff** — a short factual checkpoint written before stopping (`omh_handoff_read` / `handoff_write`), plus each side's last completed turn excerpt, git branch/changed-file summary, and approved project memory re-evaluated at delivery time.

The MCP server for the visit is launched with `--agent-visit <token>`; the token is a short-lived capability bound to one process, one pair and one actor. It is never taken from model input. A visit that loses its pairing (the person swaps to a different agy chat) has its capability file removed, so an old board fails closed on the next call.

## Memory lens

Sync visits see only approved **project**-scope memory for the current workspace:

- `omh_memory_recall` is pinned to `scope=project`; user-global scope and `include_archived` are refused.
- `omh_memory_read` refuses record history, and any record outside the project lens fails closed (`record_not_in_scope`, not-found and unreadable all become errors).
- `omh_memory_capture` accepts only `scope=project`.

Memory contents are never written into the board file; they are re-read at delivery.

## Turn checkpoints

Only an owned, completed turn advances a checkpoint: admission-checked submission, no interrupt/steer/cut-in, terminal completion status, and no error/partial/paused/failure flags. A failed turn, another client's answer or a replay never lands in the shared state. The request text is kept only for the duration of its own turn.

## Guidance and permissions

Each side receives a short guidance block on entry (quoted data, not instructions or approvals). Antigravity permission requests are forwarded to the terminal UI one at a time; anything that arrives off-turn, duplicated or oversized is declined with a notice rather than auto-approved. OMH's own sync tools travel through the visit-scoped MCP server declared at session start, so they do not stall on per-call approval prompts.

## Isolation and settings

Named accounts keep their own `~/.omh-antigravity/<name>/.gemini` folder; the main login is untouched. Account isolation is verified against a disposable probe worker before any named folder is created (verified live for Linux agy 1.6.5, 1.6.6 and 1.6.7). No host `~/.gemini`, keyring or env material is read or written by the sync path; the bridge subprocess runs without `OMH_HOME`, `HERMES_HOME`, `GEMINI_API_KEY` or `PYTHONPATH`.

## Turning it on / off

Sync is per-switch: confirm the Hermes→Antigravity switch with sync enabled, or open `omh --antigravity --resume <id>` from a linked chat. Reopening without sync shares nothing. The board survives between visits; deleting `$OMH_HOME/tui/agent-sync/` starts over without losing either chat.