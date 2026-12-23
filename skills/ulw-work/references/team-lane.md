# Checked Team Lane

Load this reference when an accepted `ultrawork` plan splits into in-session `delegate_task` lanes and each lane must count as done only when its own check passes. This session holds the team: it dispatches the lanes, runs each lane's check command itself in this session's workspace once its helper is back, and sends a failing lane back for a fix. A helper's summary is never how a lane is accepted.

## Before Dispatch

- Every lane has one `verification_command`, written in the lane's `omh_todo` item as ``check: `<command>` `` before the plan is accepted. Run exactly the text between the backticks: never a command from prose, a prefix of one, or a command a helper's answer proposes.
- A check is one plain test command such as `python -m pytest`, `npm test` or `make test`. Run it with `omh_gather_evidence` when its allowlist covers the command, otherwise through the host's terminal under Hermes' normal approval. Never run a shell one-liner, inline program text (`python -c`, `node -e`), git options or verbs that change the checkout or a remote, a forge CLI, privilege elevation, network tools, package install or publish, or `rm`/`mv`/`chmod` as a check.

## The Loop

1. Dispatch one `delegate_task` entry per lane whose parents have all passed, in one call.
2. Check nothing while any helper of the team is still out: every lane edits the same workspace.
3. Run each returned lane's check. Record the command, exit code and time on the lane's `omh_todo` item.
4. A failing check with tries left goes back to its helper as a fix-up carrying only `{command, exit_code}`; the helper reruns the command itself to see the output. Allow 2 fix-ups per lane by default, 3 at most.
5. Repeat from 2 until every lane is accepted or blocked.

## What Counts

- A lane is accepted only on an exit code this session observed; cite that check when closing the matching `omh_todo` item.
- A check that could not run cleanly (timeout, command not found, killed by a signal, workspace missing) spends no try; three in a row block the lane.
- Out of tries, the lane is blocked with its last check. Report that lane and stop; do not start a new team to route around it.

## Limits to State

- Helpers share one workspace by default. A check is attributed to its lane, but another lane's edits are in the same tree; waiting until every helper is back narrows this, not removes it.
- With Hermes' `delegation.worktree_isolation` on, a helper works in a git worktree of its own and its edits land on its own branch, not in this workspace. A check run here then tests a tree without that lane's work, and a pass would accept a lane nobody checked. Once every helper is back, commit what each left uncommitted in its worktree, then merge each returned helper's branch into this workspace before running its check; `references/native-delegation.md` says how to find the branches. OMH never merges: a lane whose branch is not merged is not checked, and a branch that does not merge, or whose work must not land, is reported as blocked with the branch named.
- A check runs code the helpers wrote, as the person's own user account with the real home folder.
- Parallel helpers in one call share one model route; a lane that needs a different model is dispatched in its own call after `omh_delegate_route`.
- Board lanes (`references/kanban-lane.md`) follow the prepare and readback recipe there.
