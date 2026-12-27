---
name: "omh-mobile-pair"
description: "[omh] Pairing the omh-mobile phone app: confirm permission for bot chat, then report host, port, user and fingerprint. Use when the user says: mobile-pair, omh mobile pair, pair my phone, pair the phone, pair omh mobile, connect the omh mobile app, link the omh mobile app, omh mobile pairing."
license: MIT
author: "oh-my-hermes maintainers"
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, operator]
    category: operator
    phase: device-pairing
    role: tracker
    quality_tier: evidence-gated
    related_skills: [omh-mobile-release]
    fallback_for_tools: [skill_view]
---

# Mobile Pair

Required: the public key line the app shows (`ssh-ed25519 ...`), pasted by the person. Output: the pair status read from `omh_mobile_pair/v1`, host, port, user and host key fingerprint to enter in the app, the person's remaining steps.

## Why This Exists

`mobile-pair` exists because linking the phone took a hand-edited SSH key line, a forced command typed exactly, Remote Login, and a fingerprint compared by eye; `omh mobile pair` does the computer's part in one idempotent write and says what is left.

## First Steps

- Take the key from what the person pasted: the quoted `ssh-ed25519 ...` line, alone or inside `omh mobile pair '...'`. Without one, ask them to tap Copy command in the app's setup screen and paste it; never generate a key.

Contract: `references/full-contract.md` (examples, sibling boundaries, full artifact details).

## Workflow Lane

- Current lane: **Automation and status** - schedules, status, health, and ops review.
- If intent belongs to another lane, hand back to `omh-routing` or name the adjacent workflow.
- Shared product, routing, compatibility, and evidence rules: `skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.

## When to Use

Use when the person wants the omh-mobile phone app linked to this computer: they paste the `omh mobile pair '<key>'` line the app copies, or its `ssh-ed25519 ...` public key line, and ask to pair the phone.

    Strong routing signals: `mobile-pair`, `omh mobile pair`, `pair my phone`, `pair the phone`, `pair omh mobile`, `connect the omh mobile app`, `link the omh mobile app`, `omh mobile pairing`, `모바일 페어링`, `omh 모바일 페어링`, `omh 모바일 연결`, `모바일 앱 페어링`

## Catalog Metadata

Category: `operator`
Phase: `device-pairing`
Hermes role: `tracker`
Quality tier: `evidence-gated`
Reasoning demand: `light`

Quality bar:

- Name the workflow target, constraints, validation evidence, and stop condition.
- Separate Hermes guidance from executor or wrapper behavior unless evidence proves the step happened.

Handoff policy:

Only after explicit approval run `omh mobile pair --json '<key>'`. Leave steps needing administrator rights or a settings window back to the person.

Safety rules:

- Explain that a paired phone can chat with the bots and allow what they ask for, once or for a session, and that bots can run programs here. Ask for explicit approval before writing, even with a pasted command.
- Never write the account's SSH login keys or the SSH server's configuration by hand; `omh mobile pair` and `omh mobile unpair` are the only writers.
- Never run an administrator command or switch Remote Login on yourself; give the person the step `next_steps` names.
- Never ask for, read, or print the phone's secret key; the app keeps it, and only its public line is pasted.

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

## Runtime Evidence

Record observed delegation results; otherwise return `not_available` or `not_observed`.
Prepared OMH routing is not execution, review, CI, merge-readiness, or merge evidence.
- Treat wrapper memory/context summaries as advisory local context, not proof of opaque Hermes memory reads or changes.
Preserve workflow intent and stop conditions; verify before claiming completion.
Reply in the user's or channel's language across replies and progress updates (English tools never switch it; SOUL.md is fallback only); its SOUL.md persona owns tone, speech level, and sentence endings, and OMH shapes structure and content only. When the requested output is delivered, put any open points inside the result and end with no question or offer; only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it, not a list, a generic offer, or a footer; the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule.

Use Hermes-native subagent/delegation features when available: native subagents -> Hermes delegation when available, otherwise sequential lanes.
