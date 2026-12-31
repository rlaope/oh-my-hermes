# Turn Evidence and Cron Policy

This page is for operators. It describes the checks OMH runs on a reply and on
cron changes, and how to switch them off.

## Claim guard

OMH keeps metadata-only receipts for each session and turn. It compares the
reply with them.

- A reply that says a tool is unavailable, while the tool is bound and no call
  to it was blocked or failed, gets an `[OMH false-denial notice]`.
- A reply that claims tested, fixed, pushed or verified without a matching
  receipt from the same turn gets an `[OMH receipt notice]`.

A turn that edited files can be asked to continue before it ends. A turn with no
file edit cannot be retried on stock Hermes, so it only gets the notice.

`OMH_CLAIM_GUARD` selects the mode: `on` (default), `shadow` or `off`.

The guard matches English and Portuguese phrasings. It can miss a claim or flag
an honest one.

## Refusal records

An OMH refusal carries one `omh_denial/v1` record that names the gate that
refused.

## Cron policy gate

The gate reads `cronjob_manage` create, update and resume calls. It refuses a
call when any of these is true:

- the person did not ask for it, without conditions, in an attended turn;
- the job has no repeat cap, or has more than 20 agent runs or 200 script runs
  left;
- the job runs more often than every 30 minutes (agent) or 10 minutes (script).

Exceptions go in `<omh_home>/cron-allowlist.json`:

```json
{"jobs": [{"name": "storage guard", "reason": "disk safety net"}]}
```

An entry names a job by `id` or `name`. It can set `max_repeat`,
`min_interval_minutes` and `allow_unbounded`. A malformed file allows nothing.

The gate does not see jobs created through the Hermes CLI or API, and it does
not stop jobs that are already scheduled. `omh cron audit` reports the current
state and changes nothing.

OMH creates its own `omh-goals` cron job only when the `open_goals_cron` setting
or the allowlist opts in.
