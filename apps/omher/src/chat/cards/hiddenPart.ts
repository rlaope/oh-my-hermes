/** What stands in an approval where Hermes or omher hid a part: a value can end where the shell runs something else, so
 *  `API_TOKEN=***` may have been `API_TOKEN=x;evil`. Hermes v1.0.8 and v1.1.0 (agent/redact.py, redact_vault_values.py,
 *  approval/tool_policy.py) leave `***`, `****`, the first six and last four characters around `...`, `«redacted…»`,
 *  `[REDACTED…]` and `… (N chars)`; omher leaves `••••`. A command that has one of these of its own warns too. The
 *  six characters before `...` have to begin a value: no letter or digit stands before one, but for a JWT (`eyJ`) and the
 *  `-p` of `docker login`, whose quoted value can hold blanks. A character that draws nothing takes more room there, as
 *  its escape or in a `⟨…⟩`. A letter can follow the four, since Hermes drops the quotes of `--token "a;evil"Z`. What `go vet ./...` and
 *  `git diff master...HEAD` name is no value where a command starts: Hermes masks only known kinds of keys there, and
 *  none looks like that. Elsewhere it can be one (`Authorization: go master...HEAD`). The phone's banner keeps a copy (remote/push.mjs), and push.test.mjs holds the two together. */
export const HIDDEN_PART = /••••|\*{3}|«redacted|\[REDACTED|… \(\d+ chars\)|(?:⟨[^⟩]{1,60}⟩|\\(?:r|x[\da-f]{2}|u[\da-f]{4}|U[\da-f]{8}|u\{[\da-f]+\}))[\s\S]{0,6}\.{3}|(?<!(?:^|[;&|(\n]) *(?:(?:go|golangci-lint) (?=[a-z]{3} \.\/\.)|git (?:diff|log) (?:--(?:stat|oneline|name-only|name-status) )*(?=(?:[a-z]{6}|v\d\.\d\.\d|HEAD~\d)\.{3})))(?:(?<![\w-])|(?<=[_-]|-p)(?=\S{6})|(?=eyJ))[\s\S]{6}\.{3}[\s\S]{4}|^(?=[\s\S]*\blogin\b)[\s\S]*\s-p[\s\S]{6}\.{3}[\s\S]{4}/u;
