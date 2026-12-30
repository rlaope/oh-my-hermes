# Local and Open-Weight Models with OMH

OMH makes Hermes Agent work reliably with local inference servers (Ollama,
`llama.cpp`, LM Studio, vLLM, SGLang, MLX/oMLX) and low-cost open-weight model
endpoints without patching Hermes core.

This guide summarizes the runtime protections OMH enables automatically on local
sessions, the serving flags each open-weight family requires, and the measured
results behind our tier recommendations.

## What OMH Changes Automatically on Local Sessions

When your active Hermes session targets a local provider (`ollama`, `llamacpp`,
`lmstudio`, `vllm`, `sglang`, `mlx`), a loopback/LAN/Tailscale `base_url` (a
Tailscale IP in `100.64.0.0/10` or `fd7a:115c:a1e0::/48`, or a MagicDNS name
under `.ts.net`), or a
local model spelling (`name:tag`, `-gguf`, `-mlx`, `-q4_K_M`, etc.), OMH
activates its local posture automatically (override with `OMH_LOCAL_PROFILE=on|off`
or `plugins.entries.omh.settings.local_profile`):

1. **Lean tool surface (`local-lean`):** exposes 4 core OMH tools (`omh_todo`,
   `omh_status`, `omh_memory`, `omh_delegate_route`) instead of
   the full eager schema list, protecting small context windows and KV prefill
   latency. An enrolled Persistent Mode background worker with a live
   claim also has access to `omh_dag` when tool selection is automatic.
   A deliberate `local_toolset: lean` or `OMH_LOCAL_TOOLSET=lean` keeps
   the four-tool limit. Use `full` for interactive DAG work in a local
   profile.
2. **Wire-safety and tool-call repair middleware (`local_middleware.py`):**
   - In lean local chat requests, shortens descriptions for recognized stock
     Hermes `read_file`, `search_files`, `patch` and `write_file` declarations.
     Tool order, validation rules and customized declarations stay intact.
   - For direct edit requests on non-thinking Qwen profiles with only those
     stock tools available (including read and patch), a short request hint
     suggests reading named files together, using a unique patch and checking
     the diff. Follow-up hints require a complete batch of successful reads
     or patches. Failed, partial and mixed batches get no such hint. Explicit
     tool restrictions, structured output and existing recovery guidance
     take precedence. Requests to work only from supplied text or avoid
     tools or file access suppress both initial and follow-up file hints.
     The hint runs no tools and declares no task complete.
   - **Optional focused edits.** Set `OMH_LOCAL_FILE_EDITS=focused` in the
     environment of a dedicated local Hermes gateway to offer just
     `read_file` and `patch` on eligible direct edits of a single named
     Python or JSON file. A symptom description may precede an explicit
     repair, provided the edit instruction itself names the target.
     A verb in the sole target filename does not request another tool.
     An example after the edit instruction may describe expected behavior.
     Additional operations in the rest of the message still take precedence.
     When a named repair might require another tool, OMH retains the entire
     inventory. A short hint asks the model to honor the requested order
     and send tool calls directly. It never lowers the output limit or
     interrupts an in-progress call.
     The default keeps the complete inventory. The option
     requires the stock file-only Qwen turn above. Recognized search and
     file creation requests, unrecognized tool declarations, failed or
     incomplete batches and recovery turns retain the normal inventory.
     The middleware records `focused_file_edits` when it shortens a request.
     Hermes still checks permissions, executes calls and retains results.
     Unset this variable and restart the gateway for normal discovery.
     This option reduces the tools presented to the model. It does not
     restrict the backend or provide a security boundary.
   - **Edit scope.**
     A standalone instruction such as “Do not change other files.” can
     coexist with a direct edit of a named Python or JSON file. The model
     still receives the full instruction. A separate restriction on
     editing, reading, approval or tool use takes precedence.
     For a direct edit naming a Python function, its arguments and its
     file, “Do not modify the input list.” constrains the function's
     behavior. The patch reminder preserves that constraint and warns
     against copying the line numbers displayed by the reader.
     For a fix with this constraint, a complete read of one small Python
     function (up to 24 lines and 1,024 bytes) can prompt the model to
     check all requirements before replacing faulty logic. The file,
     function and parameter names must match. The reminder supplies no
     code and grants no new editing authority.
   - After complete reads of up to four named, single-function Python
     modules, a repair request can get a short reminder about the observed
     code. Examples include truth tests, ordering, repeated delimiters,
     count comparisons, nesting, slice direction, loop progress, dimensions and arithmetic. OMH parses the
     numbered source in memory. It does not run that code, supply
     replacement code or infer a test outcome.
   - In focused mode, a direct English repair request listing two to four
     Python files can receive these reminders while retaining all file
     tools. A list may pair each named function with its file, as in
     “Repair parse(s) in parser.py and emit(rows) in writer.py.”
     The hints ask the model to trace cases such as ties, missing
     keys, unequal lengths or a zero remainder when the corresponding
     operations appear in a complete read. The focused repair reminder
     includes at most two distinct checks. It distinguishes reductions
     over an iterable from scalar clamps and can combine a requirement
     such as uniqueness with an observed operation such as slicing.
     Checks cover truth-based dictionary fallbacks under an explicit
     missing-value rule and the order of scaling and integer division.
     Each file gets a chance to contribute one distinct check before a
     second check from any one file. A request with several explicit
     targets can also get a reminder to avoid identical replacements.
     After a complete read batch followed by a successful patch batch,
     OMH can check a single matching diff hunk per file against the
     numbered source. If every named repair target was read and the
     first successful batch shows changes to a strict subset, a reminder
     asks the model to check the remaining requirements. It makes no
     claim about files outside those diffs. For up to four matched files
     it flags a new import
     when the user explicitly prohibited imports. For one small, simple
     function it also flags possible mutations of inputs the user asked
     to preserve and duplicate initializations at a patch boundary. Aliases,
     indirect effects and changes outside the supplied diff can escape
     it. Warnings request another look and never apply a fix themselves.
   - For some English Python requests, the same hint can connect an import
     to its use, a property to a typed caller, or a named regex capture to
     its lookup. It uses at most four complete, numbered reads of named
     files, each at most 256 lines. A first successful patch batch can
     trigger a reminder about a missing side. The check looks at added
     statements in the diff. It cannot prove runtime behavior or verify
     a whole repository. Ambiguous imports and partial syntax fall back
     to ordinary guidance.
   - Scope hints can distinguish an aliased member from a string, an outer
     dictionary key from a variable and repeated return lines in different
     functions. For a directly imported public class, an explicit rename
     can identify the declaration, export, import and constructor together.
     A named keyword for a nested call can get a placement reminder. When
     the request excludes another file, that reminder requires a complete
     read of the one named target and leaves the exclusion in force.
     A file name such as `schedule.py` alone no longer selects
     a scheduling hint. An explicit scheduling request still works.
   - With local middleware enabled in lean mode and a known file-only tool
     list, the first turn omits instructions for an unavailable choice
     picker. Timeout recovery and unknown tool inventories stay unchanged.
     In a matching, non-delegated CLI session the debugging reminder
     focuses on tracing the cause, considering boundary inputs, inspecting
     the diff and disclosing unverified behavior. An explicit prohibition
     on shell use suppresses a conflicting terminal recommendation.
   - A new local lean CLI session with a session ID, middleware enabled
     and only file tools including read and patch gets a shorter OMH
     system section. Hermes freezes it when creating the session. It keeps
     the evidence boundary, host voice and scope rules. The directory of
     identities retains its existing space limit. Other sessions and hosts
     without the section API keep the regular guidance.
   - For eligible edits, use the smallest unique patch and leave default
     arguments out. The short completion cue needs a nonempty change in
     a successful diff and a clean syntax result. A requested report takes
     priority. An outstanding approval, a failed batch or a missing linked
     change cannot earn that cue. A syntax check does not establish that
     tests ran.
   - Strips unsupported `reasoning_effort` on non-thinking models (e.g., Gemma
     2/3, Codestral, Devstral, Qwen3-Coder, Nemotron-3-Nano) while keeping
     reasoning enabled on thinking local models (Qwen4-35B-A3B, Gemma 4,
     gpt-oss, Nemotron-3-Super, DeepSeek V4.1, GLM 5.3, MiniMax M3.1).
   - Checks `reasoning_effort` at the top level and in `extra_body`. For
     example, `gpt-oss` caps `xhigh` at `high` and Nemotron 3 Super caps
     `high` at `medium`. An explicit `off` or `none` never becomes a positive
     effort. When a reasoning profile has no known off value, OMH leaves
     the switch for the server to accept or reject.
   - Honors explicit thinking opt-outs such as Ollama's `think: false`,
     `thinking.type: disabled` and `chat_template_kwargs.enable_thinking: false`.
     They prevent automatic thinking-preservation hints and allow Qwen
     temperature zero. The server determines which switches it supports.
   - Uses a positive integer `options.num_ctx` on Ollama chat requests for
     the context warning, including under `extra_body`. Otherwise the estimate
     uses the configured window or the profile default. This is a request
     estimate, not a measurement of server allocation.
   - Recognizes the non-thinking [Qwen3 Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)
     releases (4B, 30B-A3B and 235B-A22B), including the corresponding
     [Ollama Instruct tags](https://ollama.com/library/qwen3/tags). Their
     defaults are temperature 0.7, top-p 0.8 and the Hermes vLLM tool parser.
     For [Ministral 3 Instruct-2512](https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512)
     (3B, 8B and 14B), OMH chooses temperature 0.05 within Mistral's production
     range. These profiles leave explicit sampling values alone.
   - Recovers leaked text tool calls outside `<think>` / `<|thought|>` spans:
     `<tool_call>`, Gemma 4 `<|tool_call>call:name{...}<tool_call|>`, Qwen XML
     `<function=name><parameter=k>v</parameter></function>`, `<invoke>`, fenced
     JSON, and Harmony/gpt-oss bare JSON `{"calls": [...]}` wrappers.
     The visible reply must be a complete batch of declared tools. OMH
     leaves prose examples, mixed or interrupted batches, refusals, native
     calls and structured JSON response requests alone. Tool choice and
     parallel-call restrictions still apply.
   - On local DeepSeek requests, OMH also recognizes a standalone DSML
     `tool_calls` block (ASCII or full-width bars) in a completed response.
     String parameters retain their whitespace; other parameters require JSON.
     OMH leaves malformed blocks as text and never retries the model. The
     parser accepts up to 32 calls and 131,072 characters per block.
   - Normalizes common open-weight argument aliases (`file_path`/`directory` ->
     `path`, `old_str`/`oldText` -> `old_string`, `new_str`/`newText` ->
     `new_string`, `query` -> `pattern`, `cmd` -> `command`), unwraps stray
     markdown quotes on paths, and defaults empty `search_files(target="files",
     pattern="")` to `"*"`.
3. **Single-slot KV protection:** defers background memory flush LLM calls and
   caps concurrent local delegation slots so single-GPU servers do not thrash
   their KV cache.
4. **Semantic LSP refactoring (`omh-lsp`):** enables Pyright / language-server
   symbol rename and reference lookup, which produced the largest measured lift
   on weaker local coders (`qwen3-coder-30b`: 1/3 -> 3/3) and cut cost/latency
   by 41% on `gemma-4-26b-a4b-it`. It turns on when Pyright or basedpyright is on
   `PATH` or in Hermes' own install (`<hermes_home>/lsp`).
5. **Long-horizon guards (`local_long_horizon.py`):** a short `[OMH local guard]`
   note is appended at the tail of the next request (the cached prompt prefix
   is left byte-identical, and a healthy session gets nothing) when the model
   repeats the same tool call with identical arguments 3+ times in a turn,
   when the last test run failed, or when the estimated prompt passes 75% of
   the context window. A changed `read_file` or `search_files` result starts
   a fresh count for that call. Successful edits clear repeat counts.
   A final reply that claims completion after a failed test run, with no
   passing re-run since, gets a corrective notice appended.
6. **Patch mismatch recovery (`local_patch_recovery.py`):** when a `patch`
   call's `old_string` does not match, the result keeps the host error and
   can include a nearby `LINE|CONTENT` excerpt for an eligible Python or JSON
   file in the confirmed local task workspace. OMH skips remote or uncertain
   locations, links and files outside the bounded workspace reader's policy.
   A second mismatch can suggest a targeted `read_file(path, offset, limit)`.
   When Hermes reports multiple exact or approximate matches, OMH keeps the
   error and asks for unique surrounding text without reading the file again
   or choosing a match for the model.
7. **Optional `omh_local` context engine:** below 65% utilization, automatic
   masking leaves the history alone. Under pressure it first checks whether
   replacing older exact copies of a tool result will free enough space.
   In long plain-text results, identical consecutive diagnostic blocks
   can be shown once with a repeat count. Differing lines, including
   errors between repeated runs, stay intact when this frees enough room.
   Emergency trimming preserves the latest user request and keeps parallel
   tool calls with their results at both boundaries. It skips a digest that
   would not reduce the estimated token count. Neither step calls a model.

Items 5 and 6 require an active local session. In automatic mode a local
request or a local file tool can mark the session. An explicit middleware
override is a setting and cannot establish where a model ran.

## Check a change in Hermes

Ask “Which model edited the file, and did the tests run after that change?”
The existing `omh_status` tool can report this chat's latest request and
the request that produced the last observed edit separately. A later model
switch within a local chat does not relabel the previous edit.

- `local_session` is available after an eligible model request when the host
  supplies the same session identity. It lives in bounded process memory
  for the active profile. Reset, finalization, an inactive request or process
  restart can remove it. Missing evidence means unknown.
- `requested_model` and `reported_model` compare labels. A mismatch can be an
  alias. A match cannot prove a particular model file was loaded or that
  every tool and background call stayed offline. The configured and
  server-reported context limits are separate. A missing server limit stays
  null even when token use or a recommended context size is known.
- `last_edit_tool` records successful file-tool edits. The
  `last_edit_requested_model` and `last_edit_reported_model` fields identify
  that request when available. Edits outside these tools can go unseen.
  `post_edit_test` distinguishes no observed edit, no later test, a passed
  or failed direct test run, and an inconclusive result. A further observed
  edit invalidates the previous test result. A pass needs evidence of tests
  actually running. It does not establish coverage of the change.
- For delegated work, use the linked executor's own evidence. This chat's
  status cannot certify work performed in another process. Reading status
  triggers no extra inference or server probe.

### Editing with explicit constraints

For a detected local model and a matching interactive turn, Hermes'
`tool_request` middleware can narrow a proposed edit before the host's
guards, approval and execution. The host retains the original arguments
and a reason for the change. OMH never issues a second write.

- “Rename cost to price. Preserve comments and string literals.” enables
  protection for a plain Python identifier rename. A whole-file
  `write_file` or a unique exact `patch` replacement can keep the original
  words in comments and literal text while changing executable references,
  including f-string expressions and explicit exports. The middleware
  leaves ambiguous instructions, mixed edits and unsupported syntax to
  the advisory check. A replacement containing only protected text can
  become a no-op.
- “Return JSON with changed_paths. Write JSON to report.json.” lets a
  whole-file write reconcile an existing top-level path array. The turn
  remembers pre-edit digests for up to 32 files. It compares current bytes
  after successful edits, including corrections after the first stop.
  Restoring a file removes it from the net list. An empty file differs
  from an absent file. The report excludes itself. An unobserved claimed
  file, an outstanding edit, or a tool outside the tracked file operations
  can prevent automatic reconciliation. A failed patch can be excluded
  only when the file still matches its pre-attempt bytes. If later edits
  make the report stale, the model gets at most three reminders with
  distinct inventories. A short list of safe workspace-relative names
  can be shown in the active turn. Status retains no file list. When the
  request names a single rename and asks to preserve comments or string
  literals, the first successful report write can surface remaining
  references before the host's verification stop.
  During a correction, a batch of edits can invalidate a previously
  accurate report. The next ordinary tool follow-up can show the final
  list once, after rechecking the files and the report. OMH does not
  write the report on its own.

When a complete file read matches the named Python source, OMH can
highlight import and call sites for an explicit function rename with
preservation instructions. For a requested fix with a regression test,
an explicit example such as `amount('7p') in fees.py returns 63, but it
must return 21. Fix it and add a regression test.` can identify a single
integer factor in a literal lookup table. This requires a matching
input parser, multiplication and reported result. These hints use
static analysis, run no project code and add no model call. They do
not establish that an edit succeeded or that tests passed.

These adjustments require a confirmed local file backend and secure
workspace reads of regular UTF-8 Python, stub or JSON files up to 64 KiB
each. They do not cover arbitrary shell edits, another session's changes,
or a repository-wide diff. With middleware off, neither adjustment runs.
A requested regression test also enables an early advisory on a newly
observed regression risk in a Python edit. Only a real test run can
establish whether the change works.

### What the first stop checks

For an interactive local coding turn with observed file edits, the Hermes
`pre_verify` hook can ask for one correction within the host's existing
budget. It combines these findings with the existing import, caller and
consistency checks. It never starts a test runner or contacts a model itself.
The first-stop check is inactive for delegated children, non-coding turns,
undetected local runtimes and sessions with local middleware disabled.

- An explicit request such as “Write JSON to `report.json`.” requires a
  newly observed write and a non-empty JSON object. Adding “Return JSON
  with changed_paths.” requires a list of workspace-relative file names
  matching the host's observed edits, once each, excluding the report
  and any files proven to have returned to their pre-edit bytes.
  A pre-existing file alone cannot satisfy the request.
- “Only edit `src/a.py`, `tests/test_a.py`.” limits the expected file set.
  The restriction still counts a later-reverted edit. A request to add
  regression tests checks for a retained test-file edit. An explicit
  request to preserve Python comments or string literals checks the available
  before and after snapshots, allowing changes to export declarations.
  Missing snapshots, unsafe paths and unsupported secure file reads can
  leave scope unchecked. These checks are advisory and never revert edits.
- A claim that tests passed needs a passing run after the last observed edit.
  A completion claim after a failed run should address or disclose the failure.

For Python, a local edit that renames a module-level function without
changing its signature or body can leave an untouched caller broken. The
hook follows explicit imports through one re-export, including ordinary
modules such as `api.py`. It can point to the import, an `__all__` entry
and downstream uses by workspace-relative file and line. It leaves an
unrelated method with the same name alone. Dynamic imports and ambiguous
bindings may be missed. The scan has file, text and time limits.

When asked to add a regression test, the hook also compares Python edits
with their turn-start snapshots. It can flag removed assertions or tests,
a calculation that dropped a table lookup for other inputs, or a new test
comparing a returned dataclass with a separate test-local copy. It also
checks for a newly added call to an unbound result class, including in
test setup code left behind after removing the copy. These are
reasons to check the change. To establish a regression fix, run the new
case against the original and edited implementations, then run the existing
tests against the edited one. The hook does not run or import project code.

The `first_stop_check` field in `omh_status.local_session` is null until
the check runs. It records the number of paths the host reported, finding
codes and whether another edit followed. A clean list does not certify
behavior, test coverage or changes the host missed. The hook recognizes
narrow, affirmative requests. It does not infer arbitrary file restrictions
from mentioned paths or retain the request text. Where descriptor-relative
no-follow reads are unavailable, the file check reports its limitation.

## Dedicated local file editing

For a non-thinking Qwen model on a dedicated local CLI profile, start the
Hermes gateway with `OMH_LOCAL_PROFILE=on`, `OMH_LOCAL_TOOLSET=lean`,
`OMH_LOCAL_MIDDLEWARE=auto` and `OMH_LOCAL_FILE_EDITS=focused`. Select
`--toolsets file` for the query. A dedicated profile can also set
`platform_toolsets.cli` to `[file]` so the gateway prepares file tools
at startup. This changes the CLI defaults for the entire profile. Keep
the default toolsets on shared profiles. These settings require a local provider.
Do not force the local profile for a remote model.

For a fresh, dedicated file-only profile, Hermes Agent 1.0.8 recognizes
an empty `.no-bundled-skills` marker in its profile home. When present
before the first gateway start, it seeds only essential bundled skills.
This skips optional copies even when file tools are the only tools in
use. It does not remove existing files. Leave the marker absent on
profiles that need the usual bundled catalog. The managed OMH TUI home
already uses this marker and links the root profile's skills. The
file-edit middleware does not change profile files.

An operator can also shorten the host instructions on this **dedicated**
file-only profile. The following optional Hermes settings replace three
generic prompt sections with the more limited OMH file guidance.

```yaml
agent:
  execution_guidance: false
  tool_use_enforcement: false
  parallel_tool_call_guidance: false
```

These settings affect every session in that profile, including requests
where no OMH hint applies. They trade general guidance on persistence,
verification and tool use for a shorter initial prompt. Leave them at
Hermes defaults on shared or general-purpose profiles. The standard
completion guidance, approval gates, tool permissions and anti-stall
checks remain enabled. OMH never writes these three settings. Remove the
overrides and restart the gateway to restore the host defaults.

A dedicated file-only profile that cannot run commands can additionally
set `agent.environment_probe` to `false` to skip the Python toolchain
probe at startup. This omits environment warnings about Python and pip.
Keep that probe enabled for sessions that depend on shell tools. No OMH
command writes this setting.

On a dedicated file-only profile, Hermes can also skip loading individual
unused browser, web, image and video providers at startup. Add their exact
installed keys (for example, `browser/browserbase` or `web/ddgs`) to
`plugins.disabled` in that profile and restart the gateway. Hermes still
scans their manifests. This affects every session in the profile, even
when other toolsets are later requested. Keep the model provider, approval
checks and OMH enabled. Remove the exclusions and restart to restore those
backends. OMH does not change this list.

## Quick Setup (Operator / Local Presets)

The fastest path is `omh local-setup`. It probes Ollama (`:11434`), llama.cpp
(`:8080`), LM Studio (`:1234`) and vLLM/MLX (`:8000`), checks each Ollama
model's `num_ctx` against the family's recommended context, and recommends
`local-only` (estimated size of at least 20B) or `hybrid-saver`.

By default, the largest estimated parameter count wins, with discovery
order breaking ties. A named model uses the first matching engine.
`plan.selection` explains the model and preset choices and lists engines
advertising the same ID. If size is unavailable, the automatic preset
falls back to `hybrid-saver`. Review the proposed cloud roles before applying
it or select `local-only` explicitly. Discovery and configuration do not run
a task. Even after apply, `plan.verification` marks the active model, effective
context, tool use and post-edit tests as unobserved.

```bash
omh local-setup                 # dry run (default): print the plan, write nothing
omh local-setup --json          # same plan as machine-readable JSON
omh local-setup --apply         # write model-chains.json + OMH local plugin settings
omh local-setup --preset hybrid-saver --model qwen4:35b-a3b --apply
```

`--dry-run` and `--apply` are mutually exclusive. `--apply` never writes
Hermes `model.*` keys; it prints the `hermes config set ...` lines for you to
run. Exit codes: 0 success or dry run, 1 `--apply` with no models found,
2 unknown `--model` or a refused config write.

Or pick one of two operating modes by hand:

- **Local model roles (`local-only`):**

```bash
omh model-chains preset local-only --local-model qwen4:35b-a3b
```

For `Qwen3.8-27B-Uncensored-MLX-4bit`, use `simple-work` or `quick` for
routine execution (`low`), `capable` for general work such as planning
(`medium`), and `architect`, `review-deep` or `review-wide` for design and
review (`high`). This is a category choice, not automatic plan detection.
Both presets keep `medium` on the local `capable` entry. Hybrid ordering
and the main session's model stay unchanged. Preview with the served ID:

```bash
omh model-chains preset local-only --local-model Qwen3.8-27B-Uncensored-MLX-4bit --dry-run --json
```

- **Architect / Editor Split (`hybrid-saver`, frontier planner + local worker):**
  Keeps heavy architecture/review lanes on a cloud frontier model while routing
  scoped implementation, search, and quick lanes to your local model.

```bash
omh model-chains preset hybrid-saver --local-model qwen4:35b-a3b --cloud-model claude-opus-5-5
```

Enable semantic LSP tools in your Hermes profile `config.yaml`:

```yaml
plugins:
  entries:
    omh:
      settings:
        lsp_tools: true
```

### Use a model on another Tailscale machine

In the active Hermes profile's `config.yaml`, add a named option under
`delegation.backends.model_map.options`. Keep any existing options and
default. For example, a profile that uses a GPU host and a laptop can use
this configuration. Replace both model names and the example hostname
with the values served by your machines.

```yaml
delegation:
  backend: model_map
  backends:
    model_map:
      default: laptop
      options:
        - name: gpu
          base_url: https://gpu.tail1234.ts.net/v1
          model: qwen3:8b
        - name: laptop
          base_url: http://127.0.0.1:11434/v1
          model: gemma-local
```

Mark a DAG node `local: true` to restrict it to local options. A matching
category chain takes priority, followed by other eligible options in profile
order. When Hermes reports a provider failure, the next local option can
take over within the retry budget. The node waits if no local option is
available, or fails when it runs out of attempts. It never falls back to a
cloud option. The active session's local defaults are the lean toolset and one
concurrent slot unless overridden.

A Tailscale address classifies a route as local. It does not establish who
runs the server or whether the model is loaded. Choose a trusted machine,
prefer HTTPS and restrict access to the inference port. An unauthenticated
HTTP endpoint can accept requests from anyone allowed to reach that port.
Keep credentials out of the URL. Default `omh local-setup` discovery checks
only loopback services. Selecting a DAG option sends no health check.

To check the named option once, run `omh local-setup --check-tailnet-option gpu`.
Add `--json` for machine-readable status. This command makes one anonymous
GET to the profile's base URL followed by `/models`. Use a root or `/v1` URL
with a Tailscale IP or MagicDNS hostname. No prompts or authorization headers
are sent. The check does not change a route or save a model list.

Exit 0 means the server listed the configured model. It does not prove that
inference works. Exit 1 means a missing model or an unreachable or invalid
reply. Exit 2 means an invalid option or configuration. For an authenticated
server, an anonymous request may be refused. The socket timeout defaults
to 0.8 seconds and can be raised to two seconds with `--timeout 2`.

## Spec-based routing recipes

Pick the row that matches your machine's memory (unified memory on Apple
silicon, VRAM on a GPU), then run its command. Each command writes
`~/.omh/routing/model-chains.json` through the preset above. Add `--dry-run
--json` first to see every category before anything is written, and use
`omh model-chains show` afterwards to confirm the effective chains.

How a preset fills the 19 categories:

- **Main model** (`--local-model`) takes 14 lanes: `ultrabrain`, `architect`,
  `deep`, `deep-work`, `capable`, `unspecified-high`, `visual-engineering`,
  `artistry`, `forensics`, `review-deep`, `review-wide`, `synthesize`,
  `google-search` and `x-search`, at `high` effort (or the model's highest
  allowed rung below it).
- **Fast model** (`--fast-model`, defaults to the main model) takes 5 lanes:
  `quick`, `simple-work`, `writing`, `unspecified-low` and `swarm`, at `low`
  effort. DAG fanout children and other small parallel units land here.
- **`hybrid-saver`** puts `--cloud-model` first on the 14 heavy lanes with the
  local model as fallback, and the local model first on the 5 fast lanes with
  the cloud model as fallback.

Memory figures are approximate 4-bit weight sizes plus a 32K context, not
measurements; leave headroom for the OS and other apps. Measured results are
the ones in [Measured Local Model Tiers](#measured-local-model-tiers-2026-12-14-nous-portal).

| Machine memory | Recipe | Command | Measured basis |
| --- | --- | --- | --- |
| 16 GB (MacBook Air/Pro base, 12–16 GB GPU) | Cloud plans, `gpt-oss-20b` works (`hybrid-saver`) | `omh model-chains preset hybrid-saver --local-model gpt-oss:20b --cloud-model claude-opus-5-5` | `gpt-oss-20b` 10/12 with `local_middleware` + calibration. Heavy lanes stay on the cloud model because a 20B model alone was not measured on review/architecture work. |
| 24–32 GB (MacBook Pro, single 24–32 GB GPU) | One MoE model everywhere (`local-only`) | `omh model-chains preset local-only --local-model qwen4:35b-a3b` | `qwen4-35b-a3b` 18/18 at `high`, 9/9 at `low`. One model resident, so no swap between lanes. |
| 24–32 GB, dense alternative | Gemma 4 dense on heavy lanes, MoE fast lanes | `omh model-chains preset local-only --local-model gemma4:31b --fast-model gemma4:26b-a4b` | `gemma-4-31b-it` 12/12, `gemma-4-26b-a4b-it` 12/12. Two models resident (~38 GB), so on 32 GB use the single-model row above. |
| 64 GB (Mac Studio, 2×32 GB GPU) | Dense heavy + MoE fast, both resident | `omh model-chains preset local-only --local-model gemma4:31b --fast-model qwen4:35b-a3b` | `gemma-4-31b-it` 12/12, `qwen4-35b-a3b` 9/9 at `low`. |
| 96–128 GB (Mac Studio / workstation) | `gpt-oss-120b` heavy, `qwen4-35b-a3b` fast | `omh model-chains preset local-only --local-model gpt-oss:120b --fast-model qwen4:35b-a3b` | `gpt-oss-120b` 11/12 with calibration + middleware; keep `local_middleware=on`. |
| 96–128 GB, faster heavy lane | `nemotron-3-super` heavy (capped at `medium`), `qwen4-35b-a3b` fast | `omh model-chains preset local-only --local-model nemotron-3-super:120b --fast-model qwen4:35b-a3b` | `nemotron-3-super-120b-a12b` 7/9 at `medium`. The preset clamps its heavy lanes to `medium`, never `high`. |
| Multi-GPU server or a hosted open-weight endpoint | Open-weight fanout at server scale | `omh model-chains preset local-only --local-model minimax-m3.1-flash --fast-model deepseek-v4.1-flash` | `minimax-m3.1-flash` 9/9 (fastest median), `deepseek-v4.1-flash` 8/9 baseline. |

Use the model id your engine actually serves (`ollama list`, the vLLM
`--served-model-name`, the LM Studio id); the ids above are Ollama-style
examples. `omh local-setup` picks a single model and preset for you; these
recipes add the second (fast) model and the memory tier on top of it.

**Any tier + a subscription:** swap `local-only` for `hybrid-saver` and add
`--cloud-model <id>` to keep architecture and review on a frontier model while
local models take routine and fanout work at $0.

**Keeping the recipes current:** a model enters this table only after it has a
measured row in the tier tables above, run through the pinned benchmarks named
there. When a newer generation is measured, it replaces its predecessor's row
at the same memory tier, and the section date below moves with it. Rows without
a measurement are never added on reputation alone.

Recipes as of 2026-12-16.

## Compare configurations on one machine (maintainers)

The [local comparison protocol](../benchmarks/local-machine/v1/README.md)
keeps warm, cold and return trials separate. It checks that the same model
artifact, runtime, permissions and task were used before comparing results.
The included single-machine screen is exploratory. It does not change
the setup heuristic or establish a preferred local profile.

The memory graph now compiles relation patterns on the first extraction
that needs them. When measuring startup, include that first use if a
workload extracts relations. Measure gateway startup separately from
prompt submission in an already prepared session.

When measuring a fresh full gateway, start a new gateway process in a
separate home for each task. Include time until it is ready, the CLI
startup, tool work, model requests and client exit. Record installation
and model loading separately. A session-only gateway skips messaging
and scheduled jobs, so report its timings separately. Keep client
format and the presence of installation bytecode consistent across
versions.

The [fresh gateway measurements](../benchmarks/local-machine/fresh-gateway.md)
stop at the first provider request. They isolate host startup and
message size. Compare completed edits separately with a live model.

## Measured Local Model Tiers (2026-12-14, Nous Portal)

Claim boundary: numbers below were measured on 2026-12-14 against Nous Portal
endpoints using OMH's pinned `benchmarks/live-model-tools/v1` (348 runs) and
`benchmarks/product-ab/v1` (30 runs, 5 `linked_issue` PRs). Quantized local
GGUF/MLX builds may differ slightly from hosted BF16/FP8 weights.

### Tier 1 — 24–32 GB Consumer Local (MacBook / Single GPU)

| Model | Active / Total | Measured Result | Recommended OMH Role |
| --- | --- | --- | --- |
| `qwen4-35b-a3b` | 3B / 35B MoE | 17/18 (94.4%) baseline / 13/18 (72.2%) prior override -> **18/18 (100%)** with updated calibration (−14% tokens); 9/9 at `low` (−24% wall clock) | Primary local daily driver (`low` for routine edits, `high` for complex work) |
| `gemma-4-31b-it` | 31B Dense | 8/12 baseline -> **12/12 (100%)** with `gemma4` profile + calibration (−26% tokens, −27% cost); fastest completion on `product-ab` | Primary dense local model when 24–32 GB VRAM is available |
| `gemma-4-26b-a4b-it` | 4B / 26B MoE | 7/12 baseline -> **12/12 (100%)** with `gemma4` profile + calibration (−26% cost); `omh-lsp` cut `lsp-ab` cost −41% and wall clock −41% | Fast MoE local alternative with `omh-lsp` enabled |
| `gpt-oss-20b` | 3.6B / 21B MoE | 3/6 baseline -> **10/12 (83%)** with `local_middleware` + calibration (−57% tokens, −68% wall clock); `omh-lsp` 1/3 -> 2/2 | Lightweight Harmony option (requires OMH local middleware + calibration) |
| `nemotron-3-nano-30b-a3b` | 3B / 30B MoE | 6/9 baseline, 25.8s median wall clock | Fast non-effort local search/edit lane |

### Tier 2 — 64–128 GB Workstation (Mac Studio / Dual GPU)

| Model | Active / Total | Measured Result | Recommended OMH Role |
| --- | --- | --- | --- |
| `nemotron-3-super-120b-a12b` | 12B / 120B MoE | 7/9 baseline at `effort=medium` (caps at `medium`, never send `high`) | Fast workstation coding lane |
| `gpt-oss-120b` | 5.1B / 117B MoE | 4/6 baseline -> **11/12 (92%)** with calibration + middleware (median tokens −29%: 150K -> 106K) | Harmony workstation lane |

### Tier 3 — Open-Weight Server / Low-Cost Fanout Subagents

| Model | Active / Total | Measured Result | Recommended OMH Role |
| --- | --- | --- | --- |
| `minimax-m3.1-flash` | 23B / 428B MoE | 9/9 (100%) baseline, 18.8–24.5s median (fastest); `omh` passed `PR-912` on `product-ab` | Fastest high-accuracy open-weight fanout worker |
| `deepseek-v4.1-flash` | MoE | 8/9 baseline | Low-cost general coding lane |
| `xiaomi/mimo-v2.6-flash` | 15B / 309B MoE | 8/9 baseline, 63.5K median tokens | Low-token open-weight worker |
| `glm-5.3-flash` | 18B / 320B MoE | 8/12 (66.7%) baseline -> **11/12 (91.7%)** with updated calibration (`invalid_final_json` 3 -> 0, 49.7K median tokens) | Historical result only. This model has left the default chains. |

### Local-main calibration A/B (2026-12-15, Nous Portal)

One seed, six tasks per model, control vs.
candidate with request dumps confirming the candidate text was injected:

| Model | Control | Candidate | Outcome |
| --- | --- | --- | --- |
| `deepseek-v4.1-flash` (high) | 6/6 | 6/6 | Answer-format rule kept (non-regression) |
| `mimo-v2.6-flash` (high) | 6/6 | 6/6 (median tokens 66453.5 -> 62292, wall 68.5s -> 63.8s) | Answer-format rule + `mimo-` family match kept (non-regression) |
| `nemotron-3-nano` (high) | 5/6 | 5/6 (fails E-REFERENCES `invalid_final_json`) | Rule not applied (no measured gain) |
| `nemotron-3-super` (medium) | 4/6 | 4/6 (fails E-REFERENCES, E-PREDICATE `invalid_final_json`, same as control) | Rule not applied (no measured gain) |

This is a non-regression result, not evidence of improvement; full table in
[MODEL_OPTI.md](../MODEL_OPTI.md#measured-open-weight-local-main-calibration-ab-2026-12-15-nous-portal).

## Verified Serving Recipes (vLLM / llama.cpp / Ollama)

| Family / Model | Min Ctx | vLLM Tool / Reasoning Parser | Effort Ladder | Key Sampling Rule |
| --- | --- | --- | --- | --- |
| `qwen4-35b-a3b` | 32K+ | `qwen4` / `qwen4` | `off`, `low`, `high`, `xhigh` | Never use greedy `temp=0` in thinking mode (`temp=0.6, top_p=0.95, top_k=20`) |
| `gemma-4-26b/31b-it` | 32K+ | `gemma4` / `gemma4` | `low`, `medium`, `high` | Keep thinking enabled (`gemma4` profile); stripping it broke `E-SCALE` (2/2 -> 0/2) |
| `gpt-oss-20b/120b` | 32K+ | `openai` / `openai_gptoss` | `low`, `medium`, `high` | Keep `local_middleware=on` to unpack leaked `{"calls": [...]}` and enforce sync tests |
| `nemotron-3-super` | 32K+ | `hermes` / `deepseek_r1` | `none`, `low`, `medium` | Clamp `high` -> `medium` |
| `nemotron-3-nano` | 32K+ | `hermes` / `deepseek_r1` | omit (`supports_reasoning_effort=False`) | `temp=0.6, top_p=0.95` |
| `minimax-m3.1-flash` | 32K+ | `minimax_m2` / `deepseek_r1` | `low`..`max` | Interleaved thinking (`temp=1.0, top_p=0.95`) |
| `glm-5.3-flash` | 32K+ | `glm45` / `glm45` | `low`, `high`, `max` | Preserve thinking (`clear_thinking: false`) |

For full per-family calibration text and benchmark methodology, see
[Per-model calibration map](../MODEL_OPTI.md).
