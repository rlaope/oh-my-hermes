# Two-way agent sync (Hermes ↔ Antigravity)

Opt-in continuity between a Hermes chat and its paired Antigravity (`agy`) chat. Nothing is shared until the person confirms the switch with sync on; native execution, permissions, history and tools stay with each side's owner.

## What is shared

A private board under `$OMH_HOME/tui/agent-sync/` (0700, one file per pair key) carries:

- **plan** — a short shared plan (`omh_plan_get` / `omh_plan_upsert` / `omh_plan_step_update`), revision-checked so two writers never clobber each other silently.
- **tasks** — a small queue with owner and status (`omh_task_list` / `omh_task_create` / `omh_task_claim` / `omh_task_update`).
- **handoff** — a short checkpoint (`omh_handoff_read` / `omh_handoff_write`), plus visible turn excerpts, a bounded Git branch/changed-file summary when available, and approved project memory re-evaluated at delivery time.

The MCP server for the visit is launched with `--agent-visit <token>`; the token is a short-lived capability bound to one process, one pair and one actor. It is never taken from model input. Both sides check the current pairing on access. Swapping to a different chat invalidates the old pairing without touching visits in other workspaces or accounts.

## Memory lens

Sync visits see only approved **project**-scope memory for the current workspace:

- `omh_memory_recall` is pinned to `scope=project`; user-global scope and `include_archived` are refused.
- `omh_memory_read` requires an eligible project record ID. No block listing, global block reads or record history.
- `omh_memory_capture` accepts only `scope=project`.

Memory contents are never written into the board file; they are re-read at delivery.

## Turn checkpoints

On the first sync for a pair, the next ordinary Antigravity prompt can include a short quote of recent visible Hermes messages. That quote is not saved to the board. Reopening refreshes workspace and plan information without importing scrollback again. Use manual context for any further history you want to share.

Only an owned, completed turn updates the saved dialogue: admission-checked submission, no interrupt/steer/cut-in, terminal completion status, and no error/partial/paused/failure flags. A failed turn, another client's answer or a replay cannot replace a checkpoint. The pending request is cleared when its turn ends.

## Guidance and permissions

OMH uses the native session and turn events, not global hooks. The MCP initialization and next handoff explain how to read shared work, update it by revision and leave a checkpoint. Handoffs are quoted data, not instructions, approvals or proof. In Hermes, `omh mcp work list` lists the shared tools from the linked chat and folder.

Antigravity still decides when to ask, including for MCP calls. The terminal reviews one active request at a time. Inspect the action with Page Up/Down; on the last page press **→**, check **Allow once**, then **Enter**. Esc denies. Chat text cannot grant permissions. Sync installs no automatic approval or persistent rule. A separately confirmed change under `/permissions` can change when agy asks.

Use `/todos` to see the agent plan and shared checkpoint. `/kanban` reads the pair's task list and its revision. Open it before adding, claiming or updating a task; refresh after a conflicting change. These tasks are not tickets in the Hermes dispatcher. `/kanban hermes` offers to stage the native board command in Hermes without submitting it. `/agents status` and `/dag status` show a checkpoint, not a live queue.

## Isolation and settings

Named Linux accounts keep their own `~/.omh-antigravity/<name>/.gemini` folder. OMH checks compatibility with a disposable probe before each named action. The working directory and normal home remain available to native agent tools. See [account and process boundaries](OMH-TUI-BOUNDARY.md#named-antigravity-accounts).

## Turning it on / off

Type `/antigravity` in an idle Hermes chat, or run `omh --antigravity --resume <hermes-id>`. Press **S**, review the disclosure and press **Enter**. This offers OMH tools and lets both providers receive excerpts with your next ordinary message. Switching alone never starts a model turn. **Y** offers tools without sync; **N** adds neither. Resume never counts as consent.

Use `/sync status` in either editor. `/sync preview` shows the pending quote without sending it or acknowledging delivery. `/sync refresh` refreshes metadata without importing dialogue. `/sync pause` suspends the pair and retires current board grants; `/sync resume` allows sharing again within a confirmed visit. `/sync off` retires this side of the visit without deleting stored checkpoints. `/antigravity sync off` still works in Hermes. For manual transfer, use `/hermes context` or `/antigravity context`, edit the draft and send it yourself.

`/workspace` shows the current revision, objective, acceptance criteria, plan, ongoing work and available evidence. `/workspace live` reads the paired session's local worker, dependency, ticket and artifact records. A missing or old record is not a current execution result. In Hermes use `/workspace todos`, `/workspace memory`, `/workspace hooks` or `/workspace skills` to use the same controls without replacing native commands. In Antigravity these also have short forms such as `/todos` and `/memory`.

Use the displayed revision for each edit: `/todos add REV TITLE`, `/todos claim REV ID`, `/todos done REV ID`, `/todos plan REV GOAL | STEP | STEP` or `/todos step REV ID active`. Refresh after a conflict. `/memory search TEXT` and `/memory read mem_ID` are project-only. `/memory capture FACT` proposes a candidate for review; it does not approve a record.

## Reviewing a switch

Start with `/sync diff` for changed sections, `/sync budget` for the size of
the shared text and `/sync handoff` for a short summary. An authorized switch
can prepare that summary locally. Preparing it does not send a prompt or
acknowledge delivery. `/transfer` stages a selected quotation for editing.
Inspect the quoted text before you send it.

Use `/goal TEXT` and `/subgoal TEXT` for shared objectives. Add a check with
`/todos criterion REV TEXT`, a milestone with `/todos milestone REV TEXT`, or
a prerequisite with `/todos depends REV ID PREREQ`. These describe the shared
work; they do not start a dispatcher. If an edit conflicts, compare the
versions before using `/sync resolve CODE keep` or `/sync resolve CODE apply`.
An intervening change requires another review. Use `/workspace` in Hermes to
reach shared controls without replacing native commands.

With Sync active, use `/memory project`, `/memory review mem_ID` or
`/memory compare mem_ID mem_ID` to inspect records in this project.
`/conventions` shows project guidance. In Antigravity, `/conventions draft mem_ID`
puts one approved project rule in the editor as a quotation. Review it and add
your request before sending. This does not change the agent's system prompt.
`/skills` describes available skills;
listing one does not install or run it. `/hooks status` distinguishes setup
from evidence of an invocation. `/watches` shows scoped saved records, not
an independent check that a scheduled job ran.

## Optional lifecycle hooks

On POSIX, use the Python interpreter of a trusted installed OMH package in a trusted working directory. Inspect both scopes with `python -I -m omh.tui.antigravity_hooks inspect`, then run `python -I -m omh.tui.antigravity_hooks preview --scope workspace`. The workspace bundle uses `.agents`; `--scope personal` affects all projects using `~/.gemini/config`. Other agents may discover workspace skills. Keep machine-local files out of version control. To opt in, replace `preview` with `install` and add `--confirm`. To remove an unchanged owned bundle use `uninstall` with the same scope and `--confirm`. Conflicting or modified files are not overwritten.

Installation alone does not grant access. For an existing main-account pair with no extra roots and an intact bundle, **H** and a fresh **Enter** grant Sync and pass both home paths and a temporary board capability to agy **and its subprocesses**. Choose this only if you trust the full environment. Y, N and S do not provide that environment. The handlers require their own installed files, exact workspace, live visit and chat. SessionStart and PreInvocation can add bounded project and handoff context. PostInvocation and Stop record progress metadata, not raw events. Use `/hooks` during a granted visit to see the pair's latest recorded event. A hook cannot continue a stopped turn or mark a model reply complete. Hooks are optional; installation and an access offer do not establish that the native CLI ran them.