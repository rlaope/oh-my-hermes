/** What stands in an approval where Hermes or omher hid a part: a value can end where the shell runs something else, so
 *  `API_TOKEN=***` may have been `API_TOKEN=x;evil`. Hermes v1.0.8 and v1.1.0 (agent/redact.py, redact_vault_values.py,
 *  approval/tool_policy.py) leave `***`, `****`, the first six and last four characters around `...`, `«redacted…»`,
 *  `[REDACTED…]` and `… (N chars)`; omher leaves `••••`. A command that has one of these of its own warns too. The
 *  phone's banner keeps a copy (remote/push.mjs), and push.test.mjs holds the two together. */
export const HIDDEN_PART = /••••|\*{3}|«redacted|\[REDACTED|[\s\S]{6}\.{3}[\s\S]{4}|… \(\d+ chars\)/;
