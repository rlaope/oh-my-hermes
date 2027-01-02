# Turn Evidence and Cron Policy

This page is for operators. It describes the checks OMH runs on a reply and on
cron changes, and how to switch them off.

## Claim guard

OMH keeps metadata-only receipts for each session and turn. It compares the
reply with them.

- A reply that says a tool is unavailable, while the tool is bound and no call
  to it was blocked or failed, gets an `[OMH false-denial notice]`.
- A reply that claims tested, fixed, pushed or verified without a matching
  receipt from the same turn gets an `[OMH receipt notice]`. A fix needs an edit
  and a successful check. A push needs an observed remote ref update.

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

A run count the person types (`150 runs`, `repeat 150`) allows a total up to
that number, above the 20 or 200 run cap. In a gateway reply to a cron
delivery, a message that is only a count, such as `110 runs at least`, also
counts as the request: it changes that job's `repeat` and nothing else. The
quoted report picks the job and never grants anything.

Exceptions go in `<omh_home>/cron-allowlist.json`:

```json
{"jobs": [{"name": "storage guard", "reason": "disk safety net"}]}
```

An entry names a job by `id` or `name`. When both are present the ID binds
the exception, even after a rename. It can set `max_repeat`,
`min_interval_minutes` and `allow_unbounded`. A malformed file allows nothing.

The gate does not see jobs created through the Hermes CLI or API, and it does
not stop jobs that are already scheduled. `omh cron audit` reports the current
state and changes nothing.

With `main_session: free`, set `open_goals_cron: on` in
`plugins.entries.omh.settings` and open a personal chat to register the
`omh-goals` job. When the setting is absent, a name-based exception that
allows unbounded runs at 30-minute intervals can also opt in. Setting it
to `off` prevents registration and preserves an existing job.

Open goals and Outcomes need the active local `omh-goals` script job. A
leftover script or paused job cannot move a card. Resume a paused job in
Hermes before asking for the goal again. The opt-in covers that managed
half-hour script in `omh cron audit`. An unrelated job with the same title
still needs its own exception.
