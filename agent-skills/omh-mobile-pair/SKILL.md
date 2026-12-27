---
name: "omh-mobile-pair"
description: "[omh] Pairing the omh-mobile phone app: confirm permission for bot…"
license: MIT
compatibility: "Requires the omh CLI on PATH (pip install oh-my-hermes)."
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, operator]
    category: operator
    phase: device-pairing
    role: tracker
    quality_tier: evidence-gated
---

# Mobile Pair

This is an OMH `mobile-pair` workflow skill, projected for Agent Skills hosts (Claude Code, Codex, Cursor, opencode, OpenClaw, pi).

## Why This Exists

`mobile-pair` exists because linking the phone took a hand-edited SSH key line, a forced command typed exactly, Remote Login, and a fingerprint compared by eye; `omh mobile pair` does the computer's part in one idempotent write and says what is left.

## First Steps

- Take the key from what the person pasted: the quoted `ssh-ed25519 ...` line, alone or inside `omh mobile pair '...'`. Without one, ask them to tap Copy command in the app's setup screen and paste it; never generate a key.

## Do Not Use When

- The user is releasing an iOS or Android app through a store; use `omh-mobile-release`.
- The user wants the omh-mobile app's own code changed or debugged rather than this computer paired.
- The user wants a Bluetooth device, a car, or another app's account connected to a phone.

## Examples

Good example:

- Prompt: pair my phone: omh mobile pair 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAVq omh-mobile'
- Expected behavior: Confirm that the phone may chat with the bots, then run `omh mobile pair --json` with the public key. Report status, host, port, user and the ed25519 fingerprint, and hand Remote Login to the person if `remote_login_on` is not true.
- Why: The key identifies the phone. Only the person can let a phone in.

Bad example:

- Prompt: pair my phone with the car over bluetooth
- Expected behavior: Decline the pairing workflow; this is not the omh-mobile app.
- Why: Bluetooth pairing is a phone setting, not an SSH key for the omh-mobile app.

## Completion Checklist

- After consent, `omh mobile pair --json '<key>'` was run with the pasted key and its `status` is quoted (`paired`, `updated` or `already_paired`; `old_key`, `conflict`, `invalid_key`, `invalid_name` or `unsafe_path` reported as refused with its `error.message`).
- The host (first of `host_candidates`), `port`, `user` and the ed25519 entry of `host_key_fingerprints` are given to the person, or the fingerprint is named as not yet readable.
- Every entry of `next_steps` is passed on, and any step with administrator rights or a settings window is left to the person.
- No secret key was asked for or printed, and nothing but `omh mobile pair` or `unpair` changed the SSH login keys.

## Recovery Notes

- If `omh` is not on PATH, run it by the absolute path the install reported and pair again; the forced command records the interpreter that ran `pair`.
- If the status is `conflict`, the same key is on a line the person wrote; tell them its line number and let them remove it.
- If the status is `old_key`, the phone still has the old app: the person installs the new one, which makes a new key, and pairs that. If it is `unlimited_key`, say first that this key opens a full terminal until the printed `omh mobile unpair` command removes it.
- To undo, run `omh mobile unpair '<key or SHA256:fingerprint>'` or `--all`; both remove only the lines pairing tagged for the app and end the phone's open connections.
- Use `--dry-run` first when the person asks what would change.



## When to Use

Use when the person wants the omh-mobile phone app linked to this computer: they paste the `omh mobile pair '<key>'` line the app copies, or its `ssh-ed25519 ...` public key line, and ask to pair the phone.

    Strong routing signals: `mobile-pair`, `omh mobile pair`, `pair my phone`, `pair the phone`, `pair omh mobile`, `connect the omh mobile app`, `link the omh mobile app`, `omh mobile pairing`, `모바일 페어링`, `omh 모바일 페어링`, `omh 모바일 연결`, `모바일 앱 페어링`

## Catalog Metadata

Category: `operator`
Phase: `device-pairing`
Quality tier: `evidence-gated`
Reasoning demand: `light`

Quality bar:

- Name the workflow target, constraints, validation evidence, and stop condition.
- Separate Hermes guidance from executor or wrapper behavior unless evidence proves the step happened.

Required inputs:

- the public key line the app shows (`ssh-ed25519 ...`), pasted by the person

Expected outputs:

- the pair status read from `omh_mobile_pair/v1`
- host, port, user and host key fingerprint to enter in the app
- the person's remaining steps

Artifact expectations:

- one tagged key line with the OMH SSH dispatcher in the account's SSH login keys

Safety rules:

- Explain that a paired phone can chat with the bots and allow what they ask for, once or for a session, and that bots can run programs here. Ask for explicit approval before writing, even with a pasted command.
- Never write the account's SSH login keys or the SSH server's configuration by hand; `omh mobile pair` and `omh mobile unpair` are the only writers.
- Never run an administrator command or switch Remote Login on yourself; give the person the step `next_steps` names.
- Never ask for, read, or print the phone's secret key; the app keeps it, and only its public line is pasted.

## Runtime Evidence

Use the current host's own tools and subagent/task mechanism when available;
otherwise run the same lanes sequentially or name the unavailable capability.
A prepared plan, handoff, checklist, or skill installation is not execution,
review, CI, merge-readiness, or merge evidence. Record actual tool results, or
`not_observed` / `not_available`, in the record; never invent dispatch or host
accounting.
Treat supplied context as advisory, not proof of hidden memory reads or writes.
State scope, constraints, verification, and the stop condition before work.
Reply in the user's or channel's language across replies and progress updates
(English tools never switch it; SOUL.md is fallback only); the host's persona
owns tone, speech level, and sentence endings, and OMH shapes structure and
content only; OMH's record terms
(surface, lane, wrapper, handoff, evidence boundary, not_observed) stay in
records and tool calls, never in the sentence the user reads unless they ask
about one; and when a real unresolved user decision or a useful briefing discussion
remains, offer one specific, content-linked question. Completed work needs no question;
omit unrelated non-action footers and generic offers to continue.
Supporting paths are relative to this skill directory; sibling skill paths are
relative to its parent. Resolve them from the host-provided skill base directory
(`{baseDir}` on hosts that provide it), never a hardcoded install location.
A named workflow not installed here is unavailable, not permission to emulate
its host-specific capabilities. Verify through the real surface before done.
