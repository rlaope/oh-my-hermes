# Installation

This guide is for people and operators who want Hermes Agent to see the OMH
skill pack. Normal users should talk to Hermes through Hermes' skill and chat
surfaces. Their direct OMH command surface is normally limited to `omh setup`,
`omh update`, and `omh doctor`. The broader CLI is deterministic backend
infrastructure for Hermes Agent, wrappers, coding agents, automation, and
maintainers.

AI agents and operators who need a pasteable protocol should use the root
[Agent Install Protocol](../INSTALL_FOR_AGENTS.md). That protocol defines what
to run, what to report, and what is still unobserved after install.

## Standalone Desktop installation

Use the [OMH Desktop downloads](https://omher.app/#desktop) for Apple Silicon
and Intel Macs, Windows x64 or Linux x64 (.deb or AppImage). On Windows and
Linux, install Hermes Agent and OMH first and run `omh setup`. The downloads
include SHA256 checksums. The Windows installer is unsigned. See the
[desktop guide](../apps/omh-desktop/DESKTOP.md) for setup and feature availability.

**Mac builds through 0.1.28** use ad hoc signing without Apple notarization.
macOS may block the app from opening. The release workflow requires Developer ID
signing and Apple notarization by default for subsequent Mac releases.

To install the standalone Oh-My-Hermes Desktop app on macOS, run

```sh
omh desktop install
omh desktop status
```

The installer downloads the published `omh-desktop-latest` release for Apple
Silicon or Intel, checks its SHA256 and macOS code signature, and installs it
to `~/Applications/Oh-My-Hermes.app`. Quit an already running Desktop before
replacing it. Open the installed app to choose a Hermes profile and continue
its sessions. This companion is separate from omher. Installing it does not
change Hermes, OMH, or profile configuration. An unpublished release produces
a download error and leaves the existing app in place.

Maintainers can install a signed local build with

```sh
omh desktop install --from /absolute/path/Oh-My-Hermes.app
omh desktop install --from /absolute/path/Oh-My-Hermes-macos-arm64.zip
```

A local ZIP requires its adjacent `.zip.sha256` sidecar or an explicit
`--sha256` digest. Local builds may use an ad hoc signature. A checksum and an
ad hoc signature do not establish notarization. `omh desktop status --json`
returns installed metadata without contacting a server. Other operating
systems remain outside this installer.

## Runtime state in Hermes profiles (operator reference)

A native Hermes profile must select its own OMH store, or deliberately select
an explicitly shared store. Configure the existing plugin setting in that
profile's `config.yaml`:

```yaml
plugins:
  entries:
    omh:
      settings:
        omh_home: ~/omh-stores/profile-a
```

Setup and update record the resolved store when this setting is unset, for
both the implicit default `~/.omh` and a custom store selected by `--omh-home X`.
A single-profile process reaches the default with nothing named, but a multiplexed
process (a gateway serving several profiles, Desktop `serve`) refuses to load
the plugin for every profile that names no store (#2037). A value already
there is never replaced. A bot profile that already names a store, through
this setting or through `OMH_HOME` in its own `.env`, keeps it untouched; a
profile that names neither is given the primary's resolved store, including
the implicit default; its skill registration may still point at that store.
Uninstall reverses an unchanged binding only under its managed-write rules.
If a profile's `.env` names `OMH_HOME` after OMH gave it X, the setting would
outrank that choice, so setup and update remove it while it still names the
value OMH recorded writing, and say so per profile; a value OMH did not write,
or one changed since, is kept.
`omh doctor` warns (`plugin_omh_home_binding`) when the plugin in the Hermes
home would bind a store other than the one it checked, or names no store and
so is refused in a multiplexed process, and
(`plugin_omh_home_binding:<profile>`) for each profile that names no store,
and for each profile whose `.env` `OMH_HOME` is outranked by a setting OMH
did not write.
Once recorded, the setting outranks an exported `OMH_HOME` for that Hermes
home, and setup does not move it. To switch stores, remove or edit the
setting and run setup with the new `--omh-home`, or run `omh uninstall`
from the old store first.

Two trusted profiles may explicitly name the same directory. That shares OMH
records and home-wide ledgers; it does not make them separate stores. Existing
memory principal/admission checks still apply within shared stores. Different
directories are not an OS sandbox. The dreaming counters and the consolidation
brief stay per profile even in a shared store, and each profile can turn its
brief off with `plugins.entries.omh.settings.dreaming_mode`
([Per-profile dreaming state](MEMORY.md#per-profile-dreaming-state-and-the-mode-setting)).

The copied plugin and package use the same uncached root resolver, in this order:

1. A trusted programmatic/CLI home pair (also supports offline operations).
2. The active profile's `plugins.entries.omh.settings.omh_home`, with the
   existing legacy `config.omh_home` fallback.
3. Legacy `OMH_HOME` from Hermes' active credential scope, verified against
   the host's profile-home-keyed snapshot (its `.env` plus already hydrated
   external sources), never another routed profile's process environment.
   Anonymous scope mappings have no owner identity: mismatching/unverifiable
   values are refused before I/O. Use an absolute profile setting for bindings
   supplied only through an ad hoc in-memory secret mapping.
4. For standalone/launch-owner operation -- the independent `omh` CLI and the
   OMH TUI's HUD reader, which load no Hermes module -- the same setting
   read from the Hermes home's own `config.yaml` by text scan (the user file;
   the managed overlay the native lane validates against is not reachable
   there), then the legacy `OMH_HOME`, then `~/.omh`. The scan follows the
   block shape Hermes writes, last duplicate winning; a `plugins:` section
   written inline that names no `omh_home` reads as an absent setting. Refused
   as a binding error, never a substitute store: a blank or null setting, an
   inline section that does name `omh_home`, an alias or merge key the
   setting could be inherited through, a leaf a YAML loader would not hand
   back as one string (`true`, `123`, `{a: b}`), a tab-indented file, an
   unreadable `config.yaml`, and a `$VAR` other than `$HERMES_HOME` or
   `$HOME` -- this lane has no secret scope to verify a variable against, so
   it will not read one out of the process environment. Each refusal names
   `--omh-home` as the way to run the tool that reads the file. So
   `omh --hermes-home ~/.hermes/profiles/<name> model-chains`, and
   `/omh-model` in the OMH TUI `omh --hermes-home ~/.hermes/profiles/<name>`
   opens, read and write the store the profile's own plugin dispatches from. The CLI has no Hermes dependency and
   retains its explicit `--omh-home`, `--hermes-home`, and `--scope project`
   behavior; an explicit `--omh-home` wins over the setting.

Importing `hermes_constants` alone does not select native operation. A plain
OMH CLI colocated with a compatible Hermes installation still uses process
environment variables. Native home/secret scopes or multiplex mode select the
native lane. Actual registration through Hermes' `PluginContext` or memory
provider collector also marks that **bundle instance** as native: ordinary
single-owner memory loading and later callbacks can run without task scopes.
That marker records only the execution lane, never a profile, home or secret.
Missing scope-probe APIs are ambiguous and fail closed; missing required
callable APIs in an active native host are reported as a bounded
`RuntimeBindingError` before configuration or store reads, not downgraded to
standalone. Internal host import faults still propagate.

A routed profile without a binding, an unscoped multiplex call, and blank or
malformed settings are unavailable with a binding error. They do not create
an empty substitute store. Relative profile settings are anchored at that
profile's Hermes home. `~` still names the OS user's home. Prefer absolute paths;
`$HERMES_HOME` is expanded against the active profile, but an already-expanded
native `${HERMES_HOME}` value that disagrees with that profile is rejected with
an absolute-path diagnostic. Validation follows the winning raw configuration
leaf, including administrator-managed precedence; a shadowed user template
cannot veto a managed absolute setting. Literal paths and setting presence
must also agree with the effective native configuration. Unresolved variables
are rejected. Evidence `project_root` and `workdir` accept literal absolute or
relative paths and the current user's `~`/`~/...`, but not `~other-user/...`
or variable references: model paths never query other OS users, credentials
or environment values.

Explicit empty-string/whitespace home arguments are rejected in both user and
project scope rather than silently selecting a default. This intentionally
tightens the former empty-string fallback: omit the argument (`None` in Python)
to request defaults. Blank configured native bindings never inherit ambient
state. Filesystem failures while resolving runtime homes are also bounded
`RuntimeBindingError`s. Hooks classify failed binding before observation I/O
and then degrade rather than veto, `pre_tool_call` included: a binding fault
means no store was reachable, and the tool-call rules this hook enforces live
inside one. A store that does resolve and whose rules file cannot be read
allows the call as well, by `toolcall_rules`' documented fail-open contract,
so refusing the case where no store can be located at all was the harsher
response to the weaker signal. A rules file that loads and matches still
blocks the call, with its own message. Where the degraded call becomes
visible depends on the hook: Hermes reads a `pre_tool_call` result's `action`
only, so a binding fault there is a silent allow, while a `pre_llm_call`
result's context text is injected into the turn once per turn. That text
names the exception type, which is what keeps a session no profile owns
(`UnattributableSessionError`) distinguishable from a store that was named
and could not be read. For an unreadable profile `config.yaml` the host also
reports the parse error itself, on stderr and as a saved copy of the file.
Direct runtime readers still raise on unreadable state instead of claiming idle.
Evidence child binding failure returns an error without spawning a command.

Native tools/hooks do not treat home-looking model arguments or observation
metadata as permission to choose another store. Legacy model-facing home fields
are explicitly rejected by native tools before observation or store I/O, even
when blank or equal to the active home; omit them. Their schemas retain and
label standalone operator overrides, and trusted offline APIs remain separate.
Standalone observations honor explicit top-level operator homes in both package
and copied-bundle paths; nested observation metadata is never store authority.
Provider and optional
observer/egress/browser instances bind before their first I/O; providers refuse
reinitialization with another Hermes home. Project recall uses the host's
logical cwd rather than a multiplex launch repository; absent/deleted logical
context selects no project. Evidence subprocesses receive only the existing
minimal non-secret environment plus the resolved OMH/Hermes homes. A separately
launched process such as the OMH TUI must likewise receive its owning process's
home pair;
Python context scopes do not cross process boundaries.

Runtime homes are canonicalized (including symlinks) for store identity and
per-home guards. Core project-store paths were already canonicalized; native
logical cwd is passed through without replacing it with the process cwd. Stable
project identity and bound absent-cwd behavior are unchanged.

Repository-scoped artifact defaults are explicit:

| Invocation | `omh_home_named` | `project_artifact_dir` |
| --- | --- | --- |
| Standalone or colocated OMH CLI, no explicit home | false | Logical repository `.omh/`, or user store outside a repository |
| Ordinary single-owner native profile | false | Logical repository `.omh/`, or profile-selected store outside a repository |
| Routed native profile (multiplex or a non-launch home) | true | Profile-selected OMH store; never a launch repository |
| Trusted explicit OMH home/pair | true | Explicit OMH store, including inside a repository |

When logical cwd is absent there is no inferred repository; artifacts use the
selected store. Explicit `--scope project` still selects the logical project's
`.omh`/`.hermes`; without a logical cwd it fails rather than borrowing process
cwd. Naming a runtime store does not change the project's stable identity.

This binding uses native `hermes_constants` profile APIs,
`agent.secret_scope` (including `build_profile_secret_scope`),
`agent.runtime_cwd`, `hermes_cli.managed_scope.load_managed_config`, and the
read-only config loader plus its strict readability validator. A present but incompatible/broken host is
not treated as standalone. Setup/profile synchronization does not stamp one
profile's store into every child or migrate data; configure each routed
profile explicitly before activation. Existing child settings are preserved.

Maintainers can run the opt-in synthetic real-loader suite with a Hermes
checkout's `scripts/run_tests.sh`, passing this repository's
`tests/native/test_profile_runtime.py`, `tests/native/test_review_native.py`,
and `--native-source=/absolute/path/to/hermes`. Use an explicit pytest root/cache
inside the test workspace. The ordinary OMH unittest suite needs no Hermes
installation. These tests distinguish actual turn-start behavior from positive
recall after the native background queue; this change does not alter upstream
turn-start pack invalidation or claim live model delivery.

### Coding checks for interactive and single-query runs

These Hermes plugin checks work with hosted models and local models, including
when `OMH_LOCAL_PROFILE=off`. They use native host events. No check starts a
model request, switches models, runs a test, or changes the host's retry limit.

On a successful source edit, the plugin can point out possible importers and
tests among files already read this turn. That partial hint works in a fresh
home without a repository scan. A local `oneshot` request naming one source
can also use an existing, current Python or TypeScript impact index. Feature
requests get a prompt to test the public behavior, requested limits, defaults,
error handling or cleanup, and a control for unchanged behavior. An edit to a
test and a passing command cannot establish coverage of every requirement.

Before the first stop after an edit, OMH checks observations from this turn.
A new edit makes earlier runs stale. Recognized runners include pytest,
unittest, Jest, Vitest, Go and Cargo. A clean result needs a positive summary
and the runner's own zero exit. A successful pipeline, missing exit, truncated
summary or zero collected tests cannot establish success. Run the original
command directly if its status was hidden. For an existing failure, run the
same command in the same directory before editing and again afterwards.
Matching failure identifiers are a lead, and the check still counts as failed.
No terminal output, commands or file bodies are persisted by these checks.
They cannot see changes outside the host's observed tools. Continuation
depends on Hermes calling `pre_verify` and its remaining nudge allowance.

For a local coding job with a known deadline, set the environment on the
Hermes process before starting it. For example, in a POSIX shell:

```sh
OMH_RUN_BUDGET_SECONDS=900 OMH_SOURCE_POLICY=repo-first omh
```

- `OMH_RUN_BUDGET_SECONDS` is optional, from 1 to 604800 seconds per turn.
  Elapsed time is measured with a monotonic clock. The last quarter is
  reserved in guidance for validation. Expiry prompts a status report.
  Enforce a hard deadline in the calling process if needed.
- Repeated unchanged results, empty replies, output limits and API errors
  trigger bounded recovery advice. After interruption the same session and
  model can resume with smaller actions and earlier repetition warnings.
  A hard host stop requires a new user-started turn. By default this state
  lives in process memory. `OMH_RUN_RECOVERY_PERSIST=1` enables restart
  recovery on hosts with safe directory-relative operations. Under the
  OMH home's `runtime/run_reliability/`, a file keyed by a session and model
  digest contains only a schema, reason and timestamp. The next matching
  turn consumes it and ignores records older than one day.
- `OMH_SOURCE_POLICY` defaults to `off`. Both restricted modes allow
  `read_file`, `search_files`, `patch` and `write_file`. `local-only` allows
  only those tools. `repo-first` also allows terminal commands for local
  work and rejects recognizable remote retrieval. Set
  `OMH_SOURCE_DOC_HOSTS=docs.python.org,doc.rust-lang.org` to permit
  `web_extract` for initial HTTPS URLs on those exact hosts in `repo-first`.
  Every URL must qualify. Only trust an extractor whose redirects and
  downstream requests you accept. Other tools, including general web
  search and delegation, are blocked. An unknown policy blocks all tools.
- These restrictions apply to calls reaching the plugin. They do not
  confine local paths or the model provider. Scripts, dependencies and
  commands can still access the network in `repo-first`. Use a confined
  workspace and external network controls for enforced isolation. Choose
  permitted sources with the operator before starting an evaluation.

## Hermes compatibility and support boundaries (operator reference)

Loader observation follows the selected Hermes runtime, not a leftover legacy
venv. An explicit interpreter or `HERMES_PYTHON` override takes precedence; a
direct Python launcher remains supported. Otherwise the PATH launcher is queried
with `--print-runtime-command`, and the observer reads the host's PM-committed
dependency environment before loading PluginManager in a disposable home. It does
not run the state-changing PM bootstrap. The Hermes desktop app's launcher has no
such option: when the PATH launcher (or `~/.local/bin/hermes`, which the app keeps
linked to itself) belongs to the app, the interpreter and the code tree come from
the app's own `manifest.json`. A Hermes installed as a Python package (Nix, pip)
has no checkout: when the Hermes home has none either, the observer reads the PATH
launcher, through a shell wrapper that ends in `exec "/path/hermes"`, to find its
interpreter, and uses the `hermes_cli` in that interpreter's `site-packages`.
A present launcher that fails its printer
reports `hermes_runtime_command_failed`, without falling back to another runtime;
a missing explicit override reports `hermes_python_override_missing`. Finding an
old `venv/bin/python` alone is not proof of the active PM runtime. Successful tool
and hook registration is registration evidence only, not full startup, update,
plugin execution, or browser execution. PM-only browser-skill promotion is not
covered by this loader fix.

The optional browser bridge requires explicit trusted-wrapper opt-in, a bound
principal/session/profile/message identity, and request-bound cache bypasses.
`host_browser_capability()` (also exposed as `ctx.browser_capability()`) reports
API support, not admission. On audited Hermes main revision
`4ea8d23cc9f527332ccb1d55359b27741b6ea51b`, optional browser execution remains unsupported:
`_BROWSER_CONTROL_PRINCIPAL` and `_BROWSER_CONTROL_TRANSPORT_FAMILY` are absent.
The diagnostic is `host_scope_unavailable` with
`host_browser_identity_unsupported` and the missing capability names. OMH does not
manufacture a principal from environment/config/user IDs or bypass approval,
identity, lease, effect, or cache checks. Stable `v0.22.5` supplied the audited
identity/cache APIs, but API support and loader registration do not demonstrate
actual browser acquisition or effect execution on either host.

The compatibility workflow and `tools/check_hermes_compatibility.py` are
maintainer admission checks, not install or support certificates. A local helper
result is not a hosted CI result. The local candidate probe observed a real
stable `v0.22.5` PluginManager, a validated harmless status tool and completed
pre-LLM callback using existing PM dependencies and disposable homes. Fresh PM
provisioning, the hosted stable/main matrix, native Windows execution, Ubuntu
runner execution, and branch-rule enforcement were not observed by this repair.
The local macOS result does not close those gaps. A dirty candidate's receipt
keeps its base SHA and bundle digest separate from an immutable source SHA.

Profile synchronization recognizes genuine Hermes identity markers
(`config.yaml`, `.env`, `SOUL.md`, `profile.yaml`, `auth.json`, or `state.db`),
not directories containing logs/cache alone. Hidden and tombstoned profiles are
excluded. Marker symlinks remain identity claims for existing symlink refusal
and ownership checks, not permission to write through them. A configured child
remains discoverable through its OMH-written `config.yaml` if its initial
`SOUL.md` is later removed; this does not promise recovery after all identity
files are deleted. Setup preserves supported inline-comment `skills:` headers
and existing settings; ambiguous/unsupported YAML shapes are refused rather
than shadowed with duplicate keys.

## Command Audience

| Audience | Normal interaction |
| --- | --- |
| Person using Hermes | Ask Hermes for the result in natural language. Run `omh setup`, `omh update`, or `omh doctor` only for local maintenance. |
| Hermes Agent or wrapper | Route requests and call structured chat, coding, runtime, memory, and evidence commands behind the conversation. |
| Coding agent or automation | Consume prepared contracts, record observed evidence, and run scoped control-plane commands. |
| Maintainer or advanced operator | Inspect catalogs, harnesses, release checks, fixtures, and machine-readable payloads. |

Commands outside the three human defaults can still be run manually for
integration, debugging, or maintenance. When this guide shows them, treat them
as agent, wrapper, operator, or maintainer references rather than prerequisites
for using OMH.

## Quick Start

> **Publication status:** Use the npm package and the `rlaope/tap/omh` formula
> as the package-manager distribution sources; check their official metadata
> for the version you intend to install. Publication is not runtime verification:
> it does not establish a successful install, update, or Windows CI result.

Choose one installation path. On macOS and Linux use the universal installer;
on native Windows use the PowerShell installer. The package-manager paths
install the same `omh` command from the published release.

### Universal installer (macOS/Linux)

```sh
curl -fsSL https://omher.app/install | sh
# same as: curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh
```

OMH needs Python 3.11+, and the installer finds one itself: it probes `python3`
and the versioned `python3.x` commands, then the usual Homebrew, python.org,
pyenv and uv locations, and reports the interpreter it used. macOS's own
`/usr/bin/python3` is 3.9, so it is skipped rather than used to build a virtual
environment the wheel cannot be installed into. With nothing suitable found and
`uv` already on the machine, the installer has uv install Python 3.12 —
`OMH_PROVISION_PYTHON=0` declines that — and with neither it stops and names the
versions it did find. `OMH_PYTHON=/path/to/python3.12` overrides the search
entirely.

Debian and Ubuntu keep `ensurepip` in a separate `python3-venv` package. Without
it the installer adds pip to OMH's own environment from a pip wheel pinned by
version and SHA-256, so neither root nor `apt install` is needed.

### Hermes, OMH and the omher desktop app in one command

```sh
curl -fsSL https://omher.app/omher | sh
# same as: curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh -s -- omher
```

```powershell
irm https://omher.app/omher.ps1 | iex
# same as: & ([scriptblock]::Create((irm https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.ps1))) omher
```

The `omher` argument adds three things to the plain install, and only with it
(`omher@beta`, its name before omher 1.0, is still accepted):

| Starting point | What runs |
| --- | --- |
| OMH and Hermes installed | OMH is upgraded; the omher app is added |
| Hermes, no OMH | OMH is installed, `omh setup` + `omh doctor` connect it to Hermes; the app is added |
| Neither | Hermes' official installer runs non-interactively first, then OMH, `omh setup`, and the app |

The app is the newest `omher-v*` release: the `.dmg` for your Mac's architecture is checked against the release's
`SHA256SUMS.txt`, mounted, and `omher.app` is copied to `/Applications` (or `~/Applications`, or `OMH_APP_DIR`)
under a temporary name, then swapped for an older copy only once the copy is whole; on Windows the per-user
installer is checked the same way and runs silently. On Linux x86_64 the AppImage is checked the same way,
put at `~/.local/bin/omher` (or `OMH_APP_DIR`) and given an app menu entry ([omher on Linux](omher-linux.md));
other Linux machines get Hermes and OMH only, with a note.
`OMH_WITH_HERMES=0` skips installing Hermes and `OMH_WITH_DESKTOP=0` skips the app. Run from a Hermes profile
shell (`HERMES_HOME=<root>/profiles/<name>`), the installer looks for Hermes under `<root>`, as omher does.

The release lookup reads GitHub's API ten releases at a time and stops at the first omher one. Without a token
GitHub allows 60 API requests an hour per network; when that runs out the installer stops with exit 1 and says so
(set `GITHUB_TOKEN` to raise the limit). A Hermes installed this way skipped its setup wizard: open omher and sign it in
to an AI account from the line above the chat box (without the app, run `hermes setup`). `irm ... | iex` cannot
pass an argument, which is why the PowerShell form runs the downloaded script as a script block; a failed run
leaves its exit code in `$LASTEXITCODE`.

### Windows (PowerShell 5.1+)

```powershell
irm https://omher.app/install.ps1 | iex
# same as: irm https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.ps1 | iex
```

Windows npm/Bun launcher support is gated by the Windows CI suite and is still
pending: the shared launcher has Windows path, `py -3`, and command-shim
handling, but no Windows job installs the packed tarball and runs the CLI yet
(the packed-tarball smoke runs on Ubuntu and macOS only). Use the PowerShell
installer on native Windows.

### Homebrew

```sh
brew install rlaope/tap/omh
```

### Bun

```sh
bun install -g oh-my-hermes
```

### npm

```sh
npm install -g oh-my-hermes
```

Bun and npm need Node 18 or later on PATH as well as Python 3.11+ (`python3`,
or one of `python3.14` through `python3.11`). The `omh` command they install is
a Node launcher, so a Bun install on a machine without Node fails at the first
`omh` call with `env: node: No such file or directory`. Check both before you
install:

```sh
node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 18 ? 1 : 0)' && echo "Node 18+ OK"
python3 -I -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' && echo "Python 3.11+ OK"
```

A bare `python3 --version` that succeeds is not enough: macOS's own
`/usr/bin/python3` is 3.9. Homebrew installs its own Python.

### Set up OMH

After any installation path, install the managed skills and register them with
Hermes:

```sh
omh setup
```

Setup installs with safe defaults and asks nothing. It ends by telling you
whether your agent answers: it sends your agent one short message with `hermes
chat`, in your own Hermes home, and waits up to 180 seconds.

- **It costs one model call**, with your agent's full instructions, and leaves
  one short session in Hermes' history. `omh setup --skip-test` leaves it out;
  setup then says that the answer was not tested.
- **Your agent answered:** setup is complete, exit code 0.
- **No answer:** everything stays installed. Setup says why in one sentence and
  what to do, and exits with code 4. No answer within 180 seconds is not called
  broken: the model may only be slow. The reason never repeats what the
  provider wrote, which can contain a key; `hermes logs` has the details.
- **No Hermes, or no model connected yet:** there is no agent to test. Setup
  says what is missing and what to run, and exits with code 0. The same holds
  for a Hermes too old for the message.

The first message in a new Hermes can take a minute longer, because Hermes
installs the parts its agent needs. A first chat would do the same.

Setup sends the message with `--yes`, `--json` and without a terminal too. It
does not with `--skip-apply`, `--dry-run`, `--model-setup` or `--scope project`,
or when `--omh-home` or `--hermes-home` names the homes. `omh update` never
sends one. The one question left is which coding tool to connect, and only for
`omh setup --with-mcp --interactive`.

What setup no longer asks has a command:

| To choose | Run |
| --- | --- |
| Models, by conversation | `omh`, then say "set up my models" |
| Which providers count | `omh model-chains provider set`, `exclude` or `clear` |
| A Claude Code subscription | `omh model-chains provider subscription claude-code` |
| Models per kind of work | `omh model-chains interview` |
| Models for coding tools | `omh coding category-maestro interview` |
| Update check at launch | `omh update-check set --mode notify` |
| Reopening a dropped session | `omh auto-resume shell install` |
| Setup in this repository only | `omh setup --scope project` |
| A backup model | `hermes fallback add` |

### Workflows in Claude Code, Codex, Cursor, opencode, OpenClaw, or pi

These hosts can load OMH workflows as Agent Skills without Hermes. The
per-host clone installers need no Python and no `omh`. See
[Agent Skills projection](AGENT-SKILLS.md) for the install commands, the
[duplicate copies](AGENT-SKILLS.md#duplicate-copies) that two installers can
leave for Cursor and opencode, and [removal](AGENT-SKILLS.md#removal).

### Open the terminal, and come back to a session

Bare `omh` opens the OMH TUI (described below), and these Hermes session
flags pass straight through on that bare launch:

```sh
omh --resume <session-id>    # reopen one session by id (short form: -r)
omh --resume                 # open the TUI on the session picker, to choose one
omh --continue               # continue the most recent session (short form: -c)
omh -p <profile>             # open a bot profile's own home
omh -w                       # open a fresh session in an isolated git worktree (--worktree)
```

A bare `omh --resume` passes no id to Hermes: the OMH TUI starts as plain `omh`
does and opens its session picker (the one `/resume` opens) at once, so you
pick a stored session or press Esc to stay in the new one. When the OMH TUI
cannot start and Hermes' own terminal opens instead, that terminal starts a
new session, and its own `/resume` picks one.

They are a bare-launch surface only. Passing one together with a subcommand
is an error naming the flag, never a silent no-op, because dropping `-p`
would run that subcommand against a different profile than you selected.

`-w` / `--worktree` opens a fresh session in a new worktree, so it rejects
`--resume` and `--continue`, skips dropped-session auto-resume, and is
omitted on update relaunch (where `--resume <id>` already points to that
session's worktree). On normal close, an `omh -w` session exits `0` instead of
`CLOSED_EXIT` so Hermes runs its dirty/unpushed `keep / archive / discard`
prompt and clean-worktree removal before OMH prints its exit card.

When you close the session (`/quit`, `/exit`, Ctrl+C twice, Ctrl+D), OMH
prints a short card for the session that was open, and only the `omh` way
back:

```text
omh · Fix the login bug

  omh --resume 20261025_101530_ab12cd
```

The first line is the session's title (`untitled session` when Hermes has
not named it). After a blank line, the `omh --resume` command reopens it by its whole id,
which always resolves to this session, and a blank line closes the card so
your shell prompt does not sit right under the command. With a profile it carries `-p <profile>`, since a profile
has its own `state.db`. A session in which nothing was said gets one line instead, `omh:
nothing was said in this session, so there is nothing to resume.`, unless
an earlier session of the same launch (before a `/new` or a switch) has
messages: then the card names the newest such one.

Hermes' own exit summary, which names `hermes --tui --resume`, does not
print: the OMH TUI closes with a code of OMH's own, which Hermes' launcher
prints no summary for, and `omh` returns 0 to your shell, as before. A
failure (exit 1, a signal) is returned as it was and prints no card; a
lost gateway names `omh --resume <id>` on its way out. The
OMH TUI records the session it has open, and the Hermes home it runs on, in
a private file `omh` names for the launch and removes once it has read it,
so a resumed session is named too. When Hermes' own terminal opened instead,
its summary prints, and the card follows it for the session the Hermes state
database shows ending with the launch; it prints nothing whenever more than
one session could be the one that closed, or the database cannot be read.

### Chat with Antigravity in the OMH terminal

If you already use Google's Antigravity CLI, you can keep its agent, login and
models while using the OMH composer and transcript, and move between it and
Hermes in one terminal. It isn't a Hermes provider: each agent keeps its own
chat, tools and permissions. Plain `omh` still opens Hermes.

For your usual login (`main`), check `agy login --status` and `agy acp --help`
in a folder you trust. Sign in with `agy login` if needed. Then type `/antigravity` in an open Hermes
chat, or start from the shell:

```sh
omh --antigravity                       # a new Antigravity chat
omh --antigravity --resume <hermes-id>  # Antigravity, linked to that Hermes chat
omh --antigravity --resume <agy-id>     # an earlier Antigravity chat
```

Check the account, executable and folder on the opening screen. **Y** offers OMH's
MCP tools for this visit, including access to governed project memory.
**N** starts the agent without adding that server. **S**, when a Hermes chat is
available, opens a separate [sync review](AGENT-SYNC.md). Confirm with Enter
to include OMH tools and share work for this visit and the return to Hermes.
For an existing main-account pair with an intact hook bundle, **H** opens a separate review for Sync
and optional [lifecycle hooks](AGENT-SYNC.md#optional-lifecycle-hooks).
All choices that open a chat let Google's
agent use its own tools, configured integrations and account. Prompts, file
contents and tool results can reach Google. **Esc** goes back before it starts.

**Choose a separate login (optional, Linux)**

With `agy` 1.6.5, 1.6.6 or 1.6.7, type `/antigravity work` in Hermes or run
`omh --antigravity --agy-account work`. Pick a short name starting with a
lowercase letter, up to 32 lowercase letters, digits or hyphens. `main` is
the usual CLI login; `accounts` and `context` are commands.

- Press **L**, check the folder and press **Enter** to sign in through
  Google's browser flow. Use a desktop with a browser. Never paste login
  details into the chat. Return to the opening screen and choose **Y** or **N**
  to start the chat. Press **O**, then **Enter** to sign out of that folder.
  **Esc** cancels before confirmation. Sign-out keeps local history, so use a
  different name for each Google account, even after signing out.
- `/antigravity accounts` in Hermes lists local names, not sign-in status.
  Choose the name every time, including on resume:
  `omh --antigravity --agy-account work --resume <hermes-id>`. Without a name
  you get `main`. OMH never rotates accounts or retries with a different one.
- `agy` saves the login **in a file instead of the desktop keyring**, under
  `~/.omh-antigravity/work/`. Protect that folder and its backups. OMH
  uninstall leaves it alone. This separates logins, not access to your files:
  tools still run as you. Close the other visit before reopening a name.
  If OMH can't verify separate storage it refuses the named visit.

**Move between the agents**

- `/antigravity` switches from Hermes and `/hermes` returns to the same chat.
  Hermes has to be idle, with nothing queued or drafted; otherwise the switch
  is refused, not queued. News from Hermes waits until you return.
- **Alt+G** switches between an idle Hermes editor and the main-account
  visit without submitting either draft. Each editor retains its own text,
  cursor and attachments in memory. Return to a named account explicitly.
  Finish pending work first; a shell launch or detached chat cannot hold a
  draft for a different process. Switching or closing the Hermes session
  clears its in-memory drafts.
- Your first message to a new Antigravity chat links it to the Hermes chat.
  After that, switching reopens the same pair for that account, folder and
  Hermes home. Press **F** on the opening screen for a new Antigravity
  chat instead; the link moves when you send a message there.
- Switching starts no model turn. With sync on, a short handoff joins your
  next ordinary message. `/antigravity sync off` in Hermes stops sharing.
  For a manual handoff, `/hermes context` in Antigravity, or `/antigravity
  context` in Hermes, puts recent messages from the other chat in the composer
  as a quoted draft, at most 8,000 characters and without tool output or
  approvals. Edit it, add your request and press Enter.
- After you return, resizing the window redraws only the Hermes chat. Your
  Antigravity messages are back when you switch to it again.

**Reopen a chat from the shell**

- `<hermes-id>` is the whole ID from the exit card, in the profile plain `omh`
  opens or the one `-p <profile>` names. Antigravity opens in that chat's
  folder with a new chat the first time and the linked one after that.
- `/session` and the line printed on exit show the command that reopens the
  chat. Start in the same folder for an Antigravity chat with no Hermes chat.
- Write `hermes:<id>` or `agy:<id>` if OMH says an ID is ambiguous.
- For a fresh interactive launch, `/defaults agent antigravity` in either
  terminal makes plain `omh` offer Antigravity on `main`. A fresh
  `omh --antigravity` uses the same runtime home as plain `omh`. Other
  profiles keep their own choices. Use `/defaults agent hermes` to restore
  Hermes. Arguments, noninteractive launches and Hermes recovery take
  precedence. This never chooses a named login or
  accepts the access offer. `/defaults save` remembers confirmed choices
  for this runtime and account, not permissions. Use `/defaults apply model`
  or `/defaults apply effort` separately; `/defaults clear` clears that
  profile's settings without changing the launch choice.

**In an Antigravity chat**

- Press **Tab** at an empty prompt or after a partial command like `/mo`.
  Type to filter local commands and those offered by this agent. Use ↑/↓
  and Enter to insert one for editing. Press Enter again to run it.
- While drafting, **Ctrl+G** opens the model list and **Ctrl+T** opens the
  thinking levels. Search by name or ID. Enter selects; Esc goes back.
  Neither sends your draft. `/model` and `/effort` also open these lists.
  If you type while the agent works, press Enter after it says Ready to send.
- A switch from Hermes asks for its current effective effort, or the closest
  level the selected model offers. For example, `max` maps to `xhigh` when
  that's the highest choice. This works on resume too. A manual `/effort`
  choice wins for the rest of the visit. Without a known Hermes level (for
  example, starting directly from the shell), agy keeps its setting.
- `/queue TEXT` sends plain text now if idle or after the current turn
  succeeds. `/queue` shows the list. A stop or error pauses it; use
  `/queue resume` or `/queue clear`. You can also `pause`, `cancel N`,
  `move FROM TO` or `edit N`. Editing withdraws the row and pauses the queue.
  On supported Google clients `/steer TEXT` or **Ctrl+Enter** on plain text
  guides a running turn. Older or unrecognized agents get a labeled fallback:
  `/steer` stops the turn and sends a new one after the stop. No automatic
  retry after a refused or uncertain send.
- `/image PATH` stages a PNG, JPEG or WebP when agy accepts images.
  `/paste` or **Ctrl+V** stages clipboard text
  or a local clipboard image where supported. Edit before sending.
- Use `/file PATH`, `/file` or **Tab** after `@name` for a snapshot of a
  workspace text file, PDF, audio or video. Stage up to eight attachments.
  Inline images and audio allow 20 MiB each and 30 MiB combined. Embedded
  resources keep their smaller limits, at most 4 MiB combined. **Alt+I**
  shows the staged sizes, types, resource URIs and text excerpts without
  reopening files. Review what you select: even an ordinary file may contain
  private data. The picker skips hidden paths, links and common sensitive
  names; its checks do not guarantee content is safe to share. `/roots add
  PATH` and `/roots clear` reopen the chat with a new access review.
- `/sessions` lists chats in this folder when agy supports listing and
  loading them. Picking a different chat ends the visit and asks again about
  tools. Browsing from Hermes leaves the original pairing in place.
- `/resume` uses fast resume when available (no history replay); `/sessions`
  loads history. `/new` opens an independent chat. Use `/fork` or `/branch`
  at the tip, or `/fork at` to select a reported message ID. Each requires a
  fresh choice. `/reconnect` reopens the current chat. After a disconnect,
  choose **Reconnect** to keep only the local draft and paused queue, not to
  resend the last prompt. Check the result before submitting more work.
  `/recover` offers choices for a stalled turn. Silence is not proof that
  the request failed. `/btw TEXT` opens a branch when supported and leaves
  the question in the editor for you to send.
- **Ctrl+P** folds the plan; **Alt+M** reviews a native mode change. Press
  **Ctrl+S** for Places, **Alt+P** for proofreading, or **Esc** twice to
  recall a prompt. While working, check `/status`, `/activity` or `/usage
  local`. Use **↑** on an empty editor to edit queued text and **Alt+↑/↓**
  to rotate the queue. `/q`, `/s` and `/ts` abbreviate `/queue`, `/steer`
  and `/timestamps`. A mouse click selects a row; use Enter to confirm.
- `/capabilities` shows what the connected agent advertises. `/pairs`
  lists linked chats in this workspace. `/timeline` shows recorded events;
  `/transfer` lets you choose a quotation to review. `/request` prepares a
  supported Hermes command for review, not execution. See [Agent Sync](AGENT-SYNC.md)
  for workspace access and revision checks.
- `/history` or **Ctrl+R** searches messages. `/rewind` puts earlier prompt
  text in the editor without deleting messages, restoring files or sending
  anything. `/copy` copies the last completed reply. On resume it uses the
  last answer in the loaded history; agy does not report historical stop
  reasons. An interrupted live turn never replaces it. `/diff` opens the Git
  pager; use `/diff staged` to see the index.
- `/status` shows the confirmed model, effort, mode, tools and sync. `/keys`
  and `/help` list controls. `/details` or **Ctrl+O** toggles live tool
  details, including reported locations, text output and inline changes.
  `/theme`, `/hud`, `/timestamps` and `/wallpaper` change this visit's
  display. A scene needs a supported look and color terminal. `/hooks bell`
  rings on approval requests and turn endings; `/hooks off` silences it.
- `/usage local` shows this visit's totals and context use, plus reported
  tokens for the last 16 finished turns and the status of any running turn.
  `/usage` or `/cost` also requests the native cumulative report only if
  a compatible agy advertises that command. `/reasoning` aliases `/effort`.
  `/usage quota` separately runs `agy usage --json` for `main` only. Named
  accounts never fall back to the default login.
- `/omh plan a release` recommends workflows locally. Enter on a suggestion
  fills the composer; edit it and press Enter again to send. `/dag plan a
  release` previews a dependency plan locally. Neither runs Hermes workers or
  installs skills.
- `/todos` shows the agent's plan and any synced steps. With [sync](AGENT-SYNC.md)
  enabled, open `/kanban` before using `/kanban add TITLE`, `claim ID`,
  `block ID`, `release ID` or `done ID`. `/agents status` and `/dag status`
  show the last shared delegation checkpoint, not live worker state. With
  Sync, `/agents`, `/dag`, `/persistent`, `/kanban live` and `/workspace live`
  refresh local records. Filter with `live TEXT`, search with **/**, refresh
  with **r**. `/places`, `/inbox`, `/signals`, `/artifacts` and `/bots` are
  read-only. `/workspace` shows the shared snapshot and revision. `/skills`
  lists available names, not proof of activation; `/skills refresh` rescans.
- To use Hermes itself, try `/kanban hermes`, `/agents TASK`,
  `/dag run GOAL` or `/persistent status`. Choose **Stage in Hermes**,
  review the draft there and press Enter to run it. Without Sync, `/agents`
  alone asks for a task. `/persistent pause`, `resume` and `stop` also stage
  commands. Start new persistent work directly in Hermes. No worker starts
  just by switching. Inspect updated records back in the paired view.
- For an agent's clarification form, choose or enter each answer and check
  **Review answers** before confirming. **Esc** cancels the form, **Ctrl+D**
  declines it and **Ctrl+C** interrupts the turn. This is not a tool approval.
- `/permissions` lists the native session modes agy offers. A change needs
  separate confirmation: review the effect, press **→** to select **Apply**,
  then **Enter**. Some modes let agy act without asking. Leave the default
  in place if you want to review individual edits.
- **For a pending request**, use ↑/↓, Page Up/Down or
  Home/End to inspect the full action. On the last page press **→**, check
  **› Allow once**, then press **Enter**. **Esc** denies. Typing or pasting
  a reply is not a decision. A cancelled request needs a fresh attempt;
  ask for smaller edits if it exceeds the review limit. If agy rejects an
  action without asking, check its own policy. Hermes approvals do not apply.
  Ctrl+C stops a turn even during a request.

See [Antigravity session boundaries](OMH-TUI-BOUNDARY.md#antigravity-agent-mode)
for what crosses the process boundary.

### The OMH TUI

The OMH TUI is OMH's own terminal over your Hermes install. Bare `omh` runs
your `hermes --tui` with `HERMES_TUI_DIR` pointing at a small frontend OMH
ships, so Hermes' launcher still resolves the profile, the session to resume,
the working directory and whether the session is already open somewhere else,
and then starts the OMH frontend in place of its own. Every model call, tool
run and approval decision stays Hermes'; the screen is OMH's.

On native Windows (no WSL) the OMH TUI runs in Windows Terminal or another
console that takes virtual terminal input and output: it sets the console to
VT input and output with UTF-8 code pages, reads keys as the same escape
sequences a POSIX terminal sends, polls the window size in place of SIGWINCH,
and puts every console mode back on exit. An old conhost that refuses virtual
terminal input gets one line saying so, and bare `omh` opens Hermes' own
terminal. Ctrl+Z does nothing there (no job control), and the TUI's own
runtime home is not built on Windows (it is a tree of symbolic links, which
needs Developer Mode), so sessions open on the shared gateway. No real Windows
console run backs this yet: CI proves the console layer against a fake and the
wake pipe on real Windows pipes.

- Finished replies, tool summaries and notices go to your terminal's own
  scrollback, so selecting, copying and scrolling back work as they do in any
  shell. Only the region under the last line printed repaints, each repaint
  (and each page of a pager) one synchronized update (DECSET 2026), so a terminal that
  supports it shows it whole and nothing flickers. A full redraw (a resize,
  Ctrl+L, `/redraw`, switching or resuming a session) prints the session's
  last 4,000 rows again under one row such as `⋯ 412 earlier entries ·
  /history shows all`; `/history` pages through the whole session. The OMH
  TUI holds a session's last 2,000 entries (a prompt, a reply, its
  thinking, the tool calls between two replies, a notice, a command with its output, a
  steer and a turn's done line are one each); older ones are
  left to the terminal's scrollback until a full redraw clears it, and from
  then on that row says how many `/history` still shows.
- That region holds, from the top: the tail of the reply that is still
  streaming (a prompt you sent, a steer included, stays in the transcript
  above it and scrolls off with it; scroll up to read it), one slot for the
  OMH plan (or a question Hermes asked, or the slash-command
  menu when it does not open under the composer), the
  composer between two full-width rules as Claude Code draws it (`───`,
  then `❯ …` rows, then `───`, with no side edges or corners),
  one dim info line under it, and, while there are subagents, the agent view
  under that, always expanded (below) and, on a terminal of 36 rows or more,
  set off by a blank row. A blank row stands between the reply and
  the working row, between the working row's tip and the plan, and between
  the plan and the composer's top rule, wherever the terminal has a row to
  spare for it. The one over the working row stays when a long turn's rows
  are cut short, and the oldest of them goes instead, as long as six of them
  still show above it; on a shorter terminal it gives way first. Your sent prompt runs on a band to the right edge, a quiet
  tint of the launch look's card edge. On a terminal 6 rows tall the composer keeps its
  top rule and drops its bottom one, so the slot above it still gets its
  two rows; from 7 rows it has both, and under 6 rows (or 20
  columns) the composer is a bare `❯ …` row with no rule. A `/name` you type
  that names one of Hermes' commands or skills is drawn bold in the skill
  colour, in the composer and in your prompt once it is sent; a resumed
  session's prompts are drawn again once Hermes
  names the session's commands and skills, when that moves one of the
  prompts a redraw prints. A
  path such as `src/a.py`, a `/name` nothing answers to and
  a word with a slash inside it stay plain. An explicit `/dag <task>` or
  `DAG: <task>` has the same effect as the old command. `/dag`, `/agents` and
  `/persistent` light up as soon as you have typed them, each in its mode's
  colours, and go plain again when a control such as `status` follows. The
  colour shows the mode, it starts nothing: a bare `/dag` sent as it is still
  opens the graph. While the draft holds `dag-ulw`,
  `dag ulw` or `/dag-ulw` (any case, as a whole word), its letters run
  violet, magenta, pink and lavender with a brighter band sweeping through
  them, and the composer's two rules are drawn heavy (`━`) in the same
  gradient with a band travelling along them; it ends the moment the word
  goes or the prompt is sent. It moves only on a truecolor terminal with
  motion on, and not while the agent list or the dag tree has the keys; at
  256 or 16 colours it stands still, and with `NO_COLOR`, or on a
  background too close to its colours for the band to show (a mid grey),
  the word and the heavy rules are bold and still. A Korean particle right
  after the word (`dag-ulw로`) keeps it lit, as the router reads it. While you pick from a
  list (a question answered by picking, or the `/sessions`, `/rewind` or bare
  `/model` picker) or search the history with Ctrl+R, the
  composer and its rules are not drawn and the list or the search stands in
  their place, right above the info line. A `/sessions`, `/rewind` or
  `/model` picker sets its list off from its header and its filter row with
  a muted rule, set in by one cell (the header's first, then the filter
  row's), while the list keeps at least three rows. While the agent list or the dag
  tree has the keys the composer keeps its rules and its row says
  `↑↓ browsing · esc to type` instead of the prompt, so nothing moves. A question and the agent list show
  no caret; a picker shows it at the end of its filter row and the search at
  the end of its query, where what you type (an input method's composition
  too) appears. The banner above the
  session is one row: the brand, the version, the session it resumed and the
  working directory. A fresh session says under it where the last one is
  (`last session: <title> · /resume <id> reopens it`), unless you have
  already sent something by the time Hermes lists its sessions; the line
  stays in scrollback like any notice. At 24 rows or taller, the start shows a compact OH-MY-HERMES
  wordmark from 77 columns and the full design from 100 columns. The letters use
  single-width ASCII cells so the strokes line up even when box characters take two
  cells. Smaller terminals keep the one-line banner. The logo takes its colours from
  the current look; `/new` and a switched session do not repeat it, and a full
  redraw shows it again only on top of the whole session. Until the first
  prompt the start fills the screen: the logo and the banner on top, the
  composer and the info line on the bottom rows, the rows between them empty.
- The first fresh session after the version changes says under the launch
  card, a blank row between, `What's new in v4.0.4` and a few one-line
  items, once: the version is recorded in `<omh_home>/tui/whats-new.json`
  when the block is drawn, so a launch that cannot draw the card does not
  use it up. A card that leaves too few rows keeps the heading alone with
  `· /whats-new lists it`, which counts as said. A home with no record that
  has run the OMH TUI before (it holds `tui/launch-skills.json`, which only
  the TUI writes) is told too; a new install, a resumed session, and a
  version with no notes show nothing; `/whats-new` (also `/whatsnew`) says
  the current version's notes whenever you ask.
- The info line under the composer, two cells in so it starts under the
  composer's text (on the edge on a terminal too small for the rules), is the
  one line under it. On the left it starts with `[⚚ OMH Native v4.0.4]` in the
  launch look's colours, the version faint; while npm has published a newer
  release it says so beside it in the warning colour, `[⚚ OMH Native v4.0.4]
  v4.0.5 available · omh update`. That check asks
  `https://registry.npmjs.org/oh-my-hermes/latest` at most once a day, on a
  thread the screen never waits for, keeps only the version and the time of
  the ask in `<omh_home>/tui/update-check.json`, and says nothing when it
  fails; `OMH_TUI_UPDATE_CHECK=0` holds it off in one terminal, `omh theme
  update-check off` in every later session, and so does choosing `off` for the
  launch check (`omh update-check set --mode off`); without an OMH home nothing is asked. The request honours
  `HTTPS_PROXY`, `no_proxy` and the system's proxy settings, as Python's
  urllib reads them, so a proxy you set sees `registry.npmjs.org`. Then the session directory's git branch
  (`branch:<name> | !3 ?128`: tracked files changed, then untracked, each
  only when not zero; a detached HEAD by its short sha; nothing outside a
  repository, or on a terminal too small for the rules), read by `git status`
  off the screen's thread after each tool, each turn and every 15 seconds,
  then, while the session owns a process Hermes runs in the background, its
  row: `✳ background  terminal(<command>)  8s`, its clock ticking each second,
  and after the turn who will be told when it ends (`🔔 will ping you when
  done`, or `🔕 Hermes won't be pinged · OMH is watching it`); who will be
  told is what Hermes' `terminal` result said as it started the process,
  since Hermes writes its process record before it arms the notification and
  that record keeps saying no one will be told; once one ends
  unreported, `✓ background  terminal(<command>)  finished 0:12 ago  ↵ report
  result`, and Enter on an empty composer asks the session for the results.
  A question, a picker or the history search hides the row while it has the
  keys. Then the input mode or the keys that matter right now; on the right it says
  the session's title once Hermes names it, the model, how full the context
  is and the reasoning effort, as `Fix the login bug ·
  deepseek/deepseek-v4.1-flash · ctx ━━━━──────── 37% 74k/200k · effort medium`
  (the context as a twelve-cell gauge, its percent, and the tokens it holds of
  the most it can; the filled cells and the percent in the warning colour from
  80 % full and the error colour from 95 %; `ctrl+t effort` while no level is
  known). As the line narrows, the update notice shortens first, to
  `↑ v4.0.5` beside the version, before anything live on the line
  shortens; then the session's title goes; then the
  background row cuts its command to 8 cells, drops who will be told, drops
  the command, and goes; then the right side's other fields shorten and then
  go, the context last: its token counts, then its gauge, leaving `ctx 37%`;
  then the badge's version goes, `↑ v4.0.5` with it (and the room they leave
  goes back to the right side's short form); then the branch's name is
  cut to `…` (24, then 12 cells); then the
  badge shortens to `[⚚ OMH]`, then `⚚`, then goes, and then the branch;
  the mode's label, the agent count and what the next key does (a question's
  or a picker's way out) keep their words until all of those are gone. Room
  the left side leaves goes to the right side's shortest fitting form, so a
  filling context still shows. Between turns in
  the normal mode the left side is the badge and the branch: the launch card names
  `? every shortcut`, and `?` on an empty composer still opens the list that
  names every key. In accept all it reads `⏵⏵ accept all on (⇧⇥ to cycle)` in
  accept's colour and in plan `⏸ plan mode on (⇧⇥ to cycle)` in plan's;
  while Hermes has approvals off on its own it reads `⏵⏵ accept all on (⇧⇥
  plan)`, since Shift+Tab then turns only plan on and off. The composer's rules
  keep their colour in every mode. While a turn runs the line names no key
  for it: the working row offers the interrupt, and the row under the queued
  prompts the send-now key (in accept all and plan the line keeps the label
  and where Shift+Tab goes); while Hermes asks something it names that question's keys (`↑↓
  pick · enter confirms · d or esc denies and stops`), and while a picker or
  the Ctrl+R search is open, its keys (`↑↓ move · enter switches · esc
  closes`). After a first Ctrl+C on an empty composer it says `ctrl+c again
  to exit` for the 2 s a second one exits in, and writes nothing to the
  transcript; during a turn that first press also interrupts it, and the
  second leaves even while `interrupting…` still shows. The interrupt is offered in one place, the working row's `esc
  to interrupt`, and only while Esc does it: in every mode, with or without a
  draft, while nothing else takes Esc (a question, a picker, the history
  search, the agent list, a picked steer or rewind, the `/` or `@` menu, or in
  vim mode a draft, does), and not again while `interrupting…` shows, so Esc means one thing
  on the screen. When the OMH
  HUD sees a call repeating, or tool calls of this session in flight during a turn, the right
  side says that first (`repeat x4`, `1 tool · 9s`). On a narrower terminal
  the right side gives way first: the session's title, which leads it cut
  to 24 cells (`Rename every production… · deepseek/…`), goes first, then
  the model shortens to its last path
  segment, then that segment loses its first word (`deepseek-v4.1-flash`,
  then `v4.1-flash`; never down to a bare version, so `glm-5.3` stays
  whole), then the model goes, then the effort, then the context,
  and the HUD's counts last. Only then does the left side take shorter
  words: on a line too narrow for what the next key does, the mode's label
  shortens (`⏵⏵ accept`, then `⏵⏵`; `⏸ plan`, then `⏸`) before that is cut,
  and on one too narrow for the label's own words it shortens the same way
  (`⏵⏵ accept · ⏸ plan` with both on); the right side takes whatever room
  the shorter left side leaves. The
  info line is on every terminal of 3 rows or more, so the mode is never
  hidden.
- The plan in that slot changes the moment Hermes' todo tool changes it
  (Hermes' `todo.updated` has the HUD read again at once, instead of at its
  next poll two to eight seconds later), and a subtask keeps its place under
  its parent. Once every item is done it shows `✓ 3/3` until the turn ends,
  then leaves the panel, its final list written to the transcript above the
  turn's done line; a plan finished between turns leaves the same way, and
  one already finished when the session opens is not drawn. A plan with an
  item left stays. The active item's colour wave is the plan's only motion.
- The composer sits right under the output until the screen fills, then
  stays on the bottom rows. A fresh session shows it right under the banner,
  and after a turn it sits under the turn's last line with one blank row
  between, the spacer every block opens with. Until the screen is full, the
  plan or a question above the composer moves it down as it grows and up as
  it shrinks or closes, and the agent view under the info line follows it. The `/` and `@` menus open under the composer
  instead wherever they fit there short of the bottom rows, as in Claude
  Code, so the composer and the caret do not move; on the bottom rows, close
  to them, or before the TUI knows its place on the screen, they open above
  it. Output that brings the composer to the bottom rows while a menu is open
  under it takes the menu above it with that output, so closing the menu
  there moves nothing. Once the composer has reached the bottom
  rows it stays there: what grows above it scrolls the transcript up, and a
  list or question closing there does not pull it up, its rows staying blank
  above the composer until more is printed into them. A turn's end is the one
  exception: the blank row over the plan goes with the turn, so the composer
  rises by that row (left blank under the footer) and the done line stays one blank row
  above it or the plan; the next turn's output takes it back down. The agent view under
  it takes at most a quarter of the screen, seven rows on a terminal of 28
  rows or more (so a one-row composer's input row is row 16 of 24, or 30 of
  40, where a blank row stands above the view), raised only to show every running agent and never past a third of the
  screen; a DAG run's tree takes up to a third of the screen from the start
  (8 rows of 24, 13 of 40), and no more rows than the tree has. While
  a turn runs the view leaves the working row its place above the composer.
  As the view shrinks, the composer moves down, never up. On the bottom rows,
  once a turn ends, the view does not take the working row's place unless it
  needs more rows to show its agents, so the composer stays where it is and
  that place stays blank above it until output fills it. A resize or a
  redraw starts again under the output. Hidden while you pick from a list or
  search the history with Ctrl+R (the search's row stands where the
  composer was, the caret at the end of what you typed), it comes back as
  you left it.
  As it starts, the TUI scrolls what your terminal showed above its cursor
  (your shell, the launcher's warnings) off the screen, erases the
  terminal's scrollback (ED 3), as a full redraw (a resize, Ctrl+L,
  `/redraw`, switching or resuming a session) already does and as Hermes'
  own TUI does in its default alternate-screen mode (its main-screen native
  mode, `display.tui_native`, erases no scrollback), and opens on the top row of
  a clean screen, so scrolling up stops at the top of the session instead
  of reaching your shell's history. When you quit, the session stays above
  your shell's prompt, as any output does. A terminal that ignores ED 3
  keeps what was there one scroll up. iTerm2 asks first: while its
  app-wide Advanced setting "Prevent CSI 3 J from clearing scrollback
  history?" is unset, as it is by default, it shows "A control sequence
  attempted to clear scrollback history. Allow this in the future?" and
  keeps the history; once you choose Always Allow, the history is erased
  from the next launch or full redraw on (a resize or Ctrl+L, which
  already erase the scrollback, can show the same prompt). Inside
  tmux, ED 3 clears that pane's history, as `tmux clear-history` does. A
  launch that falls back to Hermes' own terminal leaves the screen as it
  was.
- A notice Hermes sends outside the transcript (the agent still starting, a
  credit warning, a provider that could not be reached) takes one row above
  the composer, in its level's colour with a glyph. The next one
  replaces it, Hermes withdraws it, a timed one leaves when its time is up,
  and switching sessions drops it. A call Hermes refuses is said in words:
  under a command's echo, Hermes' own reason (`/undo` on an empty session:
  `No user messages to undo.`); otherwise what did not happen and why.
- What Hermes' background review saved to memory or skills after a turn
  is one dim row in the transcript, each skill named once with what it went
  through (`💾 skill <name> · created · wrote references/a.md · patched`),
  cut with `…` at the width rather than wrapped. While a
  `/goal` stands, the row above that notice says so as Hermes' own terminal
  does (`⊙ goal · 3/20 turns · <title>`, `⏳ goal parked · until 14:05 · …`,
  `⏸ goal paused · …`), until the goal is done or cleared. A mixture-of-agents
  turn keeps each reference model's answer as a collapsed row
  (`▸ ◇ Reference 1/3 — <model>`, its text in Ctrl+O's details), and the
  working row adds `MoA: refs 2/3`, then `MoA: aggregating…`.
- While a turn has delegated work, the agent view under the info line lists
  its subagents as Claude Code's agent list does: `● main`, then one row per
  agent on a tree branch (`├─`, the last `└─`; no branches under 40 columns).
  The `● main` row sums the batch: a meter of up to 12 cells (`━` settled,
  green for done, red for failed and grey for interrupted or cancelled, `─`
  still out), the counts in words (`2
  running · 1 waiting · 1 failed · 3 done`) and, at the right edge, the
  batch's time, tool calls and output tokens; a narrow row drops the right
  edge first, then the meter, then all but the first count. An agent's row has its mark (a
  spinner while it runs, `✓` done, `○` cancelled, `✗` failed, `▪` interrupted,
  `◌` waiting for a worker), a short title (its goal up to the first field
  label such as `DELIVERABLE:` or the end of its first sentence, which an
  abbreviation such as `e.g.` does not end; a dag lane keeps its own label),
  and on the right, in columns, the model it runs on, how long it has run, how
  many tools it called and how many output tokens it wrote
  (`deepseek-v4.1-flash  12s  3 tools  ↓1.2k`; `deepseek-v4.1-flash  waiting
  35s` while it waits, the model once a frame names it). Where the row has
  room for all of those, the space between says what the agent does now (its
  newest call or line, `starting…` before the first) or, once it ended, the
  first line of its reply or its error. The token count is read from the
  subagent's own Hermes session in state.db while it runs, so it grows a poll
  behind each model call, and is Hermes' own count
  once the agent finishes; there is no token part until there is a count,
  and as a row narrows it drops the token count first, then the tool count,
  then the time, and keeps the model longest; a row too narrow for the model
  shows the title alone. A subagent whose session
  Hermes' rotating compaction (`compression.in_place: false`) replaced with a
  new one counts every session it wrote in.
  The info line counts them (`2 agents · ↓ agents`; the count alone where
  the line is too narrow for both, or where Down would not open the list:
  while you type, while a question or a picker is open). During a DAG run the
  count is the run's running lanes (`1,204 agents`), and it goes once none
  runs or the run is over. The view stays
  while agents outlive the turn, each one's mark saying whether it still
  runs, and while any runs the rows' spinners and clocks keep moving. With
  motion on, a new row types itself in at its final height, a batch's rows one
  after another, so nothing below it moves as it arrives, and a row that just
  finished is drawn with its title in its mark's colour (within 0.9 s of its
  end). `OMH_TUI_REDUCED_MOTION`, `NO_COLOR` and a
  window without focus turn both off; the clocks still count on, once a second.
  With more agents than the
  view has rows, the running ones keep theirs and the rest are counted on its
  last row (`✓ 3 done`, or `+4 more · 1 waiting · 3 done`); in two rows or
  fewer `● main` gives its row up first. While the conversation's delegation
  graph is a DAG run (a lane
  waits on another, or a lane delegates), the view is the run's folding tree
  instead: the graph's header (`DAG · <name> · N nodes · E edges · …`, the
  run's lanes and the edges between them, main and its dispatches not
  counted, then the same meter over the nodes where it fits; none for one node
  or a graph the node cap cut), a row per layer (`▾ layer 2 · 4 nodes · 2 running`; `28 of 640
  nodes` where the graph's node cap left some out, `▸ layer 4 · 0 of 161
  nodes` for a layer it left none of) with a blank row between
  two layers when either is open, and a row per node: a `▾`/`▸` fold
  triangle where something is under it, its state glyph (the spinner while
  it runs), its title, and its category, model, state and output tokens. The
  title is the node's label, followed by its prompt's first clause when the
  label is under 24 cells, cut at a word with `…` past 52 cells, an absolute file path
  in it cut to its last name. The figures
  stand in columns two cells after the widest title, each as wide as its
  widest value; where the row is too narrow the tokens go first, then the
  category, then the model.
  Under an open node two `›` rows say what its child is doing: its latest
  call (`terminal(gh pr checkout 138300)`) and its latest other line, a
  thinking line, Hermes' progress line (the names of its last five calls) or
  its reply, whichever came last, never repeating the call above it. While
  a child waits on its model, Hermes sends its spinner text (`(°ロ°)
  pondering...`) as that child's thinking line, with nothing marking it as
  such, and the tree shows it as sent. A
  repair hangs under the node it repairs (`↻ repair 2 · …` in its second
  repair cycle), and the agents no node names close the tree as `other
  agents`. Running and failed nodes are open, and so is a node with one of
  them under it; the rest are shut. A tree taller than its rows shuts its
  quiet layers, then folds a busy layer's quiet nodes into one `▸ N more ·
  …` row, then shuts open nodes from the bottom (one over a running repair
  stays open). What still does not fit is cut: the shut all-done layers go
  first, so running and failed nodes keep the rows, then the rows from the
  bottom, and the last row counts what is cut (`… N more nodes · ↓ to
  browse`). A new turn keeps the open run's agents, so the rows under its
  nodes stay. Your folds last as long as the run: a new run, or another
  session, starts with none. `/dag` shows the
  graph with boxes. Once every lane has
  settled and the turn has ended, the tree is one line (`DAG · <name> · done
  5/6 · 1 failed`); while the turn still runs, it stays. On the screen's
  bottom rows the tree keeps the most rows it took this turn, blank under it
  where it shrank, so the rows between the transcript and the working row
  never open up mid-run.

  ![A dag run's folding tree under the OMH TUI composer: layer 1's accepted inventory shut, layer 2's two running groups open with each child's latest call and line under it, the failed group 3 with its error and the repair running beneath it, group 4 ready, and the verification waiting in layer 3](../assets/omh-tui-dag-tree.png)

  With no live subagent the view shows the HUD's agents block (`● main │ 3
  agents · 1 running`, then its rows). On a terminal under 6 rows or 20
  columns there is no view, and the info line keeps the count. Down on an empty composer
  gives the view's rows the keys as a list you pick from, as from a picker:
  the composer keeps its rules and says `↑↓ browsing · esc to type` while it
  is open, so nothing on the screen moves; the list scrolls when there are
  more agents than rows; and
  the info line says its keys (`↑↓ select
  · ⏎ view · x stop · s steer · esc back`). In a DAG run Down gives
  the keys to the tree instead, on its first running node, the same way:
  ↑↓ move over its rows, ← shuts the highlighted row (or, shut, goes to its
  parent), → opens it and Space flips it (an `N more` row gives way to
  the nodes it held), a fold you make stays, the rows scroll between `… N more nodes
  above` and `below`, and Enter, `x` and `s` act on the highlighted node's
  agent as they do in the list (`↑↓ select · ←/→ or space fold · ⏎ view · x
  interrupt · s steer · esc back`); on a layer's row, or a node no agent ran
  for, they do nothing. A click on a tree row highlights it, and on a node's
  row shows its agent's session as Enter does. With fewer than three rows for the tree, Down
  opens the list instead. Esc, `q` or Ctrl+C closes the list or the tree,
  and so does Left in the list (in the tree Left shuts a row or goes to its
  parent, and never closes the tree); the composer comes back on its row as
  you left it; any other key does
  nothing while the list is open, so nothing typed there lands in the
  composer. Enter, or a click on its row, shows that agent's session on the
  main screen, as Claude Code shows a teammate's: a dim `› From main` row, its
  brief as the first prompt, its tool rows and its reply, and its own working
  row while it runs. The agent list stays under the info line with that
  agent's row marked `⏺` and the others, `main` included, `◯`; the
  composer's top rule ends with its name and reads `Message @<name>…` when
  empty. What you send there goes to that agent: a steer while it runs
  (`subagent.steer`); once it ended, on Hermes' own stdio gateway a turn that
  continues its conversation, while the shared gateway, which cannot, says
  `<name> finished · continuing it is not supported by this Hermes` and keeps
  your text. Slash commands, `!` lines and images go to main, so the view
  refuses them with one notice and keeps your text; a paste or drop still
  being read is waited for first, and an image in it refuses the whole
  prompt. The view's composer is its own: what you had typed for main is set
  aside as you open it and comes back exactly when you leave, and what you
  typed in the view and did not send comes back when you open that agent
  again. `s` on another agent's row still steers that agent. Esc goes back to
  main (in Vim INSERT the first Esc leaves INSERT, as anywhere), and so does
  the list's `main` row with Enter; a session switch, `/new`, a gateway
  restart, or a question from main (an approval, a clarify, a sudo or secret
  prompt) goes back first, so main's question is answered on main's screen.
  Main's transcript keeps everything that happened meanwhile and is drawn
  again on the way back; stopping main's turn (Esc, `/stop`, Ctrl+C, Vim
  `Space c`) works on the main screen only. Ctrl+O pages the transcript on
  screen, the agent's in its view. Opening a view is refused with one notice
  while a rewind or a tell row is armed: send or cancel it first. Where Hermes cannot
  show the session (an older Hermes, no child session yet, a refused read)
  Enter opens that agent's log on the alternate screen instead (its thinking
  lines, tool calls and reply, read-only, refreshed while it runs); Left and
  Right move between agents and q or Esc goes back. Two keys in the list act on the
  highlighted agent and nothing else does: `x` asks on the info line
  (`x again interrupts <agent> · any other key cancels`) and a second `x`
  interrupts it (`subagent.interrupt`); `s` makes the next line you send that
  agent's steer (`subagent.steer`), which Hermes hands it at its next tool
  call, with the info line saying so until you send it or press Esc (which
  keeps what you typed, as an ordinary draft). A steer
  Hermes does not take comes back to the composer, and so does one Hermes
  has not answered in 120 s, which is never sent again; its row says which,
  with Hermes' reason when it gave one. Its row reads as the main
  steer's does, a prompt row naming the agent before the text (`❯ <agent>:
  <text>`), and it and what `x` reports
  wait under the running call and are written at the next block boundary,
  so neither cuts that call off nor splits a reply.
- When a subagent finishes, the transcript says so in a short briefing, as
  Claude Code does for a teammate: `● <name> finished  1m 35s · ↓1.8k`, then
  the first lines of its reply, or its error, in up to two dim rows under the
  name, ending in `…` where it said more. A dag node's child is named by the
  node's role and its id as a handle (`● build @notify finished`, `● verify
  @check failed`), as Claude Code names a teammate, the handle bold in a hue
  of its own, picked by the node's place in its run, so the first seven
  nodes of a run differ, and the same on every
  row (plain bold under `NO_COLOR`), with the node's label on one dim row under
  it, cut with `…` (none when the label is the id). Until the HUD holds the
  node, the id is the one the child's `[dag:<run>/<node>]` marker names, with
  no role. Any
  other agent is named by the short title the agent list shows, with no role,
  no `@` and no such row, since Hermes' subagent frames carry no name. The
  mark is green only for an agent that completed; a failed one reads `●
  <name> failed` in red with its error under it, an interrupted one `▪ <name>
  interrupted` and a cancelled one `○ <name> cancelled`, both muted. One
  briefing per agent, in the order they finished, and nothing when one
  starts. A briefing that arrives while a reply streams or a call runs waits
  under it and is written at the next block boundary, so it never splits a
  paragraph or a table; `/history` and Ctrl+O show it meanwhile. While more
  than three wait under a running call (`delegate_task`), or more than the
  rows left above the composer hold beside the call, the newest ones that fit
  are drawn whole and the rest fold into one row above them (`● 9 more
  finished · 1 failed`; `● 2 finished` when none fits whole, without the
  blank row above it, or no row at all, where the screen is too short), so
  the call stays on screen; every one is written
  whole, in order, at the boundary. Briefings are the TUI's own rows, not
  part of the session Hermes stores: a resumed or rewound session is drawn
  again without them. The messenger's replies are unchanged.
- The OMH TUI takes the mouse on the main screen once it can tell which row
  a report lands on (once the session's output has reached the bottom of the
  screen, or after Ctrl+L). A drag over the transcript or the rows under it
  selects the text (shown reversed) and copies it when you let go, without
  the rail a block hangs on or a reply's margin, and with the rows the OMH
  TUI wrapped to fit the screen joined back into the line they were written
  as (a space where the wrap dropped one, nothing inside a long word or
  path, code exactly as it is), so a long command pastes as one line; the row above the
  composer says `✓ copied 694 chars to clipboard` for 2 s (the copy goes out
  as the pager's does, below); a double click copies a word and a triple
  click a row, and a key, the wheel, the next click or, once it is copied,
  the next output drops the selection. The composer's rules, its `❯` and its placeholder are never
  copied, only what you typed. The info line and the agent view under it
  are never selected, and while a turn runs neither are the working row,
  its tip and the rows under them: a drag carried onto them runs to the end
  of the last row above them, so dragging to the bottom of the screen
  copies the transcript. During a turn that puts your draft out of a drag's
  reach too, and an approval or a value prompt, which sit under the row
  counting how long Hermes has waited; Ctrl+O opens the question's own
  view, where a drag copies it. A question with choices, framed
  between two rules, has no such row and can be dragged over during a turn
  as well; its rules, its bar, the `❯` on the highlighted choice and its
  key row are never copied, only the question and the choices. A drag over the transcript's rows stays on them
  while output scrolls the screen; one over the live rows that change (a
  reply still streaming, the panels, the composer) is dropped, highlight
  and all, and copies nothing as soon as the rows under it change, and the
  row above the composer says `selection dropped: text moved`, so it never
  copies text other than what it showed. Its highlight never goes into the
  scrollback. Ctrl+C within 2 s of a drag that copied only drops the
  selection, since Windows Terminal and VS Code copy with it; the next
  Ctrl+C acts as always. The wheel up scrolls the terminal's own
  scrollback, as in any shell, and opens no view: its first notch hands the
  mouse to the terminal, and the next key or paste takes it back, so a drag
  copies clean again. The wheel down does nothing on the main screen while
  the OMH TUI holds the mouse. Ctrl+O still opens the transcript view. A row the OMH TUI did not print in this screen (the shell's
  output above the session, the rows from before a Ctrl+Z) selects nothing,
  and dragging from there opens nothing: the mouse never opens a view over
  the screen, only Ctrl+O does. While the
  window is being resized the mouse is the terminal's, and a selection is
  dropped; on a terminal that ignores the erase of its scrollback (`CSI 3 J`)
  rows reflowed into the scrollback with a selection on them can keep it
  reversed there. The agent list still takes a click on its rows, and the
  wheel over the list does nothing. If you scroll the terminal's
  own scrollback (its scrollbar, Shift+PageUp) and then drag, the row a
  report names is the terminal's to say: some terminals jump back to the
  bottom first or report nothing over scrollback rows, and one that reports
  the row it shows could select another row than the one under the pointer;
  the OMH TUI cannot tell, so drag after coming back to the bottom. On Linux
  a middle click is the X primary selection's paste, and a drag there no
  longer sets that selection: the click reaches the OMH TUI, which does
  nothing with it. Hold the bypass modifier (Shift) with the middle click to
  paste the primary selection as before, or select with it to set one. Your terminal's own
  selection is still there with its bypass modifier: Shift while dragging in
  xterm, kitty, WezTerm, Ghostty, Alacritty, foot, GNOME Terminal, Konsole,
  Windows Terminal and Otty (its default; Settings → Controls → Mouse →
  Bypass Mouse Reporting chooses another), Option in iTerm2, Fn in
  Terminal.app (or turn off View → Allow Mouse Reporting, ⌘R); VS Code's
  terminal on macOS has none unless
  `terminal.integrated.macOptionClickForcesSelection` is on. That selection
  copies the rail, as it always has. Inside tmux the reports reach the OMH
  TUI with `set -g mouse` on or off, and with it on tmux hands the OMH TUI
  the wheel and the drag instead of starting copy mode. With
  `OMH_TUI_MOUSE=0` the main screen's mouse is the terminal's:
  the wheel scrolls its scrollback and a drag selects natively, rail
  and wrapped rows included, and click reports are on only while the agent list or the
  `/theme` picker is open, as the next item says.
- With `OMH_TUI_MOUSE=0` the OMH TUI asks the terminal for click reports only while the agent list
  is open, so during a turn the wheel scrolls and a drag selects as in any
  shell, and the agent view is reached with Down; nothing in it, and
  nothing on the info line, is clickable while the list is closed. While the list is open a plain drag no longer selects text in
  most terminals and the wheel does not scroll. To select anyway, hold the
  bypass modifier above. Selection and the wheel
  come back as soon as the list closes, while a question is open, and while
  the window is being resized. While click reports are on there, and for 0.5 s after they go off, an Esc pressed on
  its own acts after 0.3 s, the time a click report split by a slow
  connection has to arrive whole. Where the main screen takes the mouse
  (the default) the Esc waits only where a report can still
  come split: over SSH or WSL, while a mouse button is held, and for 0.5 s
  after the last report (a wheel turn, a click); otherwise it acts at the
  first silence, as with reports off. Another key typed within that time ends
  the wait, and both keys act, except `[`, which is read as the rest of a
  sequence, as is `O` arriving together with the letter that ends F1 to F4,
  an arrow, Home or End. A key the terminal sends in the same burst as the
  Esc is Alt with that key, with click reports off too (tmux before 3.5
  holds an Esc for half a second and sends a key typed meanwhile that way):
  the Esc is lost and a character still types, while Enter and the arrows
  keep their Alt meaning, a new line and a word, and so do `b` and `f`,
  which move back and forward a word (readline's Alt+B and Alt+F, and what
  macOS Terminal.app sends for Option+← and Option+→). A report that starts later
  than 0.5 s after they went off, split by the connection right after its
  first byte or two, can still type its rest, and so can any report that
  takes more than 0.8 s to arrive whole.
  A click is read only where the OMH TUI can tell which row it landed on:
  once the session's output has reached the bottom of the screen, or after
  Ctrl+L. Until then it leaves the mouse to the terminal, and the keys still
  open the list and the logs.
- When the activity strip shows `↓ Kanban`, press Down or Ctrl+N on an
  empty composer to select a `[bot]` row right where it is. Use `a` to open
  actions beneath that row, or `Enter` to read the ticket. Neither leaves chat.
  `Esc` backs out one step at a time and leaves the chat draft intact.
  Type `/kanban` for the current board, `/kanban needs` for tickets waiting on a
  person, or `/kanban resume` to return to a paused Kanban draft, all below the
  composer. In those views, `Tab` or `n` cycles lenses (`All`, `Needs You`,
  `Review`, `Running`, `Scheduled`, `Archive`), `b` pins a board locally without
  changing Hermes' global board, `/` searches all active and archived tickets,
  `f` filters by status, `c` captures a triage ticket (without dispatching), `o`
  opens board/worker operations, `?` shows keys, and `r` refreshes. Supported
  writes use stock `hermes kanban` after OMH checks that the ticket hasn't
  changed. Actions that could interrupt a worker are not run inline. In the
  capture form, `Ctrl+Q` previews **Queue for Hermes** before you press `y`
  to queue. The preview estimates the initial status; Hermes resolves the
  default owner when it creates the ticket. `Enter` or `Esc` cancels without
  discarding the draft.
- A view on the alternate screen (Ctrl+O, `/history`, `/logs`, `/dag`, Places,
  an agent's log, the bot board, `/keys`) takes the mouse for itself, since that
  screen has no scrollback for the terminal to scroll: the wheel scrolls the
  page three lines a notch (on the bot board too, where the highlight stays
  on its row), a drag selects text (shown reversed) and copies it when you
  let go, without the rail a block hangs on or a reply's margin, a double
  click copies a word and a triple click a row, and a key or the wheel drops
  the selection; the wheel does nothing while you drag. A second click
  counts toward a double click only after a plain click on the same cell, so
  dragging again from where the last drag started selects again. The footer then says `✓ copied 694 chars to clipboard` for
  2 s. The copy goes out as OSC 52 to kitty, Ghostty, WezTerm and Alacritty,
  which honour it as they ship; on a Mac the OMH TUI runs on locally (no SSH),
  any other terminal gets it through `pbcopy`, and so does tmux once `tmux
  show-environment SSH_CONNECTION` says its last client did not attach over
  SSH. Elsewhere it
  goes out as OSC 52 with nothing to confirm it, and the footer says `⚠ copy
  sent (terminal may not support OSC 52)` (under tmux, that tmux passes it on
  only with `set-clipboard on`). The terminal's own selection (its bypass
  modifier, or everywhere with `OMH_TUI_MOUSE=0`) copies what the screen
  shows, so it keeps each row's rail (`┃ ` in front of each row, and a
  reply's margin after it), and the terminal shows no copy notice of its
  own.
- The composer takes a paste whole when the terminal brackets it, as most
  terminals do. A paste of more than 3 lines or 800 characters shows as one
  chip, `[Pasted text #1 +60 lines]` (or `· 1,204 chars` for one long line):
  the caret steps over it, Backspace, Delete and the line and word kills take
  it whole, and sending puts its text back where it stood. The transcript
  shows the chip. The chip's text is held in memory until you send it; once
  sent, the input history keeps the whole text, in this session and in
  Hermes' input history file (`$HERMES_HOME/.hermes_history`). A line that
  starts with `!` or `/` is a shell line or a command only when the composer
  shows it so: a chip whose text starts that way is sent as a prompt. A paste whose end marker never arrives ends after 0.5 s
  without input, as what arrived so far, and the keys after it are keys
  again, Ctrl+C included. Until that end marker arrives late, or for a second
  after the paste ended, a line break in what follows adds a line instead of
  sending, so the rest of a paste that only stalled stays text. Each read of
  several keys at once (how the rest of a paste arrives) starts the second
  again; keys typed one at a time do not, so an Enter typed within the second
  adds a line and the next one sends.
- When Hermes asks something (an approval, a clarify question, a sudo
  password), the question takes the slot until you answer. Nothing is answered
  for you: Esc or Ctrl+C declines. A question you answer by picking (an
  approval, a clarify question with choices) hides the composer while it is
  open, as Claude Code does: its choices stand where the composer was, each
  from a row of its own and wrapped under its number when long (so Hermes'
  `(Recommended)` at the end of the first one shows), the highlighted one
  marked `❯`. Nothing you type while it is open goes
  into your draft, and the draft comes back as you left it (its text, caret
  and paste chips) when the question closes, or when the last of several
  questions Hermes asked one after another does. While another question waits
  behind the open one, the open one says so after its first words
  (`· 1 more question waiting`). When the model asked a clarify question
  without writing any reply first and put its explanation only in its
  reasoning (which Hermes does not send while `display.show_reasoning` is
  off), the question shows that reasoning dim above it, at most three rows
  (Ctrl+O shows the rest), so it never opens with nothing to say what it is
  about. An approval offers deny,
  allow once, allow this session, always allow when Hermes offers it, and
  last no, and tell Hermes what to do instead, one per row in that order,
  with deny highlighted; allowing takes the arrows (Down or Right) and then
  Enter. Always allow is Hermes' own permanent
  allow, labelled with what it allows (`always allow recursive delete (Hermes
  saves it)`): Hermes saves that kind of command in its config
  (`command_allowlist`), so later ones run without asking, and Hermes does
  not offer it for a command its smart approval flagged. The last row
  denies at once, so the turn goes on, and opens the composer for what Hermes
  should do instead, labelled `↪ tell Hermes what to do instead · enter sends
  · esc cancels` on the info line: what you send goes into the running turn
  as a steer, the way Ctrl+Enter sends one (a steer Hermes does not take
  waits in the queue, and one it never answers comes back to the composer
  after 120 s), or as an ordinary prompt once the turn has ended, which
  waits behind a turn that started since (one you queued). The tell
  row of a later approval, picked while that composer is open, keeps it open
  with what you typed there. Esc there
  sends nothing more, since the deny already went: your draft comes back, and
  what you typed stays in this session's history. The
  highlight stops at either end, an approval opens on allow once (so Enter
  alone allows that one command and Up then Enter denies), no number
  picks a choice, `d` or `n` denies. Every deny (Esc, Ctrl+C, `d`, `n`, Enter on deny) also stops the
  running turn, as Esc does in Claude Code, which is what the info line's
  `esc denies and stops` says: the deny goes first, so the waiting tool ends
  denied, then the interrupt, and with no turn running only the deny goes,
  and the info line says `d or esc denies`.
  When the approval came from a subagent, that stops the session's whole
  running turn, not only the subagent. The tell row is the one deny that
  does not stop the turn; it redirects it. A clarify question with choices
  stands between two rules, as Claude Code's own question dialog does: the
  context Hermes wrote dim (its first rows), the question itself bold, a
  choice written `label — description` as its label with the description
  under it, and its keys on a row of their own immediately inside the bottom rule, with
  how long it has waited once that is a minute (Hermes gives up after an
  hour). It numbers its choices: a digit, or Up and Down
  then Enter, picks one. One that takes several says `(choose one or more)` and
  puts a box before each choice: Space or its digit ticks the choice (`[x]`)
  or unticks it, Enter sends the ticked ones (the highlighted one alone when
  none is ticked), and an answer of your own joins the ticked ones. Its last row, `Type something.`, opens the
  field for an answer of your own on that row itself, as Claude Code's question dialog does: what you type
  shows there and the caret stands there (a long answer scrolls on the row), and so does typing any
  character that picks nothing, which becomes the answer's first character;
  Up or Down goes back to the list and keeps what you typed for that
  question, and Enter on an empty field does too; the next question's field
  starts empty. A sudo password, a secret and a clarify question
  without choices are typed into the composer. A long command wraps under its
  own indent and shows its first lines, and the line that names it wraps too.
  Whenever the slot cannot show the whole question (a long command, a long
  list, a short terminal) it says so, `… ctrl+o shows all` (under a command's
  first lines, `… +14 more lines · ctrl+o shows all`; `… ctrl+o` where the row
  is too narrow for more; beside a list cut short, on the side it is cut,
  `… +3 more choices, 1 ticked · ctrl+o shows all`, or an approval's
  `… more choices · ctrl+o shows all`), and Ctrl+O opens the
  whole question in the pager: it answers nothing, and q or Esc comes back to
  the question as you left it. A terminal too short for every row keeps the
  highlighted choice and, from 6 rows, a command's first row; one under 6 rows
  or 20 columns still shows a typed question's label above the composer.
  The question's keys are on the info line at every height.
  Keys pressed in the first moment after any question appears are ignored,
  Enter included (nothing is typed into an answer, cleared or sent), and so
  are those right after each next question of a batch, so typing that was
  meant for the composer, or for the question before, cannot answer it.
  The terminal bell rings once as any question opens (an approval, a clarify
  request however many questions it asks, a sudo password, a secret), so a terminal in the background can
  flag it, and a terminal that shows notifications gets one too, saying what
  Hermes asks (Hermes drops a clarify question nobody answers after its
  timeout, 300 s by default), and a turn that ran 10 s or more ends with the
  terminal's own notification: OSC 9 in iTerm2, WezTerm and Ghostty, OSC 777
  in foot and rxvt, the bell elsewhere (tmux among them, which flags the
  window); `OMH_TUI_BELL=0` keeps all of it quiet. The notification waits
  for a window that is not in front: once the terminal has reported focus
  (it answers the TUI's focus reporting) and has it, only the bell rings;
  a terminal that never reports focus gets both, as before.
- The living wallpaper uses each look's background colour while the TUI
  runs (OSC 11). A light terminal gets a pale version of the same ground.
  `spectrum` keeps the background still, so an idle screen writes nothing.
  Other looks draw a small animated scene with two pixels per terminal
  cell. `moonlit` has a crescent and clouds, `sakura` a flowering branch,
  `aurora` a ribbon of lights, `ember` a flame, and `kanagawa-wave` a
  curling wave. `desktop-navy` has a light travelling along the blue,
  red and yellow line from Hermes Desktop. `gold` has a sun with eight
  rays, `violet` a jellyfish, and `graphite` a rain cloud.
  The theme is measured against that ground, and every word and mark also
  keeps its floor against the terminal's own background, which the rows
  printed during the session show on after exit. Keeping another look past
  the launch screen prints the session again on its ground, once; moving
  through the `/theme` picker only changes the background, and Esc puts
  the look in use back with nothing printed again. A `/theme light` or
  `/theme dark` that holds the wallpaper off says so and names
  `/theme auto`. Each motif moves as a whole to a clear area on the
  right above the controls. When the space is too small, only the
  background colour remains. Two costs come
  with that: a selection across several rows copies the glyphs in their
  tails along with the text, and a repaint under a selection may end it on
  terminals that clear a selection when its cells change; `/wallpaper off`
  removes both. Nothing reaches the scrollback (a cell a scroll would carry
  there is taken off first). At
  most a sixth of the screen is lit, and no cell is brighter than 3:1
  against the ground. Between frames it repaints only the cells that
  changed, every 0.25 s, not while the composer holds text (so typing and
  an IME's pre-edit are left alone), and stands still with reduced motion;
  a screen under 80×24 keeps the ground with no scene. It shows at
  truecolor, on a terminal that answered the background query at start,
  not under `NO_COLOR`, and not where `/theme light` or `/theme dark` names
  the other side from the terminal's own background (its text colour would
  not read on a ground of the other lightness).
  The terminal's own background, the colour it reported at start, comes
  back on every way out: on exit (normal, a crash, or a signal), while the
  job is stopped with Ctrl+Z (set again when it continues), and as soon as
  the wallpaper is turned off.
  `/wallpaper off` turns it off and `/wallpaper on` back on (`/wallpaper`
  alone switches it); the choice is saved as `wallpaper` in
  `<omh_home>/tui/theme.json`, and `omh theme wallpaper on|off` saves the
  same choice from the shell. `OMH_TUI_WALLPAPER=0` holds it off in one
  terminal whatever is saved. Each row of the `/theme` picker shows the
  look's colours on its ground.
- Each tool call is a block of its own on a rail in its state's
  colour, with two blank rows between two calls (one between any other two
  blocks) and no header over a turn's
  calls: its state's mark (below), its name, and what it ran on (a path, a
  command, a query) in parentheses, cut with `…` where the row is too narrow
  (`┃ ● terminal(rm -rf ./tmp-cache)  1.9s`). Under it (`  ⎿  `) it shows the first three lines of what the tool
  printed and counts the rest (`… +5 lines · ctrl+o shows all`); a successful
  `terminal` or `execute_code` run, and any failed call, shows the last three
  instead, the count above them, since a run's summary or error comes last. A read says
  in one line what it read instead: `Read 715 lines` for
  `read_file`, `12 matches` for
  `search_files` (`3 files` when it listed files, `50+ matches` when Hermes
  stopped counting, and Hermes' warning on the line under it when it gave
  one, such as why nothing matched). An `omh_memory` or `omh_remember` recall that found
  records lists them from its own result, a line each, type then summary
  (`decision  rotate refresh tokens per session`), so a found recall prints
  your memory's summaries into the local transcript; as the call lands, one
  band of the DAG aura sweeps those lines once, where the composer's
  aura moves (truecolor, motion on), and in scrollback they are plain.
  Loading skills and reading tool details
  (`skill_view`, `tool_describe`) are plumbing: a run of them is one row,
  `● Loaded 4 skills + tool details · github-development-workflows, dag-ulw,
  hermes-agent, omh-routing/skill-common-rail.md  2.8s`, and any other call
  ends the run. A failed one keeps a row of its own with its error, and
  Ctrl+O unfolds the run, each load saying what it loaded (`loaded skill
  omh-docs`, `loaded references/api.md from skill omh-docs` for a file in
  it). Consecutive calls of any other one tool fold the same way, each
  call's command on its own row under the first, its time after it:

  ```text
  ┃ ● terminal · 3 calls  0.9s
  ┃   ⎿  rg DBGM src  0.2s
  ┃      sed -n 1,9p app.py  0.3s
  ┃      pnpm test  0.4s
  ```

  Calls the model sends together are one run from the start, `…` standing for
  a command it still writes. What each printed is left out until Ctrl+O
  unfolds the run. When a call follows one that already showed its output, the
  last of those lines stay under it and give way one by one to the commands
  that join, so nothing jumps while the turn works. A call with an
  answer under it, a diff, recalled records, or a failure keeps a row of its
  own. A shell call whose heredoc feeds an interpreter its script
  (`python3 - <<'PY'`, `uv run python - <<'PY'`, `bash <<EOF`) names the
  interpreter and counts the script's lines and the commands around it
  (`terminal(python3 script · 23 lines)`), one a line: another heredoc's
  body, a comment and a `\` continuation add none; any other command fed a heredoc
  (`cat > a.py <<'EOF'`, `git commit -F - <<'MSG'`) shows its own first
  line, and Ctrl+O shows the command. A failed call (a red `✗` on a red rail) shows its error's first line,
  or, when it failed by its exit code alone (a test
  run, say), the last three lines it printed, under the
  count of the lines above them. An edit's diff hangs under the same `⎿`, and a long diff counts
  its rest the same way. Its code lines take the same syntax colour as fenced
  code, named by the file's extension (keywords, strings, numbers and comments
  each in their own colour, over the line's green or red band); a colour that
  would not read on a band is brightened there, and a file with no syntax
  table keeps one colour per line. A resumed session's earlier calls (`omh --resume`,
  `/resume`, a switch) are drawn the same way, two blank rows between two,
  with a grey `●` on a grey rail, since Hermes' record of them keeps no
  outcome, and an edit's diff under it where Hermes kept the one it showed.
  A turn Hermes started on its own in that session (a background process or
  a delegated agent finishing, its own notice, a turn it resumed after a
  restart, a model switch) is one dim `↳` row with Hermes' title for it,
  such as `↳ Subagent Tasks Completed: …`, never a `❯` prompt as if you had
  sent it. Ctrl+O opens the whole transcript with every detail
  (thinking, tool output, whole diffs) in the pager, at its end.
- While a turn runs, the working row reads as Claude Code's does,
  `✶ Synthesizing… (1m 24s · ↓4.2k tokens · thinking with high effort · esc
  to interrupt)`: a glyph that turns, what Hermes says it is doing as a verb
  (its kaomoji and dots left out, `Working…` while it says nothing; a notice
  such as `No response from provider in 120s — reconnecting…` or `Retrying
  in 5.0s (attempt 1/3)…` keeps its words, cut at the edge), the
  time, the tokens the turn has written so far, and the reasoning effort when
  the session reports one (a row too narrow for all of it leaves out the
  effort first, then the tokens, then the time, then `esc to interrupt`,
  each one whole rather than cut). The tokens count up as the reply, the
  reasoning (when Hermes' `display.show_reasoning` sends it) and each tool
  call's arguments arrive, about four characters a token and one per CJK
  character, and move to Hermes' own count each time one of its usage
  reports arrives; the number never goes back during a turn, and the done
  line below carries Hermes' count. On a terminal 16 rows tall or more a tip sits
  under it, one a turn, each naming a key (`⎿  Tip: ctrl+o shows the whole
  transcript`). Once you interrupt it (Esc, with a draft typed too, which
  stays; or Ctrl+C on an empty composer) it reads `✻ interrupting… (12s)` until Hermes has stopped the turn. What you queued behind that turn is not sent then:
  it comes back into the composer, as Claude Code does it, joined in order;
  a queued `!` line or slash command, which is never joined to a prompt, and
  what follows it stay queued (`held · ↑ edit`) until you send your next
  prompt or take them back with Up, and so does the whole queue if you typed
  something while the turn was stopping. Each turn ends with a dim line,
  `✻ 34s · 3 tools · ↓1.2k`, under the reply's words (a line too narrow for
  it drops the tokens, then the tools, then the wait, each whole, and keeps
  the time). While a question Hermes asked
  waits on you, the working row reads `? waiting for your approval (11s)`
  for an approval, `? waiting for your answer (11s)` for a clarify question
  and `? waiting on you (11s)` for anything else (a sudo password, a secret), its
  one clock counting that wait (the info line's OMH count of running tool
  calls, `1 tool · 9s`, drops its seconds meanwhile and leaves once the
  turn ends), and a tool's time on its row leaves the wait
  out, so a command you took 20 s to allow shows the 2 s it ran (a call Hermes
  ran beside it, which the question did not hold up, keeps its whole time). The done
  line keeps the turn's whole time and names the wait beside it,
  `✻ 30s (27s waiting on you) · 1 tool`, so it still matches the clock you
  sat through. The terminal's title names the session (Hermes
  titles it after its first turn) and whether it is idle, running or waiting
  on you; on exit the title you had comes back where the terminal keeps a
  title stack.
- Between turns, while the session waits on something that will wake it (a
  background process Hermes will tell it about, a delegated child or DAG
  node), the working row's place says what the longest of those waits is:
  `✻ Waiting for CI… (38m 0s · #2975 · +1 test run · 1 agent)`. It is named
  from structure only, never from what the model said: a process by the words
  in command position of its command (after `cd`, `export`, `VAR=value` and
  wrappers such as `uv run`, `npx` or `time`), so `gh pr checks`,
  `merge_when_green.sh` read `Waiting for CI` (with the PR number when one is
  an argument), deploy commands `Deploying`, test runners `Testing`, builds
  `Building`, installs `Installing`, `ffmpeg` and renderers `Rendering`,
  `git push` `Pushing`, clones, fetches and downloads `Downloading`, and a
  bare `sleep 240` `Sleeping` with the time left; a process woken on a
  matching line reads `Watching for "<its first pattern>"`; a DAG run
  reads `Running <run name>` with its nodes done of all and any that failed;
  a single child reads `Reviewing`, `Researching` or `Writing` by its
  category or role, with its model, else `Running agent`. A command nothing
  names (`echo pytest` names nothing: the word is an argument) keeps
  `Waiting…`. The other waits are counted after it (`+4 agents` beside a
  first agent), and a narrow terminal
  drops their kind words first, then the detail, then shows the plain
  `Waiting… (38m 0s · 1 agent · 2 terminals)`. As the wait ends with nothing
  else waiting, one muted row says so for 3 seconds: `✓ Review finished (5m 0s)`,
  `✗ … failed` for a child or run whose graph says it failed, and
  `· Tests ended (10m 0s)` for a process, whose record carries no exit code,
  so it is never called passed or failed. A process this machine cannot ask
  about (another pid namespace, or not POSIX) gets no end line, and a DAG
  run is said to have finished only once every node has settled. Nothing of
  this shows during a turn or in another session.
- Motion and colour follow one rule set, so scrollback reads at a glance:
  - Each block hangs on a continuous thin `┃` rail with no fill behind it
    (with `NO_COLOR` set your prompt's is the light `│`, so it is told apart
    from a reply's): grey
    for your prompt, the theme's accent for what Hermes said (which opens
    with a header row, `⚚ Hermes · <model>`, bold in the rail's colour and
    the model the reply was written under muted), and a tool call's state colour for
    the call. The accent is left on the banner's title and that rail only;
    the rest of the chrome (rules, marks, hints, a call's arguments and what
    it printed) is neutral grey, and words are the brightest text.
  - A call's name is bold in its tool family's colour: skills and tool
    plumbing orchid, shell amber, files peach, web lime, delegation and the
    dag magenta, and a tool in none of them the text colour. Each reads at
    4.5:1 on a light and on a dark terminal, and none is a state colour.
  - A tool call's mark and rail say its state as the dag view's boxes do,
    each state in its own colour and its own glyph so colour is never the
    only signal: a blue `○` while it runs, pulsing between the blue and dim every 0.5 s
    from its own start (parallel calls pulse on their own; the rail holds
    still), a green `●` once done, a red `✗` when it failed or was denied,
    with the lines under a failure saying why: the error's
    first line, the denial's words (`denied` when the result gives none), or,
    for a command that failed by its exit code alone, the last lines it
    printed. The same running blue is the working row's glyph, the agent
    view's spinners and `● main`, and a running lane's dot and status in
    the dag tree; nothing that is not running is drawn in it (a list
    bullet, a diff hunk, a key, a question's bar are grey or bold).
    `▪` marks a call that was cut off and
    `◌` one still being written (a call Hermes never starts, such as a streamed
    attempt it discards and retries, leaves no row and is not counted in the
    turn's done line). Only the live region at the bottom
    moves; what reaches scrollback is the settled mark, never a frame of a
    pulse.
  - The working row's glyph turns (`· ✢ ✳ ✶ ✻ ✽`) and a highlight sweeps
    across its verb, beside the elapsed time and the tokens written.
  - Your prompt reads as in Claude Code, the composer's dim `❯` and dim text with no
    band behind it, on a grey rail. A command
    you run is echoed the same way, on the same rail (`┃ ❯ /model`), so a
    bare `❯` on the left edge is only ever the composer.
  - A prompt queued behind the running turn shows in the chat as Claude Code
    shows one: right above the working row, on the prompt band, dim, with its
    images' labels and previews under it, never as a row over the composer.
    Under the oldest a dim `⎿ Queued · ctrl+enter to send now · ↑ to edit`
    names the key that sends it now (or `Queued · ↑ to edit`, `Held · ↑ to
    edit`); up to three are drawn and the rest counted.
  - A steer shows as the prompt it is, dim under what is running until the
    turn takes it in, then as any prompt you sent; a refused one is the amber
    refusal (see below).
  - Each turn closes with its done line, dim and with no rule after it
    (`✻ 34s · 3 tools · ↓1.2k`), so the start of the next one is easy to
    find when you scroll back.
  - Green and red mark outcomes as full-row bands (each row's background is
    erased to the right edge, so a copy carries no trailing spaces). The answer you gave an approval is written
    under the call it was about, as the first row under its own: allowed
    (`⎿  ✓ allowed once · <command>`) on a light green band, denied
    (`⎿  ✗ denied · <command>`) on a light red one. A question names no call,
    so the answer goes under the last call still running (for a clarify
    question, the last running `clarify`); with none running, such as a
    subagent's question after its turn ended, it is a row of its own. The
    answer you gave any other question goes the same way: the label you picked or what you
    typed (`✓ red · Which colour?`, ticked labels joined with commas, empty
    items of a multi-select answer left out, as Hermes leaves them out), and
    for a sudo password or a secret only `✓ answered · sudo password` or
    `✗ declined · sudo password`, never the value; a question you cancelled,
    sent empty (a multi-select answer with no item left too), or Hermes
    withdrew says so in red (`✗ cancelled · <question>`,
    `✗ skipped`, `✗ timed out`, `✗ interrupted`, or `✗ withdrawn (<Hermes'
    reason>)`), and the `clarify` call it was about has a red `✗` too, with
    `cancelled`, `timed out` or `not delivered` under it when no such answer
    of yours is under it already to say so. Once a call has ended failed or
    denied, its own `✗` is the one mark: the red answer rows under it keep
    their words and drop theirs (`⎿  denied · <command>`). An error notice and a
    command's error line (for a failed `!` command, with what it printed
    above it) are on the light red band too. A tool call itself has no
    band: its rail and its mark say how it ended, and a denied call shows one
    mark, a failure's red `✗`. Warnings stay amber, with no band. The bands follow
    the theme and the background: light tints on a light terminal, dark
    ones on a dark terminal, with words on them at 4.5:1 and marks at 3:1
    against the band; with no background reported (by the terminal or its
    `COLORFGBG`) and none named with `/theme light` or `/theme dark`, no band
    is painted. Only
    settled rows carry bands, never one that moves. Every notice still
    reads apart without colour, by its glyph or its words; a tool call's
    state is its mark's shape and colour, with a failure's or a
    denial's line under it. Diff lines keep their own bands.
  - `OMH_TUI_REDUCED_MOTION=1`, or `NO_COLOR`, stops the motion: no pulse
    and no sweep, every spinner holds its first frame, and while a turn runs
    the screen repaints once a second for the elapsed time instead of ten
    times.
  - `NO_COLOR` set to anything but an empty value (no-color.org) also draws
    the whole TUI without colour: the transcript, the composer and info
    line, the agent view and the dag tree, the pager, the pickers, the diff,
    the logo, and the rows on a band. Bold, dim, italic, underline and
    reverse stay. The bands are not drawn: a diff line keeps its `+` or `-`,
    and an answer keeps its words. The highlighted row of a menu or a list
    and the pager's footer bar are reversed, and every state keeps its
    glyph.
- Images: drag an image file onto the terminal, press Ctrl+V for an image on
  the clipboard, or type `/image <path>`. Each one is a token at the caret,
  `[Image #1]`, in the text you type around it (`[Image #1] like this`).
  Images are numbered upward through the TUI run, as Claude Code numbers
  them, past any number a resumed session already holds. The OMH TUI keeps
  the image's bytes in memory, and Hermes holds the image only while the
  prompt it goes with is sent, so the image belongs to its token: whatever
  deletes the token (Backspace into it, Cmd+Backspace, Ctrl+W, Ctrl+U,
  Ctrl+K, Ctrl+C, Esc Esc) removes the image, and an undo puts both back.
  The prompt keeps the `[Image #N]` labels in its text so the model can name
  them, and the transcript lists under it each image Hermes accepted for it
  (`⎿  [Image #1]`), with a small preview under each: real pixels on kitty,
  Ghostty, Otty and omher's terminals (omher 1.1.4 and later) at truecolor,
  coloured half-blocks
  elsewhere (tmux, Terminal.app, iTerm2, WezTerm, VS Code), even where Hermes'
  config names kitty, none under
  `NO_COLOR`; `display.inline_images: off` in Hermes' config turns it off. The
  prompt waits up to 2 seconds for its previews before it is printed, and
  prints with only the image names when they do not come in time. `/history`
  shows a kitty preview as its name only. An image the prompt already holds is
  not attached a second time: a notice names the token it has. A `!` line or a command that sends no prompt gives its
  tokens back to the composer. Enter right after a paste or a drop waits for
  Hermes to answer it, under `waiting for the image…`, and the prompt goes
  with that image (a one-line paste shaped like a path joins it the same
  way; any other text paste is typed at once, in order with the keys around
  it); Esc or Ctrl+C meanwhile gives the prompt back. Typing `[Image #1]`
  yourself attaches nothing, and a prompt recalled from history is plain
  text. Dropping a file
  that is not an image types Hermes' reference to it instead.
- A line that starts with `!` is a shell command: while the composer holds
  one, its `❯` mark turns the shell family's amber and the info line says
  `! shell (not sent to the model)`. Sending it runs it through Hermes'
  `shell.exec` (Hermes' own limit of 30 s, its refusal of dangerous commands,
  and its redaction of what the command printed) and shows `┃ ❯ !command`
  with what it printed (its stdout, then its stderr, in the same colour) and
  its exit code when that is not 0 (`exit 0` when it printed nothing; a
  failure's lines are red on the red band with that exit line), or
  Hermes' reason for refusing it. Neither the command nor its output goes to the
  model. During a turn it waits in the queue and runs when the turn ends; a
  prompt queued behind it waits for its output. Only a line you sent with
  `!` waits as a shell line: a steer Hermes refused, or a message a command
  built, goes to the model even when its text starts with `!`, and ↑ takes
  a queued `!` line back on its own, never joined to a prompt.
- Use `/rewind` to list this session's prompts, newest first. Esc twice
  (within 0.8 s) on an empty composer between turns opens the same picker.
  Highlight a prompt to preview its text and see where the history would be
  cut. Press Enter to bring the prompt into the composer. The history stays
  intact until you send it, and the info line shows which prompt you'll replace.
  When you send it, with or without edits, Hermes drops the selected prompt and
  everything after it (`prompt.submit` with `truncate_before_row_id` and
  `confirm_truncate`). The screen redraws from the cut with your new prompt
  below it. Press Esc instead to cancel and empty the composer.
  A rewind goes as a plain prompt, never through plan mode. A
  slash command you send instead still runs: one that sends a prompt (a
  skill, `/plan`, `/steer <text>`) sends it in place of the picked prompt,
  the same way, and one that only prints (`/help`, `/usage`) leaves the
  rewind picked for the next prompt you send. `/retry` and `/undo` cancel
  the rewind, even one picked while they were out, and say so, since Hermes
  takes the last turn back itself: `/retry` resends as it does without one,
  and the prompt `/undo` puts in the composer goes plain. If Hermes refuses a
  rewind, the screen goes back to how it was before you sent, and is then
  redrawn from the history Hermes sends, as Hermes still has the session; if
  Hermes does not send that history, a notice says so and the
  screen stays as it was before you sent. A prompt you queued behind the
  rewind goes once that is settled.
  Esc twice with text clears it, keeping it in this session's input history
  (not in Hermes' history file, since it was never sent).
- `/antigravity` switches this terminal to Google's Antigravity agent and `/hermes`
  brings you back ([Chat with Antigravity](#chat-with-antigravity-in-the-omh-terminal)).
- `/sessions` (also `/resume`, `/switch`, `/session`, or Ctrl+X) opens a compact table of
  sessions across **All local profiles**, one block per bot (its name in the
  colour of its face on the bot board, a blank row between bots), each
  session with its title or preview, source and last activity as room allows. Type to filter; Tab and Shift+Tab
  cycle profiles without clearing the filter. Ctrl+G loads older gateway
  sessions when available. Enter checks the gateway's listing before opening
  local-only results in the connected profile. If the gateway doesn't offer
  resume, or the row is from another profile, Enter opens read-only history.
  Only the connected gateway can authorize switching, renaming or deleting.
- Bare `/resume` uses the all-profile table too. The launcher's `omh --resume`
  session picker retains the connected gateway's card-style picker, with a
  rounded search box above its cards. Each session has a card,
  its name on one row and `2 days ago · 14 messages · tui` under it. The
  one you are in heads the list under `Current` (`this session` until it
  has a title, and `● this session` on its card), and the rest sit under a
  heading for the day each was last active (Today, Yesterday, Previous 7
  days, Earlier), the age on each card counting from then; `↑` and `↓` in
  the pointer's column say more cards sit above or below. A long name
  wraps onto a second row, and the keys are listed under the cards,
  wrapped between two keys, in place of the info line's. On a terminal too
  short or narrow for the cards it is the one-row list it was, each
  session's age and message count in columns of their own and the filter
  on its last row. Attached to Hermes' shared gateway, a session it holds
  open and the stored history of that same conversation are one row, and
  older sessions you were active in lately are not pushed off the list by
  newer ones. A session Hermes lists as held open by another runtime (a
  Hermes with that support only) says `read-only` on its card and opens
  read-only: Enter shows its newest messages in a pager without taking the
  session over, and Ctrl+R and Ctrl+D are refused on its row. Type to
  filter (what you type shows in the search box, with the caret, and only the
  headings with a match stay), Up/Down or PageUp/PageDown to move from
  session to session, Enter to switch, Esc to close. Ctrl+R renames the
  highlighted session (the search box becomes its title: Enter renames, Esc
  cancels) and Ctrl+D deletes it once a second Ctrl+D confirms. If the row
  offers to discard a lost turn, a third Ctrl+D discards it and any queued
  inputs counted on the row, then deletes the session without switching to it.
  The session you are in is not deleted from there. Both `/sessions` and
  `/resume` show the project when the local stores can identify it. On a shared
  gateway, press Ctrl+E on an editable row, choose a project (or Remove from
  project) and press Enter. Esc returns to the same list. Tab before Enter also
  moves the working folder to the project's primary folder between turns. If
  the old folder is missing, Hermes can repair it even without Tab. A folder
  move can fail after membership changes; check the row for the result.
  Hermes' own terminal
  entry renames only a session it has open, so there a stored session's rename may be
  refused, and the row says Hermes' reason. The `/` menu offers `/resume` under its
  own name once what you type starts it: `/res` and `/resu` complete to
  `/resume`.
  `/sessions <id or exact title>` (or `/resume <id or exact title>`)
  switches directly. A title Hermes' shared gateway does not resolve as an
  id is looked up by its exact title over all your sessions, then among
  the listed ones ignoring case: one session with that title is opened,
  and when several (titles that differ only in case) or none have it the
  picker opens filtered by what you typed and says how many matched. The
  screen is redrawn as
  the session you picked, with its earlier turns; the one you left closes only
  after the new one opened, so a session that cannot be opened (for example
  one another process holds) leaves you where you were.

Keys (`?` on an empty composer, or `/keys`, opens a grouped overview in the TUI;
`f` toggles this full reference, `/keys full` opens it directly, `v` toggles
Vim mode help, `/keys vim` opens it directly, and `q` or `Esc` closes it):

| Key | Does |
| --- | --- |
| Enter | Sends the composer; while a turn runs, typed text goes into it now as a steer (shown as your prompt above the working row, read at the next tool call); a slash command, a `!` line, a prompt with images, one sent in plan mode or behind queued lines queues for the turn's end instead (`/stop`, `/steer`, `/queue`, `/btw`, `/bg`, `/yolo`, `/effort`, `/reasoning <level>` and the commands about this terminal run at once), whatever Hermes' `busy_input_mode` says |
| `\` then Enter, Alt+Enter, Shift+Enter, Ctrl+J | Adds a line; with a list or menu focused, Ctrl+J moves down instead. Alt+Enter and Shift+Enter still add a line in an open menu; backslash then Enter may accept a completion |
| Ctrl+Enter | While a turn runs, sends the composer's text into it now as a steer (`/steer <text>` too); with images, stops the turn and sends the prompt with them as soon as it ends; idle, sends as Enter does |
| Ctrl+Enter, Ctrl+J | While a turn runs, on an empty composer, send the oldest queued prompt into it now as a steer, or, with images, stop the turn and send it with them as soon as it ends; the row under the queue names the key (Ctrl+J where the terminal has not shown it tells Ctrl+Enter from Enter). A queued `!` line, slash command, skill prompt or plan prompt waits its turn |
| Tab | Completes the slash command or skill at the start of the input, a skill typed as `/name` after a space, or the `@` reference being typed; on an open menu, Enter takes the highlighted row too, and sends a command already typed in full; a menu opened after a space leaves Enter and ↑ to the line until ↓ moves into it |
| Shift+Tab | Cycles the input mode: normal and plan (prompts go as `/plan`); while accept all is on, exits it (use `/yolo on` to turn approvals off) |
| Ctrl+T | Steps the reasoning effort: low, medium, high, xhigh, max; the info line shows it as effort medium |
| `@` | Starts a file or folder reference; Hermes offers matches above the composer |
| `!` | At the start of a line, makes it a shell command Hermes runs when you send it (30 s at most); it and its output are not sent to the model |
| `?` | On an empty composer, shows this list; `/keys` does too |
| ↑ / ↓ | Move between the composer's rows, walk the input history at its first and last row (earlier sessions' too, shared with `hermes --tui`), or move through an open completion menu (Ctrl+J / Ctrl+K and Ctrl+N / Ctrl+P move through the menu too). Sending a recalled line puts the draft you left back |
| Ctrl+N / Ctrl+P | Move down / up in lists, menus, pickers and prompts; scroll one line in pagers, including /dag. Also work in CLI theme, model-chain and setup pickers |
| Ctrl+R | Searches the input history, showing the matching line of a prompt with several; Ctrl+R again finds an older match, Enter puts it in the composer as ↑ would, Esc leaves the composer as it was |
| Ctrl+X | Opens the all-profile sessions table |
| Alt+P | Opens correction or dictionary actions at cursor; Cancel/Esc closes; never sends |
| Ctrl+S | Opens Places (Inbox, Signals, Artifacts, Board, Bots; `/places`, `/inbox`, `/signals`, `/artifacts` also open it); lands on the most urgent unread signal or Inbox item, else last Place or Bots |
| Ctrl+P | Folds the plan above the composer to its header and the item it is on, or expands it again, while a turn runs or between turns; the header says which on its right; on an open menu, Ctrl+P and Ctrl+N move the menu instead |
| ↑ | On an empty composer with prompts queued, takes them back into the composer to edit; a queued shell line comes back on its own |
| ↓ / Ctrl+N | On an empty composer while the agent view under the info line shows subagents, gives its rows the keys as the agent list; in a DAG run, to its folding tree; while it shows `↓ Kanban`, focuses the existing ticket rows |
| ← / → | Move by a character; with Ctrl or Alt, by a word (Alt+B and Alt+F too) |
| Home / End, Ctrl+A / Ctrl+E | Go to the start or the end of the line |
| Backspace / Delete | Delete a character, or a paste chip or an `[Image #N]` token whole; deleting a token removes its image |
| Ctrl+W, Alt+Backspace, Ctrl+Backspace | Deletes the word before the caret (Ctrl+Backspace where the terminal reports it apart from Backspace) |
| Ctrl+U / Ctrl+K | Delete to the start or the end of the line; with a list or menu focused, Ctrl+K moves up instead |
| Ctrl+_ / Ctrl+Y | Undo or redo an edit in the composer (Ctrl+_ is what Ctrl+- and Ctrl+/ send on most terminals); a run of typed characters is one edit |
| Esc | Closes the `/` or `@` menu; in a subagent's session, goes back to main (in Vim INSERT the first Esc leaves INSERT); else interrupts a running turn, with a draft typed too, which stays in the composer (the activity row shows how long it has run, then `interrupting…`, and what you queued comes back to an empty composer unsent, or waits); cancels a rewind you picked; cancels an agent steer you picked and keeps what you typed; after an approval's tell row, sends nothing more and brings your draft back |
| Esc Esc | Between turns, with text, clears it and keeps it in this session's history; on an empty composer, lists your prompts to rewind to (`/rewind` does too) |
| Esc (vim mode) | With display.vim_mode on in Hermes' config, the composer starts in INSERT and Esc goes to NORMAL and does nothing else; in NORMAL, . repeats the last completed local change and [n]. overrides its count rather than multiplying it. Insert/change sessions complete on Escape and undo as one transaction; put repeats its captured payload even after another yank. External paste/image edits and oversized insertion sessions do not replace the saved change. Submit, clear, history/draft replacement, masked transitions and Vim toggles reset it; motion, yank and undo do not. Repeat is local to this composer, not a macro. In NORMAL, v enters character VISUAL; motions extend its inclusive atom selection, d/c/y delete, change or yank, and v or Esc cancels (Esc drops a pending command first). Visual j/k clamp to draft rows without history; counts before v or d/c/y do not scale the selection. Visual delete/change dot repeats the selected atom length forward, with [n]. scaling that length. In NORMAL, V enters VISUAL LINE over whole hard lines; v/V converts modes retaining endpoint columns, and V again cancels line selection. Linewise d/c/y use a linewise register without a terminal separator; put supplies it. Line delete/change dot repeats the selected hard-line count forward, with [n]. scaling that count. NORMAL-only gv restores the last completed selection with exact anchor/head, type and direction; its count is ignored (vl Esc h 9999gv restores the original two atoms). Escape, toggle-out and yank save it. Text or paste/image metadata generation changes, undo/redo, submit, clear, history/draft replacement, masking and Vim toggles invalidate it, even when text becomes identical again; failed/no-op edits do not. Resize and navigation preserve it; absent/stale gv is a consumed no-op and gv inside VISUAL is unsupported. Space is not a visual leader; Enter sends unchanged text and Ctrl+V invalidates active and saved selection before attaching the clipboard image, never block visual. In NORMAL, h l 0 ^ $ w W b B e E ge gE j k gg G move, f F t T and a character find on the line and ; , repeat the find, i a I A o O insert, x X dd D C cc S s r, d c y with a motion (operator j/k select logical hard lines, never wrapped rows or history; gg/G select through the first/last hard line, or an absolute line with a count), iw aw, a quote object (i or a with double quote, single quote or backtick; inner count 1 selects inside, count 2 or more includes the quotes, around includes quotes and adjacent blanks without extra pairs; quote objects never cross a logical line; empty inner y keeps the register and moves inside, d keeps register and caret, and c enters INSERT inside), or a bracket object (i or a with (, ), [, ], {, }; closing aliases identical; inner and around count selects enclosing ancestor; empty inner y keeps register and moves to interior, d keeps register and caret, and c enters INSERT at interior), p P, u and Ctrl+R edit, a motion or edit count scales or repeats, and Esc does what it does without vim mode, except that during a turn it takes two to interrupt on an empty composer, and two clear a draft as between turns. In NORMAL, Space is the leader: Space s opens sessions, Space b opens bots, Space w opens watches, Space d opens diff, Space u opens rewind, Space y copies the last reply to the system clipboard, Space p folds the plan, Space r or Space / searches history, Space m opens the model picker, Space Tab cycles the input mode, and Space t steps reasoning effort. Space Enter submits or steers typed text, or sends the oldest eligible queued prompt now on an empty composer; Space c interrupts a running turn, else clears the draft into session history. Esc or an unmapped key cancels the leader; Ctrl+C, Ctrl+O, Ctrl+L and Ctrl+Z cancel it and do what they always do. In NORMAL, : opens the command line to run any registered / command without losing the draft (Esc or Ctrl+C cancels; commands that would replace the draft or leave the session ask first). A picker taking input also cancels pending leader and Vim commands; a session picker waiting while you type leaves typing, leader shortcuts and Enter with the composer until ↑, ↓, Esc or Ctrl+C or Ctrl+N / Ctrl+P takes the picker; Ctrl+J / Ctrl+K still edit a typed draft. The info line says INSERT, NORMAL, VISUAL or VISUAL LINE, NORMAL · SPC while the leader is armed (steady block), or REPLACE while r waits for one character (steady underline, CSI 4 SP q). A non-character follower cancels r without editing or firing a mode shortcut; continuous R is unsupported |
| Ctrl+V | Attaches the clipboard image as an `[Image #N]` token at the caret; with no image, pastes the clipboard's text |
| Ctrl+O | Opens the whole transcript with every detail (thinking, tool output, whole diffs) at its end, or, while Hermes asks something, the whole question (it answers nothing); q leaves it |
| Ctrl+L | Redraws the screen |
| Ctrl+Z | Suspends the OMH TUI to the shell, as Ctrl+Z does in any terminal program (Hermes stops with it); fg brings it back |
| Ctrl+C | Clears the composer, else interrupts a running turn; a second press within 2 s exits, mid-turn too; a prompt held for its pasted image comes back to the composer |
| Ctrl+D | On an empty composer, exits; with text, deletes the character ahead |
| ↑ / ↓ or ← / → then Enter | On an approval, highlight allow once, allow this session or (when Hermes offers it) always allow, and allow it, or the last row to deny and tell Hermes what to do instead; Enter alone allows once, and ↑ then Enter denies and stops the running turn |
| `d`, `n` | On an approval, deny and stop the running turn |
| 1 to 9 | On a clarify question's list, pick that choice, or the last number opens the field for your own answer; ↑ / ↓ then Enter picks too, and any other character starts your own answer |
| Space | On a clarify question that takes several choices, ticks or unticks the highlighted one; Enter sends the ticked ones, or the highlighted one when none is ticked, and a digit ticks its choice |
| Esc, Ctrl+C | On a question Hermes asked, decline it (an approval is denied and the running turn stops); Ctrl+C first clears an answer being typed |
| ↑ / ↓, PageUp / PageDown, Enter, Esc | In the `/sessions`, `/rewind` or `/model` list, move, take the highlighted row (switch to that session, put that prompt in the composer to send again, or switch this session to that model), or close it; typing filters the list |
| Ctrl+E, Tab | In `/sessions` or `/resume` on a shared gateway, Ctrl+E opens projects for an editable session. Enter assigns or removes a project, Tab toggles moving the working folder too, Esc goes back. |
| Ctrl+R, Ctrl+D | In `/sessions`, Ctrl+R edits the highlighted title (Enter renames, Esc cancels). Ctrl+D asks on the row and a second Ctrl+D confirms deletion. If the row then offers to discard a lost turn, a third Ctrl+D discards it and any queued inputs counted on the row, then deletes the session without switching to it. Another picker key cancels a confirmation. Hermes' refusals appear on the row. The current session is not deleted. |
| ↑ / ↓, Enter, Esc, ←, q, Ctrl+C | In the agent list, move, show the highlighted agent's session on the main screen (its log where Hermes cannot show it; on main, back to main's session), or go back; any other key does nothing there |
| x, s | In the agent list, on an agent: x twice interrupts it; s steers it with the next line you send (Esc cancels) |
| ↑ / ↓ or a click, d / ?, Enter, Esc | In the `/theme` picker, preview a launch look (spectrum, violet, gold, graphite, sakura, moonlit, aurora, ember, kanagawa-wave, desktop-navy) on the logo, the card and the chrome, toggle full description (d or ?), keep it, or put the one in use back; `/theme <look>` keeps one at once |
| Click | On a row of the agent list, shows that agent's session as Enter does (on main, leaves the list and goes back to main's session) |
| Enter, Esc | In a subagent's session on the main screen, Enter sends what you typed to that agent (a steer while it runs; after it ended, a turn that continues it where Hermes can); Esc goes back to main; slash commands, `!` lines and images stay in the composer |
| ← / →, q or Esc | In an agent's log, show the agent before or after, or go back; the pager's keys scroll it |
| Tab / n, Shift+Tab / p, Space / Enter, d | In `/dag`, highlight the next or the previous box, fold or unfold the highlighted one, or show or hide Node details; ↑ / ↓, PageUp / PageDown, Ctrl+D / Ctrl+U, Ctrl+F / Ctrl+B and g / G scroll, h opens Runs, q or Esc leaves |
| 1-5 or [ / ], Enter or →, Esc or ←, q, r | In Places (Ctrl+S, `/places`), switch between Inbox, Signals, Artifacts, Board and Bots, move with j / k or ↑ / ↓, open or back out (l / h too), refresh, or close; m marks a live Inbox run read, n starts a new empty chat, s stages a reference without sending, p promotes a verified signal, d dismisses a signal until it happens again, and u mutes its profile rule or, on a Muted row, unmutes it (each asks y/Esc) |
| ↑ / ↓, Enter or →, ← or Esc or q, r | On the bot board (`/bots`, `/watches`; Bots and Watches, Tab or 1 / 2; / filters lists, n opens new-watch templates), move, open a profile's sessions or a session's last messages or watch details (l / h also drill in/out), go back (on the top list, close the board), or read it again now; it reads again every 5 s by itself |
| a / f / x | In Watch detail, open actions, draft a fix, or draft a run-once request; the board stays read-only |
| ↑ / ↓, Enter, y, Esc / q | In watch actions, choose and select, confirm after the prompt appears, or go back |
| e | In a watch that needs action, prepare a worktree fix draft without creating a ticket |
| ↑ / ↓, a, Enter, Esc / q | On focused Kanban rows, select a ticket, open actions beneath it, read details, or go back without changing the chat draft |
| Tab / n, b, /, f, c, o, ?, r | In `/kanban`, `/kanban needs`, or `/kanban resume`, cycle lenses, pin a board, search, filter by status, capture triage, open board/worker ops, show help, or refresh |
| j / k, Space / b, g / G, q or Esc | In a pager (`/history`, `/logs`, an agent's log, this list), move a line, a page (Ctrl+D / Ctrl+U half-page, Ctrl+F / Ctrl+B full-page), or to either end (g / gg top), or leave; flat pagers (diff, keys, /logs, bot-board detail) also support / line search and n / N (Esc clears search before closing) |
| Drag, double click, triple click, wheel | In a pager (`/dag`, Places and the bot board too), select text and copy it when you let go (without the rails), copy a word, copy a row, or scroll three lines; the footer says what the copy did |

In Vim NORMAL, Esc cancels a pending Space leader and discards any earlier
Escape confirmation without clearing the draft, interrupting a turn or opening
rewind. The next Esc starts a fresh confirmation; another Esc within 0.8 s
completes it. Ordinary Esc Esc still confirms as before.

Bracket text objects (`(`, `)`, `[`, `]`, `{`, `}`) balance within the requested
family across the entire composer, characterwise, preserving intervening newlines
and indentation without linewise promotion or blank-line injection. Quotes and
backslashes are treated as literal content rather than language or escape syntax.
Count multiplication (capped at 9999) on both inner and around selects enclosing
same-family ancestor depth; an unmatched or missing opener returns no span
without mutating state. An empty inner span preserves register and caret on `d`,
preserves register while moving caret to normal-clamped interior on `y`, and enters
INSERT at interior on `c`. This target policy prioritizes deterministic composer
integration rather than claiming exhaustive Vim parity.

Ctrl+Enter and Shift+Enter reach the OMH TUI as keys of their own only where
the terminal reports them. On start it asks iTerm2, kitty, WezTerm, tmux, VS
Code's terminal and Windows Terminal (native or under WSL) for the kitty keyboard
protocol and xterm modifyOtherKeys, and Ghostty for modifyOtherKeys only: the
terminals Hermes' own TUI asks, recognised as Hermes recognises them, from
`TERM_PROGRAM`, `TERM`, `TMUX`, `KITTY_WINDOW_ID` or `WT_SESSION`. The
start-up query then asks every terminal which kitty flags are on (`CSI ? u`).
A terminal it did not ask that answers speaks the protocol, so it is asked
then (Otty with its `kitty-keyboard` setting on is one; never Ghostty); an
answer that says the request took names Ctrl+Enter from the first frame. A
terminal the environment does not name (over SSH, where `TERM_PROGRAM`
rarely arrives) is also asked its name (XTVERSION) and is asked only when
that names kitty, WezTerm, foot, Alacritty, Rio or Otty, since an unnamed
answer may be Ghostty's. Both reports are switched off on exit, a crash,
SIGTERM and SIGHUP included (a `kill -9` leaves them on, as it leaves raw
mode), and asked for again after Ctrl+Z and `fg`. Elsewhere, Terminal.app
among them, both keys send what Enter sends, so there Ctrl+J is the send-now
key (every terminal sends it as a line feed, apart from Enter's carriage
return); anywhere else, `\` then Enter, Alt+Enter or Ctrl+J adds a
line; while a draft spans lines there (typed, or pasted), the info line
says so (`⏎ sends · \⏎, alt+⏎ or ctrl+j adds a line`). A terminal on the
list can ignore the request too (tmux with `extended-keys off`), so the row
under the queued prompts names `ctrl+j` until the terminal shows it took the
request (its answer to the query, or a first key in one of those reports),
and `ctrl+enter` from then on. `OMH_TUI_KEYBOARD=legacy` stops the request
and the query on any terminal.

<!-- tui-vim-guide:start -->
Vim mode: with Hermes' `display.vim_mode` on, the composer edits modally, as
`hermes --cli` does with that setting. Turn it on with
`hermes config set display.vim_mode true` and start `omh` again. The OMH TUI
reads it from the active profile's config (at launch and after a gateway
restart). Only
a true turns it on (a number other than 0 too, or, written by hand as a
string, `true`, `yes`, `on` or `1`); off or absent, every key does what the
rest of this page says.

- The terminal's cursor follows the mode, an OMH addition (Hermes keeps a
  steady block in both modes): a steady beam in INSERT, a steady block in
  NORMAL (including `NORMAL · SPC`) or VISUAL, and a steady underline in
  `REPLACE` while `r` waits for one character (`CSI 4 SP q`). Non-character
  followers cancel `r` without editing or firing a mode shortcut. This is
  single-character replacement, not continuous `R` mode.
  Shapes use DECSCUSR (`CSI Ps SP q`) and are written only when they change.
  Non-modal question answers and picker/search filters use a steady beam
  while vim is on. Hidden approval/list cursors return to the terminal's
  default, as do vim-off, exit and Ctrl+Z. On exit it is
  the terminal's default shape (`CSI 0 SP q`), not whatever your shell had
  set before the TUI started, the same compromise Vim and Neovim make. A
  terminal that ignores the sequence keeps its own shape.
- The composer starts in INSERT, and the info line says `INSERT`, `NORMAL`,
  `VISUAL` or `VISUAL LINE`
  first on its left, before accept or plan. In INSERT every key does what it
  does without vim mode except Esc: it goes to NORMAL, steps the caret back
  onto the character before it and closes the `/` or `@` menu (neither
  opens in NORMAL), and does nothing else (it arms no clear or rewind,
  cancels nothing and interrupts no turn). In NORMAL, Esc first drops a
  command typed halfway (`d`, `3`, `g`); otherwise it does what Esc does
  without vim mode, so Esc Esc from NORMAL clears the draft or opens the
  rewind list. The one difference is a running turn: on an empty composer
  in NORMAL, Esc only arms the interrupt (the info line says
  `esc again to interrupt`), and a second Esc within 0.8 s interrupts, so
  Esc pressed twice to leave INSERT never stops a turn. The working row
  says so: `esc esc to interrupt` in NORMAL, and no Esc hint in INSERT,
  where Esc goes to NORMAL first. The `@` menu is never taken in NORMAL,
  even when Esc and the next key reach the TUI as one Alt chord.
- In NORMAL the caret sits on a character, never after the last one on a
  line, and a character you type is a command, never text. The commands,
  all of them:
  - motions `h` `l` (on the line), `0` `^` `$`, `w` `W` `b` `B` `e` `E` `ge` `gE`, `j` `k` (a row
    down or up, as ↓ and ↑, walking the input history at the first and the
    last row), `gg` and `G` (the first and the last line, or line N with a
    count, on its first character that is not blank);
  - finds on the line: `f` `F` `t` `T` and a character move to its next
    (`f`) or previous (`F`) copy on the line, or stop just before it (`t`
    `T`); `;` repeats the last find and `,` repeats it the other way, and a
    repeated `t` or `T` skips the copy right beside the caret. A find that
    misses does nothing and leaves `;` as it was;
  - into INSERT: `i` `a` `I` `A` `o` `O`. Counts on these commands
    repeat the completed insertion recipe on Escape, not each typed key.
    Starting with `abc` and the caret on `a`, `2iZ<Esc>` produces `ZZabc`,
    `2aZ<Esc>` produces `aZZbc`, `2IZ<Esc>` produces `ZZabc`,
    `2AZ<Esc>` produces `abcZZ`, `2oZ<Esc>` produces `abc\nZ\nZ`, and
    `2OZ<Esc>` produces `Z\nZ\nabc` (`\n` denotes a hard newline).
    `i` inserts before the caret, `a` after it, `I` at the first nonblank,
    `A` at the line end, and `o`/`O` open lines below/above;
  - edits: `x` `X`, `dd`, `D`, `C`, `cc` and `S`, `s`, `r<char>`; the
    operators `d` (delete), `c` (change: delete, then INSERT) and `y` (yank)
    with a motion `h` `l` `0` `^` `$` `w` `W` `b` `B` `e` `E` `ge` `gE` `j` `k` `gg` `G` `f` `F` `t` `T` `;` `,`
    (`dw`, `cw`, `d$`, `c$`, `yw`, `db`, `de`, `dt)`, `cf,` and so on), with
    the text objects `iw` (the word under the caret, or the blanks) and `aw`
    (the word and the blanks after it, or before it at the end of the line;
    on blanks, the blanks and the word after them), on the line (`diw`,
    `caw`, `y2aw`); quote objects (`i`/`a` with `"`, `'` or backtick) and
    bracket objects (`i`/`a` with `(`, `)`, `[`, `]`, `{`, `}`) also work
    with all three operators. Quote objects stay on one hard line; inner
    count 1 excludes the quotes, count 2 or more includes them, and around
    includes adjacent blanks without selecting extra pairs. Bracket objects
    balance across the draft, with counts selecting enclosing same-family
    ancestors (see the bracket policy above). Operators are doubled for whole lines (`dd`,
    `cc`, `yy`). Operator `j` and `k` include the current logical hard line
    and N following/preceding lines, independent of wrapping and input history;
    `gg` and `G` select through the first/last hard line, or absolute line N
    with a count. Counts on either side multiply once, capped at 9999
    (`2d3G` targets line 6). These operations use linewise registers; change
    leaves one replacement line in INSERT. Standalone `j`/`k` still move screen
    rows and may visit history. A `c` whose find misses stays in NORMAL.
    Single-step `dw`/`dW` on a nonblank stop before the current line's newline;
    larger word counts may cross lines. An exclusive forward word endpoint at
    column zero excludes the target line and promotes the selected lines only
    when the origin is at or before its first nonblank; otherwise it remains
    characterwise and excludes the preceding newline. Nonblank `cw`/`cW`
    include the current run end plus count-minus-one end steps; on blanks they
    use the exclusive `w`/`W` span. `p` and `P` put what the last
    deletion, change or yank took after or before the caret (whole lines
    below or above the line); `u` undoes and Ctrl+R redoes;
  - a count before a command or a motion repeats it: `3w`, `2dd`, `d2w`,
    `2dw`, `3x`, `2p`, `3G`, `2f,`, `d2aw`; `0 ^ $` ignore counts.
    Counts are capped at 9999. Counts for insertion, dot repeat and visual
    selection follow their rules here rather than repeating raw keys.
- In NORMAL, `.` repeats the last completed local change at the current caret;
  `[n].` overrides its count rather than multiplying it. For example, after
  `2x`, `3.` deletes up to three characters, and the next `.` again uses the
  original count of two. Insert/change sessions complete on Escape and undo as
  one transaction; each successful repeat is one undo step. The replay resolves
  motions and text objects at the new caret; put repeats its captured payload
  even after another yank. Repeat is local to this composer, not a macro, and
  never sends a prompt. External paste/image edits and oversized insertion
  sessions do not replace the saved change; motion, yank and undo/redo preserve
  it. Failed, cancelled and no-op edits also leave it alone. Submit, clear,
  history/draft replacement, masking and Vim toggles reset it. An over-budget
  repeat is an atomic no-op: it leaves the draft, register and undo history
  unchanged and rings once unless the bell is disabled.
- In NORMAL, `v` enters character VISUAL with an inclusive selection from a fixed
  anchor to the moving head. The motions above extend it; `j`/`k` use rendered
  rows but clamp at draft edges, never input history. A chip, image or grapheme
  remains one atom. `d` deletes, `c` changes in INSERT, and `y` yanks characterwise;
  counts before `v/V` or `d/c/y` do not scale the selection; motion counts
  still extend the head.
  Delete/change dot repeat consumes the selected atom length forward from the new
  caret; `[n].` scales that length and clamps at EOF. Change and replacement text
  undo together. Yank/cancel leave the saved change alone.
  `v` or Esc cancels character selection at the head; a pending count/find/`g`
  takes one Esc first. `V` converts it to line selection.
  Selection highlights override chip/mark/glow backgrounds. A selected newline
  shows `␊` and an empty selection shows a blank cell, neither part of the draft.
  Space is not a leader in VISUAL; unsupported commands are no-ops. Enter sends
  the unchanged draft; Ctrl+V cancels selection before attaching at its head.
  Submit, clear, history/draft replacement, external paste/image insertion,
  undo/redo and Vim toggles clear the selection. The info line says `VISUAL`.
- In NORMAL, `V` enters VISUAL LINE over whole logical hard lines, independent
  of soft wrapping. Motions move the head as in character VISUAL; `j`/`k`
  still use rendered rows without input history, and the selected span expands
  to include every hard line touched. `v/V` converts modes retaining endpoint
  columns, and `V` again cancels line selection. Linewise `d/c/y` use a
  linewise register without a terminal separator; put supplies it. Change
  leaves one replacement line in INSERT. Line delete/change dot repeat takes
  the selected hard-line count forward from the new caret; `[n].` scales that
  count and clamps at EOF. The replacement text and deletion undo together.
  A selected newline shows `␊`; an empty or unterminated line shows a selected
  end cell. These display cells are not draft text. Both visual modes keep
  chip/image labels atomic and share the Enter, clipboard and cancellation
  rules above. Block visual is unsupported.
- NORMAL-only `gv` restores the last completed selection with exact
  anchor/head, type and direction; its count is ignored (`vl`, Esc, `h`,
  `9999gv` restores the original two atoms). Escape, toggle-out and yank save
  it. Text or paste/image metadata generation changes, undo/redo, submit,
  clear, history/draft replacement, masking and Vim toggles invalidate it,
  even when text becomes identical again; failed/no-op edits do not. Resize
  and navigation preserve it; absent/stale `gv` is a consumed no-op and `gv`
  inside VISUAL is unsupported. Reselect itself changes neither the draft,
  register, undo history nor saved dot change.
- Enter in NORMAL always sends the composer, as Enter does in INSERT, even
  with a `\` under or before the caret; `\` then Enter adds a line in INSERT
  only, and Alt+Enter, Shift+Enter and Ctrl+J add one in both modes.
  A sent prompt starts the next one in INSERT. Any other character in NORMAL
  does nothing, and so does a key that arrives while a command is typed
  halfway (`d` then Enter sends nothing): it drops the command. Backspace is
  `h` and Delete is `x`; ← / →, ↑ / ↓, Home / End, Tab, Ctrl+V, the other
  Ctrl keys, `?` on an empty composer and ↑ on an empty composer with
  prompts queued do what they do in INSERT, and a paste inserts at the
  caret and stays in NORMAL. Ctrl+R searches the input history from INSERT
  only.
- A paste chip and an `[Image #N]` token are one character to every motion
  and deletion, as is a character of several code points (a Hangul
  syllable, an emoji with a ZWJ or a skin tone, a letter with a combining
  mark). `p` puts a chip back with its text and a token back with its
  image; put twice, the image goes twice. Each edit command is one undo step;
  an insertion (`i`, `a`, `I`, `A`, `o`, `O`) or change (`c`, `s`, `S`, `C`)
  and what you type after it until Esc are one, including counted copies.
  Deleting a word or to a line's start or end in INSERT (Ctrl+W, Ctrl+U,
  Ctrl+K and the by-word Backspace and Delete) starts a new step, so `u` brings
  the deleted text back.
- On a terminal that sends no key reports, an Esc and the key after it in
  the same read arrive as Alt and that key. In INSERT that is Esc and then
  the key: NORMAL, and the key as its command (Esc then `h` moves left).
  Alt+B and Alt+F stay word moves, since Terminal.app sends Option+← and
  Option+→ that way. An Alt chord the terminal reports (kitty, xterm
  modifyOtherKeys) is a real Alt and does nothing, as without vim mode. So
  on such a terminal Esc and the next key typed as one burst can read as
  Alt and that key: type them apart when it matters (Esc then `b`, or `f`).
- Only the composer that holds your draft is modal, including while it
  takes a steer for an agent you picked or a rewind you picked. The one
  other modal field is a clarify question's text field: it opens in INSERT,
  the first Esc goes to NORMAL and keeps the question and your text, and in
  NORMAL Esc cancels the question and ↑↓ go back to its choices. Enter sends
  the text. A sudo password, a secret (both masked) and the tell row after an
  approval are typed into composers of their own, which are not modal;
  approvals, pickers, the agent list and pagers keep their own keys (pagers
  add Ctrl+D/U/F/B, `g`/`gg`, and `/` line search + `n`/`N` on flat pagers; in
  NORMAL, `Space w` opens Watches alongside `Space b` for Bots).
- What differs from Hermes' Vi mode (prompt_toolkit's, in `hermes --cli`):
  OMH supports character and linewise visual, `gv`, `.` repeat, counted inserts,
  and quote and bracket text objects alongside `iw`/`aw`, with the composer
  rules above rather than exhaustive Vim parity. There is no REPLACE mode
  (`R`), block visual, named register, search (`/`), `~`, `J`, `>>` or mark.
  `w` `b` `e` `ge` stop at keyword, punctuation and paste/image boundaries
  while `W` `B` `E` `gE` move by words between blanks (preserving paste/image
  boundaries), and `iw` `aw` take words between blanks on one line; standalone
  `j` and `k` move a row on the screen, as ↑ and ↓ do, while operator `j`/`k`
  select hard lines. Hermes keeps the cursor a steady block in both modes,
  where OMH changes its shape with the mode (see the first item above).
<!-- tui-vim-guide:end -->

Shift+Tab cycles between normal and plan modes, and the info line shows the
mode that is on (while accept all is on, Shift+Tab exits it; use `/yolo` or
`/yolo on` with explicit confirmation to turn Hermes' approval prompts off for
that session only). The OMH TUI sets Hermes' per-session switch, and never
`approvals.mode`; it shows accept all once Hermes confirms the switch for this
session (or, when Hermes confirms neither a switch on nor the switch back off
after it, shows accept all, since approvals may then be off), and switches it
back off when you leave accept all with Shift+Tab or `/yolo off`, and before it
leaves the session (`/new`, a switch, `/quit`, any exit), since Hermes keeps it
through closing a session a messaging gateway started. A new or resumed session
starts from what Hermes reports for it, and when Hermes reports approvals off
for its own reasons (`approvals.mode` is off, it was started with `--yolo`, or
`/yolo` turned them off) the info line shows accept all as well. Those approvals
are not the OMH TUI's to turn back on: Shift+Tab then sends nothing and turns
plan mode on and off beside accept all, and the transcript says so once per
session. A typed `/yolo` (or `/yolo on`, `/yolo off`) sends the same per-session
switch (asking to confirm before turning approvals off) and leaves plan mode as
it is, and says the outcome under the command. Shift+Tab presses made before
Hermes answers are kept: the info line shows the mode they lead to at once,
dimmed with `…`, and the TUI goes there once Hermes answers. In plan mode each
prompt you send goes to Hermes as `/plan <text>`, its prompt for a written plan
instead of the work; that is an instruction to the model, not a restriction on
its tools. An answer to a question Hermes asked is sent as typed in every mode.

Ctrl+T steps this session's reasoning effort, and `/effort <level>` sets any
level Hermes takes (`none`, `minimal` and `ultra` as well). The info line shows
the session's level on its right, as `effort medium`, and Ctrl+T steps on from
the level shown. Hermes names it once it has built the session's agent, which
it starts right after the session opens; until then the line shows the level
Hermes' config sets (`agent.reasoning_effort`, read from the settings the TUI
reads at launch and after a gateway restart, and shown again in each session
`/new` or a switch opens), which a resumed session that ran with a level of
its own replaces once Hermes names that one. Where none is configured, so
the provider's own default applies, it says `effort default` and the
first Ctrl+T sets `low`; where per-model overrides (`agent.reasoning_overrides`) may apply,
it says `ctrl+t effort` until the session reports one. A level you set
shows dimmed with `…` until Hermes confirms it; a level Hermes refuses leaves
the line as it was and says so. `/reasoning <level>` sets the level as
`/effort <level>` does, and a typed command says the level set under it.
When Hermes reports that the session's route sends a weaker level than the one
set (`reasoning_effort_wire`: `ultra` goes out as `max` on a Claude or other
OpenAI-compatible route), the info line shows the level sent and the reply
says so (`Reasoning effort ultra for this session; this route sends max.`).

A steer adds what you typed to the turn that is running, without interrupting
it, as Claude Code does with text you send mid-turn: Enter sends one while a
turn runs (so do Ctrl+Enter and `/steer <text>`), unless what you typed is a
slash command, a `!` line, a prompt with images, a prompt in plan mode, or
lines are already queued, which queue as before. Ctrl+Enter on a prompt with
images stops the turn instead (Hermes takes text alone into a running turn):
the prompt shows above the working row as a dim prompt and goes, with its
images, as soon as that turn ends; Esc again gives it back to the composer.
The stopped turn ends quietly, with no `Interrupted.` notice, as Claude
Code's send-now does (Esc and `/stop` still say it), and its partial answer
stays as it streamed. Its images show under it there, as under any prompt. A steer you sent before
it that the stopped turn had not read yet goes with it, ahead of its text, as
one prompt, so nothing you sent is dropped or goes out of order.
A prompt with images that Enter queued gets the same offer: its queue row
names the send-now key, and that key on an empty composer stops the turn and
sends it the same way.
Hermes reads a steer after its
next tool call, or, while it is compressing the
context, queues it and sends it as the next prompt once compression is done.
Hermes gives the same answer for both. The steer shows as a dim prompt row
(`❯ <text>`) right above the working row, as Claude Code shows one, until the
turn takes it in: the first tool that finishes carries it to the model, or the
turn ends first (Hermes then read it before a later model call, or sends it as
the next prompt). It then reads as any prompt you sent and is written into the
transcript at the next boundary, never between calls that are still running
or inside a streaming reply. A turn you stop before taking it in says so
(`⧗ not read — the turn stopped first`). If Hermes does not take the steer
while the turn still runs (an agent still starting, or one that takes no
steer), the text joins the OMH TUI's own queue (`⧗`) and goes when the turn
ends, as everything sent during a turn does, so it never interrupts the
turn; if the turn had already ended, it goes as an ordinary prompt. Either
way the steer's row says so in amber (`⧗ queued — Hermes refused the steer
(<why>) · <text>`). A steer Hermes has not answered in 120 s is never sent or
queued again, since Hermes may have taken it: its text comes back to the
composer, after what you are typing (while Hermes asks you something, after
the draft you get back when the question closes, never into your answer),
and its row says so (`⧗ back in the composer — Hermes did not answer the
steer in 120 s · <text>`). An agent's steer comes back to the composer the
same way. If you
left the session (`/new`, a switch) before Hermes answered, the text comes
back to the composer and is not sent to the session you are in, and a notice
says so; for an agent's steer it names the agent and the session you left. The OMH TUI
steers only with text you typed and sent: a prompt already queued is never
turned into a steer unless you send it now with the send-now key.

A slash command you run is echoed in the transcript as `┃ ❯ /name arg` (but
`/steer`, whose own row is its echo, and a bare `/sessions`, `/rewind`,
`/model`, `/keys`, `/history`, `/logs`, `/dag`, `/bots` or `/redraw`, which only open a picker
or a pager, or repaint, and print nothing to attribute), and what it prints stays there, under it after `⎿`, in the terminal's scrollback
(each command's output under its own echo, also when you send a second command before the first answers).
A skill command (`/<skill> <request>`) is one row: its echo gives way to the row of the prompt the skill sends
once Hermes answers. That row shows the command, as Hermes names it for the turn (the row a resumed session shows)
or else as you typed it, not the expanded skill prompt that is sent; an echo already written to the scrollback
before Hermes answered stays, with the prompt's row under it.
Typed during a turn, a command waits in the queue (`⧗`, as a prompt Enter cannot steer does, whatever Hermes'
`display.busy_input_mode` says) and runs when the turn ends, in the order you sent it: a prompt queued after a
`/compress` goes once Hermes has answered the `/compress`, and the lines queued after a `/new` or a
`/sessions <id>` go into the session it opens. A command that opens a question (a guarded model's confirm) holds
the queue until you answer it. Up takes a queued command back on its own, its paste chips as you typed them. The
send-now key on a queued command stops the turn and runs the command the moment it ends, ahead of the rest of the
queue, which then goes on behind it, as Claude Code's `ctrl+x ctrl+s` runs a queued `/context`; Esc or `/stop`
before the turn ends takes that back, and the queue is held as after any stop. Which commands run at once follows
Claude Code (measured on 2.1.332): `/usage` (`/cost`) and `/status` print beside the running turn, and `/model`
opens its picker at once (bare or with `--refresh`) or switches to the model it names, which Hermes holds for the
next turn while one runs, so the running turn ends on the model it started with; `/model` with any other flag
(`--global`, `--once`) is Hermes' own form and waits. `/context`, `/compress` (`/compact`), `/export`, `/new`
(`/clear`), `/resume`, a skill and every other Hermes command wait, as they do in Claude Code. Also at once:
`/stop` and `/steer`, which are for the running turn, `/queue`, `/btw` and `/bg`, which Hermes runs beside it, the
commands about this terminal (`/help`, `/keys`, `/whats-new`, `/redraw`, `/history`, `/todos`, `/details`,
`/logs`, `/dag`, `/bots`, `/kanban`, `/copy`, `/theme`, `/wallpaper`, `/image`, `/paste`), `/gateway restart`, which asks
first and lets running turns finish, `/quit`, `/yolo`, `/effort <level>` and `/reasoning <level>`, the typed forms
of Shift+Tab and Ctrl+T, which set the session and leave the turn as it is, and the ones that only say where they
run. `/antigravity` answers at once too, but refuses to switch until Hermes is idle. Bare `/reasoning`, or with anything but a level, is Hermes' own and waits. Interrupting is Esc or
`/stop`, never Enter. The echo and output of a command run during a turn wait under what is running and are
written after it, as a steer is, so a command never cuts off a running tool call or splits a reply; one Hermes has not finished
answering when the turn ends is written above that turn's done line with what it printed so far, and
what it prints later goes under a repeat of its echo. In the transcript, a long output shows its
first 12 rows and a count of the rest
(`… +K rows · ctrl+o shows all`, rows at that width), and Ctrl+O or `/history` shows all of it. Nothing a
command prints opens a pager; a pager opens only when you ask for one
(`/history`, `/keys`, `/logs`, `/dag`, `/bots`, an agent's log), and output that arrives while
one is open is in the transcript when you leave it.

If Hermes paused a session after losing a turn in a gateway restart, open it and
run `/queue`. The section **Held by Hermes** shows which prompts are queued and
which turn was lost. Use `/queue cancel N` for any queued input you don't want
to run, then `/queue discard N` for the lost turn, using the numbers shown for
those entries (lines queued in this terminal are listed apart, with their own
numbers, and are edited with the Up key). A cancel that arrives just as Hermes
starts that input stops it. Discarding does not replay the lost turn, but it can
let the remaining queued inputs run. New prompts stay in your draft while the
queue is paused. Retry a blocked `/model` switch after settling the lost turn.
If you only want to delete the session, start in `/sessions` instead. Press
Ctrl+D twice, then press it a third time if the row offers to discard the lost
turn. If inputs are queued behind it, the row tells you how many will also be
discarded. This confirmation covers only the inputs the row counted; if Hermes
cannot confirm the cleanup or the queue changes, the session is kept. If the row
points to `/queue` instead, use that command to inspect the pending work.

Slash commands the OMH TUI runs itself: `/help` (which also lists, in Hermes'
words, any skill whose name a built-in command takes, such as Hermes' own
`plan`, and which runs as `/skill <name>`; that is no notice at the start),
`/keys`, `/quit`, `/new`,
`/sessions`, `/redraw`, `/history` (an in-memory pager over this session),
`/details` (show or hide thinking and tool detail on the live block),
`/queue`, `/steer <text>`, `/effort <level>`, `/logs` (the gateway's recent
stderr, kept in memory only), `/dag` (the session's delegation graph as
boxes, full screen in the pager and redrawn from the HUD's newest read: Tab
and Shift+Tab move the highlight, Space folds a box, d shows or hides Node
details; it sends nothing anywhere; q or Esc closes it), `/places` (opens the
Places hub, also Ctrl+S, optionally naming `inbox`, `signals`, `artifacts`,
`board`, or `bots`; `/inbox`, `/signals`, and `/artifacts` jump straight to
those Places), `/bots` (the standalone read-only bot board, described below),
`/copy`, `/image`,
`/paste` (the clipboard
image), `/theme`, `/wallpaper`, `/omh-model`, `/rewind`, `/todos` (the session's whole
plan), `/whats-new` (this version's What's new, also `/whatsnew`), `/model` (alone, a picker of the models Hermes offers this session,
from Hermes' `model.options`, opened on the session's model, marked `●`, which
comes first when no provider lists it, and with the highlight's place in the
header, `Model (12/162)`, once the list scrolls; with nothing typed, the last five models
Hermes switched to (kept in `~/.omh/tui/recent-models.json`) head the list under
`Recent`, the whole list following under `All models`; the one you pick is sent as Hermes' own
`/model <name> --provider <slug> --session`, so it lasts for this session;
`/model <name>` goes to Hermes as typed), `/export` (Hermes' export writes a
profile archive, not the transcript, so the first `/export` says so and the
next one runs it), and `/reload-skills` (Hermes re-scans its
skills for this session and the TUI reads its command list again, so a skill
installed since the start, by `omh update` or `/skills install`, runs as
`/<name>` without a restart), and `/gateway restart` (restarts Hermes'
gateway and reattaches to the same session: it first names the gateway's
profiles, its connected messenger bots and its running work, and runs nothing
until you pick Restart. It then runs Hermes' own `hermes gateway restart`; a
gateway a service (systemd, launchd, or a custom supervisor) runs lets running
work finish first, up to Hermes' `restart_after_turn_timeout`, and new turns
wait meanwhile. Restarting the whole gateway loads new OMH plugin code after
`omh update`. In a named profile the shared gateway serves, you pick that
profile alone (its running turns stop now, only it reconnects, and new OMH
code is not loaded) or the whole gateway. While it restarts, commands that
call the gateway, `/image` and `/paste` included, wait in the composer. Your draft
stays and nothing is sent again; a failure says why and the command to run
in a terminal; bare `/gateway` stays Hermes' platform status). Claude Code's `/cost`, `/permissions` and
`/compact` run Hermes' `/usage`, `/approvals` and `/compress` (`here [N]`, a
focus topic, or `--preview`; typed during a turn, it waits in the queue for
the turn's end). Hermes' shared gateway,
which a Hermes from v0.22 runs, does not take `/compress`, `/branch`,
`/retry`, `/undo`, `/stop`, `/bg`, `/btw`, `/rollback`, `/reload`,
`/reload-mcp`, `/tools`, bare `/plugins` or `/config` as a typed command. The
TUI runs each one through the gateway call Hermes' own Ink TUI uses for it,
and `/branch` then opens the new session. The shared gateway answers one call
at a time, so while a `/compress` this TUI sent runs, a command, prompt or
interrupt sent meanwhile waits until the compression ends; the TUI waits for
its answer that long, at most 780 s in all.
Commands that only Hermes' classic CLI runs (`/handoff`, `/worktree`,
`/snapshot`, `/import`, `/hatch`, `/palette`) are left out of completion, and
`/help` names them on one line. Typed, they go to Hermes, which says where to
run each one.
Commands whose screen exists only in Hermes' own terminal (`/voice`, `/pet`,
`/agents`, `/subscription`, `/save`, `/prompt`, ...) say so and name
`hermes --tui`. Everything else goes to Hermes as it would from Hermes'
terminal, except that bare `/skills`, whose screen there is an overlay,
prints the help of Hermes' skills command here instead of opening the skills
hub. The command list is read again for each session
the TUI opens, so a project's own skills are listed in its workspace, and
completion also matches a part of a name: `/uml` finds `/omh-codebase-uml`.
Names whose letters only appear in order come last, so `/rld` offers
`/reload-skills` after every name that starts with or contains `rld`. The
`/model`, `/sessions` and `/rewind` filters rank the same way: rows that
contain what you type first, then rows holding its letters in order.

Places (Ctrl+S, `/places [inbox|signals|artifacts|board|bots]`, `/inbox`,
`/signals`, or `/artifacts`) is a full-screen hub on the alternate screen while
Chat stays home. It groups five Places (`[1] Inbox`, `[2] Signals`,
`[3] Artifacts`, `[4] Board`, and `[5] Bots`), with `1`–`5` or `[` / `]` to
switch Places, `j` / `k` or `↑` / `↓` (plus `Space` / `b`, `PageUp` /
`PageDown`, `g` / `G`, `Home` / `End`, and the wheel) to move or scroll,
`Enter` / `→` / `l` to open detail, `Esc` / `←` / `h` to back out, `r` to
refresh, and `q` (or `Esc` at the top level) to return to Chat. A terminal
under 100 columns shows a single-pane list or detail view; 100 columns or wider
shows a split master/detail view; below `40 × 10` it refuses to open (or
returns to Chat on resize) with a muted size notice. `Ctrl+S` and a bare
`/places` land on the most
urgent active failure/watch signal, then a waiting/review signal, then an
unread Inbox run, otherwise the last visited Place or Bots on first open.
When attention is needed, the **Needs you** list opens over the tabs.
Press Enter to go to the listed item and `0` to return. Use `/` to search,
`e` to expand a job’s earlier runs, `c` to copy the selected path or ID and
`t` to read an available local source transcript. A `new` marker compares
against the last displayed snapshot without marking anything read.
Confirm `z` to snooze a signal locally for a day and `u` to wake it.
See the [Places screen contract](places-screen-contract.md) for details. When
any count is positive, the info line shows one quiet chip (`watch`, `signal`,
and unread Inbox counts with `Ctrl+S`; warning styling only when a watch needs
action; zero/unavailable counts take no space). Navigating through Places keeps
your composer draft, caret, attachments, queue, and approvals intact. When the
TUI is on a shared gateway with native change events, open Places refresh from
those events; on standalone stdio or when an optional RPC
is unavailable, Places degrades honestly to bounded read-only local projections
(marking Inbox read requires a live connected gateway, and `permission_denied`
never bypasses to local reads). Every preview is inert sanitized text (no
HTML/JS execution or Kitty image sequences). Artifacts and Board stay read-only
inside Places (Kanban ticket actions stay in `/kanban`), and Inbox continuation
is unavailable in the TUI under stock Hermes; the actions available inside
Places (`m` to mark an eligible live Inbox run read, `n` to start a new empty
chat when idle, with a notice naming the Inbox run, `s` to stage a reference into the composer
without sending, `p` to promote an active verified signal with a structured
diagnosis to a triage ticket on the current Kanban board, `d` to dismiss an active signal locally
until it happens again, and `u` to mute an active signal's profile rule locally
while keeping underlying reports readable, persisted off the render thread under
`<OMH_HOME>/tui/places-preferences/<profile>.json`) each require an explicit
`y` confirmation and disarm on `Esc`, resize, focus loss, selection change,
Place switch, or a refresh that changed the item. A muted rule that hides
something stays as one `Muted:` row at the end of Signals; `u` there takes the
mute back. On a `Dismissed:` row, `u` restores that occurrence. TUIs open
side by side share these choices. Press `?` to open the shortcut list and
`?` or Esc to return to the selected row. The footer lists the
keys that act on the selected row, and says why when one cannot.

The standalone bot board (`/bots` or `/watches`; `Space b` / `Space w` in Vim
NORMAL; Bots is also Place 5 in Places) unifies Bots and Watches (`Tab` or `1`/`2` switches tabs) full screen,
and changes nothing. Every region on it is a rounded box, in the
launch card's style, its columns divided by lines that meet the edges in
joints. Its first page opens with a box of what every profile adds up to
(gateways up, agents running, and the active sessions' tokens and cost), then
lists the Hermes home the TUI runs under and every named profile beside it
(`<root>/profiles/<name>/`), each in a full-width card, one to a row, every
card's columns lined up with the next. A card's top edge carries
its gateway's state as a coloured mark, the bot's name (with the display name
Hermes keeps in `profile.yaml`, when it set one) and, on the right, the running
gateway's uptime, agents and resident memory; its bottom edge carries what the
gateway says when it is not plainly running, each platform as a chip coloured
by its state (`!` when it needs attention or failed, `○` when the gateway that
recorded it has since stopped or restarted) and a restart Hermes was asked
for. Inside, at the left, is a small face drawn from the bot's name alone,
the same on every run, then the bot's fields, in two columns where the
terminal is about 117 columns or wider and stacked in one below that:
`model`, the default
model its `config.yaml` names (and the model its newest session ran, when that
differs); `now`, its newest session but delegated children, its title cut to
fit and its source and age at the right; `24 h`, a sparkline of the active sessions' tokens by the hour each
was last active, how many were active, and how many are stored; `tokens`,
their input, output and cache-read tokens; `cost`; `memory` and `user`, Hermes'
`MEMORY.md` and `USER.md` as gauges against the limits its `config.yaml` sets
(green below 70%, amber to 90%, red past it); and `OMH`, the record count of
the OMH store its `config.yaml` names. The highlighted bot's card takes the
theme's accent colour. Tokens and cost are each
session's lifetime totals, since Hermes records no time per call, and the board
labels them `lifetime` wherever it shows them; a cost
appears only where Hermes priced it (`~` marks an estimate); sessions it did
not price are counted as unpriced, never as $0. A store, config or memory
file it cannot read is named as such, and a store without the token columns
shows neither tokens nor a sparkline. A narrow terminal gives up the least
important figures first (the top edge's figures, then the last chips and the
face) and never wraps a row. Enter opens a profile's
sessions under that profile's box, drawn as on the first page and holding
the gateway record in full (state, pid, how old it is), each platform's error,
each memory target's gauge with its exact entries and characters, and the
sessions by source, a narrow box giving up whole fields rather than cutting
words; the sessions follow in a table box of their own, newest activity
first, under a header row and a rule: title, then, past one divider, model,
input and output tokens, cost, source, last activity and message count,
numbers right-aligned, the highlighted row banded from edge to edge; a narrow
terminal gives up source, then
cost, then tokens before the title runs short (delegated subagent sessions
are counted on the first page, not listed), and Enter again a session's last 40 messages
in a box beneath the session's own (its source, messages, age, model, tokens
and cost), each message's time and role in a column of their own; `l` / `h` also
drill in and out alongside → / ←, `/` filters the active list (`Esc` clears the
filter before leaving), and in detail views `/` searches lines (`n` / `N` step
matches, `Esc` clears search before going back); q closes it from the
first page, and r reads again at once. The Watches tab groups watches into four
states with per-profile health badges, shows Activity & proof details, and
opens a 10-source template picker on `n` or `/watches new` that stages a prompt
into the composer in Vim INSERT mode (confirming before replacing a live
draft). It reads again every 5 s by itself, off the screen's own thread.
It counts sessions active in the last 24 hours rather than open ones, because a
messaging gateway leaves every chat it served open, so a Slack bot idle for weeks
would still show dozens. A gateway shows as running only while the process its
record names still runs and is the one that wrote the record (its start time
is compared as Hermes compares it); a platform's state from a gateway that has
since stopped or restarted shows as what was last recorded. Each `state.db` is
opened read-only (and immutable when no connection has it open, so SQLite
creates no file beside it), `config.yaml` and the memory files are read only up
to 1 MiB each (a larger one is reported by size), the OMH store's records are
counted from its directory listing, the only signal it sends is the signal-0
liveness probe, and it calls nothing in Hermes' gateway.

#### The TUI on a Hermes runtime of its own

Bare `omh` opens its session on a Hermes runtime of the TUI's own, not on the
gateway that serves your bots. Hermes runs one gateway per host for every
profile under `profiles/`, and refuses its standalone entry beside it, so a
session on that gateway shares the bots' fate: a whole-gateway restart with a
bot turn running drains first, up to Hermes' `agent.restart_after_turn_timeout`
(30 minutes by default), and refuses every session meanwhile. The TUI's
runtime is a Hermes profile, `<root>/profiles/omh-tui`, whose config says
`gateway.standalone: true`: the host gateway never serves it, Hermes starts a
gateway for it when the TUI attaches (auto-started, exits once idle), and
nothing that happens to the bots' gateway reaches it. `/gateway restart` there
restarts only that runtime, which loads new OMH code without a bot
reconnecting. Your login is the TUI's too: a profile without an `auth.json` of
its own reads the root's store for every provider (Hermes' profile rule) and
rotates an OAuth provider's tokens back into it, so there is no copy of the
store, no second login, and nothing the bots lose. `hermes profile list` and
Hermes Desktop show the profile; it holds no bot.

`omh` builds the profile from the root Hermes home at every launch and
refreshes only what changed: `config.yaml` copied with `standalone: true` set
in its `gateway:` block (the rest byte for byte: model, providers and their
keys, OMH's memory provider, OMH's skills through `skills.external_dirs`, the
plugins; a copy you changed in the profile is replaced, with a line saying
so), `.env` copied without any messaging credential, and the same names
stripped from the environment the TUI is started with (no adapter of the TUI
runtime ever polls a bot's token), `SOUL.md` linked, `skills/` a link per
skill at its own `<category>/<skill>` path over the root's and every served
profile's (a skill is any directory holding `SKILL.md`; the root wins a name
clash; a skill or link you put there yourself is left alone and stands for its
name), `plugins/omh` linked to the same OMH bundle the bots run, and Hermes'
`.no-bundled-skills` marker so `hermes update` seeds only its essential skills
there. A new profile is built whole under a dot name and renamed into place,
so the host gateway never sees it half-built. A root `config.yaml` that
connects a messaging platform under `platforms:` keeps bare `omh` on the
shared gateway, with a line naming the entry. Sessions, Hermes' own memory,
cron and kanban are the profile's, and so is what the TUI's own reads follow:
the background-process row, the `✳ Waiting…` row over the composer and the
info line's HUD read the profile's `state.db` and `processes.json`. The bot
board alone keeps reading the bots' home, and never lists the TUI profile.
`omh --hermes-home` and `omh -p <profile>`
stay on the home they name; `omh --resume <id>` opens where that session is,
whichever runtime is chosen, and says so when that differs (the id as the exit
card printed it; a title is not looked up). `omh-tui-home.json` in the profile
records what was built from what.

`omh theme runtime shared` puts bare `omh` back on the bots' gateway (`omh
theme runtime own` is the default). The TUI home an OMH before this one built
under the OMH home (`<omh_home>/tui-home`, with a copy of `auth.json`) is
removed by the first build once its gateway is not running. `omh update`
rebuilds the profile too (the plugin bundle it links moved with the update),
`omh uninstall` removes it, `omh doctor` has an `omh_tui_runtime` row (which
runtime, what the profile was built from, how many skills, a messaging
credential or adapter that should not be there, whether its gateway runs), and
the menu bar's settings name the runtime and the TUI gateway's pid while it is
live.

One cost, Hermes' own for every per-profile gateway: a gateway under the root
ticks every root profile's cron store, standing down each tick for a profile
another gateway owns, and its idle exit counts their scheduled jobs as work.
On a host whose bots have scheduled cron jobs the TUI gateway therefore stays
up between sessions (`/gateway restart` stops it; the next `omh` starts a
fresh one). Hermes calls `gateway.standalone` a temporary compatibility shim;
should a later Hermes drop it, the host gateway serves the profile and `omh`
behaves as on the shared gateway (it waits out a drain), with the login
unchanged.

When the OMH TUI cannot start, `omh` says why in one line on stderr and opens
Hermes instead, so you lose the OMH screen, never the session. For a reason
that is the OMH TUI's own — a Windows console that cannot take virtual
terminal input (an old conhost), a non-Windows platform without `termios`,
its frontend missing, or a Hermes whose gateway no longer speaks what the TUI
was built for — that is Hermes' own TUI (`hermes --tui`). A gateway that is
there but not answering is not such a reason, since Hermes' own TUI would ask
the same gateway: a launch while it restarts waits for it on one shell line
(`omh: the Hermes gateway is restarting; waiting… (12s)`), and while it drains
for a restart, letting running turns finish first (a `/gateway restart` of the
whole gateway while a bot's turn runs, up to Hermes' `restart_after_turn_timeout`,
30 minutes by default), the line names that work (`the Hermes gateway restarts
after 2 running turns (it allows up to 30 min); waiting… (40s) · ctrl+c
leaves`) and the launch opens once the gateway is back. Past the wait it says
what to check (`hermes gateway status`) and exits 1. With `TERM=dumb`,
with `OMH_NO_TUI=1`, or with no Node for Hermes' launcher (Hermes' TUI needs
it too), it is plain `hermes`, which opens what your `display.interface`
chooses. On Windows, when neither `HERMES_NODE` nor `PATH` supplies Node,
`omh` also checks `tools/node-<version>-win32-x64/node.exe` and
`tools/node-<version>-win32-arm64/node.exe` under the Hermes home, where
`<version>` is a three-part number such as `26.7.0`.
`omh` reopens Hermes' terminal only
on the TUI's own request (exit 75 together with a file `omh` named for that
launch and removes afterwards), so a 75 Hermes returns for a reason of its
own ends the launch like any other exit code. If the gateway stops accepting a method or a key mid-session, the
TUI leaves with the command that reopens the same session in `hermes`; on the
three calls a session does without, reading Hermes' settings (for the
effort its config sets and Vim mode), reading the command list and the
`/reload-skills` rescan, it says so instead and the session goes on. If
the gateway itself exits mid-session with a failure, the TUI starts it again
the way Hermes' launcher set it up and resumes the same session, saying so
(`The Hermes gateway exited (code 1): starting it again and resuming session
<id> (1 of 3 in 60 s); you can keep typing, Enter waits until it is back, and
ctrl+c leaves.`), as Hermes' own
TUI does; each attempt waits up to 15 s for the new gateway, the time Hermes'
own TUI gives one before it reports a slow start (or what
`HERMES_TUI_STARTUP_TIMEOUT_MS` sets, at least 5 s, as there). A question it had asked closes
unanswered, a turn that was running is reported lost and is not sent again,
a steer it had not answered, and what you were typing in an approval's tell
field, come back to the composer at once (never sent), the subagents in the agent view stay there (those still running marked
interrupted, `▪`), and what you queued comes back to the composer as after an interrupt. It
does this at most three times in a minute, and a new gateway that exits
before it resumed the session counts as one of them; after that, or when the
new gateway refuses the resume or does not answer it, it leaves with the command that reopens
the session, `omh --resume <id>` (`hermes --tui` when something other than `omh` opened the TUI),
and Ctrl+C or Ctrl+D while it waits leaves the
same way, the new gateway stopped. While it waits, or reattaches after a
restart, what you type shows in the composer at once; Enter, a paste and the
keys after them wait until it is back, in order. If it leaves instead, what
you typed and never sent is printed under its last line, so nothing typed
during a restart is lost. When the gateway's record
says it was stopped with no restart asked, the TUI tries nothing (a try would
start a gateway you stopped) and watches the record for up to 30 s, because
Hermes' own `hermes gateway restart` without a service stops the gateway the
same way and starts the new one seconds later: a new live record reattaches
the session, and a record still stopped then leaves with the resume command.
A gateway that exits normally, or after you quit, is not started again. A
turn that brings no event the TUI shows, only types it does not know (Hermes
renamed its turn events), gets one notice pointing at `omh doctor`, which
prints the installed Hermes commit next to the one the TUI was declared
against; a single renamed event among known ones, such as `message.complete`
alone, is not detected, and neither is a renamed `message.*` family that
arrives behind a known event such as `status.update`, `reasoning.available` or
`tool.generating`; either shows as a turn that never finishes.
The gateway, and every tool it runs, inherits the environment `omh`
set for the frontend, `OMH_HOME` included, so `omh --omh-home <dir>` also picks
the store the OMH plugin inside that gateway uses when the profile names none.
The OMH TUI writes no transcript, attachment, secret or Hermes question to
disk, and prompt text in one place only: each line you send from the composer
is appended to Hermes' own input history, `$HERMES_HOME/.hermes_history`, in
the format `hermes --tui` reads and writes, so Up and Ctrl+R reach your earlier
prompts from either terminal. It only appends to that file (creating it mode
0600), reads at most its last 1 MiB, and only when it is a regular file (not a symlink or a FIFO), and never writes an answer to a question
Hermes asked or a masked value there. Everything else it writes
is metadata: the launcher's active-session file, which holds the session id,
what OMH's own HUD reader and model-chain picker write under the OMH home
(the HUD's fan-out cache, and the chains `/omh-model` saves), the skill
names and counts the launch card last drew (`<omh_home>/tui/launch-skills.json`),
the version whose What's new was last said (`<omh_home>/tui/whats-new.json`),
the update notice's last answer from npm and when it was asked
(`<omh_home>/tui/update-check.json`), and an empty fallback marker at the path `omh` named, which `omh` removes.

The OMH TUI opens with the theme `omh theme use` saved under the OMH home
(see [TUI Themes](#tui-themes)); `/theme <name>` switches the open session only.

A fresh session's launch draws the block logo, the banner's title and a
launch card in one of ten launch looks: `spectrum` (the logo swept through
the tool kind hues, a box per section, soft violet labels and rails, the
default), `violet` (one box),
`gold` (one box in two columns), `graphite` (grey and white with turquoise
hyphens, a rule above and below), `sakura` (pastel pink, sky blue and cream,
one box), `moonlit` (moonlight yellow and silver over navy, a rule above and
below), `aurora` (emerald and teal into violet, a box per section), `ember`
(amber through orange to crimson, one box in two columns), `kanagawa-wave`
(indigo, spring teal and violet over sumi-ink, rules without side edges) or
`desktop-navy` (Hermes Desktop's white and electric blue over its navy, rules
without side edges). The look also
tints the chrome: the composer's rules and the frames drawn like them take
its card-edge colour, and a tool call's rail and the working row's spinner
its label colour (a failed or denied call's rail stays red), as do a sent
prompt's band, the catch rows and the `[⚚ OMH Native]` badge. Body text, the grey details, the reply's header and the state colours
(running blue, done green, warning amber, failure red) keep the theme's
colours, so a look never changes what a colour says. The card sits under the banner until your first
prompt, then stays in scrollback above it. It names the model and effort,
the new session, the last stored session, the first
keys, and the skills Hermes has: OMH's grouped by capability family with
the ulw lanes on a row of their own, and Hermes' own by category. It fills
in as Hermes answers. Until Hermes reports the session's skills, the card
can show a `last-known` list from the same Hermes home and profile. The OMH
home keeps one snapshot. Without a matching snapshot, `loading…` lasts at
most five seconds. If the session list is missing, the card can show how many
skill commands Hermes reported or say the list is unavailable. An empty
report can also mean discovery failed. It does not establish that you have
no skills installed. A later list updates the live card. After you send
your first prompt, resizing the terminal preserves the skill information
that appeared above it.
The card shortens long new session IDs. If the full `/resume <id>` command
would crowd out the last session title, it shows `/resume` to open the picker.
On a short terminal it drops rows, the last ones
first, never reaching the composer. The `/theme` picker shows a strip of
colours and a short palette description where space permits. Press `d` or `?`
for the full description, including the card layout. The picker
previews each look on the logo, the card and the chrome as you move (arrow keys, `j`/`k`
or a click; once the launch has scrolled away, a compact preview above the
list shows it); Enter keeps the highlighted look, Esc puts the one in use
back, and `/theme <look>` (Tab completes the name) keeps one at once. The look is saved beside the theme, as
`launch` in `<omh_home>/tui/theme.json`; a saved name OMH does not have is
said once and `spectrum` is used. The looks are OMH's own colours: the skin
file Hermes' banner reads is unchanged.
Before its first frame it asks the terminal for its background colour (OSC 11,
in the same wait as the cursor-position query, at most 0.1 s; a terminal that
does not answer can still say light or
dark through `COLORFGBG`: a light background by its colour, a dark one, colour
0 to 6 or 8, as the dark stand-in `/theme dark` uses) and measures the theme
against it: your prompts and the replies are in the terminal's own text colour,
every other colour a word is drawn in reaches 4.5:1 contrast on that background
and every rule or mark 3:1 (on the pager's footer, against its bar: the
theme's own bar colour on a dark background, a light tint of it on a light
one; the info line under the composer has no bar),
and
on a light background the diff bands are light tints, their words at 4.5:1 on
each. The menus (the completion menu, the pickers, choice prompts, the agent
list, the delegation view and the bot board) have no band on any background:
the highlighted row is a `❯` and its name bold in the skill hue, at 4.5:1. With no answer and no `COLORFGBG` that names one, the background is
taken as dark, and nothing that would depend on knowing it is painted: your sent prompt gets no band, and a diff band names its own text colour
rather than leave your terminal's on it. `/theme light` and `/theme dark` measure against a
light or a dark background whatever the terminal said, `/theme auto` follows
the terminal again, and each, like `/theme <name>`, redraws the screen in the
new colours.
With `omh --profile <name>` and no `--omh-home`, the OMH home the TUI gets is
the store that profile's config names in
`plugins.entries.omh.settings.omh_home`, when it names one, so it opens with
that profile's theme and its HUD and `/omh-model` read the profile's store.

Bare `hermes` is stock Hermes. OMH writes none of its display keys and
installs nothing into its terminal, so it opens whatever your Hermes config
chooses — the classic REPL unless you set `display.interface` — with no OMH
skin and no HUD. The OMH plugin is still loaded there, so OMH's tools, hooks,
memory and skills work in it; the HUD and `/omh-model` are the OMH TUI's.
An install made before this is migrated by the next `omh setup` or
`omh update`: see [Returning `hermes` to stock Hermes](#returning-hermes-to-stock-hermes).

### Keep every installed layer current

The same command updates every supported installation path:

```sh
omh update
```

For Homebrew, Bun, and npm installs, the launcher records the owning package
manager. `omh update` runs that manager's native upgrade first, then re-enters
the newly installed `omh` command. The curl and PowerShell installers use the
same flow through their isolated managed virtual environment. After the command
package succeeds, the re-entered command refreshes managed skills, an already
installed plugin bundle, and existing Hermes registration.

An OMH TUI that is open through an update keeps running the generation it
started on, and a running Hermes gateway keeps the OMH plugin code it loaded.
Neither is restarted for you, because a restart cuts a running turn and the
gateway is shared with your bots. Instead each one asks, and both questions
default to no:

- `omh update` asks at the end, on a terminal, for each running gateway that
  still runs the old plugin code, and names what that gateway's record says a
  restart interrupts first (see the gateway hint under
  [Bot profiles](#bot-profiles)).
- An open OMH TUI that was started by `omh` from the installer-managed
  environment shows `restart to update` within a few seconds of the update
  finishing. By default (`prompt`), it asks once between turns. Pick **Not now**
  to keep only the hint or **Restart the TUI** to resume the same session on
  the new version.

  To restart without asking, opt into `auto` by launching the TUI with
  `OMH_TUI_RELAUNCH_MODE=auto omh`. Use `never` to show only the hint.
  A valid `OMH_TUI_RELAUNCH_MODE` overrides `relaunch_on_update` in
  `<omh_home>/tui/theme.json`. If neither setting is valid, OMH uses `prompt`.

  Both manual and automatic restarts wait for the turn and any work the
  session depends on to finish, and for you to send or clear your draft.
  Pending `/bg` and `/btw` answers do **not** delay a restart and will not
  appear in the reopened TUI. Restarting the TUI leaves the shared gateway
  running. If it still uses the old plugin, the TUI suggests `/gateway restart`.

On a machine that never completed `omh setup`, `omh update` bootstraps OMH
instead of skipping it: it installs the plugin bundle (which carries the
Hermes Desktop half), registers and enables OMH in the Hermes config, and
seeds `~/.omh/routing/model-chains.json` — update and setup converge on the same
machine state. One deliberate opt-out is honored: after
`omh uninstall --registration-only` the plugin directory stays in place, so
update never re-registers a machine whose owner removed the registration on
purpose.

`omh update` keeps a Hermes edit, under a narrower rule than `hermes update`
applies to bundled skills. Hermes records every skill edit in its curator ledger
(`<hermes_home>/skills/.curator_ledger.jsonl`), including the ones its
background self-improvement review makes unprompted. `omh update` keeps a
managed skill as it is when the ledger accounts for what is on disk: a changed
`SKILL.md` counts only when the newest ledger write to that file left exactly
its current content, and an unchanged `SKILL.md` counts when a ledger write to
another file of the skill still matches, or a file OMH renders for it that
Hermes removed is still absent. Only the directory OMH renders for the skill
counts: a same-name copy of a managed skill elsewhere in the skills directory
is never kept, carried, or cleared as a Hermes edit, and an edit in a
directory an earlier release rendered the skill into, after a release moved
it, is named in the summary as left behind and is not carried. A kept skill
is carried into the new install (when the install's skill profile includes
it) and named in the summary, and it receives no OMH update until a run with
`--force` clears that directory and renders it again; the summary then says
whether Hermes' ledger still holds a copy of the replaced files, and names any
file it removed that OMH does not render and the ledger holds no copy of.
When a ledger could not be read, those lists count only the ledgers that
could be read: the entry carries `ledger_copy_partial: true`, and one line
after the summary's loss lists names what could not be read. A
change the ledger does not account for, including a hand edit to `SKILL.md`
beside a ledgered change to another file, still stops the update until you
resolve it or pass `--force`. A managed skill whose `SKILL.md` is gone is
rendered again and named in the summary, unless the recorded skill profile
leaves it out; `omh doctor` reports either case under
`missing_managed_skills`, with no `--force` advice. The OMH plugin refuses
Hermes' edits and deletes of managed skills in the first place and points the
model at a separately named skill or the workflow-learning lane instead, and
`omh doctor` reports what the ledger records under OMH-managed skills under
`hermes_skill_edits`.

Each install marks the manifest record of every `SKILL.md` it wrote with the
hash it wrote, and flags the manifest as carrying such marks. Under a flagged
manifest, OMH removes a skill directory (one recorded for a skill the catalog
does not ship, or a top-level directory named for a catalog skill that now
renders in its category directory) only when it rendered that directory, the
`SKILL.md` it rendered there is unchanged, and no Hermes write is recorded
under it; every other file in that directory is removed with it (for a
directory that is also a category, only its own `SKILL.md` and, when it is a
real directory, its `references/` go, and the summary names only what went).
The summary names each directory removed by its path and says what was
checked, and nothing more; the `--json` result lists each one under
`removed_skill_directories` with the rule that removed it. A directory whose
record has no mark is one an install merely found, such as your own skill in a
category directory or a renamed copy beside a managed skill: it is never
removed, with or without `--force`, and is listed under `prune_skipped_skills`
as `not_rendered_by_omh` on every install; the summary names it once, on the
install that first records it. A marked directory whose `SKILL.md` was edited
after OMH wrote it, whose record carries kept Hermes-edit evidence, or under
which Hermes' ledger records any write -- still on disk or not, and whether it
came before or after OMH last rendered there, which OMH cannot tell, since a
removal is final -- is listed as `changed_since_rendered` and left by a plain
install in the skills directory it writes; a staged `omh update` starts its
new generation without that directory, as it does without any other local
change that is not a kept Hermes edit, and the directory stays in the previous
generation. `--force` removes it, except under `OMH_SECURITY=strict`, where
`--force` overrides no local change, and lists it under `force_pruned_skills`,
with the files Hermes' ledger still holds a copy of and the files that are
gone for good; when a ledger could not be read, that entry carries
`ledger_copy_partial: true` and the summary says the lists count only what
could be read, naming what could not. A Hermes curator ledger that exists but
cannot be read (for example a permission error, or bytes that are not UTF-8),
that holds a line naming a path in the skills directory that is not a ledger
row, or whose last line has no line end (an append may be in progress), may
record such a write, and so may a bot profile's ledger when
`<hermes_home>/profiles` cannot be listed or an entry in it cannot be read. So
a marked directory with nothing else against it is listed as
`ledger_unreadable` and left in place, with what could not be read and its
error named in the summary (and under `unreadable_ledgers` in the `--json`
result, each ledger once: more than one torn line is named by a count and the
first line number, a single one by its line number); a ledger that does not
exist records nothing. `--force` removes it on the same terms, and names what
could not be read instead of what the ledger holds. A manifest
written before marks existed is handled once more by the earlier rule, which
does not know what OMH rendered or look for Hermes writes: an unchanged record
at the top level or in a category directory, inside the skills directory, is
removed, including a directory of your own there, and `--force` also removes a
changed one. The summary names each directory that install removed by its
path and says that OMH cannot tell whether it rendered it, and the manifest
that install writes carries marks from then on.
Under either rule a directory is never removed when it resolves outside the
skills directory, when it is a category directory or holds other skills, or
when it is, under another spelling, a directory OMH renders a skill into (a
render directory renamed to another letter case on a case-insensitive
filesystem). An edit reported as left behind is likewise never removed while
the catalog ships its skill, with or without `--force`: it stays until you
delete its directory yourself, which the summary says each time it names it.

Plugin reinstalls protect local additions as well as edits to managed files.
If `$HERMES_HOME/plugins/omh/` contains entries absent from its installed OMH
manifest, `omh setup` refuses replacement and names those entries. `omh update`
leaves that plugin tree unchanged and prints a warning while continuing its
other updates. Dry runs apply the same protection without writing plugin files.
Move additions outside the plugin directory before retrying, or use
`omh setup --force` / `omh update --force` only if you intend to discard local
changes and additions inside that directory. Unchanged files listed in an older
manifest can still be refreshed or removed when the current bundle retires them.
Recognizable Python bytecode caches for managed sources do not block refresh.
A cache written by omh's own Python qualifies only as a bounded, complete
timestamp or hash `.pyc` with a valid code-object payload (the cache is parsed,
never executed); oversized, truncated, non-code, or trailing-data payloads
remain protected as additions. Hermes imports the plugin with its own Python,
which may be another version, so a cache under another version's tag qualifies
by its well-formed header alone; a foreign header under omh's own tag does not. The staged
replacement checks the renamed original again before installing; late additions
or managed edits that diverge from the incoming bundle cause a refusal and
restoration of the original directory.
If a plugin tree appears after an initially empty path was inspected, setup
restores it instead of treating it as the original tree, even with `--force`.
A tree that becomes Hermes-managed during staging is likewise never replaced
by OMH, including forced refreshes.

Replacement uses an invocation-owned private transaction directory alongside
the plugin. Existing `.omh.previous` and `.omh.installing` siblings, including
symlinks, are never cleared, even with `--force`. If replacement fails, OMH tries
to restore the original tree; if rollback also fails, the error names the
retained backup for manual recovery. Inspect any old recovery directories before
removing them yourself. Hermes-managed plugin installs remain Hermes-owned:
`--force` does not override that boundary; use `hermes plugins update omh`.

The installed bundle carries a Hermes Desktop half at
`plugins/omh/desktop/plugin.js` and a HUD backend route at
`/api/plugins/omh/hud`. `omh doctor` reports `plugin_desktop_half` for whether
the bundle carries its files, and `plugin_enabled` for local Hermes config;
neither check proves Desktop copied, enabled or mounted the half. Rescan in
Desktop (Capabilities -> Plugins -> Rescan, or restart the app), inspect the
Plugins page, and verify the pane/backend in that runtime before reporting
it ready. In Desktop's redesigned shell the pane is a tab of the right side panel
and takes that shell's fonts, hairlines and colours; in the classic shell it keeps
its own look. On a Desktop whose plugin SDK has the routes, sidebar nav and
session row areas, the half also adds a DAG page (a rail entry named DAG) and a
chip on chat rows; an older Desktop gets the pane and the status item alone.
The page lists the DAG runs of every chat, live ones first, from
`/api/plugins/omh/runs`, and shows the picked run from `/api/plugins/omh/run`:
its goal, state, counts, verdict and criteria, its graph as the pane draws it,
and for a picked node its role, model and provider, every attempt, what it is
parked on, its handoff text, the pull requests it named (only an `https:`
address is a link, opened through the app's external-link call) and a button
into the child's chat. A chat with a live run shows that run's done/total on
its row, and pressing the chip opens the page on that run; the pane's DAG head
links to the page too. The list and the rows share one read, every 5 seconds
and every 2 while a run is moving, and none while the window is hidden. On a
Hermes with the plugin event API, `omh_dag` tells the connected Desktop windows
when it wrote a run (`plugin.omh.dag.changed`, identifiers only), and the pane
and the page read again at once; after the first such event the page's own
timer is every 15 seconds. The pane always draws the same five sections, each
with an empty line when it has nothing to say. In the classic shell they come
in the OMH TUI's order (usage, catches, plan, DAG, agents) and in its look. In
the redesigned shell the order is DAG, agents, plan, caught, usage, so the run
and what failed in it are the first screen and the cost the last line: usage
starts folded to one line (tokens and cost) and the DAG's figures and stats
start off until the View menu turns them on. There the pane is text on the
panel's own surface, with sentence-case labels in the app's face, no filled
card, pill or emoji tile, and three inks (the app's text, its brand for what
runs now, its error ink for what failed). A chat row's chip leads with the
failed count when the run has failed nodes. Each shell keeps its own View
choices. In both shells a model's name is led by the mark of the company
behind it where one is known (Lobe Icons' static SVG paths, MIT License,
https://github.com/lobehub/lobe-icons), drawn in the text's colour. The
sections: USAGE (the focused chat's
figures: what Hermes recorded for the chat, or the gateway's live
`session.stats` counters where they count more, or the status bar's stream
where neither has any), CATCHES (what OMH caught earlier in the session), PLAN
(the plan as it stands), DAG (the session's one graph, a DAG run, the
native delegation tree or a fanout, drawn as cards, with a timeline: folded,
one strip beside the run's span, coloured by how many nodes ran at once (one,
two to five, more), its gaps the run's idle time (only time no drawn node ran
where the graph is cut or a node that ran has no clock); open, a line per node with its
name and time; hovering any part opens a card with its nodes, clocks, waits,
idle time and layers; a
subagent the run did not orchestrate is a row under Outside DAG, below the
cards and out of their edges) and AGENTS (a row for each subagent the DAG does not draw, up to six and then
a count of the rest, beside the routes OMH dispatched; a subagent Hermes started itself has its route written in
full and, while it runs, its tokens where a dispatched route has its clock, since the app's composer already
ticks one for it). Each section folds, and the folds are kept in the app's local
storage. The DAG section follows the focused chat: a pane that names its chat
does not draw a fanout whose record names another chat as its origin, draws
one that names this chat as this chat's, and draws one with no recorded origin
as the home's, as before; that includes any fanout still running, whichever
chat started it, since the origin is recorded when the dispatch ends.
The yolo chip follows the focused chat too. Where OMH holds no observation of
that chat (it has not ticked yet, or other sessions pushed it out of the
ledger) and some session of the gateway was observed ON within the ledger's
freshness window, the chip still shows, whichever session ticked last, since a wrong ON
is the safer error. The pane reads idle when nothing is
running and keeps the plan and status bar in agreement. A failed lane reads as
failed (red), apart from blocked (yellow), and done DAG work is green.
The pane is laid out like Desktop's own right-hand panes (Files, Review): its
sans, row heights and small section labels. Its colours are the OMH TUI's
default look (spectrum), mixed from the theme's tokens: a pink brand, peach
section labels, violet rules and card edges, a pastel blue for what runs and
softened red, amber and green for the states. Token use is what the pane
shows largest: USAGE is a card with the total in large type, the cache hit and
cost beside it, the split as one bar and the four parts (cache read, uncached
input, cache write, output) under it in the bar's colours, then the speed (TPS)
and the last turn's wait for its first token (TTFT). The DAG reads in
four levels: the section; a card with the run's name, its tokens, cache, cost
and node time and their bar; its blocks (stats, timeline, graph, Outside DAG)
under one kind of heading, each body on a rail, the layer-fold modes in the
graph's heading; then the layers and node cards. The rest is a hover away: a
node card shows its name, state and usage bar. Every hover in the pane and on the status-bar item opens one kind of card
in the app's tooltip layer (a head with a mark and a figure, label/value rows,
small bars, a muted note): USAGE's has every figure, where they came from and
what the prompt is made of; a node's has its route, layer, upstream, usage and the start of its task,
and a timeline row's adds its clocks. PLAN marks each step with a ring in its state on a
rule that joins the steps, the step in hand lit; each CATCHES entry is a small
card with its icon. The DAG's cards fold by layer. The graph's heading picks
Auto (from
nine lanes on, finished layers and those more than two past the work in hand
fold), Focus (the running layers and the layers either side), Unfold all, or
Fold all (the work in hand stays open); a layer's chip or tag opens or folds
that layer by hand. The View menu turns the figures, the stats, implied edges
and compact cards on or off, and the fold mode and those choices are kept in
the app's local storage. A settled run keeps its cards under its run line;
under Auto, one of nine lanes or more shows them as folded layer chips. A
graph too large for the pane's payload comes as a bounded layer view: lanes in
hand (running, or returned to be checked) and lanes that stopped short
(failed, blocked, stuck) first, then the layers nearest the work in hand. Each
layer that lost lanes counts them by state, an edge that skips cut lanes is
drawn dotted, and the layers drawn open are asked for again within the larger
open-view bound: a layer bigger than that comes back cut, with its hidden
count. A run too deep for
even its layer rows reads as its counts by state. The pane follows Desktop's
language when Korean or Chinese is selected.
`omh uninstall --registration-only` does not disable the plugin or
change `plugins.enabled`. Desktop mounting must be observed separately.

An explicit `--source` or `--from-skills-dir` remains a workflow-content-only
operation, and `--dry-run` never changes the command package. A source checkout
or other unmanaged Python environment is not rewritten implicitly; the result
reports the supported installer command instead.

On installer-managed installs (the curl and PowerShell paths), the update is
staged rather than applied in place. OMH builds the new command environment and
its workflow pack off to the side, smoke-tests them, and only then swaps them in
with a single pointer move. This keeps the command and workflow pack paired;
it does not make shared plugin/config refreshes atomic. If the new version fails
its post-activation check, OMH attempts to restore the previous pointer and
re-enters that version to restore shared resources. A failed restoring reentry
leaves recovery required, even when the pointer is already back. To select a
retained known-good generation deliberately, run:

```sh
omh update --recover-known-good
```

See [Staged installer updates and recovery](#staged-installer-updates-and-recovery)
for what is on disk and what the JSON payload reports.

### Verify or troubleshoot the installation

Run doctor separately after setup:

```sh
omh doctor
```

Doctor has two independent privacy controls, which also work with `--json`:

- `--no-personal-files` does not open or read the bodies of `SOUL.md`,
  `memories/MEMORY.md`, or `memories/USER.md`. The
  `soul_missing_or_starter` and `hermes_memory_staleness` advisories remain in
  the report as `skipped`, with a reason saying they were not run; they are not
  passing or failed observations. Other checks and advisories are unchanged,
  and Hermes `config.yaml` reads still happen.
- `--no-state-write` does not create or update `runtime/state.json` and skips
  the `.doctor-write-test` writes for `runtime_artifacts` and `workflow_state`.
  Those checks report `write access not probed` and use a non-writing
  permission check instead of claiming observed writability. JSON output has
  an empty `state_log` and a `privacy_controls` marker; human output says state
  write is disabled. This control removes doctor's state and probe writes
  under the OMH home, including on check or advisory error paths. It does not
  make every subcheck write-free: the separate Hermes loader-registration
  smoke can still copy the plugin into a temporary directory when a Hermes
  install is found, so this flag is not a promise of no writes anywhere.

For managed plugin upgrades, a local file whose bytes are identical to the
incoming bundle does not block a non-forced `omh setup` or `omh update`, even
when its hash differs from the older installed manifest. The normal install
rewrites the manifest. A locally divergent file still requires `--force`, and
the staging revalidation applies the same distinction.

First-run expectation:

1. Your chosen package manager or installer exposes the `omh` command.
2. `omh setup` installs the managed skills and records safe defaults.
3. `omh doctor` checks local registration and points to the next repair action.
4. You restart or reload Hermes Agent.
5. You ask Hermes normally, for example: `I want to safely add a feature to this repo.`

By default, `omh setup` installs the **full** skill profile: every packaged
skill, the ULW engines included — installing OMH means getting OMH. Pass
`--core` for the lightweight footprint (the doctor health floor plus the
chat/plan/status/handoff essentials); see
[Skill Profiles: Core vs Full](#skill-profiles-core-vs-full) for the
context-weight trade-off each choice makes.

You do not need to know or name a workflow. The quickstart card offers
representative natural-language starters from the locally tested request corpus
and tells the wrapper which workflow and next action each starter should expose.
An adapter that needs an explicit workflow can still use
`Use OMH request-to-handoff for: I want to safely add a feature to this repo.`

First-value packs are the stronger first-use paths once setup is done:

- **Frontend Rescue** for natural frontend layout, anti-AI polish, responsive
  repair, accessibility checks, and visual QA handoff.
- **Repo First-Win** for mapping a new repository and finding the first safe
  valuable improvement.
- **Failure-to-Fix** for failing deploys, Pages, CI, DCO, builds, and tests.
- **Visual Deliverable** for polished PR, release, report, deck, PDF, or image
  summary packages.
- **Toolbelt Readiness** for local CLIs, MCP hosts, credentials, connectors,
  and executor runtime readiness.
- **CTO/Product Loop** for roadmap, architecture, launch, QA, security, and
  operations tradeoff review.

These packs prepare routes, handoffs, and evidence boundaries. They do not
claim execution, visual QA, CI, deployment, publication, credential validity, or
merge evidence until Hermes or the selected runtime observes those steps.

If the next step is still unclear, ask Hermes:

```text
what should I do next with OMH setup?
```

Hermes/wrappers can answer with the same compact quickstart card without asking
for shell command approval. The backend command is:

```sh
omh quickstart
```

`omh quickstart` prints the compact first-use card instead of a deep diagnostic
dump. It reads the current doctor/probe state, suggests the next Hermes chat
prompt, and separates local readiness from evidence that still has to be
observed by Hermes or a wrapper. The JSON form is `omh_quickstart_card/v1` and
is the same card that `omh chat interact` returns as
`chat_response.kind == quickstart` for setup/first-use questions:

```sh
omh quickstart --json
```

Use `omh quickstart --language en` or `omh quickstart --language ko` to select
English or Korean starter examples in the terminal. You can also set `OMH_LANG`.
Both control OMH's terminal CLI output only, never chat reply language: in chat,
reply language follows the active user or channel dynamically.
The JSON card is not localized. `omh quickstart` exits 0 when it prints a card,
even if setup needs attention. Run `omh doctor` for a diagnostic exit status:
it exits 1 when a blocking check fails.

If the user asks what OMH is or how to use it, wrappers can answer with
`chat_response.kind == context_brief` and `[omh] context` before opening the
full workflow picker. This keeps the first explanation conversational while
still exposing `omh_context_brief/v1` for adapters that want structured lanes,
rules, and boundaries.

### What the Hermes interpreter must be able to import

`omh setup` copies the plugin bundle to `$HERMES_HOME/plugins/omh`, and
installing `omh` from Hermes' plugin catalog places the same bundle there.
Hermes loads it with **its own** interpreter. Every documented install —
Homebrew, bun, npm, the universal installer, `uv tool install`,
`pip install --user` — puts the `omh` **package** in OMH's environment, not
Hermes'. On a Hermes install its package manager prepares (`hermes pm`),
nothing a person may do puts it in Hermes' environment either: the package
manager admits only dependencies a plugin declares from a package index, it
takes its interpreter's own `site-packages` off `sys.path` when Hermes starts,
and `oh-my-hermes` is not on an index.

So the bundle reaches the package where OMH installed it. When `omh setup` or
`omh update` copies the bundle, it records the directory its own `omh` package
is installed in — the `site-packages` of the installer venv, the Homebrew
libexec venv, a `uv tool` or `pip` environment, or the npm/Bun launcher's
extracted cache — as `package_site` in the bundle's
`.omh-plugin-manifest.json`. When the interpreter Hermes runs has no `omh` of
its own, the bundle imports `omh` from that directory, under these limits:

- Only `omh` and its submodules are imported from it. `sys.path` is not
  changed, so nothing else in that directory (the venv's `pip`, anything else
  an installer added) becomes importable or can shadow a module Hermes uses.
- Only when the directory holds a wheel install of oh-my-hermes at **the same
  version as the bundle**. A stale, moved, or mismatched install is reported
  and never imported.
- An `omh` the interpreter can already import (a Hermes environment you manage
  yourself with the package installed in it, a source checkout) always wins;
  the recorded directory is not consulted.
- No bytecode is written into that directory. It belongs to OMH's installer,
  and the npm/Bun launcher treats any extra file in its cache as tampering.

On an ordinary install, then, the package-backed features below work after
`omh setup` or `omh update` and a Hermes restart, with nothing else to do. A
bundle copied before this change records no package; `omh update` rewrites
its manifest, and `omh doctor` reports a bundle whose recorded package is
missing or out of date as stale.

When the bundle still cannot import `omh` — no `omh setup` has recorded a
package yet, the recorded package was removed, or it is another version —
Hermes still registers every tool and hook of the plugin. Every module of the
bundle imports without the package: the imports that need it are guarded, and
the features it carries report their own absence instead of failing. These
features live in the package rather than the bundle, so absence turns them
off:

| Feature | Behavior when Hermes cannot import `omh` |
| --- | --- |
| Agent board (`omh_agent_board`) | Answers `unavailable` with reason `omh_agent_board_core_unavailable`, and leaves native `kanban_*` calls alone. See [Agent board and native Kanban coordination](AGENT-BOARD.md). |
| Native Loop (`omh_loop`) | Answers `service_unavailable` with a `package_backend` block whose `status` is `absent`, and reads or writes no Loop state. The `omh loop` CLI reaches the same Loop store when it is given that profile's OMH home: `omh --omh-home <that home> loop status`. |
| Connector decision gate (`omh_decision_gate`) | A payload of the required shape answers `unavailable` with reason `package_backend_absent` and the same `package_backend` block, and records no gate answer. See [Decision-gate connectors](DECISION-GATE-CONNECTORS.md). |
| Local activity observer engine | `register` reports `observer_setup_failed`; the rest of the plugin still loads. See [Session activity receipts](SESSION-ACTIVITY-RECEIPTS.md). |
| Route hint for your own trigger packs | A phrase that only a pack under `<omh-home>/routing/trigger-packs/` recognises gets no route hint in chat; `omh chat route-hint` still hints it. |
| Coding owner on coding-delivery route hints | The hint asks the user to choose the executor instead of carrying the router's coding-owner decision. |

The route hint itself still works without the package. It uses the bundle's own
copies of the router's cue tables, guards and classifiers, so for some messages
it disagrees with `omh chat route-hint`: it hints a different workflow, hints
none where `omh chat route-hint` hints one, or hints one where it hints none.

`omh probe` reports which state a host is in, apart from registration: its
`package_backend` row reads `available` (and names the recorded directory when
the package came from there); `absent` (the interpreter cannot import an
`omh` package, the state above); `incompatible` (an `omh` that does not provide
what this bundle imports: an oh-my-hermes of another version, or an `omh`
module that is not an installed oh-my-hermes package at all); or `broken`
(any other failure while importing it, including one that is not an
`ImportError`).
`omh_loop` and `omh_decision_gate` carry the same block, with the plugin's own
version beside the package's, whenever they refuse for one of these; the
other tools in the table above keep their own refusals. The block's `package_site` says what the bundle found at
the recorded directory (`added`, `not_recorded`, `missing`,
`version_mismatch`, `unreadable`, or `already_importable` when the
interpreter had its own `omh`). An `absent` block also carries
`off_path_install`: the directory, when there is one, where an oh-my-hermes
install sits in the interpreter's own site directory while that directory is
not on the import path the plugin runs with.

Every `absent` refusal names the same repair: run `omh update` (or
`omh setup`) with the `omh` command you installed, then restart Hermes. That
records the package the command runs from beside the bundle.

Do not add the package to an environment Hermes' package manager prepares with
`pip` or `uv` by hand: Hermes' rules forbid it, and its developer guide says
"Dependencies installed manually with pip are not durable PM declarations".
Copying it into the managed interpreter's own `site-packages` does not work
either. Hermes runs on a Python the package manager keeps in the Hermes root's
`tools/` directory (`~/.hermes/tools/python-<version>/` on a default install),
and when Hermes starts it takes that interpreter's own `site-packages` off
`sys.path` and imports from the dependency environment it prepared instead
(under the root's `installs/`). Such a copy imports when you run that
interpreter yourself, even with the same `-I` flag Hermes' launcher uses, and
is still absent for the plugin (#2415); the refusal's `off_path_install` names
it. A check run outside Hermes cannot show what the plugin sees: ask Hermes to
call `omh_loop` and read the `package_backend` block of its answer, which the
plugin interpreter writes. Delete such a copy (the
`omh` directory and the `oh_my_hermes-*.dist-info` beside it) so a later
reader does not mistake it for the install the plugin uses.

What is **not** supported is a bundle module that imports `omh.*` at module
level without a guard. Hermes' memory-provider lane execs every top-level file
of the bundle and keeps the module in `sys.modules` when one raises, so the
next import of that module fails on the name, its feature is silently dead, and
every tool call that reaches it logs a hook warning (#1623). `omh doctor` reads
the installed bundle and reports this as `plugin_bundle_standalone_imports`,
naming the module and the import:

```text
plugin_bundle_standalone_imports: 1 module-level import(s) in
/Users/you/.hermes/plugins/omh cannot resolve on a host without the `omh`
package: agent_board_bridge.py:36 `from omh.workflows.agent_board import
AgentBoard`. ...
```

A machine reaches that state when the installed copy is stale, hand-copied, or
locally edited rather than written by OMH. Run `omh update` to reinstall the
managed bundle from the current OMH package (`omh setup --force` if this copy
carries local edits you are willing to replace), then restart Hermes Agent and
run `omh doctor` again.

Hermes 0.21.5 and later (and canary builds from 2026-09-25) also put a
deadline on that load: a plugin's import plus `register()` must finish within
`plugins.load_timeout_seconds` (10 seconds unless the Hermes config sets it;
`0` turns the deadline off), or Hermes skips the plugin for that load and its
plugin loader registers no OMH tool or hook. The bundle loads cold in
0.4-0.8 s on a contended 14-core Mac (2026-10-13), and
`tests/test_plugin_load_deadline.py` holds it under half the default; on
Windows the only measurement is the timing that test prints in CI.
`omh doctor` reports the `plugin_load_deadline` row: the value it read from
the Hermes config, and whether `<hermes-home>/logs/errors.log` or its two
rotated backups hold a line Hermes writes when the deadline costs `omh` its
load. A record there is a past load, so check `/plugins` in a running session
for the current state; files with no record are named for what was read of
them (at most the last 4 MiB of each) and are not proof the plugin loaded;
and a missing log reads `not_observed`.

## Guided Model Setup

Normal users can ask Hermes **set up my models**. The CLI in this section is an
**agent/maintainer** configuration and diagnosis surface, not a prerequisite for
installing or using OMH.

The guided flow is deliberately staged:

1. **Inspect.** `omh setup --model-setup` scans bounded, allowlisted metadata
   roots for Codex, Claude Code, Hermes, OpenCode, and the pi-family runtime
   with its host CLIs. Discovery does not
   open auth files or call providers. It parses bounded local session/config
   records, which may contain prompt or tool-result fields, but emits only the
   allowlisted provider, model, variant, timestamp, and source identifiers; it
   never returns or persists transcript prose or credential values.
2. **Confirm active.** Prior session/config metadata is only `observed_before`.
   A model becomes `confirmed_active` for this flow only through an explicit
   `--confirm-model PROVIDER/MODEL` choice. This is still user-declared local
   configuration, not entitlement, credential validity, quota, or execution.
3. **Preview.** Repeated `--model-alias ALIAS=MODEL` values produce exact Hermes
   `model.aliases` changes and a digest-bound preview. Existing aliases remain
   user-owned; collisions fail closed unless separately allowed. One
   `--fallback-model PROVIDER/MODEL` (it needs `--model-setup`, and onboarding
   keeps one) previews Hermes' fallback chain in the same preview and digest:
   the effective chain before (`fallback_providers`, then legacy
   `fallback_model` entries) and the one entry after. Apply is one write:
   `fallback_providers` set to that one entry. When your fallback still lives
   in Hermes' older `fallback_model` setting, the preview says so and apply is
   refused before any write; run `hermes fallback clear` (Hermes then uses its
   current format) and set the fallback again. It is also refused when OMH
   cannot read either fallback setting from Hermes, when the provider has no
   credential in Hermes, when it is the main model, or when an existing entry
   carries a field OMH cannot show faithfully (a key, for example; change that
   chain with `hermes fallback` instead). A chain Hermes already holds is
   replaced only after the preview shows that. If Hermes refuses the write and
   the config file is unchanged, nothing was changed; if the file did change,
   or the result cannot be read back as exactly that one entry, OMH says so
   and points you to `hermes fallback list`. OMH never rewrites your earlier
   entries to undo a fallback write; aliases written in the same apply are
   still rolled back.
4. **Apply.** No preview writes. An apply requires both
   `--apply-model-config` and `--model-config-digest` set to the preview's
   `approval_digest`, which names the Hermes config file and the exact change
   shown (every alias and fallback write), so approving one preview never
   applies a different change; an interactive flow asks after showing the
   preview. Hermes' own `config set` command owns the mutation.
5. **Verify.** The adapter re-inspects the native Hermes alias and reports a
   verified receipt. Preview, apply, and verification remain separate states.

Agent/maintainer preview example:

```sh
omh setup --model-setup \
  --confirm-model openai-codex/gpt-6.2-sol \
  --confirm-model google/gemini-4-argon \
  --model-alias main=openai-codex/gpt-6.2-sol \
  --fallback-model google/gemini-4-argon \
  --no-interactive --json
```

Show the resulting `steps.model_activation.preview.changes` and
`fallback_model` to the user. Apply only after approval by repeating the same
arguments with:

```sh
--apply-model-config --model-config-digest <preview approval_digest>
```

An approval from a preview of a different plan, another config file, or a changed
starting state is refused before any write.

An explicit unavailable model returns `choice_required` and never silently
falls through. A missing recommended model is different: setup remains usable
and ordered recommendation chains skip missing entries in favor of a confirmed
compatible alternative, so a model that heads no chain stays a valid
user-selected alternative. If no candidate is
confirmed for the selected category, role-slot, and domain chains, the resolver
consults one shared final order: Claude Opus 5.6, then GPT-6.2 Sol. These names
remain editorial candidates filtered through caller-confirmed metadata; they
do not prove subscription, entitlement, authentication, or runtime readiness.
If no candidate is confirmed anywhere, the resolver records `owner_default`;
Hermes or the selected external owner keeps its native default model, setup
completes with `status: defaulted`, and no model-config write is prepared or
applied.

### Editable recommendation categories

The shipped catalog is editorial policy, not benchmark output:

<!-- omh:model-chain-table:begin (generated: uv run python -m omh.cli docs chain-table; source: src/coding/model_recommendations.py) -->
| Surface | What it is for | Shipped editable order |
| --- | --- | --- |
| Hermes `main` suggestion | The session's own model | GPT-6.2 Sol (`high`), Claude Opus 5.6, Claude Fable 5.2, GPT-6.3 Astra (`xhigh`), Kimi K3.1 Pro |
| `ultrabrain` | Deepest reasoning | GPT-6.3 Astra (`xhigh`), Claude Fable 5.2 (`xhigh`), Gemini 4 Carbon (`high`), Claude Opus 5.6 (`xhigh`) |
| `deep` | Strong default tier | Gemini 4 Neon (`high`), Gemini 4 Carbon (`high`), Claude Opus 5.6 (`high`), GPT-6.2 Sol (`high`), Kimi K3.1 Pro (`high`) |
| `architect` | Architecture and system design | Claude Opus 5.6 (`xhigh`), GPT-6.3 Astra (`xhigh`), Gemini 4 Carbon (`high`), Claude Fable 5.2 (`xhigh`), Kimi K3.1 Pro (`xhigh`) |
| `unspecified-high` | Default working model | GPT-6.2 Sol (`medium`), Gemini 4 Hydrogen (`high`), Claude Opus 5.6 (`medium`), Kimi K3.1 Pro (`medium`) |
| `unspecified-low` | Cheaper fallback | GLM 5.3 (`low`), Gemini 3.5 Flash-Lite (`low`), DeepSeek V4.1 Flash (`low`), GPT-6.2 Sol (`low`), Claude Sonnet 5.6 (`low`) |
| `quick` | Short tasks | DeepSeek V4.1 Flash (`low`), Claude Sonnet 5.6 (`low`), Gemini Helium (`low`) |
| `writing` | Prose and docs | Gemini 4 Neon (`medium`), Claude Opus 5.6 (`medium`), Kimi K3.1 Pro (`medium`) |
| `visual-engineering` | Frontend and visual | Claude Opus 5.6 (`high`), Gemini 4 Neon (`high`), GPT-6.3 Astra (`high`) |
| `artistry` | Unconventional work | Gemini 4 Neon (`high`), Claude Opus 5.6 (`high`), Claude Fable 5.2 (`high`), Kimi K3.1 Pro (`high`) |
| `capable` | Strong general work | Claude Opus 5.6 (`medium`), Gemini 4 Hydrogen (`medium`), GPT-6.2 Sol (`medium`), Claude Fable 5.2 (`medium`), Kimi K3.1 Pro (`medium`) |
| `simple-work` | Small everyday tasks | GPT-6 Luna (`low`), Gemini 3.5 Flash-Lite (`low`), Claude Haiku 5.5 (`low`), DeepSeek V4.1 Flash (`low`) |
| `deep-work` | Long tasks at frontier depth | GPT-6.3 Astra (`max`), Claude Opus 5.6 (`max`), Gemini 4 Carbon (`high`), GPT-6.2 Sol (`max`) |
| `google-search` | Research grounded in Google Search | Gemini 4 Argon (`medium`), GPT-6.2 Sol (`medium`), Claude Opus 5.6 (`medium`) |
| `x-search` | Live search on X | Grok 4.7 (`high`), Gemini 4 Hydrogen (`high`), Kimi K3.1 Pro (`high`) |
| `review-deep` | A different model tries to break the diff | GPT-6.2 Sol (`xhigh`), Claude Opus 5.6 (`xhigh`) |
| `swarm` | Many parallel workers on separate slices | DeepSeek V4.1 Flash (`low`), GPT-6 Luna (`low`) |
| `forensics` | Root-causing a live symptom or a captured trace | GPT-6.3 Astra (`xhigh`), Claude Opus 5.6 (`xhigh`), Kimi K3.1 Pro (`xhigh`) |
| `synthesize` | Merging many results into one answer | Claude Opus 5.6 (`xhigh`), Gemini 4 Carbon (`high`), GPT-6.2 Sol (`xhigh`), Gemini 4 Argon (`high`) |
| `review-wide` | Reads the code around the diff in a 1M-token window | Gemini 4 Neon (`high`), Claude Opus 5.6 (`high`) |
| `x_platform_data` affinity | X-platform data affinity | Grok 4.7, Kimi K3.1 Pro, Gemini 4 Argon |
| Shared final order (`last_resort.any`) | Last resort when a chain is exhausted | Claude Opus 5.6 (`medium`), GPT-6.2 Sol (`medium`) |
<!-- omh:model-chain-table:end -->

Chain customization is a config edit, not a source edit — bare
`omh model-chains` (or `omh model`) opens an arrow-key picker on a terminal:
one row per built-in category and one row per validated custom identity. Built-in
rows keep the shipped/default versus override model-chain controls. Custom
identity rows are labelled `Custom identity`, keep their prompt untouched, and
use the same left/right and `-`/`+` controls for their model chain; `space`
toggles a custom identity between active and disabled. Disabled custom
identities remain visible so they can be restored, but routing, prompt
injection, and fanout reject them until re-enabled. Up/down moves through both
sections, Enter saves and Esc (or `q`) leaves the files alone;
inside the OMH TUI, `/omh-model` opens the same picker over the transcript
(Hermes' own `/model` picks the session model and keeps its name; the two edit
different things); `omh model-chains show` prints the current per-category
state, `omh model-chains interview` walks every built-in category with numbered
choices, and `omh model-chains set <category> "model[:effort], ..."` remains the
scriptable category write (agents included).

The common identity discovery catalog is main-agent-only and is frozen when
Hermes builds the session system prompt. It presents built-in and custom
responsibilities equally, with omissions disclosed. For agents and operators,
`omh_role action=list` reads the current directory and `action=read
identity=builtin:builder` (or `custom:<name>`) reads a full definition.
Start a new session after edits to refresh the system snapshot. DAG guidance
compares responsibilities, honors user instructions and project ownership, and
records a suitable qualified `identity` on each node; no match leaves it absent.
Run the complete returned route and tasks unchanged. Outside DAG, route
explicitly with `omh_delegate_route(identity=REFERENCE, category=...)` before
`delegate_task`; `[omh-identity:REFERENCE]` selects prompt guidance. A configured
chain supplies models; a definition without one uses the category route.

Picker saves validate both documents before writing. Each file replacement is
atomic, but the pair is not a transaction: if identity I/O fails after category
save, CLI/TUI report the saved categories and unsaved identities. Existing
operator writers share no global lock; concurrent edits are not isolated.

![Bare omh model-chains on a fresh OMH home: one row per category with its shipped head model, effort bar and state; the cursor row shows the left/right and -/+ handles, and the key row ends with esc cancel](../assets/model-chain-picker-cli.png)

All of them edit the same document: `omh setup` seeds
`~/.omh/routing/model-chains.json` (`mixture_chain_overrides/v1`) with an
empty `categories` object, meaning the shipped defaults above stay live and
keep updating with `omh update`. A category written into that file replaces
its whole chain — for delegation routing, `omh_delegate_route` fallback
walks, and HUD category labels alike — until the user removes it. An invalid
document is ignored whole (defaults apply) and reported by
`omh_delegate_route` `action=status` as `chain_overrides: invalid: ...`.

A fresh seed, and an edit that replaces two chains:

```sh
$ cat ~/.omh/routing/model-chains.json
{
  "categories": {},
  "schema_version": "mixture_chain_overrides/v1"
}
```

```json
{
  "schema_version": "mixture_chain_overrides/v1",
  "categories": {
    "architect": [
      {"model": "claude-fable-5-2", "reasoning_effort": "xhigh"},
      {"model": "gpt-6.2-sol", "reasoning_effort": "xhigh"}
    ],
    "quick": [
      {"model": "deepseek-flash", "reasoning_effort": "low"},
      {"model": "claude-sonnet-5-6", "reasoning_effort": "low"},
      {"model": "gemini-helium", "reasoning_effort": "low"}
    ]
  }
}
```

The interview offers Ultrafast only for a reviewed pairing in the current
chain. A price entry or a provider listing can outlive a route. Neither
makes the route a recommendation. The shipped Quick jobs chain uses
`deepseek-flash`, the served ID for DeepSeek V4.1 Flash.

Next to those two documents, `omh_delegate_route` maintains
`~/.omh/routing/route-provenance.json` (`delegation_route_provenance/v1`): a
capped history of the routes it prepared (head, explicit, fallback, chain
exhaustion, clear) that the HUD uses to label a fallback lane as a fallback,
an exhausted chain as `category(model inherit)`, and a lane routed to the
model the parent session itself runs as that lane's own category — one
`category(model tag)` shape for every lane, where the category names the
lane and only the parenthesized model and state token move. The state token
names an event in the route (`fallback`, `inherit`) and nothing else; a lane
that landed on the parent's own model carries none, because the row already
names the model that ran. The `read_omh_hud` payload still reports it as
`same_as_parent` for a caller that holds both models. A child on the
parent's model with no route record at all is the plain `inherit(model)`:
inherit is not a category. Each record also names the Hermes session that
prepared the route, so a HUD reading one conversation labels the lanes that
conversation routed and leaves another conversation's alone; a record
written before that field existed names no session, and a session-scoped
HUD leaves those unclaimed rather than guessing. It is written
automatically, carries its own `claim_boundary` (prepared routes only,
never dispatch evidence), and is safe to delete — an absent or invalid file
only means HUD rows fall back to plain category projection.

Beside it, `~/.omh/routing/route-restore.json`
(`delegation_route_restore/v2`) holds the way back out of a route. The first
time OMH writes `delegation.*` over values it did not write, it records what
those three keys held — a key the file did not carry is recorded by being
absent, so putting the baseline back removes the key rather than writing an
empty string — together with what OMH wrote and which session wrote it. The
baseline is captured once and survives later routes. A candidate baseline
that exactly matches the newest route in `route-provenance.json` is OMH's
own leftover rather than a value the person set, and is recorded as "keys
absent" with `baseline_origin: omh_leftover`. Two things follow that are
worth knowing before pinning a model by hand. Pinning exactly the model,
provider and effort OMH last wrote is indistinguishable on disk from OMH's
own leftover while the write is open. When OMH itself restores a pin that
matches the temporary route, it marks that route as restored for ownership
checks and retains the conversation’s fallback position. If
`route-provenance.json` is missing or unreadable the check cannot run, which
is reported as `baseline_captured_provenance_unavailable` rather than
assumed either way. The record also names the `config.yaml` it describes,
since two profiles may share one OMH home. During overlapping routes,
each additional profile keeps its own v2 record beside the first in
`route-restore-<sha256-of-config-path>.json`. All writers still share one
lock. Each restore removes only its own file.

A route is scoped to the task that wrote it. `action=clear`, the end of that
task, and the start of a later session when the writing session is gone all
put the previous values back; chain exhaustion puts them back instead of
clearing, and will not remove a value OMH cannot prove it wrote. In the TUI
and the CLI a task is one turn, so a route lasts one turn. On a gateway
platform (Slack, Discord, Telegram, Feishu, the API server) the task id is
the session id, so a route lasts the session.

A route is also the route of the conversation that set it. The three keys
are shared by every session on the profile, so `~/.omh/routing/conversation-routes.json`
(`delegation_conversation_routes/v1`) records which conversation asked for
which route, and just before Hermes reads the keys for a `delegate_task`,
OMH's `pre_tool_call` puts that conversation's own route back if another
session replaced it. A delegate child that dispatches its own workers (with
`delegation.max_spawn_depth` above 1) gets the route of the conversation it
was delegated from, found through the `_delegate_from` marker Hermes writes
on the child's `state.db` row. A conversation that set no route in this task
gets the profile's default instead of another session's live route. Another
session's `set`, `clear`, `fallback` or turn-end restore therefore changes
which route the keys hold between dispatches, but not which route a dispatch
runs on. A recorded route ends with its task, at the turn end or at the
session-start restore that takes it back, and one older than six hours is
ignored. When OMH cannot put the right route in place (another writer holds
the lock for two seconds, or the write is refused), the `delegate_task` call
is refused with `route_overwritten_by_other_session`, `route_not_applied` or
`other_session_route_live`, naming both sessions, and no child starts. A
dispatch whose unlocked read found nothing to change goes ahead when the lock
is busy. A `clear` or an exhausted chain whose release of the conversation's
entry fails does not bring the route back: before the release it records the
entries it takes out in `~/.omh/routing/conversation-take-outs.json`
(`delegation_conversation_take_outs/v1`), whatever the restore found, keyed
like the entries (the session, or `task:<id>` for a host that names no
session), and a dispatch ignores an entry recorded there. A `set` that wrote
its route but not its conversation entry does not get the conversation's older
route put back over it either, even after another session's `set`: before the
entry, each `set` records the route it wrote in
`~/.omh/routing/conversation-writes.json`
(`delegation_conversation_writes/v1`), one stamp per writer keyed like the
entries. An entry older than its own stamp is replaced by that stamp, so the
conversation's dispatch, and a delegate child inheriting from it, runs on the
route it set last. Any other older entry of the same writer (the same task,
or the same session when neither names a task) that names another route is
ignored. A stamp never brings back a route a `clear`, a chain exhaustion or a
turn end took out: it stands in only for an entry still recorded, and each of
those marks the conversation's stamps released before it removes the entries,
so a removal that fails does not let the stamp stand in either. A delegate
child inherits the newest route the conversations it descends from wrote,
including across a compaction, and never one older than the same
conversation's newest stamp or take-out; a later write by a grandparent's
conversation does not hide the parent's route. Stamps are kept for six hours, at most 64 of them,
and a missing or unreadable file reads as "no newer write". Two
cases are left in place as before: a route whose writer recorded no
conversation entry, such as one written by an older OMH that is still
running, and any route when the dispatching session's own `state.db` row
cannot be read, since that session might be the route's child. That second
case is not silent: the call still goes ahead, and the hook result carries
`omh_route_fallback` (`lineage_unresolved`, naming both sessions) and Hermes'
log gets a warning from `omh.delegation_route`. `action=status` reports the
calling conversation's own route as `conversation_route`, beside the
profile-wide keys in `route`, with `in_keys` saying whether the keys hold it
now.

One window remains: Hermes reads the keys after the hook returns, so a write
by another session in that interval still wins. When another check asks a
person to approve the `delegate_task` first, the route is written before
they answer, so the wait for the answer is part of that interval. A released
Hermes offers no per-call route that would close it. With
`HERMES_IGNORE_USER_CONFIG=1`, Hermes ignores the `config.yaml` OMH writes,
so no route applies at all.

Every one of those is gated on the same recorded value: if the keys no
longer hold what OMH wrote, someone else set them, and OMH reports that and
changes nothing. The session-start path additionally asks the writer's own
`state.db` row whether it is still running. Only a row the host closed
answers that it is not; a row the host never closed, which is what a killed
TUI and most gateway sessions leave behind, falls back to a six-hour bound
on the route's own age. Such a route can outlive its session by that long
rather than risk being taken back while the writer is still dispatching.
A row Hermes closed to compact the conversation (`end_reason` `compression`,
which its rotating compaction writes when `compression.in_place` is `false`)
does not answer either: the conversation goes on in a new row, so the
question goes to the rows Hermes continued it in, following only the
continuation links Hermes itself writes. If those rows cannot be read or do
not match how Hermes records a compaction, the route stays and the restore
reports `continuation_unverified`, but only until the route is six hours old,
the bound a writer row that cannot be found gets; after that it is put back
and reported as `continuation_unverified_expired`.

What returns is the previous values, not the previous bytes: the writer
normalises quoting, emits the three keys in a fixed order, and drops an
inline comment on one of those lines, leaving every other byte untouched.

If the record itself fails to write after a route has landed, the route is
reported as unrecorded and whatever the keys held before it is gone with the
record, so a model pinned by hand will not come back. Deleting the file by
hand is safe and means only that OMH stops claiming it knows what the keys
held before it.

#### The rest of the chain inside the child (opt-in)

By default a route names only the chain head, and the rest of the chain is
used only after a child has failed and the agent calls `action=fallback` to
re-dispatch. On a quota error (HTTP 429) Hermes retries the head several times,
waiting between attempts, before the child gives up, so the later positions sit
idle for minutes. With this option on, `omh_delegate_route set` also writes the
chain positions after the head into `delegation.fallback_providers`, in chain
order and each as `{provider, model, reasoning_effort}`, so a child whose head
fails moves to position 2 at position 2's effort in the same dispatch. Turn it
on with `~/.omh/routing/delegate-route.json`:

```json
{"schema_version": "delegate_route_options/v1", "write_fallback_providers": true}
```

It is off without that file and with an invalid one, and it applies only on a
Hermes that honours a fallback entry's own `reasoning_effort`. Older Hermes
releases give every fallback the `agent.reasoning_overrides` or global effort
instead (hermes-agent #136441), and a chain run at efforts the operator did not
choose is worse than no chain. OMH looks for hermes-agent PR #144787's
`resolve_fallback_reasoning(agent, entry, ...)`, reading the entry's
`reasoning_effort`, in `agent/fallback_reasoning.py` of the Hermes source. It
reads the file as text and never imports it. On a Hermes without it, only the
three scalars are written, the `set` result's `in_child_fallback` says
`host_unsupported`, and `omh doctor` (`plugin_delegate_route_fallback_chain`)
says why. The file on disk is not always the code that runs. Inside a running
Hermes, the capability module already loaded counts as support. A capability
file changed after that Hermes loaded OMH's plugin is `restart_pending` instead,
and nothing beyond the scalars is written until Hermes restarts. `omh doctor`
compares the file with the gateway's `gateway.pid` the same way.

What OMH writes is what Hermes will try, in chain order:

- A position whose provider you have not configured is passed over. A
  fallback sends the child's whole task to its provider, and the re-dispatch
  passes it over too.
- Writing stops at the first position Hermes would not try or OMH cannot
  write. That is a position with no provider route in
  `~/.omh/routing/model-providers.json` (Hermes drops such an entry), an effort
  the model refuses, or a provider and model that the head or an earlier entry
  already has (`same_backend_as_earlier`: Hermes drops the duplicate or skips
  its own backend). Those positions are left for the re-dispatch.
- Skipped positions are listed with their reason. An explicit `model` routes no
  chain.

OMH records the chain it wrote with the route and takes it back out at the end
of the turn and on `clear`, so an absent key stays absent. The lost-update
guard and the per-conversation route both include it. A dispatch puts a
conversation's chain back only while the option is on and the host honours it.
A value you set yourself is never written over: `set` reports `person_owned`
and writes only the three scalars. Your value can be any of these:

- `[]`, which tells Hermes to give delegated children no fallback at all.
  Unsetting it (`hermes config unset delegation.fallback_providers`) is how you
  opt in.
- A list with `base_url`, or with any key other than the three.
- A comment anywhere in the block.
- A list in OMH's own shape that OMH did not write.

A person's chain is never part of OMH's route, so editing or removing it
during a route does not stop the route coming back out. If you edit or remove
the chain OMH wrote during the turn and leave the scalars alone, the chain
becomes yours and stays as you left it, and the scalars still come back out
(`chain_foreign_edit`). A bare `null`, or a `fallback_providers:` with nothing
under it, is Hermes' "absent": OMH may replace it, and the restore leaves the
key absent.

`action=fallback` is still how a child that ended in failure gets
re-dispatched. It continues after the last position the route wrote into
`delegation.fallback_providers` (`walked_in_child`), which it identifies by
chain index, so an alias that appears twice is not confused. The child already
tried those positions.

A fourth sibling, `~/.omh/routing/dispatch-models.json`
(`omh_dispatch_model_preferences/v1`), applies to a different surface:
`omh coding fanout dispatch`'s `--model` fallback for a spawned agent CLI,
used only when a unit's prepared handoff routed no model at all. It is
operator-edited (`omh model-chains provider subscription claude-code` adds the
`claude-code` entry when there is none; nothing else writes it). See `docs/FANOUT.md`
(Dispatch-model preference) for the schema and the `claude-code`/`codex`
behavior it fills the gap for; on `omh coding run` it sits below that
command's own `--model` flag and any routed handoff model, above only the
executor CLI's own default.

A fifth sibling, `~/.omh/routing/category-maestro.json`
(`omh_category_maestro/v1`), is the Maestro lane's own category dial — the
same category vocabulary as the mixture above, applied to the dispatched
`codex`/`claude-code` CLIs. `omh coding category-maestro show` prints the
effective category → model table (operator overrides marked, invalid pieces
named), `omh coding category-maestro set <profile> <category>
<model[:effort]>...` is the scriptable write,
`omh coding category-maestro clear` restores a built-in chain, and
`omh coding category-maestro interview` walks it guided. The file's
presence is the opt-in: machines without it keep byte-identical routes, and
routes resolved against it record `catalog_kind: "operator_category_config"`
plus the config fingerprint in the frozen contract. Catalogless profiles
(for example the `pi-family-runtime` profile and its host CLIs) are
deliberately not configured here — their categories resolve from the
locally-derived model catalog (that runtime's own config). See
`docs/FANOUT.md` (Category-maestro) for the full
rules.

A sixth sibling, `~/.omh/routing/identities.json`
(`omh_identity_profiles/v1`), lets you name your own *identity*: one prompt
paired with one ordered model chain. You write the file by hand; there is no
`omh` command that creates or edits it, and nothing infers an identity from
your request. Presence of the file is the opt-in. An absent, unreadable,
malformed, or future-`schema_version` file reads as absent and changes
nothing.

```json
{
  "schema_version": "omh_identity_profiles/v1",
  "identities": {
    "script-coding": {
      "prompt": "You write small, dependency-free scripts. Prefer the standard library.",
      "model_chain": [
        {"model_id": "deepseek-flash", "reasoning_effort": "high"},
        {"model_id": "glm-5.3"}
      ]
    }
  }
}
```

An identity name is `[a-z0-9_-]{1,64}`. `prompt` is non-empty and at most
4000 UTF-8 bytes. `model_chain` holds 1 to 8 entries; the first entry is the
selection and later entries are fallback candidates. Each entry takes only
`model_id` (a token with no whitespace and no leading `-`, at most 120
characters, and not a non-generative model) and an optional
`reasoning_effort` (at most 32 characters of `a-z`, `0-9`, `-`). Unknown
fields are rejected. Each identity is validated on its own: a broken one is
dropped (and named on stderr by `omh coding` commands) while the valid ones
keep working.

For agents and operators, DAG nodes select a built-in or custom definition with
`identity: builtin:name` or `identity: custom:name`. Define, repair and extend
use the same field. `role` still means build/baseline/verify/review, while
`category` describes work. Calls group by identity and each node's retry count;
default routes carry `action=set` and a zero-based `attempt`, while model_map
tasks carry matching options. A chain never falls back to an unrelated local
option on a `local: true` node. Missing, disabled or drifting selections fail
closed. The direct child's verified node/attempt binding wins over quoted
markers; its continuations retain it and grandchildren do not inherit it.
Selected identities require default or model_map routing; profile/unknown
backends, DAG external-owner exports and parent fallback after the child budget
is spent refuse the unsupported capability.
No-identity DAGs and external exports preserve their existing behavior.

Existing explicit selection adapters remain:

- **Prompt:** put `[omh-identity:script-coding]` in the request (or in a
  delegated child's goal). Without a structured DAG binding the first marker wins;
  the legacy unqualified marker names a custom identity. OMH adds the identity's
  prompt to that turn's OMH context. A marker quoted, relayed, or written by
  the host rather than typed by the person selects nothing, and an unknown
  name adds a warning that lists the available identities instead of
  falling back to another one.
- **Model, from the CLI:** `--identity script-coding` on
  `omh coding model-route`, `omh coding run`, and `omh coding delegate`, or
  an `identity` field on a `fanout prepare` unit, resolves the identity's
  chain head. The prepared route records `identity_id`, the identity
  fingerprint, and `catalog_kind: "user_identity_config"`, never the prompt.
  The `--identity` flag and the unit `identity` field carry model routing only;
  the prompt reaches a turn through the marker above.
- **Model, in Hermes-native delegation:** `omh_delegate_route` takes an
  `identity` argument. Under the `default` backend, `set` writes the chain
  head to the delegation route; under `model_map` it names the matching
  option and writes nothing; under `profile_routes` or an unknown backend
  it answers `not_applied`. An unknown identity answers `choice_required`.

Precedence for the model, highest first: an explicit model or effort
(`--model`, a unit `model`), then the identity's chain, then an explicit
category, role, depth or scale, then the built-in chain or the executor's
default. An `--identity` or unit `identity` the document does not hold
(a typo, or a profile dropped by validation) is refused with the available
names, the same way `omh_delegate_route` answers `choice_required`; it never
falls back to the executor's default model. The
vocabulary stays separate: a *role* (`[omh-role:name]`, `docs/ROLES.md`) is a
shipped specialist stance, a *category* is a work type with a model table,
and an *identity* is the common prompt definition, with model policy determined
by whether that definition configures a chain. CLI custom-identity adapters
continue to read the user's existing file.

This is prepared routing and prompt guidance, not observed execution: an
identity does not prove the named model ran, and a fallback is a candidate,
not a record of one used. With no structured selection or marker, routes and
prompts retain their legacy behavior. Built-in discovery does not require an
`identities.json` file. In CLI custom-identity contracts,
changing the file between `fanout prepare` and dispatch shows up as a
`config_fingerprint` mismatch rather than silently re-routing. Not included
in this version: an automatic identity selector or carrying one from an
unrelated session to the next; name it again
when you want it.

### Per-model reasoning efforts

`-`/`+` in the picker step the head model's effort along that model's ladder;
left/right still change the model. A model with a contract in
`src/coding/model_contracts.py`, by exact id, declared alias or dated snapshot,
gets the contract's ladder. `none` is on it only where the contract documents
turning thinking off, so models whose thinking is always on never list it.
On Hermes builds through v0.21.6, Haiku is sent neither thinking nor effort, so
`none` there runs the API default `medium`. A provider's mapping is not a rung:
DeepSeek maps `medium` and `xhigh` to `high`, so its ladder is
`none, low, high, max`.

A model with no contract and no user entry keeps the shared steps `low`,
`medium`, `high`, `xhigh`, marked `?` as ladder not known. `model-efforts.json`
is optional; it narrows or extends a ladder, and an empty list is the one way to
turn the keys off.

`~/.omh/routing/model-efforts.json` (`model_effort_options/v1`) sits beside
`model-chains.json`:

```json
{
  "schema_version": "model_effort_options/v1",
  "models": {
    "claude-haiku-5-5": {"efforts": ["low", "high"]},
    "my-custom-model": {"efforts": ["none", "max"]},
    "fixed-model": {"efforts": []}
  }
}
```

`efforts` is the complete list for that model, in any order. The key is the
chain alias or the wire id its `model-providers.json` route names, wire id
first; it is not the contract id, so an entry for `deepseek-v4.1-flash` does not
reach the `deepseek-flash` pointer. A rung outside `none, minimal, low, medium,
high, xhigh, max`, as well as `off` (write `none`), `auto`, a duplicate or an
unknown field, makes the whole document invalid. An invalid document is ignored
whole: the picker says so and keeps `-`/`+` off until it is fixed and the picker
reopened, and a model-only save still goes through, with a warning. The file is
user metadata, not proof that a provider accepts a rung, and it is per model id,
so a shared chain also feeding an external CLI lane is not checked against that
lane's own ladder.

Only a press is checked. Opening, cancelling or saving another row never
rewrites a stored value: an old `off`, a mapping alias or a value your list
removed stays stored and marked `!` until a press moves it. A head switch is not
checked either, but a `none` it carries onto a model whose route refuses it gets
`!` and a line saying so. Enter on a pressed value its head's list does not hold
keeps the picker open on that row with every edit intact; `-`/`+` or `d` fix it
and Enter saves. A save reads the file again, so a list edited while the picker
was open refuses a press it no longer allows, and writes nothing. Bare
`omh model-chains` and `/omh-model` share all of this; `show`, `set` and
`interview` do not check efforts against these lists.

### Reaching models through a provider

Chains name models the way a person says them (`glm-5.3`, `kimi-k3.1-pro`). A host
that reaches models through a provider usually needs two different values
instead: a provider id, and that provider's own model string, which is often
namespaced like `vendor/model-name`. Which provider serves which model, and
under what name, belongs to one account — so OMH ships no routes and hardcodes
no provider.

Which providers and subscriptions a machine holds is a third, separate
question. OMH finds the providers itself, as described below, and `omh setup`
does not ask. What you record with `omh model-chains provider` goes into
`~/.omh/routing/providers.json` (`provider_entitlements/v1`) and wins over what
OMH finds:

```json
{
  "schema_version": "provider_entitlements/v1",
  "providers": {"og": "gateway", "zai": "zai"},
  "subscription_clis": ["claude-code"]
}
```

OMH reads the providers
Hermes is already linked to and counts them on its own, the moment they are
linked: the ids under `providers` in `auth.json` and the `credential_pool`
entries Hermes itself counts (a `hermes auth` device-code or PKCE login, a
manual add, an `env:`-seeded row whose variable is still in `.env` — never a
credential borrowed from another CLI), every `providers.<id>` key and
`model.provider` in `config.yaml`, an installed model-provider plugin OMH
can place (see below), and the API-key variable NAMES Hermes' registry
lists, read from `$HERMES_HOME/.env`. A key exported only in a shell is not
counted (Hermes did not record it; `omh model-chains provider set` does).
Only ids, names, and a pool row's `source` label are read — never a token
or a key — and nothing is invoked. A registry id carries its
vendor family (`openai-codex`, `zai`, `kimi-coding`); an id OMH cannot place
is your own endpoint, and the block says where it points — a `base_url`
naming a vendor's documented API host (`openrouter.ai`, `api.deepseek.com`,
`api.z.ai`, …) carries that vendor's family, exact hosts only, so a private
relay of your own is never renamed after a vendor whose name happens to
appear in its URL — and anything else counts as a `gateway` unless the
`base_url` is a loopback address (LM Studio, a local Ollama), which is left
out entirely; a Hermes
provider whose models the catalog never describes (MiniMax, StepFun) is
ignored rather than guessed, and so is `CLAUDE_CODE_OAUTH_TOKEN`, which
Hermes' registry marks implicit. The recorded document sits on top: its kind
wins for an id both name, it is the only source of `subscription_clis`, and
`omh model-chains provider exclude <id>` writes a linked row to
`excluded_providers`, so it stops counting — the one way short of unlinking it
from Hermes. Beyond
that neither side removes the other's providers. `omh model-chains show`,
the CLI picker, and `/omh-model` list the providers counted, each with where
it was found (`login`, `config`, `plugin`, `env`, or `recorded`).

#### A Claude Pro/Max subscription through the DirectSDK plugin

`claude-subscription-directsdk` is the official Hermes model-provider plugin
from Nous Research
([hermes-official-plugins](https://github.com/NousResearch/hermes-official-plugins/tree/main/claude-subscription-directsdk)).
It runs Hermes turns on a Claude Pro/Max subscription through the official
Claude Code CLI, so the `claude` CLI must be installed and logged in.
Install it with Hermes:

```sh
hermes plugins install claude-subscription-directsdk
```

Its settings, such as its `extra_usage` policy, are in the plugin's own
README. Usage and billing belong to the plugin and your Claude account, not
to OMH.

OMH counts the installed plugin as an `anthropic` provider under the id
`claude-subscription-directsdk-experimental`, with the source `plugin`. It
finds the plugin the way Hermes does — in `$HERMES_HOME/plugins/model-providers/<dir>/`,
or cloned flat into `$HERMES_HOME/plugins/<dir>/` with a manifest declaring
`kind: model-provider` (only the flat layout needs it) — and reads only the
manifest's `name` and `kind`;
the plugin is never imported or called, and the Claude CLI login is never
read. Claude aliases then count as served and the chains reorder, and a
delegated Claude lane on a session whose provider cannot serve it is pinned
to the plugin. `omh model-chains show` lists it as
`claude-subscription-directsdk-experimental (plugin)`.

In chat, ask “Reconnect my Claude subscriptions and tell me how many are
signed in.” Specify the Hermes profile if it differs from the active one.
The agent checks that profile’s pool before suggesting a new login. The
following commands are for agents and operators using a DirectSDK version
that supports multiple logins.

```sh
hermes auth list claude-subscription-directsdk-experimental
hermes auth status claude-subscription-directsdk-experimental
hermes auth list claude-subscription-directsdk-experimental
```

A stale signed-out entry may return to rotation when `status` rechecks
Claude Code. This check may query usage. Keep the output private. Count
signed-in accounts separately from accounts waiting for a limit to reset.
A single plugin entry in `omh model-chains show` can serve multiple logins.

For a directory still signed out, sign in again in the same directory
using Claude Code on your own machine. For a missing account, use a
separate directory and add it once through the Hermes prompt. For example,
on macOS or Linux, to add a new work account, run these commands locally
and enter `~/.claude-work` at the second prompt.

```sh
CLAUDE_CONFIG_DIR=~/.claude-work claude auth login
hermes auth add claude-subscription-directsdk-experimental --label work
```

A nonempty pool replaces the usual Claude Code login for this profile.
Include the usual login in the pool if you want to keep using it.
Recheck status and the pool, then use `/model --refresh` in the session.
A restored login alone normally needs no restart. If updated plugin code
still needs loading, wait for work to finish before restarting the affected
gateway with permission. Reconnect and check the same profile again.

When another provider you hold also serves Claude — a Hermes Anthropic
login, an `ANTHROPIC_API_KEY`, a recorded `ccapi` — the automatic pin keeps
choosing that provider, as it did before the plugin was installed: OMH does
not pick between two billing paths on its own. To prefer the subscription:

- record only it: `omh model-chains provider set
  claude-subscription-directsdk-experimental anthropic`. When several
  providers could be pinned and exactly one of them is recorded, that one
  wins. The other provider must not be in the record as well
  (`omh model-chains provider clear <id>`);
- or route the alias to it in `~/.omh/routing/model-providers.json`, for
  example `"claude-opus-5-6": {"provider":
  "claude-subscription-directsdk-experimental", "model": "claude-opus-5-6"}`;
- or leave the other provider out: `omh model-chains provider exclude <id>`.

To stop OMH counting the plugin, add it to `plugins.disabled` in Hermes'
`config.yaml` or in Hermes' managed config (Hermes then stops loading it as
well), or run `omh model-chains provider exclude <id>`.

A private gateway is the case no host can answer. `omh setup` asks nothing
about providers, so recording what one serves is a command, for people and
install scripts alike:

```sh
omh model-chains provider set work-gateway openrouter   # record what it serves
omh model-chains provider exclude work-gateway          # do not route to it
omh model-chains provider clear work-gateway            # go back to detection
omh model-chains provider subscription claude-code      # you hold this plan (--remove undoes it)
```

It validates before it writes `providers.json`, refuses a kind outside the vocabulary by naming the accepted
values, refuses to overwrite a record it cannot read, and is idempotent — so
an install script can run it on every run. `omh model-chains show` says when
a machine's providers all resolve to nothing, and names this command as the
way out.

With linked providers found or that document present, every chain is
reordered so the entries such a provider can serve lead and the rest follow;
nothing is removed, so a wrong answer costs one rejected fall-through, never
a missing model. A gateway, `openrouter`, `opencode`, or `unknown` kind
serves every family; any other vendor kind serves only the models whose
editorial candidates name it; an explicit route in `model-providers.json`
decides before either. The same reordered chains feed `omh_delegate_route`,
the HUD labels, and `omh model-chains show`, which marks a reordered chain.
A confirmed Claude Code subscription is a Maestro-lane entitlement: its only
effect is seeding the Claude Code `--model` preference in
`dispatch-models.json` when none is set (Hermes spends a Claude
subscription's plan allowance only through the DirectSDK provider plugin,
which is counted under providers as above; Hermes' own Anthropic OAuth login
draws on extra-usage credits instead; a Codex login is spent by Hermes' own
`openai-codex` provider and is counted under providers the moment `hermes
auth` records it).

Supply wire-id routes in `~/.omh/routing/model-providers.json`
(`model_provider_routes/v1`), a sibling of the chain document:

```json
{
  "schema_version": "model_provider_routes/v1",
  "models": {
    "glm-5.3": {"provider": "my-gateway", "model": "z-ai/glm-5.3"},
    "kimi-k3.1-pro": {"provider": "my-gateway", "model": "moonshotai/kimi-k3.1-pro"}
  }
}
```

### Token prices

The cost figures OMH shows when a host records none are ballparks from a
shipped table, and what you actually pay is not: a gateway applies its own
markup, an enterprise contract is not the list price, a free tier bills
nothing, and vendors reprice. Put your own rates in
`~/.omh/routing/model-prices.json` (`model_price_overrides/v1`):

```json
{
  "schema_version": "model_price_overrides/v1",
  "models": {
    "claude-fable-5-2": {"input_per_mtok": 8.0, "output_per_mtok": 40.0},
    "grok-4.7": {"input_per_mtok": 2.0, "output_per_mtok": 6.0},
    "my-free-tier-model": {"input_per_mtok": 0, "output_per_mtok": 0}
  }
}
```

A model listed here uses your rate; a model not listed falls back to the
shipped ballpark, and a model neither prices reports no cost at all rather
than claiming it was free. `cache_read_ratio` is optional and defaults to the
shipped ratio for that model. Zero is a real rate, not an absent one, so a
free tier can say so. Validation is strict and atomic, like its siblings: an
invalid document is ignored whole rather than half-applied.

A recorded cost from the host is never replaced by any of this — overrides
only reach the approximation that fires when nothing was recorded, and an
approximated figure still renders with its `~` marker. A row whose figure
came from your own rate is marked `cost_override` beside `cost_approximate`,
so a number you chose can be told apart from our shipped ballpark.

"Nothing was recorded" covers two shapes, both of them the host declining to
state a cost: no cost provenance at all, and Hermes' own `unknown` status,
which it stamps whenever its pricing produced no amount
(`agent/usage_pricing.py:549`, persisted into the usage table by
`agent/turn_usage.py:236,257`). Every child served through a custom gateway
provider carries that status, because Hermes prices only the routes it has
rates for. A row where the host did record an outcome — `included`, a billed
zero, any word it chose — keeps that figure untouched, and in a session whose
rows mix the two the recorded outcome is what the row reports. When the model
has no rate on either side, the row keeps rendering `$0.0000 (unknown)` rather
than gaining a figure OMH cannot support.

Every shipped rate carries the vendor page it was read from and the month, so
a reader can tell a current price from one that drifted.

A dispatch that inherits its provider is checked before the route is written:
if the session's own provider cannot serve the model being pinned — the
catalog records which provider families serve each model — the route is
refused, naming the inherited provider and which of your recorded or linked
providers could serve it instead. The check only refuses what is known
wrong. A provider neither recorded nor linked, a model the catalog never
described, and a multi-vendor relay (which serves every family) all leave
the answer unknown, and unknown dispatches unchanged.

A relay stops being unknown when its `providers.<name>` block in
`config.yaml` lists models: Hermes reads that same `models:` list to find
the block serving a model, so a block that lists models and omits this one
cannot serve it. A session on `custom:<name>` is the same provider as the
`<name>` OMH records, whichever spelling either side uses. When the
inherited provider cannot serve the model and exactly one provider you
configured is known to serve it (a vendor family the catalog names, never
a relay), the route pins that provider instead of refusing, on `set` and on
`fallback` alike, and its result carries `provider_pinned` naming both the
inherited and the pinned provider. With none or several such providers the
route is refused as before, and the providers it names leave out any listed
block that does not list the model.

A route is also refused when Hermes would not send the child where the route
says. OMH reads `config.yaml` and Hermes' managed config
(`$HERMES_MANAGED_DIR/config.yaml`, otherwise `/etc/hermes/config.yaml`),
which Hermes applies over it. It refuses in these cases:

- `delegation.base_url` is set and the route names a provider. Hermes'
  `delegate_task` then builds the child against that endpoint, with
  `delegation.api_key` (or the parent session's key) and `delegation.api_mode`
  (or a mode it detects from the URL), and takes only request overrides from
  `delegation.provider`. Two kinds of route still write. One is a provider
  Hermes resolves through its own SDK: `bedrock`, `vertex`, `google`,
  `google-genai`. The other is an endpoint Hermes itself names as the routed
  provider, when `delegation.api_key` is set: `https://api.anthropic.com` for
  `anthropic`, the Codex backend for `openai-codex`, and any other URL for
  `custom`. Without that key, the parent session's key goes to the endpoint,
  unless a credential pool for that provider serves it.
- The route names no provider, but `delegation.base_url` is set and the file's
  `delegation.provider` is one of those SDK providers. Writing the route
  removes that provider, so the child would move to the endpoint. Otherwise a
  route that names no provider writes: the child runs that model on
  `delegation.base_url`, which is the endpoint the person configured. The
  `status` action names it under `child_endpoint`: the file it comes from,
  its host and port, and the provider Hermes names the child.
- `model.base_url` is on a host other than openrouter.ai, anthropic.com and
  openai.com (or their subdomains), and `model.provider` is unset or `auto`.
  Hermes then sends an explicit delegation provider through its local-endpoint
  fallback, which resolves it as OpenRouter, or as the custom endpoint for a
  custom alias. `model.base_url` here is what Hermes reads after it moves a
  root `base_url`, a root `api_base` or a `model.api_base` into it, in that
  order, when the key is empty. A managed value replaces the person's value
  one key at a time, even an empty one. Some providers reach the same place
  with or without that fallback, so they still route: `openrouter`, `custom`,
  `moa`, `azure-foundry` and the Vertex names. `openai` is refused, because
  Hermes v0.21.1 to v0.21.3 send it through the fallback. A `model` section
  OMH cannot read safely counts as having that shape.
- The managed config sets `delegation.model`, `delegation.provider` or
  `delegation.reasoning_effort`, or gives `delegation` one value that is not
  null. Hermes would apply those values over the route, and a single value
  replaces the whole section.
- OMH cannot read one of the two files safely. That covers a repeated key
  (Hermes' loader rejects one), a merge key, a value continued past its line,
  and a block, tagged, escaped or `${VAR}` value. A `model:` or `delegation:`
  whose whole value sits on its line counts too when it is an anchor, a tag
  or a `${VAR}`. OMH reads a one-line flow mapping there
  (`model: {default: llama3, base_url: ...}`, the shape Hermes keeps when it
  saves such a section). That mapping is unreadable when it has a comment, a
  `?`, a repeated key, or a `key:` with no space after the colon. In the
  `delegation` section it also covers any line that is not a plain
  `key: value`, a comment, or a nested line under a key with no value. A
  value Hermes reads as unset (`''`, `~`, `null`, `false`, `no`, `off`, zero)
  counts as unset. For `model.provider` that holds only up to Hermes v0.21.3:
  from v0.21.4 Hermes keeps `false`, `no`, `off` and zero there as their text
  (`False`, `0`, `0.0`), a set provider, and the local-endpoint fallback above
  no longer applies. OMH still counts them as unset and refuses, which is
  what the older versions need. `''`, `~` and `null` read as unset on every
  supported Hermes. A spelling Hermes versions read differently is
  undecidable, like a value OMH cannot read: Hermes 0.21 reads `n` and `0e0`
  as text, and later versions read them as false and zero.
- `config.yaml` gives an alias (`*name`), `<<`, or a tag Hermes' loader
  cannot build (`!!merge`, a local `!name`, a verbatim `!<...>`; it builds
  `!!str`, `!!int`, `!!map` and the other standard tags) as a value in the
  `model` or `delegation` section, on its header line, on a nested line or
  inside a flow collection, or in a root `base_url`, `api_base` or
  `provider`. Hermes' loader fails on each of them, then uses its last good
  copy of the file, so every route is refused here, with or without a
  provider. OMH does not follow anchors, so it
  refuses a defined alias too. In the managed config the same values make
  their section unreadable and refuse as above: Hermes skips a managed file
  it cannot load, but OMH cannot tell that file from one whose aliases are
  defined.

Each refusal names the keys to change and changes none of them, in either
file. Restoring the person's own values is never refused.

An alias listed here dispatches as that provider's model; an alias not listed
dispatches unchanged with no provider, which is what a direct-billing host
wants — the file is optional and absent by default. A `provider` passed
explicitly with its wire `model` to `omh_delegate_route` outranks any stored
route. Provider and model change atomically; partial pairs and providerless
wire-shaped models fail before Hermes config is mutated. Fallback translates
an active exact provider/wire pair back to one alias. With no category passed,
it uses the one the conversation's own route was set under, and refuses when
the alias is not in that chain; with neither, it requires the category when
that alias has multiple chain origins. Validation is strict, token-only,
and atomic: an invalid file is reported by `action=status` and blocks set or
fallback rather than silently inheriting a parent provider.

`action=status` and fallback results expose the complete
`alias`/`provider`/`model`/`reasoning_effort` shape. HUD rows use the same
configured mapping for labeling and mark the provider source as
`model_provider_routes`; that configured metadata is not provider execution
or credential evidence.

The X/Grok row is a static, editable affinity for work explicitly declaring X
platform data. It is not a measured capability, performance, or availability
claim, never removes another candidate, and never overrides an explicit user
choice. CCAPI for Claude is preferred provider-family metadata only. It is
not a bundled or probed integration and is considered only when the user
declares the corresponding local route active. OMH never copies its tokens or
keys.

Agents and maintainers can replace named chains with a secret-free
`model_recommendation_overrides/v2` JSON file. Only the existing category,
`main` role, `x_platform_data` domain, and shared `last_resort.any` keys are
accepted; named chains replace rather than merge with shipped order. Legacy v1
documents remain accepted but cannot define `last_resort`. For example:

```json
{
  "schema_version": "model_recommendation_overrides/v2",
  "categories": {
    "deep": [
      {
        "model_alias": "kimi-k3.1-pro",
        "model_family": "kimi",
        "preferred_provider_families": ["kimi-coding"],
        "reasoning_effort": "high",
        "reasoning": "Local editorial choice for this installation."
      }
    ]
  },
  "last_resort": {
    "any": [
      {
        "model_alias": "claude-opus-5-6",
        "model_family": "claude",
        "preferred_provider_families": ["anthropic"],
        "reasoning": "Local final metadata selection."
      }
    ]
  }
}
```

The agent/maintainer routing preview accepts it with
`omh coding model-route --executor hermes --from-inventory --recommendations
/path/to/overrides.json --json`. Override files cannot carry credential,
secret, token, password, or provider-configuration fields.

### Hermes-native and Maestro ownership

Hermes-native routing resolves a reviewed alias/provider/model binding and
keeps native skill, Kanban, and `delegate_task` execution in Hermes. It does
not cross Maestro.

Maestro is the external handoff boundary for Codex, Claude Code, the pi-family
runtime, OMC, OMX, and generic profiles. It projects an ordered eligible recommendation chain,
coordinates existing prepared handoff/status adapters, and rejects Hermes as an
external profile. Maestro does not execute work, write Hermes aliases, own
credentials, or convert a prepared handoff into observed evidence. External
owner observations must still be recorded by the selected executor or wrapper.

For offline diagnosis, agents and maintainers can run:

```sh
omh coding model-routing status
omh coding model-routing status --json
```

The report separates confirmed models from discovered-only metadata, Hermes
aliases from Maestro category readiness, and the stored coding-owner choices
from both. Its missing recommendation heads are advisory. A stored choice
selects no owner: a coding-owner choice counts only for the request it was made
in, so the router asks again unless the request names an owner or the setup
profile holds one. To clear one route's stored choices, an agent/maintainer may
run `omh coding model-routing reset --route-family <id>`; this does not alter
aliases, recommendations, providers, or credentials.

### External coding CLI handoff (claude-code / codex)

**Audience: agents and maintainers.** Normal users describe the goal to
Hermes in chat; the commands below are the backend surface that lets Hermes
(or an operator) discover and configure the Maestro external-handoff stack for
Claude Code and Codex. Discovery and configuration here are read-only and
never spend a token; the one exception is the readiness probe in step 2,
which runs a bounded no-op call against the CLI itself to earn the word
"observed." Order follows `EXTERNAL_CLI_PROFILES` in
`src/coding/executors.py`: claude-code first, then codex — neither is the
implicit default.

1. **Install and authenticate the CLI yourself.** OMH does not install, log
   in, or hold credentials for either CLI — that stays each CLI's own
   installer and login flow, run once outside OMH.
2. **Verify with a readiness probe, not a file check.**
   ```sh
   omh coding executor-readiness --executor claude-code
   omh coding executor-readiness --executor codex
   ```
   This is the honest evidence boundary the router itself holds
   (`READINESS_EVIDENCE_RULE`): *"A binary on PATH and an auth file are not
   run evidence."* A binary on `PATH` plus a local auth/config marker is
   `prepared`, not `observed` — the probe actually invokes the CLI (a
   `--version` or no-op call) and reads its configured model before calling it
   ready. Treat a `prepared`-only result as not yet ready.
3. **Optional: route per work category.** The Maestro lane resolves each
   unit's model from a category → model table (`ultrabrain`, `deep`, `quick`,
   `writing`, ...). Override it per profile with
   `omh coding category-maestro set codex ultrabrain gpt-6.2-sol:xhigh`, walk
   it guided with `omh coding category-maestro interview`, and inspect the effective table with
   `omh coding category-maestro show`. A unit declares its category
   (`omh coding run --category <c>`, or a `category` field on a fanout unit);
   an explicit `--model` always wins. See `docs/FANOUT.md`
   (Category-maestro).
4. **Optional: set a dispatch-model preference.** `omh coding fanout
   dispatch` spawns each CLI headlessly and falls back to a `--model` value
   only when a unit's prepared handoff routed no model at all. That fallback
   lives at `~/.omh/routing/dispatch-models.json` — given a
   `"claude-code": "claude-opus-5-6"` entry by
   `omh model-chains provider subscription claude-code` when no entry exists (the head
   of the Maestro lane's Claude chain, a pinned id since 2026-10-13),
   otherwise operator-edited —
   (`omh_dispatch_model_preferences/v1`, a `profiles` map from owner to model
   string, e.g. `{"schema_version": "omh_dispatch_model_preferences/v1",
   "profiles": {"claude-code": "opus"}}`). Neither profile ships a shipped
   default; `"opus"` is documented here as the alias to use when the account
   does not serve the pinned `claude-opus-5-6` id the command writes, or when
   the entry should follow whichever Opus the client recommends. Claude Code
   resolves that alias to the provider's recommended Opus. Use
   [Claude Code v2.1.354 or later](https://code.claude.com/docs/en/model-config)
   for Opus 5.6 and Sonnet 5.6. A one-off
   run can skip this file entirely with `omh coding run --model <id>`, which
   always outranks it. See `docs/FANOUT.md` (Dispatch-model preference) for
   the full schema.
5. **Check what the CLI's own skills contribute to a handoff prompt.**
   ```sh
   omh coding executor-skills --profile claude-code
   omh coding executor-skills --profile codex
   ```
   Read-only and metadata-only: it reports the profile's locally *declared*
   skills (name, invocation string, role) that the Maestro lane arranges into
   a composed prompt — a discovered `SKILL.md` is evidence the file exists,
   never evidence the receiving agent loads or honors it.
6. **Know where routing sends the delegation intent.** Once a coding-owner
   choice for a run is explicit, the handoff is composed by the `ulw-maestro`
   skill — the skill-facing surface of the Maestro lane
   (`src/coding/maestro/`) described under "Hermes-native and Maestro
   ownership" above. `omh coding capability-snapshot` freezes the per-owner
   evidence a fanout dispatch requires before it will run, and `omh coding
   fanout dispatch` remains the one sanctioned execution surface: explicit
   per invocation, local-only, and it never merges (see Fanout: Parallel
   Split, Dispatch Bridge, and Merge Contract in `docs/FANOUT.md`).
   `omh_delegate_route`'s `~/.omh/routing/route-provenance.json` records only
   prepared routes, never dispatch or execution evidence.

## Windows

OMH runs natively on Windows. The full test suite is an enforcing CI gate on
`windows-latest`, not a smoke subset, so the library itself is held to the same
standard as macOS and Linux. What follows is the install path, the config-home
answer, and the capability boundary.

### Install

```powershell
irm https://omher.app/install.ps1 | iex
# same as: irm https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.ps1 | iex
omh setup
omh doctor
```

`install.ps1` is the PowerShell counterpart of `install.sh`. It reads the same
`OMH_*` environment contract, resolves the package source the same way, and
hands `omh setup` the same arguments. It requires Windows PowerShell 5.1
(shipped with Windows 10 and 11) or newer.

If you would rather not pipe a remote script into `iex`, the manual path is
equivalent — this is what the installer automates:

```powershell
py -m venv $env:LOCALAPPDATA\omh\venv
& $env:LOCALAPPDATA\omh\venv\Scripts\python.exe -m pip install --upgrade `
    https://github.com/rlaope/oh-my-hermes/releases/download/v<version>/oh_my_hermes-<version>-py3-none-any.whl
& $env:LOCALAPPDATA\omh\venv\Scripts\omh.exe setup
```

The installer resolves `<version>` for you from the `releases/latest` redirect.
Doing it by hand means naming the release you want.

Where it differs from `install.sh`, it differs because the platform does, or
because the two searches look in different places:

| Behavior | POSIX | Windows |
| --- | --- | --- |
| Default venv | `~/.local/share/omh/venv` | `%LOCALAPPDATA%\omh\venv` |
| Default command dir | `~/.local/bin` | `%LOCALAPPDATA%\omh\bin` |
| How `omh` is exposed | symlink | `omh.cmd` shim (a symlink needs Developer Mode or elevation) |
| PATH | hint printed | appended to the user PATH; set `OMH_ADD_TO_PATH=0` for hint-only |
| Python search | `python3`, `python3.14` to `python3.11`, `python`, then the Homebrew, python.org, pyenv, and uv interpreter directories | `py`, `python`, `python3` |
| uv's interpreters | found by that directory scan, before any download | listed through `uv python list` only after `uv python install` ran |

`OMH_ADD_TO_PATH` is the one option `install.ps1` adds. On POSIX,
`~/.local/bin` is a convention most shells already carry on `PATH`, so
`install.sh` only prints a hint. Windows has no equivalent convention, so a
hint-only installer would leave every user with a command they cannot run. The
change is user-scope, additive, announced in the installer output, and
reversible.

Installer step labels are English on Windows even when `OMH_LANG` is set.
`OMH_LANG` is still validated and still forwarded to `omh setup` as
`--language`, so the localized surface that carries real content stays
localized. `install.ps1` is kept pure ASCII because Windows PowerShell 5.1
decodes a BOM-less script as the system ANSI code page and would render
localized labels as mojibake.

### Which config home OMH targets

`~/.hermes` and `~/.omh` are expanded by Python, and Python's
`ntpath.expanduser` resolves `~` from `%USERPROFILE%` — it **ignores `HOME`** on
native Windows:

| Environment | Hermes home | OMH home |
| --- | --- | --- |
| Native Windows | `C:\Users\<you>\.hermes` | `C:\Users\<you>\.omh` |
| WSL | `/home/<you>/.hermes` | `/home/<you>/.omh` |

These are two separate stores on two separate filesystems. Installing under WSL
does not give native Windows Hermes an OMH pack, and vice versa. Setting `HOME`
in a PowerShell profile — a common carryover habit from WSL — has no effect on
where OMH looks; use `HERMES_HOME` and `OMH_HOME` to override, which are honored
identically on every platform.

To see which store a given shell is actually talking to, `omh doctor` prints the
config file it checked as `hermes_config: <hermes home>\config.yaml`. Operators
who want the home on its own line can use the agent-facing `omh probe`, which
reports `Hermes home:` directly.

### POSIX-only surfaces

No skill is POSIX-only. Every skill in the catalog is guidance plus `omh`
commands, which behave identically in PowerShell and in `sh`.

What is POSIX-only is a set of storage and locking primitives. These surfaces
**fail closed** — they refuse rather than weaken their guarantee — because they
exist to make a safety claim that Windows cannot back:

| Surface | Requires | On Windows |
| --- | --- | --- |
| Domain intelligence store (`omh memory domain-status`, `domain-capture`, …) | `O_NOFOLLOW`, `O_DIRECTORY`, dirfd opens, `fcntl` locks | Refuses with an explicit error |
| Domain context attachment in `omh chat route` | same | Routing works; the expert question is not attached |
| Prompt compatibility audit (`omh ops prompt-compatibility-audit`) | dirfd-anchored traversal | Refuses to read prompt sources |
| Plugin static risk audit (`omh ops plugin-risk-audit`) | dirfd-anchored traversal | Refuses to scan plugin source |
| Cross-harness benchmark sandbox | Linux `bwrap` process confinement | Reports `unsupported`; no real runs |
| `0600` / `0700` artifact permissions | POSIX mode bits | `chmod` is close to a no-op on NTFS; private artifacts are not enforced private |
| macOS menu bar helper | Darwin + `swiftc` | Skipped, and says so |

Generic record locking is **not** on that list: `local_store` uses
`msvcrt.locking` on Windows, so shared-record updates get a real OS lock with
the same guarantees as POSIX. See
[Architecture](ARCHITECTURE.md) for the locking model.

## What Setup Changes

OMH's setup footprint is intentionally bounded:

- It installs managed Hermes-visible skills and records local status contracts.
- It can repair or reapply managed `skills.external_dirs` when a Hermes
  profile drifts.
- It refreshes the same registration in the Hermes bot profiles where OMH is
  on, and leaves every other profile as it is. See
  [Bot Profiles](#bot-profiles).
- It enables the managed `omh` plugin. On the first setup of a home it also
  selects the OMH memory provider when that slot is free; a provider you chose
  or emptied is never changed after that, unless you pass `--memory-mode`.
- It writes no display key and installs nothing into Hermes' terminal: bare
  `hermes` is stock Hermes, and bare `omh` opens the OMH TUI. An install made
  by an earlier version, which wrote `display.interface`, `display.skin` and
  `display.sections` and installed a status widget and skin files, is migrated
  once per config by the next `omh setup` or `omh update`, in the primary home
  and in the bot profiles where OMH is on: see
  [Returning `hermes` to stock Hermes](#returning-hermes-to-stock-hermes).
  `--no-omh-tui` is accepted and does nothing; setup and update ask no
  display question.
- It adds `auxiliary.compression.fallback_chain` when the config pins
  compression to a single provider and already lists other fallback providers.
  Without a compression fallback, one unreachable endpoint leaves a session
  unable to compress and unable to fall back — an unrecoverable
  `Cannot compress further` loop. The chain is derived only from providers the
  user already configured; an existing user-authored `fallback_chain` is never
  overwritten, and no endpoint is invented. See `examples/hermes-config.yaml`.
- It keeps CLI output available for setup, doctor, update, and wrapper
  backends.
- It does not patch Hermes core, run hidden coding work, or turn a prepared
  handoff into observed execution.

The top-level `changed` value in `omh setup --json` is an aggregate: it is true
when any managed setup field changes, including skill registration, compression
fallbacks, plugin enablement, the display release, or memory-provider
selection. Model-alias writes remain a separate preview-and-approval step.

For normal managed refresh, `omh update --json` emits exactly one final JSON
document after plugin, registration and profile processing, preserving existing
install fields. Inspect `hermes_profiles` for `refreshed`, `host_managed`,
`off`, `unreadable` and `failed` rows, not just installed skills.
An unreadable/invalid-UTF-8 or protected profile is named as failed; later healthy
profiles still synchronize, without rewriting the unreadable config. A required
refresh failure produces `status: partial`, `failures`, `exit_code: 1` and a
nonzero process exit; the human summary names the failure rather than claiming
completion. Repair the named profile's permissions/config or review protected
local edits before retrying; never discard them merely to make a status green.

For the primary plugin only, `update --dry-run` can return a successful plan
with `plugin_bundle.status: would_refuse`, `applied: false`, and a `reason`
when a readable, structurally valid OMH manifest confirms dirty managed files
or unknown private entries. This is not an applied refresh: it writes nothing,
and an actual refused update remains partial/nonzero. Missing, unreadable or
malformed manifest inventories and real inspection/config errors are not
protected-only plans; required child-profile failures still make dry-run
partial/nonzero. Hermes-owned plugins remain host-managed, even with `--force`.

Explicit `--source` / `--from-skills-dir` updates remain workflow-content-only:
no command-package replacement, plugin refresh or Hermes registration/profile
sync is implied. Optional menubar handling is not required-profile success.

### Returning hermes to stock Hermes

Earlier versions made bare `hermes` look like OMH: setup and update wrote
`display.interface: tui`, an OMH skin in `display.skin` and collapsed
`display.sections`, and installed the OMH status widget
(`tui-widgets/omh-status.mjs`) and the four skin files (`skins/omh*.yaml`)
into the Hermes home. The next `omh setup` or `omh update` takes that back,
in the same config write that carries the registration forward, once per
Hermes home (the primary and every bot profile), with the rules uninstall
uses:

| Case | Before | After |
| --- | --- | --- |
| A display key OMH's record says it wrote, unchanged since | `display.interface: tui`, `display.skin: omh`, `display.sections.*: collapsed` | removed |
| A value consent replaced | you had `display.interface: cli`, OMH wrote `tui` | `cli` put back |
| A recorded value you changed since | `display.interface: cli` after OMH wrote `tui`; `tools: expanded` | kept |
| An OMH skin, with or without a record (`omh theme use` set one without one) | `display.skin: omh-crimson` | `crimson` saved to `<omh_home>/tui/theme.json` (unless a theme is already saved there, which the output then names), then the key removed |
| The default skin, with or without a record | `display.skin: omh` | removed; no theme is saved: an empty store opens with the same sky, and a saved one would beat a theme a bot profile sharing the store picked |
| A display key with no record (an install older than the record) | `display.interface: tui`, collapsed sections | kept: nothing says OMH wrote them |
| Your own skin | `display.skin: ares` | kept |
| A key OMH's record names, or a skin no record names with a value that reads as an OMH name (any of its values, when it is set twice), in a YAML shape the editor does not handle (a quoted key or an anchor anywhere in the file, a flow or duplicate `display`, a dotted key, a key set twice, a tag, a BOM, including one right before a first-line `display:`). A key OMH's record names that is set twice never reads as yours: the reader takes the first value, and Hermes may resolve another | `display.skin: !!str omh-crimson` with a record; `display.skin: omh-crimson` beside a quoted key; `skin: ares` then `skin: omh-crimson` | left as it is and named in the output; the release is not recorded, so the next setup or update tries again |
| Any other value in such a shape: no record names it, and no value of it reads as an OMH skin name, including an OMH name the reader cannot see (a flow `display`, a tag or anchor on the value) | `display: {skin: mytheme}`; `display: {skin: omh-crimson}` with no record | kept, and the release is recorded; while the value cannot be read, no theme is carried and every OMH skin file stays, and the output does not say bare `hermes` opens stock Hermes |
| A `display:` or `display.sections:` OMH created | emptied by the release | removed |
| The status widget OMH installed | `omh-status.mjs` and its manifest | removed (a manifest left without its widget goes too) |
| A widget the manifest cannot vouch for, or a symlinked `tui-widgets/` or `skins/` holding an OMH file | — | kept, named once, in the output of the pass that records the release |
| A symlinked `tui-widgets/` or `skins/` with no file under an OMH name (a dotfiles directory) | — | untouched, nothing printed |
| Skin files OMH installed (by manifest, or byte-identical to the shipped file) | `omh*.yaml` and the manifest | removed, except the one `display.skin` still names, or every one while that value cannot be read (a flow, duplicate or dotted `display`, a second `skin` in the block, a tag or anchor on the value); a quoted key, an anchor or a BOM elsewhere in the file does not stop the read |
| A skin file you edited | — | kept with its manifest record, named once, in the output of the pass that records the release |
| Everything else OMH writes: skills, `plugins.enabled`, `memory.provider`, compression, `settings.omh_home` | — | untouched |

The theme for a bot profile whose `plugins.entries.omh.settings.omh_home`
names its own store is saved there; one that names none shares the primary
home's store. A profile that names its store only in its `.env` (`OMH_HOME`),
or in a setting shape OMH's reader refuses (a flow `entries: {omh: ...}`, a
`<<:` merge key, a tab), gets none carried. That includes a profile whose
`.env` named a store after setup wrote the primary's into its setting: the
same pass takes that setting back. OMH reads the names in a `.env`,
never the values, so it cannot tell which store that is, and the output
gives the `omh --omh-home <that home> theme use <name>` that saves it there. One
store holds one theme, so the first home on the run that
carries one keeps it (the primary goes first) and the output names any
other home's skin it did not carry. When the theme cannot be saved (the
store is not writable), that home's release waits: its display keys and
files stay, the output says why, and the next setup or update tries again,
while the rest of the pass, registration included, lands as usual.

It happens once, on the first pass that leaves no key in a shape the editor
refused. That pass records `display_released_at` beside the write record in
`$OMH_HOME/runtime/state.json`, and from then on no display value
in that config is read as OMH's: a skin you pick for Hermes later, OMH
palette or not, stays through every update, and uninstall leaves it too.
So does a skin file you put back for it: after the release, setup, update
and uninstall count a skin file as OMH's only by the manifest record the
release left, so a copy of a shipped file is yours.
The pass that does something says so, per home:

```text
  Hermes display: bare `hermes` opens stock Hermes; bare `omh` opens the OMH TUI.
    released display.interface, display.sections, display.skin
    removed the OMH status widget, omh.yaml, omh-amber.yaml, omh-crimson.yaml, omh-mono.yaml
    saved OMH theme crimson for the OMH TUI; `omh theme use <name>` changes it
```

While an OMH skin file stays because `display.skin` names it, or may name
it, the first line says that instead of naming stock Hermes.
`--dry-run` previews it and writes nothing. A home that is not registered
(one `--skip-apply` left that way, or a home or bot profile that opted out
with `omh uninstall --registration-only`) keeps its config as it is, since
registering is what carries the release. In the primary home `omh update`
still removes the widget and the skin files its manifest records there,
keeping the skin its config names, and `omh setup` registers it again and
runs the release in the same write. Such a bot profile keeps its files too,
until `omh apply --profile <name>` or an uninstall.

### TUI Themes

OMH ships six palettes for the OMH TUI. They are part of the package, so
switching is instant and offline, and nothing is installed into Hermes.

| Theme | Skin name | Look |
| --- | --- | --- |
| `sky` | `omh` | Sky turquoise on deep teal. The default. |
| `amber` | `omh-amber` | Amber gold on deep bronze. |
| `crimson` | `omh-crimson` | Ember red-orange on deep crimson. |
| `mono` | `omh-mono` | Neutral grayscale with white accents. |
| `kanagawa` | `omh-kanagawa` | Kanagawa Wave: indigo, warm ivory, muted blue and violet. |
| `desktop` | `omh-desktop` | Hermes Desktop: white and electric blue on deep navy. |

```sh
omh theme                    # arrow-key picker with a live colour preview
omh theme list               # plain listing, always (the scriptable surface)
omh theme use crimson        # select one directly (also accepts omh-crimson)
omh theme use crimson --dry-run
omh theme status             # the active theme, which source decided it, and where it is saved
omh theme wallpaper off      # the living wallpaper off in every later OMH TUI session (on, or alone to show it)
omh theme update-check off   # no once-a-day ask of npm for a newer release (on, or alone to show it)
omh theme runtime shared     # open sessions on the bots' gateway instead of the TUI's own runtime (own, the default; alone to show it)
omh theme suggest on         # opt-in next-prompt ghost text in the OMH TUI, Tab fills it (off, the default; hermes, state; alone to show it)
```

Bare `omh theme` opens a picker: up/down arrows (or `j`/`k`) move the cursor,
each theme paints a sample of its own palette as you pass over it, Enter
saves the highlighted theme, and `q`, Escape, or Ctrl-C cancels without
saving anything. It needs a terminal on both ends — with `--json`, a pipe,
`TERM=dumb`, `OMH_NO_TUI=1`, or on Windows (no `termios`), bare `omh theme`
prints the same plain listing `omh theme list` prints. `NO_COLOR` keeps the
picker but drops every escape sequence, naming the hex values as text instead.

Rules worth knowing:

- **The choice lives under the OMH home.** `omh theme use` writes
  `<omh_home>/tui/theme.json` and nothing else; it never touches Hermes'
  config or the Hermes home. A bot profile whose
  `plugins.entries.omh.settings.omh_home` names its own store keeps its own
  theme there: `omh --hermes-home ~/.hermes/profiles/<name> theme use mono`.
- **The OMH TUI reads it when it opens,** in this order: the saved theme;
  else an OMH palette Hermes' `display.skin` names (an install the release
  above has not reached yet, or a palette you picked for Hermes yourself);
  else `sky`. `omh theme status` says which of the three decided, and the
  `omh model-chains` picker paints with the same theme. `/theme <name>`
  inside the OMH TUI switches the open session only; `omh theme use` keeps
  it. The palette is measured against the terminal's background as the
  session opens, and `/theme auto|light|dark` chooses that background for
  the open session (see [The OMH TUI](#the-omh-tui)).
- **The launch look is saved in the same record.** `/theme` in the OMH TUI
  writes `launch` beside `theme` in `<omh_home>/tui/theme.json`, and
  `/wallpaper` or `omh theme wallpaper` writes `wallpaper` there, and `omh theme update-check`
  writes `update_check`, and `omh theme suggest` writes `suggest`; each write
  keeps the others.
- **The next-prompt suggestion is opt-in and off by default.** `omh theme
  suggest on` (the same as `hermes`) asks Hermes, in one instruction on each
  OMH TUI turn, to end its reply with a fenced `omh-next` block holding one
  next prompt in your language; when the block ends the reply, as asked, OMH
  strips it before the reply is kept or shown, so the transcript, an export,
  memory and summaries read the reply without it. A block followed by more
  text is left as reply text. It costs a few output tokens per turn. Without a block, the suggestion comes
  from OMH's own state (the session's DAG run, then its plan's next item).
  `omh theme suggest state` uses OMH's state only, with no instruction and no
  token: use it on a sensitive or local-only setup. After a reply the empty
  composer shows the suggestion as ghost text: Tab (or Right) fills the
  composer, Esc or any other key drops it, and Enter stays yours: nothing is
  sent for you. `OMH_SUGGEST=1|state|0` overrides the saved choice for the
  OMH TUI in one terminal only: the OMH plugin inside Hermes reads the saved
  choice alone, so `OMH_SUGGEST=0` does not stop Hermes from being asked for
  the block when the saved choice is `hermes`. Hermes' own `hermes --tui`
  reports the same platform as the OMH TUI and is asked too. A suggestion that
  starts with `/` or `!` is dropped, so Tab never fills a command or a shell
  line. An older OMH that writes `<omh_home>/tui/theme.json` drops `suggest`,
  which turns the suggestion back off.
- **Bare `hermes` keeps its own skin.** `display.skin` is yours; OMH reads it
  only for the fallback above and never writes it.

## Bot Profiles

Hermes bot profiles (`hermes profile create`, Desktop bot chats) are fully
independent Hermes homes under `~/.hermes/profiles/<name>` — each with its own
`config.yaml`, skills resolution, and plugin directory — and you decide for
each one whether OMH is on:

- `omh apply --profile <name>` turns OMH on in one profile. Nothing else does,
  except omher's New bot, which runs that command for the bot you just made.
- `omh setup` and `omh update` refresh the profiles where OMH is on: the
  plugin bundle, under the same manifest-checked refusals the primary home
  gets, and the same display release
  ([Returning `hermes` to stock Hermes](#returning-hermes-to-stock-hermes)).
- Every other profile stays byte for byte as it is, and setup and update name
  those profiles and the command in one line.

OMH is on in a home when its plugin folder is there, `omh` is in
`plugins.enabled` and not in `plugins.disabled`, and the config registers an
OMH skills folder. Take away any of the three, with `hermes plugins disable
omh` or by hand, and OMH stays off there until you ask for it again. The
primary home follows the same rule for `omh update`, which then says how to
turn it on. `omh setup` is asking for OMH in the primary home, unless
`plugins.disabled` names `omh`: then setup leaves that home as it is too.

OMH reads `config.yaml` without a YAML parser. Comments, quotes, any indent
and one-line `[a, b]` or `{key: [a]}` values read as Hermes reads them. Where
`plugins` or `skills` uses an alias, a merge key, an anchor on the section or
a bracketed value over several lines, or the file holds more than one YAML
document, OMH cannot tell whether it is on: it changes nothing in that home
(status `unreadable`), and setup and update say so and what to do, on a line
of its own. `omh setup` on such a primary home stops with the reason.

`omh apply --profile <name>` runs the same per-profile pass for that one
profile and nothing else, and takes `omh` out of `plugins.disabled` there. It
does not update OMH or its skill pack, does not
read or write the main home or any other profile, makes no network call and
runs no Hermes command; no other Hermes home or profile is touched. Like the
update, it records the config write in OMH's own state file
(`runtime/state.json` in the OMH home), which uninstall reads. It refuses a
name outside Hermes' profile rule (lowercase letters, digits, `_` and `-`, at
most 64 characters), `default` (the main home: `omh apply` without
`--profile`), a name Hermes reserves, `omh-tui` (oh-my-hermes' own TUI
profile, which never gets a registration of its own), and anything that is
not a live profile folder of its own under `<Hermes home>/profiles`: a link,
or on Windows a junction, is refused, since the write would land in its
target. The folder is checked again right before the first write, so a
profile deleted or swapped for a link in between is refused too. It also
refuses before `omh setup` has installed OMH's skills. A second run changes
nothing.

Before anything is written, the registration runs as a dry run, so a config
OMH cannot edit (`skills.external_dirs` that is not a list, say) fails
the profile before anything is written to it; a write that still fails after
the bundle went in removes that bundle again. Repair the config and run the
command again.

Exit codes: 0 OMH is on there, 1 the pass failed, 2 the name was refused and
nothing was attempted. `--json` prints one object:

- turned on or refreshed, or a dry run of it: `profile`, `status` (`bootstrapped`,
  `refreshed` or `host_managed`), `registration` (`added`, `migrated` or
  `unchanged`), `registered_dir`, `retired_external_dirs`, `display_release`,
  `hermes_home`, `dry_run`, `gateway_restart_hint` (null on a dry run);
- failed: `status` `failed`, `error`, and `plugin_bundle_rolled_back` when a
  bundle had to be taken back;
- refused: `{"profile", "status": "refused", "reason", "dry_run"}`.

Hermes re-reads `skills.external_dirs` when `config.yaml` changes, so a
running gateway finds the new skills on its next skill lookup without a
restart; a conversation already open keeps the skill list it started with
until `/new`, and OMH's plugin tools in that profile load at the gateway's
next start (the command names that restart when the gateway's record shows
it started before the bundle was installed).

"Registered" means the profile names any OMH-managed skills directory, not
the exact one this install would write today. A profile registered at
`~/.omh/skills` before the command install moved to its shared generation
pointer is still registered: it gets refreshed and carried forward, not read
as an opt-out and frozen on the generation it was installed at. Only a
profile naming none of them has opted out.

Registered at one of them, never two. A profile registered at
`~/.omh/skills` before the pointer existed used to keep that entry when the
sync added the generation pointer beside it. Hermes refuses a bare skill
name that resolves to two different files across `skills.external_dirs`,
and every generation refresh makes the two copies differ, so every OMH
skill present in both failed to load by name in that bot. `omh setup` and
`omh update` run from the installer-managed command migrate such a home in
the same config write that registers the pointer: the older OMH-managed
entry is retired, matched by real path the way Hermes resolves entries (a
spelling through `${VAR}`, `~`, a trailing slash or a symlink is the same
directory; an unset variable stays as written, as it does in Hermes, and a
relative entry is read under the home that names it, as Hermes reads it,
so `../.omh/skills` in `~/.hermes` is the older entry and the directory
the command runs from never matters),
the home ends up naming exactly one managed directory, and the update
prints the move (`Bot profile <name>: registration migrated from <old> to
<new>.`; `Hermes registration migrated ...` for the primary home). Only
OMH-managed directories are retired; a directory you registered yourself
stays where it is. A command that is not the installer-managed one (a
checkout, a pip or uv tool install) keeps a registered managed skills
directory that exists on disk, including a bot's own directory or the
generation pointer, without adding another beside it. If none of the
registered managed directories exist, it adds its usual path as before.
It does not remove missing entries or existing duplicates.

A generation's own pack, `<managed root>/generations/<id>/skills`, is never
registered: only the `current/skills` pointer is. An entry naming one (an
older `omh setup` wrote the running generation's pack after the pointer) is
the same files as the pointer on the day it is written and a second copy of
every OMH skill once the next update moves the pointer, at which point
Hermes lists no OMH skill at all. The installer-managed command's setup and
update retire every such entry, from the primary home and every bot
profile, whether the generation is still on disk or already collected, and
a home naming only one is migrated to the pointer rather than read as the
opt-out; `omh uninstall --registration-only` removes them too, along with
every spelling of an older managed directory the migration retires
(`${VAR}`, `~`, relative to the home, or through a symlink). Only
entries that name a directory under the pointer's own managed root, read
from the home that names them, match: a `skills` directory under some
other `generations/` directory stays, and a relative entry matches only
when it reaches the managed root from that home. On Windows an entry
rooted without a drive, such as `\omh\...`, is read on the home's drive,
whichever drive the command runs from. Entries are expanded in the running
command's environment, which a Hermes service may not share.
`omh doctor` reports a home that still names two managed directories on
disk, an older generation's pack beside the pointer included, as
`external_dir_ambiguity` (one row per affected profile) and
promotes the row's `run \`omh update\`` to its headline next action; the
update's own post-check re-reads every home after the write and warns in
the same words, as a warning line only -- the update's exit code does not
move. The pre-pointer copy left on disk at `~/.omh/skills` is never
deleted by OMH: no manifest records it, and on a managed install it backs
the always-retained `bootstrap-legacy` generation (the self-update rollback
target, see [Staged installer updates and recovery](#staged-installer-updates-and-recovery))
until `omh uninstall` collects the generations. Doctor reports it as
unregistered but retained (`external_dir_unregistered_copy`), and only a
copy that no home registers and no generation links is named, with its
directory mtime, as safe to delete.

Whether Hermes can load each installed skill by name is its own doctor row,
`hermes_skill_visibility`, one for the primary home and one per bot profile
with a finding (`hermes_skill_visibility:<profile>`). For each home that
registers an OMH skills directory, it takes the home's own `skills`,
`skills.create_dir` and `skills.external_dirs` in Hermes' precedence,
resolved the way Hermes resolves them, and counts each skill the install
manifest records. A skill two directories of one tier hold is reported as
ambiguous, since Hermes refuses it in both, and the row says whether the
other copy is in a directory OMH does not manage. An OMH entry whose path is
gone is reported as dangling, since Hermes lists nothing from it. Doctor
reads `config.yaml`, not a running gateway, and Hermes keeps a resolved path
until `config.yaml` changes, so a gateway started before a repair can still
hold the old path while doctor reports healthy. The TUI launch card is what
says so: when a profile that registers OMH's skills sees fewer than half of
them, the card names both counts and suggests a gateway restart, or `/new`
for an older session. The per-turn skill suggestion and route hint name only
skills that Hermes, from the directories it cached, resolves to one copy and
that are not turned off in Hermes (`skills.disabled`, `skills.platform_disabled`),
so neither tells the model to load a skill that would come back "not found" or
refused.

`omh uninstall` is symmetric with the sync. A full uninstall from the primary
home (`omh uninstall`, `--all`, or `--purge`) clears its bot profiles'
registration, reverses the same
`config.yaml` keys the primary home's reversal takes back, and removes its
managed artifacts — the plugin bundle, and any status widget or skin files an
earlier version left — through the same manifest checks the primary home gets: a profile directory OMH cannot
prove it owns is kept and reported, never deleted blind. The skin file
`display.skin` still names stays, after the release only a manifest record
proves a skin file OMH's (as on update), and a widget or skin directory OMH
must refuse, such as a symlinked one, is kept and named rather than ending
the uninstall. A profile with an OMH store of its own is another install: only
the primary's entries leave its config, its own registration, plugin and
settings stay (`isolated_kept`), and
`omh --omh-home <store> --hermes-home <profile> uninstall` removes those.
`--registration-only`
removes every OMH-managed entry from each other profile — the same directories the
sync reads, so nothing is left behind for the next update to score as still
registered — while keeping their plugin directories, which is exactly the
deliberate opt-out state described below.

After a sync, new bot conversations pick up the new OMH skills on their own.
A running Hermes resolves each `skills.external_dirs` entry once and keeps
the resolved path until that home's `config.yaml` changes, so after the
`current` pointer moved it kept reading the previous generation's skills, or
none once that generation was collected. `omh update` therefore moves the
modification time of every `config.yaml` (the primary home and each bot
profile) that names the pointer's `current/skills`, after the pointer
switch. The file's bytes are never rewritten, a missing `config.yaml` is never
created, and a home that does not name the pointer is left alone. A rollback,
and a `--recover-known-good` that moves the pointer, refresh the same homes
after their last switch. Hermes re-reads the pointer on its next skill lookup,
so new conversations and every skill load use the new OMH skills without a
restart. A conversation that is already open keeps the skill list it started
with (Hermes reuses that session's system prompt, and the skills index is
part of it) until `/new`. The update says
`Hermes skills refreshed in <N> homes: ...`, and the JSON result lists each
home under `hermes_skill_refresh`. Only `<hermes_home>` and its
`profiles/*` are refreshed; another Hermes home that names the same pointer
keeps its cached path until it restarts. A home whose file could not be
touched is a warning line and a `failed` row with the reason; the update's
exit code does not move and the JSON `status` stays `ok`, so a wrapper reads
the rows, and that home's gateway hint below asks for the restart for its
skills as well.
A gateway that was running through the update still runs the OMH plugin code
it loaded at start. When Hermes' own records in a home (`gateway.pid` and the
`gateway-starts.log` ledger) show a last recorded start earlier than that
home's bundle install, the update names it with the command that loads the
new plugin code: `hermes gateway restart` for the primary home,
`hermes --profile <name> gateway restart` for a profile. That is file
evidence only: the bundle stamp moves only when an update changes the
bundle's files, so an update that ships the same bundle (only the package
directory the bundle imports `omh` from moved to the new generation) asks
for no restart, and a gateway running without a pid record is not named.
A gateway that keeps running imports `omh` from the generation it started
on while that directory exists. Once an update collects it, the next import
comes from the generation the bundle now records if that holds the same
version; another version is reported as `stale_until_restart` and needs the
restart.
`omh update --json` carries the same lines as `gateway_restart_hints`.

When it finishes on a terminal, the `omh update` you started also asks about
each of those gateways that runs now: it prints what the gateway's record says
a restart interrupts (its profiles, connected bots and running work, as
`/gateway restart` names them), then asks `Restart the Hermes gateway now so
the new OMH plugin code loads?`, as a menu or as `[y/N]`, defaulting to no. Yes
runs Hermes' own
`hermes -p <profile> gateway restart --yes --detach` with the `hermes` on your
PATH. A gateway a service runs lets running work finish first. Nothing is
asked off a terminal, with `--json`, `--no-interactive` or `--yes`, in a dry
run, or after an update that did not activate. `--restart-gateway` restarts
those gateways without asking (under `--json`, Hermes' output goes to
stderr), and `--no-restart-gateway` neither asks nor restarts. If a restart
you asked for fails, `omh update` exits 4: the update stays active, and the
line names the command to run. Ctrl+C stops the wait, not the restart. Open
OMH TUIs are not touched; each one notices the update itself (see
[Keep every installed layer current](#keep-every-installed-layer-current)).

The OMH TUI says the same at launch, once, as a transcript warning (under a
resumed session's history), and `omh doctor` reports it as the
`hermes_gateway` row (`hermes_gateway:<name>` for a profile's own gateway,
shown only when it has something to say). Both read Hermes'
`gateway_state.json` only while it is fresh (re-stamped within Hermes' own
120 s bound, in a state Hermes reads as running), and say:

- the session store, when the record says `unavailable` and
  `logs/gateway.error.log` holds a store failure logged after the gateway's
  last recorded start. The flag alone says nothing, because a restarted
  gateway keeps the old process's value until it publishes its own. A
  deleted profile Hermes still references (a cron job, a kanban board or a
  served profile) is named, with no restart advice, since a restart does
  not clear it; remove the reference or recreate the profile. A store
  replaced underneath the gateway gets `hermes gateway restart`, which
  restarts every bot it serves and first waits for their running turns;
- a stale plugin bundle, as `omh update` names it above;
- a drain (`gateway_state: "draining"`). The gateway starts no new turns
  until it is done, and Hermes holds or refuses new messages as
  `runtime_draining`. For a restart, the line names the turns it waits for,
  the seconds left when the restart-wait line in `logs/gateway.log` is
  fresh, and the knob that caps the wait, `agent.restart_after_turn_timeout`.
  With a `.drain_request.json` in the home, it is paused by a drain request
  and keeps running. Anything else is a stop. While it drains, nothing else
  is said.

All of it is local files only, in bounded reads; OMH stops, kills and
restarts nothing, and the doctor row warns without failing.

`omh doctor` also prints a **Prompt cache (read-only)** section and carries
the same report as the `prompt_cache_route` row's `detail` in `--json`
(`omh_prompt_cache_route/v1`). It reads only `<HERMES_HOME>/config.yaml`
(`model.provider`, `providers.<name>.base_url`, `prompt_caching.cache_ttl`,
`prompt_caching.route_ttl_ceilings`) and the last 2 MiB of
`<HERMES_HOME>/logs/agent.log`; it sends no model request. A main route keeps
1h cache entries when its `base_url` is a loopback, localhost or private
address serving Claude, as CLIProxyAPI does; any other host, such as
`api.anthropic.com`, is a direct route whatever the provider is named, and
OMH's small known-proxy table (`claude-proxy`, ...) is used only when no
`base_url` is set. On such a route it warns when `cache_ttl` is pinned to `5m`
(fix: `hermes config set prompt_caching.cache_ttl auto`; a `1h` route ceiling
does not lift a `5m` pin) and when the route has no `1h` ceiling (fix:
`hermes config set prompt_caching.route_ttl_ceilings.<provider> 1h`), printing
only the fixes that apply; `auto` with a `1h` ceiling matches. It also warns
when prompt caching is disabled. It also
counts the prompt-cache warmer's stop reasons from the last 24 hours with a
plain explanation of each; `cache economics unavailable` means the route has
no cache prices, so no keep-alive is sent and no quota is spent. The row
warns without failing, and `omh model` repeats the TTL warning and its fix.

`omh doctor` also prints a **Hermes gateways (read-only)** section, whatever
it finds, and carries the same report as the `gateway_health` row's `detail`
in `--json` (`omh_gateway_health/v1`, its printed `lines` included). It
answers three questions for the root Hermes home and every profile under it
(the OMH TUI's own runtime profile too):

- **Fleet against build.** Each running gateway with the profiles it serves
  and its start time, from Hermes' own `gateway_state.json` (a record counts
  only while the process it names is the one that wrote it), plus every
  `hermes gateway run` the process table shows. Each is compared
  with the installed Hermes build stamp (`hermes-agent/install-stamp.json`,
  `builtAt`; for the default home `~/.hermes` that is the Hermes desktop app's
  when `~/.local/bin/hermes` links to it, not an older checkout left behind);
  a record that stamps the commit it runs (`code_sha`) is
  believed over its start time. Beside it, Hermes' own pending-fleet-restart
  record (the host obligation file in Hermes' host state directory, or a
  home's `fleet_restart_pending` marker) and its latest update receipt
  (`logs/update_receipts/latest.json`, an incomplete gateway restart or a
  fleet row marked stale). The remedy is Hermes' own restart with the
  gateway's profile named, `hermes -p default gateway restart` for the host
  (`hermes -p <name> gateway restart` for a standalone profile), since a bare
  `hermes gateway restart` follows Hermes' sticky active profile: while
  turns are live Hermes asks first, refuses with no terminal to ask on, and
  interrupts them only with `--yes`.
- **Fleet shape.** A gateway process no record under this Hermes root names
  (another Hermes home's, such as a scratch or test home, or one left
  running), and a profile two recorded gateways both serve, by PID. Which
  home and which checkout an unrecorded process runs is not known, so it is
  never counted as a stale gateway: its start is only compared with this
  install's build, and a profile name it shares with a recorded gateway is
  said as a shared name. The listing recognizes `python -m hermes_cli.main …
  gateway run`, `python …/hermes-agent/hermes gateway run` and Hermes' own
  launcher (`python -I -c <bootstrap> … gateway run`, which service units
  use). A process Hermes retitled to just `hermes` is named as unreadable,
  not counted. An unrecorded `gateway run --idle-exit` is a Hermes client's
  own start for its home (one `hermes chat` in a scratch home, such as the
  child an OMH dispatch runs, starts one). When its idle exit is armed,
  Hermes ends it after `gateway.unmanaged_idle_exit_seconds` (600 s by
  default) with nothing to do. It is not armed when that home sets the
  value to 0 or when Hermes detects a supervisor, and an armed one stays up
  while one of its own idle checks fails or a client, adapter, cron or
  kanban job holds it. It is listed and counted but raises no finding and
  no action until it has run for more than an hour (six times that
  default); after that it is reported as a stray that has not exited. Each gateway
  in `--json` carries `idle_exit` and `overdue`.
- **Messaging adapters.** Per profile and platform, the state now: the
  serving gateway's own entry in its `gateway_state.json` when that process
  stamped it (its state, error code and Hermes' "needs attention" flag),
  else the newest line of this gateway run in the gateway log tails, read
  with the rotated `.1` when short. Both the host's `<home>/logs/gateway.log`
  and each profile's own are read, because a served profile's lines land in
  either: its reconnect lines, for one, are only in the profile's own log.
  Within one log the line written last wins; across logs, the stamps decide.
  A later "connected" supersedes an earlier failure, and a later failure or
  stop supersedes a "connected". The log also
  supplies the reason: a served profile's reconnect writes only the
  adapter's own failure line, with no `✗` line, and that line counts. A line
  from before the serving gateway started, or for a profile no running
  gateway serves, is shown as that and never as the state now. Hermes'
  in-process `local` adapter is not a bot and is left out. A reconnect Hermes
  is still retrying is not a finding until Hermes flags it as needing
  attention. A Discord bot refused for privileged intents gets which
  intents Hermes requests (Message Content always; Server Members when the
  profile has a role allowlist or a username rather than a numeric id in its
  user allowlist, as Hermes' own record says when it holds the guidance) and
  where to enable them: the Discord Developer Portal, the application's Bot
  page, Privileged Gateway Intents. Hermes does not retry that failure on its
  own, so the gateway needs a restart afterwards. A rejected token is named
  too; any other reason is shown, bounded, as unrecognized. Hermes' reason
  text never keeps an escape sequence or control character, a bot token, a
  bearer or labelled secret (`token=`, `password=` and the like), a webhook's
  credential path, a long opaque run of letters and digits, an id, an email
  address or a URL's query. When Hermes serves a profile again after a
  config or `.env` change (`Re-scanned profile`, `Now serving profile`), it
  drops that profile's old verdicts, and so does this check: an adapter line
  logged more than two minutes before that says nothing about now, and a fix
  names a log as `~/…`, never with the home folder spelled out.

The same adapter states, per bot, are what `omh hermes platforms` prints
(read-only JSON, `omh_bot_platforms/v1`): each platform's status (connected,
degraded, connecting, turned off, failed, disconnected, reconnecting, or
unknown when nothing read says what it is now), whether a person must act,
since when it is not connected, the reason and Hermes' own guidance, the fix
and the restart command for the gateway that serves it. The OMH TUI bot board
(`/bots`, and Place 5 in Places via Ctrl+S) draws them on each bot's card and box, and omher's sidebar
and bot page show them by running that command (its boundary rule 43).
Nothing on any of them restarts or changes anything.

Missing evidence is said as missing: no Hermes install, no build stamp, no
receipt, no running gateway, a log that is absent, unreadable or not in
Hermes' format, and a process table that cannot be read (on Windows, where
only recorded gateways are counted). Nothing is reported healthy from what
was not read. Doctor spawns no process for this: the process table is read
from the kernel, for your own processes only (`/proc/<pid>/cmdline` of the
processes you own on Linux; `proc_listallpids` and `sysctl(KERN_PROCARGS2)`
on macOS), and only each process's command-line arguments are decoded,
never its environment. Times are shown in UTC; a log stamp is read in this
machine's local time, as Hermes wrote it. Log reads are
bounded tails that tolerate a cut first line and bytes that are not UTF-8;
only lines in an adapter-state shape are kept, never a message, and a reason
text loses Discord, Slack and Telegram bot tokens, Discord and Slack ids,
email addresses and a URL's query. A failure to read any of it costs only
this section: doctor prints it as not read and runs every other row. `--no-personal-files` does not
change this section: it names SOUL.md and Hermes' memory files, and the
gateway log is read here as the `hermes_gateway` row already reads it.

To opt one bot out of managed skill registration, unregister that profile only:

```sh
omh --hermes-home ~/.hermes/profiles/<name> uninstall --registration-only
```

That removes every OMH-managed skills directory the profile's config named,
whichever one it was registered at. The plugin directory stays in place;
setup and update never re-register a profile in that state.

Registration-only removes managed skill entries by real path, including the
primary skill store A even when the profile selects a different runtime store B.
It also recognizes a configured runtime store's managed skills candidate; an
arbitrary external directory is never owned just because its basename is
`skills` or `omh`. It preserves store data, plugin files and plugin enablement:
it does not disable the plugin. Desktop mounting must be observed separately.

OMH workflows are skill triggers, not Hermes slash commands, so they do not
appear in the `/` autocomplete — in any chat, bot or default. Invoke them as
`$ulw …`, `$plan …`, `$research …` (or plain phrasings like `ulw work …`),
and list what is installed with `/skills`. OMH adds no `/` entry to bare
`hermes`. In the OMH TUI that bare `omh` opens, `/omh-model` is the
per-category model-chain picker, the same one `omh model-chains` opens in
any terminal; it edits the store the `omh` that opened it resolved, so
`omh --hermes-home ~/.hermes/profiles/<name>` reaches that bot's own store
when the profile names one (`plugins.entries.omh.settings.omh_home`), the
same file the bot's delegations read, and it says which file it saved to.
Earlier versions registered `/omh-model` in Hermes' Modern TUI through the
status widget; it left bare `hermes` with the widget.

![The /omh-model chain picker: the same rows and keys as the CLI picker, over the transcript](../assets/omh-model-tui.png)

The curl installer intentionally stops before setup. It installs the isolated
command package and `omh` executable only. `omh setup` is the explicit,
repairable step that installs generated managed skills and registers them with
Hermes through `skills.external_dirs`.
`omh setup` asks nothing: it installs into the user scope (`--scope project`
for one repository) and ends with one test message
([Set up OMH](#set-up-omh)). Output is English by default (`--language`
or `OMH_LANG` opt into ko/ja/zh), Hermes registration
defaults to on (`--skip-apply` opts out), and there is no upfront coding-agent
question: Hermes asks who should own coding work at the first coding request,
in natural language. Optional surfaces stay behind flags — `--with-mcp` for
the tool bridge, `--with-menubar`/`--no-menubar` for the menu bar, `--star`
to star the GitHub repo. Team/profile packs and operating models stay
available as explicit commands or flags, but setup does not make a user lock
the whole organization shape during first install. Without a terminal it
uses the same safe defaults and prints a concise step-by-step summary. Use
`omh setup --json` or `OMH_OUTPUT=json omh setup` for the full
machine-readable payload.

Setup also records OMH project-memory policy in `.omh/setup-profile.json`.
The default is `auto-safe` memory: Hermes remembers durable facts itself
through the memory provider's always-visible `omh_remember(action="save")`
tool. It uses the same admission path as `omh_memory(action="capture")`: a
locally safe summary is approved at once and recalled from the next turn,
and nobody has to run an approval command. Credentials, raw logs, full
transcripts, short-lived PR/commit IDs, relative-time phrases, duplicates, and
temporary task progress are held for review or refused instead. Operators can
choose:

```sh
omh setup --memory-mode off
omh setup --memory-mode review-first
omh setup --memory-mode auto-safe
```

A mode passed with `--memory-mode` is recorded as explicit and kept; a
profile that only stored the earlier `review-first` default follows the new
default on its next read (`omh memory status` shows `mode_source`).
`review-first` holds every capture for `omh memory approve`. This is OMH
project memory under `.omh/memory/`; setup does not mutate Hermes global or
internal memory.

The default user scope uses `~/.omh` and `~/.hermes` when no binding overrides
them. `--hermes-home <profile>` alone can select that profile's configured
store; it does not imply a private store. An explicit `--omh-home` selects
the requested store but never bypasses uninstall's shared-reference guard.
Use project scope when one repository needs isolated local skills and config:

```sh
omh setup --scope project
omh --scope project doctor
```

The installer also prints the installed `omh` command path. By default it uses
an isolated OMH virtual environment and links `omh` into a user bin directory
when possible. If that directory is not on `PATH`, add the printed directory to
`PATH` or run the printed absolute `omh` path directly. `omh doctor` includes a
non-blocking command availability warning for this case, so source checkouts,
wrapper runtimes, and absolute-path installs can still verify Hermes
registration without pretending the shell alias is ready.

### Quiet and addressee gate in Slack and Discord group chats

In a Slack or Discord group, channel or thread chat, OMH's
`pre_gateway_dispatch` hook decides whether a message opens a turn at all. It
never writes a reply and never changes the bot's voice. DMs, slash commands,
internal events and other platforms pass untouched, and any error lets the
message through.

- **Quiet.** A message whose whole text is a quiet word (`shut up`,
  `조용히 해`, `黙って`, `闭嘴`, `cállate`, `tais-toi`, `sei still`,
  `cala a boca`, `замолчи`, `im đi` and a few more), aimed at the bot (its
  mention, a reply to it, a call by its name, or a reply inside a thread),
  mutes that thread. The bot reacts with 🫡 and sends no text. Words that are
  also ordinary single words (`quiet`, `silence`, `うるさい`, `빠져`) need the
  mention, reply or name. A quiet word inside a longer sentence, quoted,
  formatted, or asked as a question does nothing. A Slack top-level message
  is not inside a thread; a mute it sets covers only the thread it opens.
- **Unmute.** A real mention of the bot, a reply to one of its messages, or
  a call by its name at the start or end of a message. A mute set by a quiet
  word does not expire.
- **Muted.** A message a muted thread skips gets a 🔇 reaction (Slack
  `:mute:`), so it is clear why no answer comes, unless it opens with someone
  else's mention. Mention the bot to unmute.
- **Not for the bot.** A message that opens with a real mention of someone
  else, or calls a configured other name at its start, or at its end after
  punctuation (`민수야 …`, `alex, …`, `田中さん、…`, `…, alex`), is skipped,
  unless it also names the bot or says "you" (`니가`, `you`, `あなた`, `你`,
  `tú`, `du`, …). A mention at the end (`summarize this for @alex`) and a
  sentence ending in a name (`범인은 민수야`) are not calls. It never mutes.

Only senders Hermes authorizes are gated; everyone else is left to Hermes.

#### Rooms where the model judges

The word lists above are the fallback. In a room where Hermes lets a silence
marker stand, the model decides instead, in any language and any wording:

- Each turn there carries one short instruction. The model answers exactly
  `[SHUTUP]` when the latest message asks it to be quiet or stop replying in
  the thread, exactly `[SILENT]` when the message is clearly meant for
  someone else, and otherwise answers as it normally would. The instruction
  asks only for a marker; it never changes the bot's voice.
- A message known to be addressed to the bot (its mention, a reply to it, a
  call by its name) is not offered `[SILENT]`, also when an aside follows it
  before the turn starts. A plain follow-up in a thread is not known to be
  addressed, so the model decides there.
- Calling just the bot's name or sending just its @mention asks the model
  to acknowledge the call. That turn gets neither silence marker as an
  option. If the model repeats `[SHUTUP]` anyway, the reply stays silent
  once, the thread stays open and the skip log records
  `[SHUTUP] not_muted_on_call`. A direct call with a request to be quiet
  can still mute the thread. Waking the bot never replays skipped messages.
- `[SHUTUP]` mutes the thread with the 🫡 reaction and no text, the same as a
  quiet word. OMH hands Hermes `[SILENT]` in its place. Because this mute is
  the model's reading of a message, it lapses after an hour.
- A turn that ran a tool (anything other than saving a memory) before
  answering `[SHUTUP]` was working on a request, not being told to be quiet:
  it stays silent once, does not mute, and leaves a
  `[SHUTUP] not_muted_after_work` line in the skip log. A reply counts as a
  marker only when it is the token and nothing else, also in code ticks or a
  fence, or the exact `[SHUTUP]` opening a brief acknowledgement on one short
  line (`[SHUTUP] okay, going quiet`). A `[SILENT]` reply is dropped by Hermes;
  it stays in the transcript. Each marker leaves a
  `omh_messenger_judged_silent` line in the skip log, so a wrong silence can
  be found.
- A real answer is delivered, with no mute. An exact token closing it is
  removed, on its own last line or after a finished sentence
  (`Deployed at 10:30. [SILENT]`), and so is an exact `[SHUTUP]` alone on the
  first line. A `[SHUTUP]` in a code fence or a list or after a colon stays, as
  does any token inside a sentence. Hermes itself removes a `[SILENT]` alone on
  a reply's last line, wherever it is.
- The quiet words and calls by other names (`messenger_other_names`) are off
  there. A message that opens with someone else's mention is still skipped
  before a turn opens, a muted thread stays skipped, and a mention, reply or
  call by name unmutes it. In `mute_only`, the instruction asks for
  `[SHUTUP]` only; `messenger_gate: off` turns this off too.

A room is judged when all of these hold:

- Hermes is 0.22.6 or later. OMH checks for Hermes' per-room silence lookup,
  not a version number.
- The serving profile's `config.yaml` sets `allow_silence: true` for the
  channel (a Slack channel covers its threads; a Discord thread inherits its
  parent channel).
- Streaming (`streaming.enabled`) is off, so a raw `[SHUTUP]` can never
  stream into the chat before OMH replaces it. A multiplexed gateway reads
  this from the launch profile for every route, as Hermes does.
- The serving profile does not set `model.openai_runtime`, `model.api_mode`
  or its provider's `api_mode` to `codex_app_server`. That runtime posts each
  finished message before OMH
  sees it, so such a profile stays on the word-list gate, whatever its display
  settings, and so does a config OMH cannot read.

To turn it on for a channel, add this to that profile's `config.yaml` and
restart the gateway. OMH never writes Hermes' config.

```yaml
platforms:
  slack:            # or discord
    channel_overrides:
      "C0123456789":   # the channel id
        allow_silence: true
```

Each channel needs its own entry: the keys are exact ids, with no wildcard. A
Slack thread is covered by its channel's entry. A Discord thread inherits its
parent channel only when it has no entry of its own: an entry that sets only
`model:` stops the lookup, so repeat `allow_silence` there. A top-level
`slack:` or `discord:` block's `channel_overrides` shadows the
`platforms.<platform>` form, and `display.platforms` is not read at all. A
channel id is in the channel's link (Slack: Copy link, the part starting with
`C`; Discord: Developer Mode, Copy Channel ID). Any other room keeps the
word-list gate and gets no instruction, because there Hermes answers a bare
`[SILENT]` with its "returned only a silence marker" notice. A mute the model
set is recorded with `"judged": true` in `runtime/messenger_gate.json`.

How this relates to Hermes' own Slack options:

- `ignore_other_user_mentions` already skips a message that opens with
  someone else's @mention, which is the same as R1 above. If that is all you
  want, turning it on is enough.
- `thread_require_mention` and `strict_mention` make the bot wait for a
  mention, so they also silence the bot on your own follow-ups that do not
  mention it.
- `thread_followup_silence` only lets a `[SILENT]` reply the model chose
  stand.

Hermes has no quiet-word mute and does not notice a message that calls
someone else by name; those are what this gate adds. Name calls (R2) are
checked only when `messenger_other_names` is set.

The word lists cover English, Korean, Japanese, Simplified and Traditional
Chinese, Spanish, French, German, Portuguese, Russian and Vietnamese, and are
all checked whatever language the profile uses. They are closed data in
`src/plugin_bundle/omh/messenger_gate_words.py`; adding a language is one row
there.

Settings, per profile under `plugins.entries.omh.settings`:

| Setting | Values | Default |
| --- | --- | --- |
| `messenger_gate` | `on`, `mute_only` (quiet and mutes only), `off` | `on` |
| `messenger_self_names` | extra names the bot answers to, comma-separated or a YAML flow list | the bot's platform names |
| `messenger_other_names` | names of other people or bots in the chats, same format | none (calls by name are not checked) |

Slack can supply an app handle that differs from the name people use in
conversation. For example, put `messenger_self_names: "루미, lumi"` under
`plugins.entries.omh.settings` in the serving profile to recognize
`루미야 …` and `Lumi, …`. The gate reads the change on the next message.
Use the name without the Korean suffix. A reference such as `루미가 …`
leaves a muted thread quiet.

The gate reads the settings of the profile that owns the message, also at a
multiplexed gateway's ingress. Mutes (the newest 1,000) are kept in
`runtime/messenger_gate.json` and the last 200 skips in
`runtime/messenger_gate_skips.jsonl` under that profile's OMH home: its
`omh_home` setting, else the home it is bound to, else `~/.omh`. Deleting a
key under `mutes` unmutes that thread. The skip log holds the first 120
characters of each skipped message, on this machine only, so a wrong skip can
be found.

Limits: the gate runs only where Hermes loads OMH's plugin in the gateway
process. A gateway in proxy mode runs its turns elsewhere, so a judged room
there gets no instruction. A message that waits in a busy session's queue for
more than 15 minutes also gets none, and a 🫡 lands on the thread's newest
message. A profile switched to the Codex app-server runtime keeps any agent it
already built until the gateway restarts, and a session `/model` override
pinned to that runtime before the setting changed is not seen; there a raw
token can reach the chat. A token mid-sentence (`Fine [SHUTUP] I'll stop now.`)
or a `[SILENT]` opening a sentence (`[SILENT] not for me`) shows as written, and
the thread is not muted. A `[SHUTUP]` at the edge of real text delivers the text
with no mute. A short answer that opens with the exact `[SHUTUP]`
(`[SHUTUP] is the token.`) reads as an acknowledgement: it mutes and posts
nothing. Discord messages Hermes batches into one event are judged as one
message, so a quiet word batched with other text does not mute. The 🫡 goes
through the adapter's private reaction method and follows its reactions
setting.

### A main chat that stays free

One line in the chat is enough. A new install has this in the main profile.
Anywhere else `omh handover on` switches it on, `omh handover off` off again, and
`--profile <name>` names a bot profile; `omh setup` and `omh update` change
nothing about an install that is there already. The chat does everyday jobs itself, with you there to approve them: apps, your screen,
websites, accounts, messages, mail, reminders, notes and your own files. Only work on
the code or files of a project becomes one task for a Hermes board worker,
and you get one acknowledgement and one result. You never name a mode. It covers
the omher app's main chat, the `omh` terminal, Hermes Desktop and messaging
chats, but not Hermes' own terminal chat (`hermes`).

- The chat keeps computer use, the browser and the shell, which skills such as
  Apple Notes, Reminders, Messages and mail need. A worker cannot do such jobs:
  Hermes lets nobody click or type where no person can approve it. The chat also
  writes and edits your own files, such as a list in Documents. It has no
  `execute_code` and no helper agents. A connected tool goes by the name of its
  server: one for local files, git, a shell, SSH, an editor, containers, notebooks or running code is the
  worker's, and of GitHub, GitLab and the like only what writes files or commits.
  Everything else stays, also a browser or screen server and a tool that writes a
  note or moves a file in your cloud drive. OMH cannot see what a server with
  another name does.
- An edit of a project's files goes to the worker. A project is a git repository.
  Your home folder kept in git, Hermes' own folder, an Obsidian vault, Homebrew's
  folder and a hidden folder right in your home folder, such as `~/.oh-my-zsh`, are
  not. With `write_file` and `patch` every file named has to be outside a project,
  also behind a link. When Hermes keeps its files in a container or on another
  machine, OMH cannot tell and refuses both tools, whatever the path; there the
  chat writes a file of your own with the shell. Hermes' own protections of its
  settings and of secret files stay as they are.
- In the shell, a command that plainly changes files or the history of a project
  goes to the worker too. OMH reads redirects (`>`, `>>`), `rm`, `mv`, `cp`,
  `mkdir`, `touch`, `tee`, `ln`, `chmod` and the like, `sed -i`, `perl -i`,
  `patch`, git commands that change files or history (also making or deleting a
  branch or a tag, worktrees and submodules), `gh pr merge` and `gh pr checkout`
  in the project's folder, and adding, removing or syncing packages with
  npm, pnpm, yarn, bun, uv, poetry or cargo, also behind `cd`, `env`, `sudo` and
  `sh -c`. Reading a project and running its tests stay in the chat. So do
  `git push` and `omh_status`, so you can deliver a branch a worker finished and
  read whether the PR delivery grant is on; Hermes' approvals apply. It misses what
  a script or another program writes: `python fix.py`, `python - <<EOF`, `make`, a
  formatter, `find -delete`, `xargs`, a download, a path held in a variable, and
  whatever comes after the first 50,000 characters of a command. This
  sorts work and is no security boundary; Hermes' own approvals are.
- The chat acts on what you write or send, a photo or a voice message included,
  and on a `/goal`, `/loop` or `/heartbeat` you set. Board news, a worker's
  report, another bot, or a message that only mentions the bot or quotes something,
  or on Slack only forwards something, with or without a file, sends and changes
  nothing, whatever the channel's history above it says: no screen and
  no browser. The chat is not offered those tools then, and a call is
  refused. When OMH itself fails and cannot tell who wrote, it holds them back too;
  what you type in the app or the terminal goes on as usual.
- **The terminal, tool search, Hindsight's reads and the skill list stay on every
  turn**, and the lookup limit does not count them. On a turn nobody started the
  terminal runs only a short list of local reads in the foreground, such as `ls`,
  `cat`, `rg` and `git status`. Anything it cannot read as one of those does not
  run, and `hindsight_retain` is refused. `tool_call` holds the tool it names to
  the same rules.
- A reply you write with Reply or quote in Hermes' Desktop app counts as yours.
  The quoted lines never do.
  What a forwarded message says about its own end counts for nothing. Words Hermes
  puts below a forward in the same message are not seen as yours; send them again.
  Other platforms do not mark a forwarded message, so there it reads as your own
  words. **One word of your own beside a forward or a quote opens every tool for the
  whole turn, and the model reads the other person's text in that turn too.** From
  there only Hermes' approvals stand between that text and your computer, so read
  what you pass on, above all when you have approvals switched off. On the email
  platform the chat only answers, since anybody can send a mail.
- **This protection is part of the hand-over and is off whenever the hand-over is.**
  That is so while no worker can take a card: Hermes' gateway does not run,
  `kanban.max_spawn` is `0`, no profile may take the card, or the chat has no board
  tools. Then every turn has all its tools, also one that a bot, a mail, a worker's
  report or a forwarded message started, as in Hermes without OMH.
- Ask for DAG or subagent work by name (`delegate_task`, `omh_dag`, `dag-ulw`,
  "use subagents") and that run stays in this chat, with its plan and its edits.
  Only your own message does that: not a question about these tools, a bot, a
  schedule or board news. It holds while children or DAG nodes are still out,
  then ends, and your next request is a task again. "Send it to the board" ends
  it early. It counts for that chat only. Before the chat edits or delegates in a
  folder where a running card works, it names the card IDs and waits for your
  go-ahead. A reply about another card does not authorize the edit. A child
  result can continue the work only if its delegation ID belongs to this run.
- The task has a goal, constraints, a "done when" with a command, evidence and
  known facts. The command has to fail before the work starts and to pass on the
  final commit ([the card's contract](AGENT-BOARD.md#hold-a-card-to-its-own-contract)).
- Change your mind in one line, at any time: the task gets your new wish and a new
  check, and you get the result of the new wish only.
- The result says what you have now and at most two things that are weak,
  unchecked or were decided for you. The line below it is OMH's own: `✓ OMH` for a
  check OMH ran itself, `✗ OMH` for one it saw fail, and `⚠ OMH: no passing result`
  when it has neither, as after a worker that ran without OMH. The rest is on the card.
- If Hermes is killed while it writes you a result, the result comes right after
  the answer to your next message.
- A worker's question reaches you as it stands, and only you can answer it.
  When several workers are waiting, use `card ID: answer`. A card ID alone is
  not an answer. It or an exact, unique title can clarify the immediately preceding
  message if that message already addressed the same question (`ID: answer` or
  `title: answer`) or was a short choice offered by only that question. The worker
  gets the original answer once. A new answer replaces it, never appends to it.
  If uncertain, send the card ID and answer together rather than a reference in prose.
  In a local chat, Hermes can also deliver a single-line answer mid-turn via
  Steer. If Hermes cannot confirm the source, combines messages into one drain,
  or the target is unclear, send the answer again in a new turn with the card ID.
  OMH checks the question before commenting. Hermes resumes by card ID, not by
  question, so a new block between that check and resume can still race it.
- What one go cannot settle stays open: "keep the docs in step with the code", "get
  the site ready by Friday". It is one task on the board with a line `Stays open:`,
  and workers can come back to it after a restart. To schedule those checks,
  set `open_goals_cron: on` beside `main_session: free` and open a personal
  chat, or [allowlist the goals job](TURN-EVIDENCE.md#cron-policy-gate).
  Setting it to `off` prevents new registration and preserves an existing
  job. The chat checks for the active local job before filing an open goal,
  turning a task into one, or proposing an Outcome. If the job is missing or
  paused, the chat leaves the board unchanged and explains how to enable or
  resume it. Ordinary one-time tasks do not need a schedule.
  The `omh-goals` schedule looks at all goals every 30 minutes without a
  model and writes one line for each: started, busy, nothing to do yet, waiting
  for you, over the limit of 6 runs in 24 hours, or failed. The lines are kept
  with the schedule's runs (`hermes cron`).
- A goal that cannot go on without you asks you at once, one question at a time,
  and waits for your answer. If Hermes collects the question for a single chat
  wake but no delivery is recorded, the schedule gives it at least 30 minutes
  from when it sees the claim, then lets Hermes try once more. The goal stays
  paused until you answer. Other news of goals and Outcomes is one message in 24
  hours for all of them together, and none for 7 days after one you did not
  answer. In between, ask the chat how it stands. A worker's other known ways to
  message you are refused; a script it writes itself is not looked into.
- With `cron_repair: on` beside `main_session: free`, the same schedule also
  watches your scheduled jobs. A job that fails twice in a row becomes one task
  in which a worker finds the cause and changes nothing. The report wakes the Bot
  Chat the job delivers to, else your main Bot Chat, and that bot decides. One
  run of failures is reported once; a run that works dismisses an open task.
  Errors that usually clear up, such as a timeout or a locked database, need one
  more failed run. Paused and removed jobs are left alone. The setting is off unless you turn it on.
- With `stewardship: on` beside `main_session: free`, the same schedule also
  reads Hermes' records, without a model, for a subagent that runs over 30
  minutes and is silent, failing or repeating itself; a local, TUI or desktop
  conversation idle for 30 minutes with an unfinished `/goal`; an OMH warning
  or error logged 3 times in 48 hours; and unfinished work left without a `/goal`
  (a local, TUI or desktop conversation idle over a day with an open action, a
  non-goal card stopped with nobody on it, merged work not yet released, or an
  open PR needing action, skipping items already on a live or waiting card and
  any pause the person made; GitHub is not read, so a PR or release counts
  only when a card or chat shows what is waiting, and a chat that names
  health or personal life is skipped). Each problem becomes one diagnosis task
  per evidence, at most 3 new ones per look. The report wakes the parent session
  or your Bot Chat, whose `Ack:` and `Decision:` are kept on the task. A report
  nobody answered in an hour goes to the main Bot Chat, at most twice, then
  stands on the task as undelivered. A broken record skips only itself and is
  logged; a temporary error is tried again on the next look. Chats on messaging platforms
  have no goal check. With `stewardship_quiet: "21:30-09:00"` (local time) no
  report or cron diagnosis is filed or sent on inside that window, except a
  stuck subagent's to the live session running it; a diagnosis already under way
  still wakes its owner. Nothing is stopped, restarted or repaired; the worker's
  known ways to send or run a job are refused, a script it writes itself is not
  looked into.
- An objective with a number, such as "get the start time below a second", is an
  Outcome. The chat proposes a command of your project that prints the number, a
  target and a budget in tokens for all runs together; OMH measures and shows
  `◎ OMH: <command> 1,480 (≤ 1,000) · 0 / 5,000,000 tokens`. Nothing starts before
  your yes, and one Outcome is open at a time. After every run, also a crashed
  one, OMH measures again and writes the number on the card before the next run
  starts. It ends at the target, once the task's own check passes, or when the
  tokens Hermes recorded for its runs are used up; a model call that is under way
  then still finishes. One that ran out of tokens stands under `blocked` on the
  board, not under `done`, until you archive it, and a card that waits for it does
  not start. When the task's own check failed then, the message says which one.
  Another command, target, budget or folder, or a changed measuring script, needs
  a new yes, and the question says what changed. The command's last line has to be
  the number and nothing else, and so has the end of `Target:`. `950ms`, `74%` or
  `12 open` is refused, since OMH does not read units. A run without recorded
  tokens is asked about. After two runs in a row that brought the number no closer
  it pauses and asks you, with the readings; a move no larger than the readings
  differ by themselves does not count. OMH reads the number up to five times
  before a worker starts or the Outcome ends, so one odd reading decides nothing.
  An Outcome that ended or was stopped never starts again. Its question waits too
  in the 7 days after a message you did not answer, until you write.
- "Keep the open todos below 5" is an Outcome too, and may be true today. The same
  schedule measures it at every look, without a model. While the number is where it
  should be, nothing runs, nobody is told, and the card gets no line. When it leaves,
  a worker brings it back within the budget. It has no end of its own: you stop it,
  or the tokens are used up and you hear that once. When the command gives no number,
  you hear that once and no worker starts; it goes on by itself when one comes again.
- "Done" is OMH's own check here too. A goal that waits for a file from outside
  needs no commit for it: OMH looks at the file where it is, and the `✓ OMH` line
  says that no commit holds it.
- "Stop that" ends a goal for good, also while a worker is on it.
- All of this needs Hermes' gateway to run. While it is off nothing starts and
  nobody is messaged; goals wait on the board and go on when it is back.

The command sets these in the profile's `config.yaml`, all of them or none. A
value of your own stays, and `off` takes back only what the command noted that it
wrote, plus the switch itself. When a setting of yours stands against it, or `off`
could not give the file back, nothing changes and the command says why.

| Setting | Value | What for |
| --- | --- | --- |
| `plugins.entries.omh.settings.main_session` | `free` | the chat hands work over, and cards are held to their contract |
| `platform_toolsets.<chat>` | `[hermes-cli, kanban, x_search]`, or `kanban` added to the list that is there | that chat can file a card, also one you connect later: `cli`, `discord`, `telegram`, `slack`, `whatsapp`, `whatsapp_cloud`, `signal`, `bluebubbles`, `mattermost` and `matrix`. Its other tools stay as they were. `x_search` is there since Hermes would otherwise drop X search for an xAI login |
| `kanban.default_assignee` | the profile itself | who works the cards. Hermes runs a card in a session of its own, so no second profile is needed. Name another profile here and the chat gives its work to that one, once `omh handover on --profile <name>` ran for it |
| `kanban.auto_decompose` | `false` | a worker's second question waits for you. With Hermes' default, `true`, Hermes plans such a task anew and runs it without your answer |
| `delegation.oneshot_max_children` | `3` | a worker may start three helpers; Hermes' default is two |

Worth setting yourself:

| Setting | Value | What it changes for workers |
| --- | --- | --- |
| `model.default` | `claude-sonnet-5-6` | the worker runs the same model. A smaller one is not recommended: Haiku got 4 of 12 follow-up messages right, Sonnet 12 |
| `kanban.dispatch_interval_seconds` | `2` (Hermes' default is 60) | a worker starts within about 2 seconds of the hand-over instead of up to a minute |
| `display.platforms.<platform>.tool_progress` and `.interim_assistant_messages` | `off` and `false`, messaging chats only | nothing; the chat sends only the two messages |

The project has to be a git repository, since a check counts for a commit. Do not
shorten `platform_toolsets.cli` for this, because the app, the terminal and every
worker read it. Without the board tools a chat keeps all its tools and does the
work itself. That is so where you left `kanban` unticked in `hermes tools` or in
Hermes' setup, since OMH does not tick it for you. Open a new chat after switching.

No other place gets the board, because a card starts a worker with a shell: not
email, a webhook, the API server or a schedule, and not a platform OMH does not
know, such as one from a plugin. Where only people you trust write to you,
`hermes tools enable kanban --platform <name>` adds it. `omh doctor` names every
connected chat that cannot hand work over, and the command that changes it.

The main profile's gateway (`hermes gateway start`) starts every worker. While it
does not run, or the board lets nothing start, the chat does the work itself with
all its tools, also in turns no person started, and hands over again from the first
message after that. Each message asks Hermes anew. `omh doctor` names the reason and what helps; for another profile
`omh handover on --profile <name>` does.

### Build identity

`omh --version` and `omh doctor` both name the code behind the command that
actually ran, because the semantic version alone cannot tell two same-version
checkouts apart:

```text
omh 2.0.1 (source 6da2a3ca, clean)
omh 2.0.1 (editable 6da2a3ca, dirty)
omh 4.0.6 (main@6da2a3ca)
omh 2.0.1 (build identity unavailable: installed package, no stamped identity)
```

`omh doctor` prints the same line, and `omh doctor --json` carries the full
`build_identity/v1` block: semantic version, install kind (`source_checkout`,
`editable_install`, `installed_package`, `standalone_artifact`, `unknown`), the
resolved command path, identity status, identity source, the full commit SHA,
dirty state, a reason when identity is unavailable, and a claim boundary.

Read the fields with these boundaries in mind:

- The revision is resolved from the running package's own source location, not
  from the caller's working directory, and only from a repository whose
  `pyproject.toml` declares this project. A wheel installed into a virtual
  environment inside somebody else's checkout therefore reports `unavailable`
  instead of borrowing that project's revision.
- Only identity is serialized. No branch name, remote URL, diff, changed-file
  list, or environment data appears in either output. The one ref shown is the
  published one an archive install was asked for (`main` or a release tag),
  never a local branch.
- Dirty state is `unknown`, never guessed, when the revision came from reading
  `.git` directly because no `git` binary was available.
- A package built from one of this repository's GitHub archives (the
  installer's `preview` channel fetches `main.zip`, and tag and commit
  archives work the same) knows its commit: `src/omh/_archive_commit.txt` is
  marked `export-subst` in `.gitattributes`, so `git archive`, which GitHub
  uses to build archives, writes the archived commit into it. The ref comes
  from the URL pip recorded in the package's PEP 610 `direct_url.json`:
  `main` for the branch archive, the tag for a tag archive, none for a commit
  archive. That gives `omh 4.0.6 (main@6da2a3ca)`.
- Release wheels, npm, and Homebrew packages are built from a checkout, where
  that file keeps its `$Format:%H$` placeholder, so they report `unavailable`
  with `no_stamped_identity`. A packager that ships a
  `build_identity_stamp/v1` `_build_identity.json` inside the package is read
  first, and an artifact without either is never given an invented revision.
- The block is diagnostic provenance only. It is not evidence that the named
  revision was tested, reviewed, passed CI, was published, or behaved
  correctly at runtime, and it never changes the doctor status or exit code.

Plugin support is installed by `omh setup` by default. It provides a thin
Hermes plugin bridge in addition to the skill pack:

That installs `~/.hermes/plugins/omh` with deterministic workflow
recommendation, metadata-only HUD/status/role support, and a bounded evidence
probe.
`omh hud` prints the same compact status line a plugin surface can render. It shows only operationally useful status: OMH version, plugin
readiness, target topology, the coding-agent segment described below, and
evidence state. Skill counts, setup inventory, token metadata, and deep
diagnostics are left to `omh doctor`, `omh_status`, and machine-readable HUD
JSON.

The HUD payload also carries a metadata-only plan todo list. When a todo is
declared — by Hermes through the `omh_todo` plugin tool, or by an agent or
operator through `omh runtime todo set` — the OMH TUI that bare `omh` opens
renders it as a compact checklist above the composer (its agent view stands
under the info line), and the Hermes Desktop pane draws the same payload. Bare `hermes` draws
neither.
`omh runtime todo show` prints the todo projection the HUD payload carries
(`todo` plus `display.todo_lines`), and `omh runtime todo clear` removes it. Todo items are plan declarations, never execution, review, CI, or
merge evidence; an all-done list collapses to a single header line and a list
untouched for 24 hours is hidden as stale.

Hermes' own checklist tool, `todo_list`, reaches the same panel. Wherever it
is present — in the session's tool list, or found through `tool_search` — it
holds the steps, and the plugin's `post_tool_call` hook mirrors each
successful `todo_list` write into the session's plan todo, so one plan shows
whichever tool holds it and the model never writes the same list twice. A
native `completed` is still a declaration, and a `cancelled` item shows as
skipped. `omh_todo` then carries only what `todo_list` cannot: `plan_stage`
on a planning run, the completion dossier, an item's `blocked_reason` and
the plan's `deferred_reason`; on a plan `todo_list` holds, `todo_list`
alone sets item states. A planning checklist awaiting acceptance stays with
`omh_todo` until you accept it or it is replaced or cleared, a `code-story`
plan while open, and an accepted plan until it goes stale; a native write
replaces none of them, `omh_todo action=clear`
is how a session leaves one for unrelated work (a recorded `deferred_reason`
only pauses it), and the session's next turn is told once when a `todo_list`
write was not mirrored and the plan is still held and not deferred. Hermes
Desktop draws a `todo_list` itself (the composer's status stack), so for a
plan `todo_list` holds the Desktop pane does not repeat its items: its PLAN
block lists only what OMH knows and Hermes does not show — an item waiting on
a recorded reason, or a checklist unchanged past the stall threshold — and
otherwise says the steps are in the Hermes todos above the composer. The OMH
TUI's plan panel draws the items whichever tool holds them: the done ones
quiet (a `✓` in the done colour, their words muted) and, when they do not all
fit, folded into one `✓ N done` row before any item still to do is cut. Ctrl+P
folds the plan to its header and the item it is on (`[Plan] │ 6/7 ▸ <item>`),
or expands it again, for the rest of the session; the header says
`ctrl+p fold` or `ctrl+p expand` on its right where there is room.

A plan may be declared from a named phase template instead of from phases the
model writes out itself. `omh_todo` with `action=set` and
`template: code-story` declares the ten phases of a code story — `I. Story`,
`II. Implement`, `III. Review`, `IV. QA`, `V. Fix`, `VI. Manual test guide`,
`VII. Deep guide`, `VIII. ELI5`, `IX. Quiz`, `X. Close` — in delivery order,
and stores the template name on the record. Every later write to that record
is held to the same coverage, so a phase cannot quietly leave the plan: a
change that needs no manual test guide carries that phase as `state: done`
with a `blocked_reason` saying why it does not apply, and the panel renders
the row as `[✓] … (skipped: …)`. Both plan headers count them — a running
plan reads `Todo · story   5/10 (3 skipped)`, a finished one
`Todo · story ✓ 6/10 (4 skipped)` — because the summary line is all that
survives once the item rows collapse, and only the finished form subtracts
the skips from its numerator. A `set` without `template` declares an
ordinary plan exactly as before, and nothing infers the template from what
anyone typed — the argument is the whole of the declaration.

Two bounds worth knowing before declaring one. The template is a plugin-tool
surface only: `omh runtime todo set` has no `--template`, and a CLI `set`
over a stamped plan replaces the record and un-stamps it, the same way a
plain `omh_todo` `set` does. And the ten phases spend half the 20-item cap, so
a story plan has ten slots left for subtasks across all ten phases. The
twenty-first item is refused, not truncated, and the whole write is lost with
it — nothing partial lands and the record on disk is untouched. A stamped plan
is told which bound it hit: `todo items are capped at 20; template
'code-story' declares 10 of them, leaving 10 for items of your own, and this
plan has 21. Nothing was written.` A plan that named no template reads the
plain `todo items are capped at 20`, as it always has.

The panel belongs to the session that declared the plan. When Hermes
declares a plan through `omh_todo`, the record is stored for that session
(`$OMH_HOME/runtime/todos/<session key>.json`) and read back only for it: the
OMH TUI names the session it shows on every poll, the Desktop pane its
focused session, and the plugin tool `omh_todo` and the pre-LLM
reminder name the session Hermes dispatched them for — never one named in
tool arguments, so a model cannot address another session's record. A plan declared from a Slack or Discord gateway session,
or from a second TUI open at the same time, is its own record, so it neither
renders in another session's panel nor overwrites that session's checklist.
Per-session records are pruned on write once they pass the 24-hour stale
bound; nothing else in that directory is touched. `omh runtime todo set|clear|show --session
<id>` addresses one session's record from the command line.

Records written without a session id — `omh runtime todo set` with no
`--session`, or anything predating the field — are the home-wide
`$OMH_HOME/runtime/todo.json`, scoped by write time instead: a plan written
before the reading session started belongs to an earlier one and reads as
stale. That fallback only applies where the host can answer it. With no
`$HERMES_HOME/state.db`, an unreadable one, no live TUI session recorded in
it, or a reading session it does not list as a TUI (a gateway session has no
row to date the record against), the projection keeps the age-only behavior
above and shows the plan, since hiding a legitimately current checklist on
missing evidence is the worse failure.

A TUI session reference (`tui_session_ref`, which the Desktop pane passes
for its focused session) has one alias, which the reader resolves: it can
be the durable session key, or, for a freshly created session, the
gateway's transport id, which no record and no `state.db` row carries. The
host's active-session lease registry
(`$HERMES_HOME/runtime/active_sessions.json`) is where the two names for one
session meet — it records both against one lease — so a reference that
names no live TUI row is looked up there and read as the session it belongs
to. Each surface therefore renders the plan its session declared and no
other's, whether that session was created or resumed.

The host claims a session's lease on its first real turn rather than at
creation, so a TUI nobody has prompted in is named by no entry — and it has
declared no plan either, so its empty panel is the same answer. A reference
the registry does not pair keeps its own identity and falls back to the
home-wide record under the gates above; it never adopts another session's
record. The plugin tools and the reminder are unaffected either way, because
Hermes dispatches them with the durable key.

The verification verdicts, review finding sets and QA results a session
declares through `omh_todo action=record` are a separate record from the
plan: the completion store at `$OMH_HOME/runtime/completion/records.json`.
`omh runtime verdict show [--session <id>] [--checkpoint <id>] [--revision <r>
--environment <e>]` reads it from the command line. `store_state` says whether
the store is absent, empty or present; each row keeps the evidence state its
writer claimed under `standing: model_declaration`, `observed: false`; and
freshness is judged only against a revision and environment you pass, `unbound`
otherwise. It writes nothing. The record shape and the reading rules are in
`docs/HARNESS_QUALITY.md` under Declared Verdicts.

Native agent activity is a separate ownership policy from todos. A mapped
valid durable identity selects native `state.db` children before row limits
and totals, following only the compaction continuations Hermes itself links
(the same rule the route restore reads), never a branch, a
reset, a `tool` session or a delegated child. Missing, invalid or unmapped
identities retain
the previous global native fallback, including best-effort manifest context.
The OMH TUI is the one exception: it names the durable key the gateway handed
it, and Hermes writes that key's `state.db` row on the session's first prompt,
so until then a fresh session owns no children and its panel lists none rather
than another conversation's.
The header line marks `[global]` whenever rows from outside this conversation
are in the list, so no surface attributes those totals to this chat.
It is one marker for one fact, not a description of the list: an entirely
unowned list and a mixed one both carry it. A session-only list carries no
word at all, because each row already carries what runs it: `[sub]` for a
delegate_task child, `[bot]` for a Kanban board worker. Mapped native rows omit
unowned manifest/route labels. OMH executor, Maestro and DAG activity remains
on the panels, explicitly global. This changes display attribution
only, not delegation or the todo policy above.

#### Status model: no-run, prepared-handoff, observed-run

`omh setup` deliberately records a safety-first `choose` preference and asks
no upfront coding-owner question, so Hermes asks which coding agent to use at
the first coding request instead of at install time. The HUD line and the
coding metadata retained by the `menubar_status/v2` payload follow the same
three-state model so that an unselected coding agent never reads as an idle
external agent named `choose`/`ask`:

1. **No-run.** No coding request has been routed yet.
   - No preference recorded (the normal safety-first default): the HUD
     `coding-agent` segment is executor-neutral,
     `coding-agent:not-selected`, and the menu bar payload's
     `settings.coding_handoff` reads `Coding agent: Not selected` with
     `source: "none"`. The menu ends with a compact `coding` metadata footer
     rather than presenting this as an observed run.
   - A real preference was recorded (for example `omh setup
     --default-executor codex`): the executor name is shown because it is a
     genuine user choice, not a placeholder — `coding-agent:idle(codex)` on
     the HUD line, and `Coding agent: Codex` with `source: "user_preference"`
     in the menu bar payload.
2. **Prepared handoff.** `omh coding delegate --record` prepared a handoff for
   a run but execution has not been observed: `coding-agent:prepared(codex)`
   on the HUD line, and the menu bar payload records
   `source: "prepared_handoff"`.
3. **Observed run.** A run recorded observed evidence (dispatch, execution,
   verification, review, CI, or merge): the HUD line shows the run's actual
   phase, for example `coding-agent:runtime(codex)`, and the menu bar payload
   records `source: "observed_runtime"`. The `evidence` HUD segment keeps the
   same prepared-versus-observed boundary as before.

A quiet no-run line looks like
`[omh] v1.0.6 | plugin:ready | target:single | coding-agent:not-selected`.

That version is the **installed** version, never the newest published
release: it is what `omh --version` prints, and for the readers inside
Hermes' interpreter (the Desktop pane, the plugin's tools) it is the version
`omh install`/`omh update` recorded, because they load the plugin-bundle
reader without being able to import the `omh` package. A machine that has
not run `omh update` since a release keeps showing the version it installed,
and an already-open OMH TUI keeps showing it until it is reopened. See [Release](RELEASE.md), "After the Cut".

The plugin also exposes `omh_memory` for a metadata-only comparison of Hermes
memory against OMH's approved records, `omh_role`, validates `[omh-role:name]` markers for
delegated subagent prompts, and records a metadata-only session-end checkpoint
when OMH runtime state exists. It also exposes `omh_gather_evidence` for
explicit allowlisted local verification probes such as OMH doctor, harness
validation, docs checks, unittest, compileall, and whitespace checks. It does
not provide an arbitrary shell, patch Hermes core, dispatch executors, prove
execution, or prove Hermes has loaded it. Wrapper session records include
`record_provenance` so plugin-authored metadata and wrapper/backend metadata
remain distinguishable.
If the target Hermes runtime requires a separate plugin enable command, follow
that runtime's plugin enable/reload step.

For a quick terminal check of the native menu bar/status-widget surface, use the
human-readable summary:

```sh
omh menubar status
```

It prints Summary, Sessions, Models, the compact coding metadata footer, and
Observation sections instead of a raw JSON blob. For native menu bar,
status-widget, wrapper, or automation integrations, use the platform-neutral
view model:

```sh
omh menubar status --json
```

The `menubar_status/v2` JSON retains the separate `hermes_agents` and
`external_coding_executors` metadata and adds read-only Hermes process, session,
and model observations. Its `display.menu_cards` contains Sessions and Models
tables followed by one compact `coding` metadata footer. The Sessions columns
are exactly `Hermes session` / `Count`, and its rows are only `live` and
`total`; source or TUI breakdown is intentionally not shown. Session counts
come from a read-only read of Hermes' own session store. In Models, `current`
is the model observed on the live Hermes session, while `main` and any auxiliary
alias rows are settings read from Hermes configuration. A configured model is
not evidence that a request used it. The `settings.coding_handoff.source` field
continues to distinguish `"none"`, `"user_preference"`,
`"prepared_handoff"`, and `"observed_runtime"` per the status model above.

On macOS, a normal user-scope `omh setup` also attempts to build and start the
small OMH menu bar helper when `swiftc` is available. The helper lives under
`~/.omh/menubar`, is started with a user LaunchAgent, and refreshes the same
`omh menubar status --observe-local-processes --json` payload. The visible menu is
grouped as Sessions and Models tables with a compact coding metadata footer
instead of a raw text list. The helper explicitly requests the bounded local
process scan so its header can show observed Hermes agent/process counts; plain
`omh menubar status` does not scan processes unless
`--observe-local-processes` is supplied.

One reading costs about 0.7 s of wall time, most of it interpreter start and
importing the CLI, so the helper does not take one every 8 s regardless. It
polls at the `--interval` cadence while the menu keeps changing, and each
consecutive reading that renders the same menu doubles the gap up to a ceiling
of 60 s; any change drops it straight back to `--interval`. Between readings a
2 s timer stats the paths the payload names in `watch_paths` (Hermes'
`state.db` and its write-ahead log) and reads as soon as one moves, so a
session starting shows up within one `--interval` plus a tick however long
the machine has been idle. That wake never reads sooner than `--interval`,
because a live session writes its store every few seconds and an unfloored
wake would read on every tick; a busy machine therefore costs exactly what
it cost before this backoff existed. A change only the process scan can see,
such as a Hermes process that has not touched its session store, waits for
the next scheduled reading instead. Setting `--interval` higher than 60 s keeps that
cadence; the ceiling never polls faster than you asked for.

Use explicit commands when you want to manage it yourself:

```sh
omh menubar install
omh menubar start
omh menubar stop
omh menubar uninstall
```

Set `OMH_MENUBAR=0` or run `omh setup --no-menubar` to skip the helper. Run
`omh setup --with-menubar` to request it explicitly. Missing `swiftc` or a
failed helper start does not make the OMH workflow setup fail; setup reports the
menu bar step separately.

A native macOS MenuBarExtra app, the OMH menu bar helper, or a test harness can
pass a short-lived `menubar_process_overlay/v1` file, or ask the backend to do a
bounded local process observation, when it has actually observed local process
state:

```sh
omh menubar status --overlay /path/to/overlay.json
omh menubar status --observe-local-processes
```

The overlay and local observation are app-local and expire by TTL. OMH does not
infer that a prepared coding-agent action was executed, reviewed, passed CI, or
merged. The session-store and configuration observers are local and read-only:
the status path makes no network request and does not write Hermes-owned files.

MCP bridge setup is also optional and intentionally conservative:

```sh
omh setup --with-mcp
omh setup --with-mcp --mcp-host codex
omh setup --with-mcp --mcp-host claude-code
omh mcp manifest
omh mcp config-recipe --host claude-code
omh mcp config-recipe --host codex
omh mcp config-recipe --host opencode
omh mcp config-recipe --host cursor
# wrapper/host adapters can record observed host load when they see it:
omh mcp observe-host --host hermes-agent --session <session-id> --event host_load --evidence-ref <host-log-ref>
```

`omh setup --with-mcp` records `mcp_mode: bridge_requested` in setup state and
keeps `observed: false` until a Hermes/MCP host records a concrete load or
tool-call event. Add `--mcp-host codex`, `--mcp-host claude-code`,
`--mcp-host opencode`, or `--mcp-host cursor` when you want setup to write the
local host config entry for the OMH stdio server. Use `--mcp-config-path` when
the host config lives somewhere non-standard, and `--mcp-command` when the host
needs an absolute installed `omh` command path.

`omh mcp manifest` prints the generic stdio MCP bridge contract, and
`omh mcp config-recipe --host ...` prints host-shaped copy-paste snippets for
common MCP-capable environments. Config text written by setup or printed by a
recipe is still only host-config evidence, not host-runtime evidence. The bridge
exposes only local `omh_status`,
`omh_recommend`, and `omh_probe` tools; it is not arbitrary shell access,
connector execution, coding dispatch, or proof that an MCP runtime is active.
`omh mcp observe-host` is for host/wrapper adapters that already observed
bridge load or use and can attach a stable evidence reference. It records
`omh_mcp_host_session/v1` metadata; it does not discover or force host loading.

The OMH plugin follows the same evidence split. `omh setup` installs the plugin
bundle and `omh doctor` can prove local import/register smoke. A Hermes host or
wrapper that actually sees the plugin load can record that runtime event:

```sh
omh plugin observe-host --host hermes-agent --session <session-id> --event plugin_load --evidence-ref <host-log-ref>
omh plugin observations
```

This writes `omh_plugin_host_observation/v1`. It is plugin load/use evidence
only; it is not coding dispatch, implementation, review, CI, merge, or proof of
unrecorded plugin calls. Observed `plugin_load`, `tool_call`, `hook_call`, or
`status_query` records count as active runtime observations. Observed
`session_end` or `plugin_unload` records are historical runtime evidence only.
`blocked` means the host or wrapper could not inspect the plugin state; it does
not preserve an older active-ready claim.

When the managed plugin is actually invoked, hosts can also pass bounded
`observation` metadata to OMH plugin tools/hooks. The plugin then records the
same `omh_plugin_host_observation/v1` event automatically, without storing raw
prompts or tool bodies. This proves only the recorded plugin tool/hook use.

### Picking work up on another surface

Audience: users first, then wrapper and plugin maintainers. F7 retired the
`omh_resume` plugin tool (no calls in 30 days), so nothing calls the reader
below in a chat today; it is described here as it stands in
`src/plugin_bundle/omh/work_resume.py`.

The reader reads the person's earlier work in this profile: each plan todo
another of their sessions declared in the last 24 hours, with its item states,
and each completion checkpoint one of those sessions froze in the last 30
days. It joins them to Hermes' own `state.db` rows for the surface, when the
session was last active, its tool-call count, and its repository name and
branch, and renders plain text newest first in the `text` field. It writes
nothing and adds nothing to any other turn.

Who is "the same person" comes only from those rows, never from the message:

- Every local surface (`cli`, `tui`, `desktop`, `acp`) is the profile's own
  user, so the TUI and Desktop see each other's plans.
- A chat-platform session counts only in a direct message: the calling row's
  `source` and `user_id` with `chat_type` `dm`. A Slack user sees their own
  earlier Slack direct messages and no one else's, which matters because one
  gateway profile serves many people. A group channel or thread is refused:
  its row names one user while anyone in the room can ask, and everyone there
  would read the answer.
- Hermes records no link between a platform user and the local user, or
  between one platform's user and another's, so those crossings are not made.
  Hermes' own `/handoff` moves a whole session to a platform when that is what
  the person wants.
- A surface that names no person (webhook, cron, a delegated subagent
  session, a shared chat), a session `state.db` does not list yet, or an
  unreadable `state.db` gets a plain statement that nothing is shown, never
  another person's work. Delegated subagent sessions and sessions the person
  archived or hid are not listed as earlier work either.

A plan whose declaring session this profile's `state.db` does not list is
never shown, so two profiles sharing one OMH home stay apart. The summary is
metadata only: no session title, activity description, deferral reason or
transcript. Plan item text that looks like a credential is redacted before
it is relayed. Items marked done are that session's declarations, not observed
results, and the text says so.

## Install Path A: Hermes-Native Skill Tap

Use this path when the target Hermes environment supports skill taps:

```sh
hermes skills tap add rlaope/oh-my-hermes
hermes skills install rlaope/oh-my-hermes/skills/omh-routing --yes
```

Use the full identifier for every tap install. A short name can resolve to
another tap's skill in current Hermes CLI releases. The router skill's directory
and its frontmatter name are both `omh-routing`.

Path A is an alternative to `omh setup`, not an addition to it. A tap install
lands in the Hermes home's own skills directory, which Hermes 0.21.6 and later
rank above the `skills.external_dirs` entry OMH manages, so on a machine that
also runs `omh setup` the tap copy hides the managed skill; older hosts refuse
the shared name as ambiguous instead. Either way the tap copy never receives
an OMH update. `omh doctor` names such a copy under `identity_conflicts`.

Install additional workflow skills when you want direct Hermes skill surfaces:

```sh
hermes skills install rlaope/oh-my-hermes/skills/ulw-interview --yes
hermes skills install rlaope/oh-my-hermes/skills/ulw-plan --yes
hermes skills install rlaope/oh-my-hermes/skills/ulw-research --yes
hermes skills install rlaope/oh-my-hermes/skills/omh-code-review --yes
```

This path reads the tap-compatible skill pack under `skills/` in this
repository. After installation, restart or refresh Hermes Agent if the target
environment requires it, then use Hermes normally:

```text
Use OMH request-to-handoff for: I want to safely add a feature to this repo.
```

Hermes should route through the installed skill guidance, name the responsible
role, and show the next action without asking the chat user to run `omh`
commands.

## Hermes CLI Release Smoke

For release candidates, OMH provides a dedicated smoke contract for the real
Hermes CLI install path. The default command is a plan-only check that can run
in CI without touching the current Hermes profile:

```sh
omh release hermes-smoke
```

The installer path has a separate first-time downloader smoke. Plan mode is
also safe for CI and only describes the isolated HOME, venv, bin directory,
command-install and installed-command checks:

```sh
omh release install-smoke
```

When you want observed evidence that `install.sh` itself works from a checkout,
run it live. This still does not mutate your real Hermes profile; OMH creates a
temporary HOME, virtual environment, and bin directory, then runs
`install.sh` and installed-command smoke inside that isolated target. It does
not run setup or doctor unless an advanced one-shot compatibility smoke opts in
with `--run-setup`:

```sh
omh release install-smoke --live --repo-root "$PWD" --install-script "$PWD/install.sh"
```

The plan also reports `installed_command_smoke` and
`first_use_status_smoke`. The first checks that the installed `omh` command is
discoverable on PATH before proving the console script can run; the second locks
the first Hermes chat/status boundary so pre-handoff status does not show
executor open/result actions.

After installing OMH into the target runtime, verify the command path too:

```sh
command -v omh
omh --help
omh release skill-content-smoke --json
omh release product-readiness --version 1.0.5 --json
omh release evidence-bundle --version 1.0.5 --write --repo-root "$PWD" --json
omh release evidence-bundle --version 1.0.5 --verify --repo-root "$PWD" --json
omh --omh-home /tmp/omh-smoke --hermes-home /tmp/hermes-smoke release hermes-smoke --install-path setup --omh-command omh --include-command-smoke
```

`release skill-content-smoke` checks the installed command package's generated
skill guidance, including router awareness and workflow context rails. It also
checks bundled role context, all-skill awareness lane coverage, full capability
manifest context, playbook capability context, standalone plugin capability
fallback coverage, fallback routing/context/boundary fields, bounded prompt
context budgets, and bounded capability payload budgets.
In short, it preserves bounded context budgets while still giving Hermes enough
OMH workflow context to route well.
It is not Hermes chat-load evidence. When an operator explicitly wants live
evidence from the target Hermes profile, run one of these:

Use `omh release product-readiness --version 1.0.5 --json` when you want a
single release-candidate card that combines skill content, G1-G10 use-case
readiness, parity contracts, and release checklist shape. It is still local
contract evidence, not live Hermes chat or executor evidence.

Use the evidence bundle when you want that local release-candidate evidence
written under `.omh/runtime/release-evidence/` for a release PR or release note:

```sh
omh release evidence-bundle --version 1.0.5 --write --repo-root "$PWD" --json
```

The bundle is not CI, live Hermes smoke, executor, delivery, merge, or GitHub
release evidence.

#### Revision-bound evidence and `--verify`

Maintainer and release-automation surface. Nobody installing or using OMH needs
to run any of it.

The bundle used to record what the gates said without recording which source
they said it about. Attached to a release, that reads as provenance for whatever
the reader assumes. It now binds to a revision, and the binding can be re-checked
without regenerating anything.

`--repo-root` names the checkout being described. OMH reads it only, never
writes to it, and records the full commit hash, the full tree hash, whether the
worktree was dirty, and a deterministic input manifest of repo-relative paths
and `sha256:` digests. Absolute paths never land in the file, and the recorded
artifact is stored by basename.

Re-check a recorded bundle with:

```sh
omh release evidence-bundle --version 1.0.5 --verify --repo-root "$PWD" --json
```

Verification is pure. It never writes and never regenerates, so a run that
disagrees with the bundle cannot silently repair it. The verdict is one of a
closed set, and exit code 0 means `matching` and nothing else:

| Verdict | Meaning |
| --- | --- |
| `matching` | Same commit, same tree, digests agree. The only exit-0 verdict |
| `dirty` | The worktree has uncommitted changes, so no clean claim is possible. Checked first and it wins over `stale` |
| `mismatched_revision` | The recorded commit is not the one you are on now |
| `stale` | Same commit, but the tree, a declared input digest, or the artifact digest moved |
| `unverifiable` | Identity is unavailable on one side, so the answer is unknown rather than assumed |
| `legacy_schema` | A pre-v2 bundle. It can never read as `matching`, because it was never bound to a revision |
| `missing` | No bundle is recorded for that version |

`--write` is fail-closed the same way. Without a usable identity, meaning no git
checkout and no explicit `--archive-digest` or `--artifact-digest`, the bundle is
still written for local use but reports `status: needs_attention` and
`publication_ready: false`, and the command exits non-zero. It never quietly
passes.

Compatibility: this is a deliberate hard bump to
`omh_release_evidence_bundle/v2`. Bundles already on disk stay exactly as they
are and verify as `legacy_schema`; that is the point, since a v1 file genuinely
was not revision-bound. The evidence index stays at v1 and only gains
`commit_sha` and `tree_sha` alongside what it already had. Release publication
regenerates the bundle from the exact tagged checkout and refuses to publish
when the binding does not hold; see [Release](RELEASE.md) and
[Distribution](DISTRIBUTION.md) for the maintainer flow.

What this proves is provenance for the recorded revision. It is still not CI,
live Hermes smoke, executor, delivery, merge, or GitHub release evidence.

```sh
omh release hermes-smoke --live --install-path tap --target-confirmed
omh --omh-home /tmp/omh-smoke --hermes-home /tmp/hermes-smoke release hermes-smoke --live --install-path setup
```

The live smoke runs the selected install path and then verifies:

```sh
hermes skills tap list
hermes skills list --enabled-only
hermes skills check omh-routing
hermes skills inspect rlaope/oh-my-hermes/skills/omh-routing
```

The tap path proves Hermes CLI install/list/check/inspect for the target
profile. The setup path proves `skills.external_dirs` discovery with
list/check plus `omh doctor`, because current Hermes CLI releases do not
reliably inspect local external-dir skills by short name. Neither path proves
that a later Hermes chat session selected OMH unless that chat response is
observed separately.

## Install Path B: OMH Bootstrap Setup

Use this path when you want a Python installer, generated managed skills,
local doctor checks, or wrapper/backend operations in the same runtime context
as a hosted Hermes wrapper.

Run the installer:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh
```

By default this installs the `stable` channel: the newest published release,
as a wheel. To pin a specific release instead, pass its version — the channel
is already the default, so naming it is optional but harmless:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_CHANNEL=stable OMH_VERSION=<version> sh
```

To track the unreleased `main` branch instead, ask for `preview` explicitly:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_CHANNEL=preview sh
```

The two channels download different artifacts, and the difference is large
enough to plan around:

| Channel | Artifact | Measured size | Measured time |
| --- | --- | --- | --- |
| `stable` (default) | `oh_my_hermes-<version>-py3-none-any.whl` release asset | 2,714,885 bytes at v1.0.6 | 0.55s |
| `preview` | `main` branch repository archive | 46,012,605 bytes on 2026-08-15 | 5.71s |

Sizes and times measured 2026-08-15 with `curl`. Two things make the gap
bigger than the byte ratio suggests. The preview archive is the whole
repository, including `assets/`, `tests/`, and `site/`, none of which is
needed to run `omh`. And GitHub *generates* `archive/refs/heads/<branch>.zip`
on demand for every request rather than serving a cached object, so preview
pays generation latency each time — on an ordinary connection that download
has been observed to take over five minutes. Release assets are static objects
served from a CDN.

Preview stays an archive because GitHub publishes release assets per tag and
there is no per-branch wheel to point at. Use it only when you specifically
need unreleased `main`.

A version-less `stable` install asks GitHub which release is newest by reading
a single redirect (`releases/latest`), which costs about 0.25s. If that lookup
fails, the installer says so and tells you to pass `OMH_VERSION` or switch to
`OMH_CHANNEL=preview`; it never guesses a URL. The installer does this lookup
itself; no `omh` command makes it. A later `omh setup`
records the release from what is installed: pip writes the exact URL it
installed into the package's PEP 610 `direct_url.json`, and setup reads the
channel, version, and source ref from that. A release wheel or tag archive
records `stable`; the `main` archive or a commit (a SHA-pinned archive, or
`pip`/`uv tool install git+...@<sha>`) records `preview` with that commit as
the source ref. npm, Bun, and Homebrew installs record the package version and
no channel, since the package manager owns that. Any other recorded URL, such
as a fork or a local wheel, is recorded as the package URL with no channel.
Pass `--channel`, `--version`, or `--package-url` to `omh setup` to name one.

> `omh update` follows the installed channel unless you [select another
> channel](#update-channels). A fresh stable install stays on releases.

Releases published before the wheel-publishing workflow existed carry no
asset. If a stable install reports a 404 for the wheel, install that tag from
the repository archive instead:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_PACKAGE_URL=https://github.com/rlaope/oh-my-hermes/archive/refs/tags/v<version>.zip sh
```

For custom release archives or local package sources accepted by `pip`, pass
`OMH_PACKAGE_URL`. To install from a fork or mirror, override
`OMH_REPO_ASSET_ROOT` and `OMH_REPO_ARCHIVE_ROOT`.

The installer creates an isolated OMH virtual environment and links the `omh`
command into `~/.local/bin` when possible. It does not run `omh setup`, register
Hermes skill directories, install plugin state, or run `omh doctor` by default.
That avoids Homebrew and distro Python `externally-managed-environment`
failures while keeping the setup boundary visible: install the command first,
then run `omh setup` when you are ready to connect OMH to Hermes.

Installer and setup output can be localized with `OMH_LANG` or `--language`.
Supported language codes are `en`, `ko`, `ja`, and `zh`:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_LANG=ko sh
omh setup --language ko
```

Installer localization is separate from routing localization. Backend routing
surfaces such as `omh recommend`, `omh playbook recommend`, and
`omh chat interact` use a deterministic local phrase layer for tested Japanese,
Chinese, Korean, Spanish, French, German, and Hindi operator-routing requests. The layer expands known
phrases into canonical routing signals, includes `locale:<code>:<label>` in the
matched evidence for scored recommendations, and never calls external
translation services. Renderable chat cards also use a small local copy catalog
for common English, Korean, Japanese, Chinese, Spanish, French, and German
operator-facing frames such as the skill picker, source finder, paper learning,
web research, image summary, and workflow-learning missed-route cards. If a
phrase or card locale is not covered, OMH falls back to the normal English
clarify or planning path instead of pretending to translate.

From the user's point of view, the intended final state matches the Hermes tap
path: Hermes can discover OMH skills and the user talks to Hermes. `omh setup`
is the bootstrap/maintenance route that produces that state through generated
skills and `skills.external_dirs`.

After it finishes, restart Hermes Agent or the hosted wrapper so it can reload
the registered skill directory.

## Set Up And Verify

Run setup explicitly after the installer, and re-run it whenever you want to
repair or refresh the local Hermes skill registration:

```sh
omh setup
omh doctor
```

The following are agent, wrapper, or operator diagnostics. Normal users do not
need to run them as part of setup:

```sh
omh list
omh runtime status
omh runtime team-readiness
omh probe
omh probe --parity
omh probe --roadmap
```

`omh setup` should report a human-readable setup summary by default, including
the setup location, overall readiness, terminal command availability, OMH
workflow path, Hermes connection path, coding request preference, profile
check, and OMH status helper state. It should not require first-time users to
understand internal config keys, topology names, MCP state, state-log entries,
or plugin manifests. It ends with the test message
([Set up OMH](#set-up-omh)). The same command with `--json` should include install and apply
steps, an `operator_summary` block, and a `hermes_native_setup/v2` block that
names the equivalent Hermes skill install path, managed skill directory, and
`skills.external_dirs` registration key. v2 marks the payload that no longer
carries the branded-TUI fields v1 did (`tui_verdict`, `steps.tui_widget`,
`steps.skin`, `steps.hermes_tui_preflight`, and `steps.apply.tui_interface`,
`skin` and `display_sections`); `steps.apply.display_release` reports what
the release took back.
`hermes_native.observed` means the local bootstrap/apply step actually ran; it
does not prove Hermes has reloaded or used the skill yet.
`discovery_status: config_registered_reload_required` means restart or refresh
Hermes before claiming the skill is visible in chat.
`omh doctor` should report a grouped health summary by default: managed skills,
runtime state, Hermes registration, target topology, optional surfaces, command
availability, issue counts, recommended next action, and the `last_doctor`
state-log entry when the runtime directory is writable. `omh doctor --json`
returns the full check payload plus `doctor_summary/v1` and `build_identity/v1`.
`omh list` should show a concise managed skill summary plus workflow lanes by
default. `omh list --json` returns the managed manifest plus
`omh_installed_skill_catalog_context/v1` and per-skill descriptions, routing
hints, examples, and evidence boundaries.
The human-default commands are `omh setup`, `omh update`, and `omh doctor`.
Several maintenance and catalog commands also print readable terminal summaries
for advanced operators: `omh install`, `omh uninstall`, `omh apply`, `omh
list`, `omh recommend`, `omh playbook ...`, `omh profile ...`, `omh probe`, and
`omh snippet --output`. Readable output does not make them normal user workflow.
Use `--json` on those commands, or set `OMH_OUTPUT=json`, when a wrapper or
automation needs the complete payload.
Plain chat preview commands such as `omh chat route`, `omh chat route-hint`, and
`omh chat interact` are also summary-first for terminal users. Use `--json` on
those commands when an adapter needs `chat_route_hint/v1`,
`chat_interaction/v1`, or another complete machine-readable envelope.
Short chat requests such as `omh update`, `omh setup`, `omh doctor`, `omh
install`, and `omh list` should stay in that maintenance lane: run the requested
command, summarize observed output, and avoid repo changes unless the user asks
for code work separately.
Agent and wrapper ledger/control-plane commands such as `omh chat session`, `omh coding`,
`omh runtime`, `omh goal`, `omh loop`, `omh memory`, `omh state`,
`omh harness`, `omh release`, and `omh demo` print JSON by design because they
are wrapper contracts rather than the normal human chat surface.
`omh runtime status` should show the local runtime artifact directory and the
latest install/apply/doctor state when those commands have run. `omh probe`
reports observable Hermes capability surfaces without mutating Hermes internals.
For MCP, `omh probe` reports the bridge server, setup preference, runtime tool
call observation, host session observation, and host config separately:
`mcp_preference` means `omh setup --with-mcp` was requested in OMH local state,
`mcp_bridge_server` means the installed command package exposes `omh mcp serve`,
`mcp_bridge_runtime` means OMH has observed a local MCP bridge tool call, and
`mcp_host_session` means a host or wrapper recorded load/session evidence with
`omh mcp observe-host`. `mcp_host_config` means OMH can currently find a
supported local host config entry for the OMH stdio bridge, such as Codex TOML,
Claude Code JSON, OpenCode JSON, Cursor JSON, or another recipe-compatible
config file. `omh mcp config-recipe --host
claude-code|codex|opencode|cursor|generic` can prepare the matching config
shape, but a written or pasted config entry is still not runtime evidence.
These fields do not prove connector invocation, coding dispatch,
implementation, review, CI, merge, or unrecorded host-specific MCP load unless
separate runtime evidence records that event.
After `omh setup` has run, `omh doctor` also checks the managed plugin manifest
plus local import/register smoke. `omh probe` reports
`plugin_distribution_ready` separately from `native_integration_claim_ready` so
operators do not mistake local install readiness for observed Hermes runtime
use. When a host or wrapper records `omh plugin observe-host`, or invokes an OMH
plugin tool/hook with bounded `observation` metadata, `plugin_runtime_observed`
can become available. `native_integration_claim_ready` can become true only when
the latest observed plugin event is active (`plugin_load`, `tool_call`,
`hook_call`, or `status_query`); observed `session_end` and `plugin_unload`
remain historical evidence only.
Use `omh runtime team-readiness` when an operator or wrapper wants to know
whether Hermes/team/swarm coding paths are ready to present. It returns
`omh_team_worker_readiness/v1` with the installed skill visibility, runtime
templates, wrapper actions, worker ACK/result requirements, and current
`runtime_observation/v1` status. If no worker event has been recorded, it should
still say `not_observed`; readiness is not worker execution. The payload keeps
`contract_status` separate from `presentation_status`, so wrappers can tell the
difference between "OMH ships this contract" and "Hermes can currently see the
installed team/ultrawork skill surface."

Use `omh probe --parity` when an operator wants the broader comparison against
common oh-my runtime capability axes. It returns `omh_parity_matrix/v1` with
available rows for skills/plugins, roles, team/swarm workers, worktree
isolation, HUD/session status, MCP/tool bridge, loop autopilot, and release
maintenance. Available means OMH has the deterministic contract or backend
surface for that axis; live runtime actions still need separate observed
evidence. The worktree row includes
`worktree_session_isolation/v1` wrapper guidance when coding handoffs need same
workspace, recommended worktree, or required worktree status before opening a
coding agent. Worktree creation is deferred to native tooling — upstream Hermes
manages worktrees (Kanban worktree-per-task since v0.15.0, Desktop Projects
since v0.18.0) or you run `git worktree add` — and OMH records
`omh_worktree_observation/v1` for the resulting worktree; that still proves
workspace isolation only, not executor dispatch or implementation.

Use `omh probe --roadmap` when the question is "what should I do next?" rather
than "what does OMH support?" It returns
`omh_capability_gap_roadmap/v1` and separates baseline product/setup gaps from
host or wrapper evidence gaps. For example, missing managed skills or Hermes
registration points to `omh setup`; missing plugin runtime, MCP host-session,
or wrapper-session observations points to the host or wrapper evidence that
must be recorded before OMH can claim those runtime states. `omh probe
--parity` includes the same roadmap so a wrapper can render capability parity
and next actions in one status card. Roadmap actions separate executable
backend commands from `operator_instruction` text so chat wrappers can render
human/Hermes guidance without treating it as a shell command.

For concrete examples that show how the installed skills should affect coding,
planning, and specialist review flows, see
[Application Cases](APPLICATION_CASES.md).

The public project site at
`https://omher.app/` is a short entry point. Treat
this `docs/` directory and the root README as the source of truth for operating
details.

## Chat Wrapper Backend Flow

If Hermes Agent is running behind a Discord bot, Slack app, or hosted chat
adapter, install `oh-my-hermes` on the same machine, container, or runtime
image that starts the wrapper.

The backend flow is:

1. The wrapper receives a user message in Discord, Slack, Telegram, or another chat
   surface.
2. The wrapper calls `omh chat interact` with the platform source and either a
   plain message or event JSON.
3. `omh` returns one `chat_interaction/v1` envelope with a renderable
   `chat_response/v1`, optional `status_card/v1`, a stable `thread_key`,
   platform-neutral actions, and a conservative `next_action`.
4. At startup or deploy time, the wrapper can call
   `omh chat native-command --source discord`, `--source slack`, or
   `--source telegram` to obtain the platform registration contract for `/omh`
   or the equivalent command/menu surface.
5. If the message is a partial command prefix such as `./`, `/`, `./o`, or
   `/om`, the wrapper renders `chat_response.state.command_preview.suggestions`
   as autocomplete when the platform supports it. If native autocomplete is not
   available for plain messages, render the returned
   `omh_command_fallback_card/v1` style card with a single `Open omh` action.
   Selecting it submits `./omh` or `/omh` and opens the workflow picker.
6. If the message is `./omh`, `/omh`, `./skills`, or `/skills`, the wrapper
   renders `chat_response.state.skill_picker.options` as a platform-native
   select menu, button list, or Hermes TUI command list. Selecting an option
   forwards the original request to that skill. This keeps installed skill
   names clean; the skills do not need an `omh-` prefix.
7. If the user asks what OMH commands, skills, or workflows are available, the
   wrapper still renders `chat_response.kind == skill_picker`. Do not ask the
   user to approve `omh list` for a catalog question; `omh_skill_picker/v1`
   already contains the workflow labels, direct invocation text, and
   routing-only claim boundary. The same response also carries
   `omh_capability_summary/v1`, which lets Hermes explain the larger
   capability lanes and representative playbooks without a second catalog
   command.
   When the wrapper needs the compact mental model rather than the full picker,
   it can use `omh context brief --json` to fetch
   `omh_context_brief/v1`: lanes, common cues, generic-tool checkpoint, optional
   route hint, and response rules without storing or echoing the raw prompt.
   If the user asks "what is OMH?" or "how do I use OMH?", `omh chat interact`
   can now return `chat_response.kind == context_brief` directly, with the same
   structured `omh_context_brief/v1` under `chat_response.state.context_brief`.
8. If the user asks what to do next after setup or install, the wrapper returns
   `chat_response.kind == quickstart` with `[omh] quickstart`, the
   `omh_quickstart_card/v1` payload, first-use Hermes prompts, and the same
   capability roadmap metadata. If the user explicitly asks for detailed status,
   the wrapper returns `chat_response.kind == status` with `[omh] status` and
   `chat_response.state.capability_gap_roadmap`. Both paths separate missing
   product setup from missing host/runtime evidence without making the user
   approve shell commands just to understand OMH health.
9. The wrapper renders `chat_response.headline`, `body`, `state`, `actions`, and
   `status_card` when present in the original channel or thread. The headline
   already starts with the visible OMH marker, such as `[omh] research`;
   adapters can read `chat_response.usage_trace` for the selected workflow,
   harness, executor, and evidence boundary without parsing prose.
   `chat_response.state.workflow_explanation` gives the same surface a compact
   why/next/not-evidence card so Hermes can explain why OMH selected this
   workflow, what the user or wrapper should do next, and which claims are
   still not observed evidence.
10. Adapters apply `chat_response.messenger_rendering` for the selected surface:
   Discord, Slack, and Telegram default to `limited_markdown`, while Hermes TUI,
   web, and generic rich Markdown surfaces default to `rich_markdown`. Render
   `chat_response.messenger_rendering.body_text` for that profile. Limited
   profiles convert wide Markdown tables into messenger-safe bullets when
   possible; rich profiles preserve tables. If a rich response is later relayed
   into a narrow chat surface, use
   `chat_response.messenger_rendering.fallback_body_text` or call
   `omh chat interact --render-profile limited_markdown`. The prefix appears
   once per response; repeat it only if the adapter splits a long answer into
   separate posted chunks.
11. If the interaction asks for clarification, the wrapper keeps the answer in
   the same thread and calls `omh chat interact` again with the updated message.
12. If the interaction presents a plan, the wrapper waits for the user to accept
   or revise it before preparing any coding handoff.
13. If the accepted interaction exposes executor or runtime selection, the
   wrapper uses the chosen profile. Codex can use the run-backed lifecycle path;
   Claude Code and generic agents use prompt-only handoffs; Hermes, OMX, the
   pi-family runtime, and OMC use runtime handoffs with team/swarm,
   worker-protocol, and worktree guidance. The wrapper records only what it
   actually observes.
14. Before dispatching to a coding profile, the wrapper runs
   `omh coding executor-readiness --executor <profile>` and reads
   `executor_readiness/v1`. OMH reuses its stored observation while that
   observation is still fresh and still bound to the same profile, tool,
   permission profile, and workspace, so the wrapper does not need a cache of
   its own. If the probe reports `missing` or `blocked`, ask the user to choose
   another coding agent, configure PATH, continue in Hermes, or keep a
   prompt/runtime handoff. Retry only after that state changes. If it reports
   `stale`, read `pre_handoff_repair_card/v1` for the missing prerequisite and
   the repair commands, and keep the handoff prepared instead of dispatching.
   Readiness is not dispatch, implementation, review, CI, or merge evidence.
15. If the wrapper observes Hermes target metadata such as `agent_ref`,
   `agent_count`, or `hermes_home`, `chat_interaction/v1` may include
   `target_notice` and `target_topology`. Render the concise notice or
   `apply_target_change` action before treating single-to-multi or
   multi-to-single target changes as persistent setup state. When target
   identity metadata is present, `thread_key` is scoped by that target so two
   Hermes agents in the same channel do not share wrapper session state.
16. If the wrapper has local memory-like context candidates, it can run
   `omh memory inspect` and attach a conflict-free `handoff_context_pack/v1` to
   the later handoff. Conflicting or stale assumptions must be shown as memory
   review, not silently reused.
17. Status updates use `omh coding lifecycle report` or
   `omh chat interact --run <run-id>` and stay in the same thread.
18. Hermes still starts with its normal config and reads `skills.external_dirs`;
   `omh apply` makes sure `~/.omh/skills` is included in that discovery list.

`omh` provides deterministic local contracts for command registration, fallback
cards, workflow selection, handoff, and status. The active Hermes wrapper owns
the transport session, platform registration side effect, and later observed
evidence updates.

For a hosted bot, the practical bootstrap shape is usually:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh
omh setup
omh doctor
```

Then restart the bot process so Hermes reloads its config and skill directory.

Minimal wrapper calls:

```sh
omh chat interact --source discord --json --event-json event.json
omh chat interact --source slack --json "risky refactor"
printf '%s' "$SLACK_TEXT" | omh chat interact --source slack --json --stdin
omh chat interact --source discord "risky refactor"
```

The default terminal output is a compact operator summary. Wrappers and adapters
should pass `--json` when they need the machine-readable
`chat_interaction/v1` envelope. The summary keeps the usual chat actions visible
for operator QA; JSON remains the complete backend contract.

If the wrapper can identify the current Hermes agent target, include that as
metadata rather than asking the user to choose a command:

```json
{
  "message": {"id": "m1", "content": "risky refactor", "channel": "dev"},
  "agent": {"id": "hermes-dev-1"},
  "runtime": {"hermes_home": "/srv/hermes/dev", "agent_count": 2}
}
```

With `--auto-apply-target-change`, OMH persists the observed target registry
update and registers the managed skill directory for the reported
`hermes_home`. Without that flag, the wrapper gets a pending
`apply_target_change` action and should ask the user before persisting the
single-to-multi or multi-to-single setup change. The action payload includes
`target_observation.source_metadata`, which is the sanitized metadata needed to
apply that exact target update without storing or replaying the raw chat prompt.

Choose an executor profile for an accepted coding handoff:

```sh
omh chat session select-executor "$session_id" codex
omh chat session select-executor "$session_id" claude-code
omh chat session select-executor "$session_id" generic
```

Check the selected coding agent before dispatch:

```sh
omh coding executor-readiness --executor codex
omh coding executor-readiness --executor claude-code
omh coding executor-readiness --executor omx-runtime
```

If the result is `missing` or `blocked`, keep the handoff prepared and ask the
operator whether to choose a different coding agent, configure PATH, continue in
Hermes, or use a prompt/runtime handoff. Do not treat this probe as proof that
the coding agent ran.

If the result is `stale`, an earlier observation no longer describes this
machine: it aged past its window, or the profile, tool, permission profile, or
workspace it was bound to changed. The payload names the gap in
`pre_handoff_readiness/v1` and the repair path in
`pre_handoff_repair_card/v1`. Keep the handoff prepared, run the card's
commands, and re-observe readiness explicitly:

```sh
omh coding executor-readiness --executor codex --force
```

Agent and wrapper operators can record a bounded local capability observation
separately when the host has actually exposed it. This is a control-plane
artifact, not a normal user command and not a substitute for executor, review,
CI, or merge evidence:

```sh
cat > capability-observation.json <<'JSON'
{
  "parallel_agents": {
    "status": "host_observed",
    "scope": {"host": "local", "surface": "native_subagents"},
    "evidence_ref": "host-probe:codex-subagents",
    "observed_at": "2026-07-15T00:00:00Z"
  },
  "visual_qa": {"status": "unknown"}
}
JSON

omh coding capability-snapshot record --executor codex --capabilities-json capability-observation.json
omh coding capability-snapshot inspect --executor codex
omh coding capability-snapshot validate --executor codex
```

`executor_capability_snapshot/v1` stores only bounded capability status,
scope, and evidence references under `.omh/coding/executor-capability-snapshots/`.
It does not select an executor, dispatch work, or claim implementation,
verification, review, CI, merge-readiness, or merge happened.

Review stale local context before a handoff:

```sh
omh memory inspect --fixture wrapper-memory.json
omh memory pack --fixture wrapper-memory.json --executor codex --session-id "$session_id" > handoff-context.json
omh chat session prepare-handoff "$session_id" --context-pack handoff-context.json "risky refactor"
```

`memory_review_card/v1` is separate from `status_card/v1`. It can drive
`keep_memory`, `forget_memory`, `update_memory`, `change_memory_scope`,
`apply_memory_updates`, and `show_memory_status` buttons. Approved changes are
written only to `.omh/memory/`; OMH does not read or mutate opaque Hermes
internal memory.

Codex lifecycle calls after the wrapper has an accepted Codex coding handoff:

```sh
start_json="$(omh coding lifecycle start --executor codex --record "risky refactor")"
run_id="$(printf '%s' "$start_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["run"]["run_id"])')"

# Dispatch to the external Codex executor outside OMH, then record the
# wrapper-observed transition.
omh coding lifecycle dispatch --run "$run_id"
omh coding lifecycle result --run "$run_id" --result completed --evidence-ref codex-log
omh coding lifecycle verify --run "$run_id" --completion-status completed
omh runtime review --run "$run_id" --status passed --reviewer code-review --evidence-ref review-comment
omh runtime ci --run "$run_id" --status passed --check "unit:passed"
omh runtime merge --run "$run_id" --ready --target-branch main
omh coding lifecycle report --run "$run_id"
```

The lifecycle commands write the same local runtime artifacts as the lower-level
runtime commands. They reject invalid transitions, keep prepared handoff separate
from execution evidence, and continue to block final completion copy when review
verification, review, CI, or merge-readiness evidence is missing.

Lower-level debug surfaces remain available when an adapter needs them:

```sh
omh chat route --source discord --record --json "risky refactor"
omh chat route --source discord "risky refactor"
omh hermes plan --source discord --record --plan-file <reviewed-plan.md> "risky refactor with review"
omh hermes plan-accept .hermes/plans/<accepted-plan.md>
omh coding delegate --executor codex --source discord --record --from-plan .hermes/plans/<accepted-plan.md>
omh coding delegate --executor claude-code --source discord --record "risky refactor"
omh runtime delegation-status --run <run-id>
```

`omh chat route` prints an operator-readable lower-level route decision by
default. Adapters should pass `--json` when they need the complete
machine-readable payload.

`omh hermes plan --record` writes a draft `hermes_plan/v1` Markdown artifact
under `.hermes/plans/`. Each plan includes a deterministic `quality_gate` and
`deep_interview` block. Weak planning requests may also write `.hermes/context/`
so Hermes can ask one blocking clarification. Review gates remain
`not_observed` unless the wrapper can prove a separate review happened.

The sections of that file are generated. To record a plan someone reviewed, pass it
with `--plan-file <path>`: the file replaces the generated sections and the front
matter says `plan_body: reviewed`. Without it the file says `plan_body: scaffold`,
and `plan-accept` refuses it with exit code 2 and a message that names the fix:
record the reviewed plan with `--plan-file` and accept that file. To accept the
scaffold on purpose, pass `plan-accept --allow-scaffold`; it then returns
`reviewed_body: false` and a `say`. `--input-bundle` (with `--plan-file`)
records planning input that `plan-accept` refuses. Stdout `plan.goals` and `plan.options` stay generated either way;
the recorded file is the plan.

The stdout JSON also includes `wrapper_contract`. Wrappers should use that JSON,
not the Markdown body, to decide the next local action. If
`wrapper_contract.coding_delegate.available` is `true`, the listed
`argv_template` is an adapter contract for preparing a lower-level delegation
after plan acceptance; `available` does not mean the plan can be accepted yet.
On a scaffold record, `coding_delegate.acceptance_requires` (the same value as
`decision_gate.acceptance_requires`) says acceptance first needs the reviewed
plan recorded with `--plan-file`. Use the accepted plan artifact or generated context pack
as the executor context; Discord/channel text is only a summary. If
`coding_delegate.available` is `false`, follow `next_action` and do not dispatch
coding work.

For hosted bots, run these commands inside the same container, virtual
environment, or user account that owns the wrapper runtime. If the wrapper can
observe executor, review, verification, CI, or merge evidence, record it
explicitly; otherwise keep the status conservative.

Wrapper-facing golden examples live under `examples/wrapper-golden/`. They show
the expected `chat_response/v1` copy, `deep_interview_contract/v1`, optional
`status_card/v1`, and platform-neutral action ids for clarification, planning,
handoff, review, CI, merge-ready, merged, and contradictory-evidence states.
`examples/wrapper-golden/harness-quality.json` shows how wrappers can map
`harness_quality/v1` into visible buttons, progress steps, and overclaim guards.

To inspect the live catalog contract that generated skills and wrappers share:

```sh
omh docs workflows --json
omh docs workflows --installed
omh harness list
omh harness inspect planning
omh harness validate
```

`omh docs workflows --installed` renders the same reference narrowed to the
skills the local install manifest records; it needs an install, and it cannot
be combined with `--json` or `--check`.

Use `omh runtime export --redacted` when you need a portable support artifact.
Exports redact prompt, response, token, secret, key, and password-shaped fields by
default while preserving proof fields such as run status, event names, observed
delegation flags, and wrapper completion status.

## What Gets Recorded

`omh` records runtime metadata only by default:

- setup/install/apply/doctor summaries in `~/.omh/runtime/state.json`,
  including `release_source_commit` -- the comparable remote `main` identity
  `omh update-check` compares against, recorded only on the preview channel
  and only when update-check is not `off`
- workflow run envelopes in `~/.omh/runtime/runs/<run-id>/run.json`
- append-only run events in `events.jsonl`
- append-only lifecycle observations in `~/.omh/runtime/journal/events.jsonl`
- wrapper chat sessions in `~/.omh/runtime/wrapper_sessions/<session-id>/`
- delegation observation in `delegation.json`
- prepared coding handoffs in `coding_delegation.json`
- wrapper observation in `wrapper.json`
- review, CI, and merge evidence in `review.json`, `ci.json`, and `merge.json`
- paper-learning cards and chunk ledgers in
  `~/.omh/paper-learning/<paper-id>/card.json` and `ledger.jsonl` (see
  [Paper reading progress](#paper-reading-progress-agent-reference))

Prepared handoff is never treated as implementation, review, CI, or merge
evidence by itself. If the wrapper cannot prove that a step happened, status
should stay `prepared_not_observed`, `not_observed`, or `not_available`.

### Paper reading progress (agent reference)

The `paper-learning` skill explains a supplied paper section by section and
ends each chunk with covered / next / missing. `omh paper` is the store that
carries that ledger across Hermes sessions; Hermes runs it for the user, who
asks in chat ("explain this paper, pick up where we left off").

```sh
omh paper plan --title "Attention Is All You Need" --source ./paper.pdf --level expert
omh paper progress <paper-id> --covered Abstract --covered Introduction --next Method
omh paper list
omh paper show <paper-id>
omh paper validate
```

- `plan` writes `paper_learning_card/v1` to
  `$OMH_HOME/paper-learning/<paper-id>/card.json`. A `--source` that names a
  local file is recorded with its absolute path, size, and SHA-256 so a later
  session can tell it is the same bytes; the file is never parsed. The size is
  read before the bytes, a file above the 256 MiB hash budget records
  `hash_skipped: over_budget` instead of blocking, a file that changes while
  it is being hashed is refused, and a file that cannot be read refuses the
  plan with `source_unreadable` and writes nothing. A URL or a reference such
  as `arxiv:1706.03762` is recorded as text. `--level` accepts the four
  contract levels and their aliases and refuses anything else rather than
  recording `choose`. `--section` (repeatable) replaces the ten default
  sections and must not be empty; `--source-state`, `--observed-section`,
  `--missing-section`, and `--evidence-ref` record what a host already
  observed.
- `progress` records one explained chunk: `--covered` sections become
  `explained` in the coverage ledger, `--missing` sections become `missing`,
  `--next` names where to resume (default: the first pending section), and
  `--note` keeps a short resume note (500 characters at most; the explanation
  itself stays in chat). Explaining a section is not the same claim as having
  seen its text: `--covered` never moves the card's `source_state`. Only
  `--observed-section` and `--source-state` do, and on this path both need
  `--evidence-ref` (or one already on the card). A section recorded missing
  cannot be covered until the same call records it observed. Each call
  appends one line to `ledger.jsonl` and then rewrites the card, both under
  one lock, so concurrent chunks serialize; the ledger is the history and the
  card its projection, so a failure between the two writes leaves the history
  complete and the card one chunk behind, which `validate` names. Section
  names must already be in the ledger; a typo is refused rather than becoming
  an eleventh section.
- `list` and `show` print plain text by default with the reading status
  (`not_started`, `in_progress`, `waiting_for_missing_sections`,
  `complete`), the covered and missing sections, and the next section.
  `list` orders records by their recorded creation instant (two plans in one
  second keep the order they were recorded), shows the latest 20 and says so
  when more exist; a linked directory under the store is skipped, the way
  `show` refuses its id. Pass `--json` or set `OMH_OUTPUT=json` for the full
  payload.
- `validate` exits 1 when a card fails its schema, a ledger line does not
  parse, a directory name disagrees with its `paper_id`, or the ledger length
  disagrees with the card's `progress_count`. A record `list` cannot read is
  counted and named in `unreadable_records` rather than dropped, and `show`
  or `progress` on one reports `record_corrupt` (as opposed to
  `record_not_found` for an id that has no record) instead of a traceback.

What the store proves is where reading stopped and which bytes the source
had. PDF extraction, page counts, figure OCR, citation checks, and the
correctness of an explanation stay `not_observed` until a host records them;
the card keeps that list and every JSON payload carries the same boundary.

## Review Checklist

Before calling the bot integration ready, verify these points:

- The installer ran in the same runtime context as the Discord, Slack, or hosted
  chat wrapper.
- `omh doctor` reports the managed skill directory as installed and registered.
- The bot process can read the same Hermes home/config that `omh apply` updated.
- The bot was restarted after installation or update.
- `omh chat interact --source discord "<message>"` or
  `omh chat interact --source slack "<message>"` returns a
  `chat_interaction/v1` envelope with a renderable `chat_response/v1`.
- The route contains `route_explanation/v1` with the selected workflow, why it
  was selected, the next action, a wrapper-ready `recommended_reply`, a
  `primary_action_label`, a `primary_action_hint`, and a short list of states
  that are not evidence yet. Special OMH intro, quickstart, status, and catalog
  routes refresh this card after they override the base route.
- Common non-English requests should preserve the user's original text while
  routing through deterministic locale hints when a tested phrase matches. For
  example, Japanese or Chinese payment-failure reports route to
  `feedback-triage`, French or Hindi safe-feature requests route to a plan
  surface, and Spanish, French, German, or Hindi issue-to-PR requests route to `github-event-ops`
  without claiming machine translation happened.
- Common non-English card frames should use the local wrapper copy catalog when
  available, while keeping contract terms such as `Route for me`,
  `source-finder plan`, and evidence boundaries visible for adapters.
- The rendered `chat_response` does not expose `omh`, argv arrays, or shell
  command text to the end user.
- Clarification and fallback interactions do not expose `send_to_executor` or
  `send_to_codex`.
- `omh chat route --source discord --record "<message>"` returns a route action
  and writes `routing.json` in the same runtime context as the wrapper when the
  lower-level route command is used.
- `omh coding delegate --executor codex --source discord --record "<message>"`
  returns a `coding_delegation/v1` payload and writes `coding_delegation.json`
  with status `prepared_not_observed` when the payload contains a real Codex
  `executor_handoff`.
- `omh coding delegate --executor codex --record --from-plan <accepted-plan.md>`
  uses the accepted `hermes_plan/v1` artifact as executor context. Draft plans
  are rejected unless an operator explicitly passes the override flag.
- `omh coding lifecycle start --executor codex --record "<message>"` creates a
  prepared Codex handoff lifecycle without storing the raw prompt body by
  default.
- `omh coding delegate --executor claude-code --record "<message>"` and generic
  profiles return a `coding_prompt_handoff/v1` prompt-only payload without
  creating a lifecycle run.
- `omh coding delegate --executor hermes --record "<message>"` and
  `omx-runtime` / `pi-family-runtime` / `omc-runtime` return a
  `coding_runtime_handoff/v1` payload with runtime, team/swarm,
  worker-protocol, and worktree guidance without creating a lifecycle run.
- Coding handoffs include `worktree_session_isolation/v1` so wrappers can show
  Prepare worktree before opening an executor when risk or parallelism calls for
  isolation. The plan remains `prepared_not_observed` until a wrapper invokes
  or observes the workspace action. Worktree creation is deferred to native
  Hermes tooling (Kanban worktree-per-task, Desktop Projects) or a manual `git
  worktree add`; once the worktree exists,
  `omh worktree bind --path <worktree> --executor codex --session <session-id>`
  returns the safe wrapper recipe for opening or attaching the selected coding
  agent from that worktree. Linked runtime ladders still require separate
  `runtime_observation/v1` records.
- Executor-choice, runtime-handoff, clarify, fallback, and prompt-only handoffs
  return `runtime.recorded=false`; wrappers should not expect
  `runtime.run.run_id` for those paths.
- Codex handoff payloads expose `codex_skill` plus
  `codex_invocation.dispatch_text_template`, for example
  `$ai-slop-cleaner {message}`. The wrapper replaces `{message}` only when it
  dispatches to Codex.
- `omh memory pack` attaches `context_pack` only when no unresolved memory
  conflict remains; otherwise the handoff contains `context_pack_blocked`.
- `omh memory apply --batch <file>` is a compatibility report: it returns
  `review_required` and never writes. Reviewed scope updates go through
  `omh memory batch-stage`, `batch-review`, and `batch-apply --apply`, which
  writes only under `.omh/memory/`.
- `omh coding lifecycle result --run <run-id> --result completed` is rejected
  until `omh coding lifecycle dispatch --run <run-id>` records dispatch
  observation.
- `omh coding lifecycle report --run <run-id>` does not claim final completion
  while executor, verification, review, CI, or merge-readiness evidence is
  missing.
- `omh hermes plan --source discord --record --plan-file <reviewed-plan.md> "<message>"`
  writes a `hermes_plan/v1` artifact holding the reviewed plan under the same
  Hermes home that the bot uses. Without `--plan-file` the file holds only the
  generated scaffold: stdout reports `quality_gate.readiness:
  needs_reviewed_body`, `coding_handoff_ready: false`, `next_action:
  record_reviewed_plan` and `decision_gate.acceptance_requires` (the recorded
  file's quality gate and next action say the same), and
  `omh hermes plan-accept` refuses the file with exit code 2 unless
  `--allow-scaffold` is passed.
- That planning command does not create a runtime `run.json` or
  `coding_delegation.json`; `.hermes/plans/` is a user-facing draft surface, not
  observed execution evidence.
- If a wrapper needs machine-readable planning fields, use the stdout
  `hermes_plan/v1` JSON payload as the contract for routing, quality gate and
  wrapper fields; the Markdown file holds the plan text an executor is handed
  (stdout `plan.goals` and `plan.options` stay generated).
- For implementation-shaped draft plans, the stdout
  `wrapper_contract.coding_delegate.argv_template` is the handoff bridge to
  `omh coding delegate --executor <selected-executor> --record --from-plan <accepted-plan.md>`;
  run it only after plan acceptance and pass the accepted artifact or context
  pack, not the original Discord/channel summary. The template's executor is
  the setup profile's default executor, else `generic`; a run-backed Codex
  handoff needs `--executor codex`, because `--from-plan` without `--executor`
  resolves the same default as a plain `omh coding delegate`.
- A chat message that strongly names a workflow reaches Hermes with installed
  skill descriptions available after the wrapper dispatches to Hermes.
- `omh runtime record` can create a run and `omh runtime show <run-id>` can read
  it from the same runtime context.
- `omh probe` reports managed skills and external skill directory registration
  as available before any deeper integration claim is made.
- If skills do not appear, run `omh setup`, then `omh doctor`, then restart the
  bot again.

Current limitation: `omh chat interact`,
`omh chat route`, `omh coding delegate`, and `omh coding lifecycle` choose
contracts and record local metadata. Hermes Agent and the selected
executor/runtime still provide the actual conversation, execution, GitHub, CI,
and merge evidence that OMH later records.

## Update

Update the installed `omh` command package and then refresh the managed skill
pack:

```sh
omh update
omh doctor
```

Most users should run only `omh update`. Homebrew, Bun, and npm launchers record
their package-manager provenance; the update runs that manager's native
upgrade, re-enters the updated CLI, refreshes the managed skills, and records a
concise update log. The curl and PowerShell installers follow the same sequence
through their managed virtual environment and recorded preview/stable source.
If `omh` is running from a pip, pipx, distro, source checkout, or custom Python
install that OMH cannot safely mutate, the update still refreshes workflows but
prints
`OMH command: not updated (workflows only)` plus the installer command needed to
update the CLI itself. Successful command package updates print a compact line
such as `OMH command: 1.0.1 -> 1.0.4 (updated)` or
`OMH command: main@old -> main@new (updated)` before the workflow summary.

### Update channels

For curl and PowerShell installs, choose a default once, then run `omh update`
whenever you want the latest build on that channel:

```sh
omh update --set-channel main
omh update --dry-run
omh update
```

`main` (also called `preview`) downloads the unreleased
[upstream main archive](https://github.com/rlaope/oh-my-hermes/archive/refs/heads/main.zip),
regardless of your current directory, fork, or Git remotes. To return to the
newest published release without looking up a version:

```sh
omh update --set-channel release
omh update
```

`release` (also called `stable`) uses the published version from npm's `latest`
and the matching GitHub release wheel. Switching from `main` can install an
equal or older version. A failed lookup never switches you to `main`.

`--set-channel` only saves a preference in the install's `self-update.json`,
shared by all profiles using that command. It does not download or install
anything. Add `--dry-run` to preview the setting without saving it. JSON reports
the canonical channel (`preview` or `stable`). Without a saved choice, updates
follow the installed package's source, falling back to `preview` if unknown.

For one update only, use `omh update --channel main` or
`omh update --channel release`. The next plain `omh update` follows the prior
default. Package-manager and unmanaged installs cannot save a channel.

### Package-manager command updates

When Homebrew, Bun, or npm installed the command, `omh update` uses the matching
native command automatically:

| Installed with | Upgrade command |
| --- | --- |
| Homebrew | `brew upgrade rlaope/tap/omh` |
| Bun | `bun update -g --latest oh-my-hermes` |
| npm | `npm update -g oh-my-hermes` |

If the manager update fails, OMH stops before refreshing content and reports the
manager error. Do not run the curl installer over a package-manager
installation; that creates a second independently managed `omh` command.

Advanced operators using installer-managed commands can still pin or test a
different command package with
`omh update --channel stable --version <version>`.
Package-manager installs take a plain `omh update`, not `--channel release`
or `--channel stable`. They reject `--version`, `--package-url`, and
`--source-ref` rather than silently installing a different release; use that
manager directly for an intentional CLI rollback. They also refuse
`--channel preview` (or `main`): the package carries one release wheel, so the
manager can only install a release, and to track `main` you reinstall with the
installer and `OMH_CHANNEL=preview`. `omh update --channel local --from-skills-dir ./skills` refreshes
workflow content only and does not replace the command package, plugin bundle,
or Hermes registration. These flags are for release validation, fixtures, or
intentional rollback testing. Local modifications block updates unless
`--force` is supplied.

Run `omh doctor` after an update, then restart Hermes Agent. `omh update`
refreshes existing Hermes registration along with the plugin bundle; use
`omh setup` only when doctor reports that first-time setup or a repair is still
needed. Rerun the installer manually only when `omh update` says the command
package was not updated, or when you intentionally want a one-shot reinstall
from a specific source ref. The installer passes command-package update
evidence into OMH so the state log can show version/ref movement such as
`1.0.1 -> 1.0.4` or `main@old -> main@new` when `OMH_SOURCE_REF` is provided:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_SOURCE_REF=main@<sha> sh
```

Successful setup, install, update, and doctor runs record concise state logs
under `~/.omh/runtime/state.json` as `last_setup`, `last_install`,
`last_update`, or `last_doctor`. The logs record operator status, managed skill
count, source metadata, command-package status, and health summaries without
storing raw chat prompts.

### Staged installer updates and recovery

Applies to installer-managed commands only: the curl installer, the PowerShell
installer, and any install whose `omh` launcher lives under the managed root
(`~/.local/share/omh` on POSIX, `%LOCALAPPDATA%\omh` on Windows). Homebrew, Bun,
and npm installs keep delegating to their own package manager and are untouched
by everything in this section, as are pip, pipx, distro, and source-checkout
installs.

An installer-managed `omh update` no longer upgrades the running environment in
place. It runs as a transaction:

1. Take an enforced lock. A second `omh update` on the same machine stops
   immediately with `another omh update is already in progress; no changes were
   made` rather than racing the first one.
2. Reconcile anything a previous interrupted run left behind (see below).
3. Stage the new release into a fresh generation directory, entirely separate
   from the one you are running.
4. Smoke-test the candidate: import the package, read its version, render its
   workflow pack.
5. Move the `current` pointer to the candidate. This is one atomic rename and it
   is the only step that makes the new version visible.
6. Re-enter through the pointer to confirm the activated version actually runs.
7. On success, keep the previous generation as the known-good fallback and
   collect the rest, except a generation something still runs from: the one
   current at each running Hermes gateway's last recorded start, and the one
   an open OMH TUI started on (it holds an OS lock on a file under
   `generation-holds/` until it exits). When the activation history cannot
   say which generation a gateway started on, every generation created before
   that start is kept, and the update prints a `note:` saying so; an update
   collects them once that gateway has restarted, or once its `gateway.pid`
   record is gone. A SIGTERM sent to `omh` alone releases the TUI's hold while
   the TUI itself runs on. On failure, attempt to
   move the pointer back and re-enter the previous generation; shared-resource
   restoration must succeed before recovery is considered complete.

A successful update ends by naming what it moved between, read from the two
generations' own files. A generation built from one of this repository's
GitHub archives knows its commit (see [Build identity](#build-identity)), so an
update between two `main` commits says so even when the release version did
not move, and an update with nothing new on `main` says it is already there:

```text
OMH update complete: command and workflow pack activated together.
  oh-my-hermes 4.0.6 main@1a2b3c4d → main@5e6f7a8b
  oh-my-hermes 4.0.6: already at main@5e6f7a8b
```

The first update onto such a generation names only the old version, and a
release wheel, built from a checkout, names versions only
(`oh-my-hermes 4.0.5 → 4.0.6`). `omh update --json` carries the same facts as
`identity_change` (`update_identity_change/v1`): `status` (`changed`,
`unchanged`, `previous_unrecorded`, `version_changed`, `unrecorded`),
`previous` and `current` (`version`, `ref`, `commit_sha`, empty when not
recorded), and `version_changed`. No commit count is shown: counting needs a
GitHub API call, which `omh update` does not make.

The pointer makes the command/workflow-pack selection atomic, not all shared
resource changes. Both things that consume the
install are spelled beneath it and never in resolved form: the `omh` launcher
resolves through `current/venv/bin/omh` (`current\Scripts\omh.exe` on Windows),
and the workflow pack Hermes reads is registered in `skills.external_dirs` as
`current/skills`. Because both names stay fixed, the command you run and the
pack Hermes serves always come from the same generation. There is no observable
moment, including a crash mid-update, where you get the new command with the old
pack or the reverse. A Hermes process that was already running resolved
`current/skills` when it first read it and keeps that path until its
`config.yaml` changes; the update moves the modification time of each
`config.yaml` that names the pointer, so new conversations and skill loads
resolve the new pack without a restart (see [Bot Profiles](#bot-profiles)).

On disk, under the managed root:

```text
current -> generations/<id>     # the single activation pointer
generations/<id>/venv           # that generation's command environment
generations/<id>/skills         # that generation's workflow pack
self-update.json                # private activation state and optional update_channel (self_update_state/v1)
generation-holds/               # lock files of open OMH TUIs, one per process
venv/                           # the pre-generation environment, kept as fallback
```

What you see when something goes wrong:

| Situation | What happens | What you get back |
| --- | --- | --- |
| Staging or download fails | Candidate deleted before anything is activated | The install you already had, untouched |
| Candidate fails its smoke checks | Candidate deleted before activation | The install you already had, untouched |
| Activated version fails the post-activation run | Attempt pointer rollback and restoring reentry | Previous command/pack selected if rollback succeeds; shared resources restored only if reentry succeeds |
| Only a bot profile fails its refresh | The activated version stays; the update exits `3` and names each profile | The new install, plus the profiles to repair |
| Restoring reentry also fails | Retain recovery marker and candidate anchor; report failed restoration | Recovery still required, not a healthy restored install |
| Machine dies mid-activation | Next `omh update` reconciles the marker and retries the required activation/restoration step | Command/pack remain paired; restoration can still fail |
| Two updates at once | The second refuses to start | No partial work |
| You want the previous version back | `omh update --recover-known-good` selects and checks a retained generation | Restoration is reported only after its reentry succeeds |

When candidate activation fails and restoring reentry also fails, the persisted
`activation_in_progress.restore_required` marker remains true and records the
candidate/previous anchors. JSON reports `rollback.status: failed`, an empty
`rollback.restored`, and `recovery.status: required` / `action: restore_failed`,
with the failure reason. Do not delete the retained candidate or clear the
marker by hand. Preserve the reported paths and failure evidence, resolve the
reported restoration error, then retry `omh update`: pending restore intent
allows only restoration until it succeeds, not a fresh candidate activation.
A healthy restoring reentry clears the marker and permits candidate cleanup,
and that same run then goes on to stage the update it was asked for; the
original attempted update still reports failure rather than success. While the
marker is open, `omh doctor` reports it as `staged_update_recovery`, and the
update's own report leads with "could not restore the previous generation:
recovery is required".

A bot profile that fails its refresh no longer rolls the update back. The
previous generation fails on the same profile, so a rollback cannot repair it,
and its restore would fail the same way on every later run. On 2026-11-04 four
bench profiles whose `plugins/omh` links pointed at deleted worktrees did
exactly that. The update now keeps the activated version, prints each
profile's failure, and exits `3`; any failure in the update's own home still
exits `1` and rolls back. A `plugins/omh` that is a link to a path that no
longer exists holds no plugin anyone owns, so update replaces it with the
released bundle without `--force` and prints a `Repaired …` line naming
where the link pointed. A link to an existing tree OMH did not write still
needs `--force`.
Pointer rollback alone does not prove shared-resource restoration or reverse
all user/plugin state. Run `omh doctor` after recovery and inspect any remaining
profile failures before treating the install as healthy.

A staged generation's venv is created from the same stable base interpreter
the installer used, not from the base the running `omh` resolves to. Run from
inside a venv, `python -m venv` links the new venv to that venv's base with
every symlink resolved, which on a Homebrew framework build is the
version-pinned keg (`/opt/homebrew/Cellar/python@3.15/3.15.0/...`); a later
`brew upgrade` plus cleanup removed it and left `omh` failing with
`bad interpreter`. The update reads `pyvenv.cfg` in the running venv and in
the bootstrap venv (`venv/` above, which cleanup never collects). From each it
follows `command` back to the interpreter that created it, then tries its
`home` folder's `pythonX.Y` (`python.exe` on Windows). Every creator is tried
before every `home`, so a chain an older `omh` built, whose middle
generations cleanup has since deleted, still reaches the installer's base
through the bootstrap venv. It takes the first candidate that runs the same
major.minor and ABI flags (`t` free-threaded, `d` debug) as the running `omh`,
probing each once for at most 10 seconds and all of them for at most 20, and
otherwise keeps the interpreter it would have used before. A move to another
minor release (3.15 to 3.16) still needs a fresh install.

A generation staged before this fix may already point at a removed keg, or at
one the next upgrade removes. `omh doctor` reports both as
`generation_base_python` and prints the repair command with this machine's
paths. A `home` folder that is itself a link, such as uv's minor-version
folder, moves with patch upgrades and is not reported. When the removed keg leaves `omh` unable to start at all, run the
repair yourself from the stable interpreter, substituting your own minor
version for `3.15`, then update as usual:

```sh
gen=~/.local/share/omh/generations/<id>/venv   # the id the launcher's error names
rm "$gen/bin/python3.15"                        # the dangling link; --upgrade keeps an existing link
/opt/homebrew/opt/python@3.15/bin/python3.15 -m venv --upgrade "$gen"
omh --version
```

`omh update --recover-known-good` refuses rather than guesses when no retained
generation exists. If the activation state file is unreadable or carries a schema
this version does not know, the update fails closed, names the file, and points
at that same recovery flag instead of rewriting it.

Installs made before this layout existed migrate lazily, and only once. On the
first staged update, after the candidate has passed its smoke checks, OMH creates
a bootstrap generation that links to the environment and pack you already have,
points `current` at it, retargets the launcher, and rewrites the Hermes
registration. Every step of that happens while both names still resolve to the
old pair, so an interruption anywhere in the migration leaves you on the version
you were already running. A candidate that fails staging or smoke never triggers
any of it. The pre-generation environment and the pack at `~/.omh/skills` survive
as fallback targets and are never collected while they are retained. You are not
asked to rerun `omh setup`, and `omh uninstall` collects the pointer, the
generations, and the state file through its normal dry-run and kept-file
reporting.

`omh update --json` reports the transaction as
`command_package_self_update/v1`, with a `phase` naming how far it got
(`staging`, `verification`, `migration`, `activation`, `post_activation`,
`recovery`, `cleanup`) plus `rollback` and `cleanup` records. `ok` is true only
after the post-activation run through the pointer succeeded, so a payload that
stops at an earlier phase is a report of what did not happen, never a claim that
the new version is live.

Windows: `current` is a directory junction, so activation and bootstrap links
do not require Developer Mode or an elevated shell. The `omh.cmd` shim is
atomically rewritten to the literal `current\venv\Scripts\omh.exe` path; it does
not name a resolved generation. Deterministic Windows seams cover activation,
rollback, junction-creation failure cleanup, bootstrap links, and the shim.
Live Windows behavior under real file locking remains **Not-tested**.

### Startup update check (opt-in)

By default, `omh`/`hermes` never runs this check on launch. It is separate
from the OMH TUI's update notice (see [The OMH TUI](#the-omh-tui)), which asks
npm for the latest published version at most once a day unless it is turned
off. Choosing `off` here (`omh update-check set --mode off`) turns that
notice off too: what counts is a mode stored in
`<omh_home>/setup-profile.json`, so a home without a stored mode keeps the
notice on, and `notify` or `auto` leaves it on. `omh theme update-check off`
turns off only the notice. `omh update-check`
turns on a bounded, best-effort comparison against the `main` branch of
`rlaope/oh-my-hermes`, not your checkout's `origin`. It runs right before
bare `omh` opens the OMH TUI. This is `omh`'s own launch door
(`commands/bare_launch.py`); bare `hermes` execs your Hermes install directly and
never passes through this process, so it never runs this check.

```sh
omh update-check status
omh update-check set --mode notify              # one-line notice when behind
omh update-check set --mode auto                 # runs `omh update` automatically
omh update-check set --mode off                  # shipped default
omh update-check set --interval-hours 12          # default is 24, 1-8760 accepted
```

`omh setup` does not ask about this and writes nothing. With nothing stored, the
launch check stays off and the OMH TUI's update notice stays on. A stored `off`
turns both off, so that install makes no network request on launch. To change it, run
`omh update-check set`.

`notify` prints a single line such as `OMH update available: 3f2a1c9 ->
9b7e21d; run \`omh update\`` when the preview channel is behind upstream `main`,
and nothing when it is current; the line prints only for a launch that
actually ran a fresh probe, not for every launch that reuses the cache inside
the same interval. `notify` never blocks or delays the launch either way.
`auto` is different: it reuses `omh update` itself (never a reimplementation,
run as a real subprocess so its own re-entry sees a normal `omh update`
argv), and by design that means the launch waits for that subprocess -- a
command-package refresh can take minutes on the preview channel, the same
wait `omh update` always has. Because the launch is held for that whole
wait, `auto` says what it is doing. It prints one line before it starts:

```
OMH Auto Update: 3f2a1c9 -> 9b7e21d (preview channel); running `omh update`.
```

and one when the update lands, naming the version now installed:

```
OMH Auto Update complete: omh 2.0.1 is installed.
```

That completion version is read back from the record `omh update` just
rewrote, and the OMH TUI the launch opens next imports the updated package,
so the line names the version its banner will show. A failure
still prints `omh: update-check auto-update failed` on stderr and nothing
else changes. `off` and `notify` never print either line. A non-blocking lock
keeps two simultaneous launches from auto-updating at once -- the launch that
loses that race prints nothing, because it ran no update -- and a failed or
already-applied attempt is never retried before the next interval.

Either mode spends at most one curl
subprocess per `interval_hours`, carrying two requests: the conditional,
ETag-cached GET against the GitHub commits API that has always been there, and a
repository-metadata read that names the current default branch. Each transfer is
capped at 1.5 seconds inside a 2.0 second whole-process bound, so worst-case
launch wall time is unchanged, and the cache still lives at
`~/.omh/runtime/update-check.json`. A network failure or timeout is a silent
skip that never blocks or delays the launch; a starved metadata read is recorded
as a partial and retried next interval rather than being read as a branch
change. An install that predates a recorded comparable identity reports the
check as inconclusive rather than guessing, and resolves the next time
update-check records one. A `stable` or
`local` channel install reports inconclusive too, but permanently -- only the
`preview` channel's `main` source ref ever records a comparable identity, so
the notice for that case says the comparison does not apply to that channel
instead of suggesting an `omh update` that cannot resolve it.

#### When upstream history is rewritten

Comparing two commit hashes only tells you they differ. It does not tell you
whether the branch moved forward, got rolled back, was force-pushed over, or
stopped existing under that name. The check used to treat every difference as
"you are behind"; after a rewrite that produced a confident, wrong answer, and a
recorded position that quietly pointed at a commit nobody could reach any more.

The watch now classifies the relationship before it claims anything. When the
recorded commit and the branch head differ, one bounded compare read decides
which of these it is:

| Ancestry | What it means | What you see |
| --- | --- | --- |
| `fast_forward` | The branch moved forward over your recorded commit | The normal `OMH update available: <old> -> <new>` notice; the only class `auto` acts on |
| `rewound` | The branch head is behind your recorded commit | Inconclusive, plus a recorded coverage gap |
| `rewritten` | The two histories diverged, so a force-push replaced commits | Inconclusive, plus a gap: `rlaope/oh-my-hermes@main history rewritten (ancestry: rewritten)` |
| `cursor_unreachable` | The recorded commit is no longer reachable at all | Inconclusive, plus a gap |
| `branch_recreated` | Unreachable commit and a head that went backwards in time. Labeled a heuristic, because one read cannot prove recreation | Inconclusive, plus a gap |
| `default_branch_changed` | The repository's default branch is no longer the one being watched | The recorded position stays pinned; the notice names the old and new branch and points at `omh update-check status` |
| `unknown` | The probe failed, or the remote answered without enough to decide (shallow or delayed visibility) | `rlaope/oh-my-hermes@main ancestry could not be verified`, plus an open gap. Never `up_to_date` |

Only a verified `fast_forward` may report `behind` or trigger `auto`. Everything
else is reported as inconclusive with a **coverage gap**: a record of the
interval the check can no longer speak for, naming the old and new refs and when
the uncertainty started. Silence never means complete coverage. An open gap is
printed ahead of the outcome, so it shows up even on a launch that would
otherwise have said nothing.

Gaps close on their own only when the recorded position converges again *and*
every declared recovery source answered definitively for that window. A readable
new head across a rewrite is not enough. When the head is readable but coverage
is incomplete, the gap stays open on purpose.

The extra reads stay rare and stay bounded. A compare fires only when the head
has actually moved away from the recorded commit, the tag read only inside an
open recovery window, and each one gets the same 1.5 second transfer inside its
own 2.0 second process bound as the launch probe. In `off` mode none of it runs.
The cache also keeps a ledger of recovery attempts, capped at 20 entries and
deduplicated by event, so re-probing the same rewritten head updates the existing
entry instead of appending a new one forever.

Inspecting and accepting a gap is a maintainer surface, not something a normal
user has to learn:

```sh
omh update-check status          # adds Ancestry: and Coverage gap: lines
omh update-check status --json   # the full v2 cache under last_check
omh update-check accept-gap      # after reviewing the rewritten history
```

`accept-gap` records that a human looked at the rewrite and the uncertain
interval and is willing to move on. It never claims the unreachable commits were
recovered, and it is idempotent: with no open gap it prints `No open coverage gap
to accept.` and changes nothing.

Compatibility: the cache grows to `omh_update_check_cache/v2` additively. An
older v1 cache reads as unknown ancestry with no gap, and the first v2 write
preserves every key it already had. A cache with no recorded default branch is
read as watching the branch it already watched, so upgrading never invents a
`default_branch_changed`. `off` remains the shipped default and still makes zero
network calls.

One boundary, stated plainly: what the watch delivers is the classification, the
notice, and the recorded gap. Before a later `omh update` records a new release
source commit, the update command enforces the engine's cursor-advance policy:
an open or unknown gap keeps the existing cursor pinned, while a verified
fast-forward or an explicitly accepted gap re-arms the write. `auto` acts on
nothing but a verified fast-forward, and a rewrite is always reported instead
of being absorbed.

## Reapply

If Hermes does not show the installed skills, reapply the config registration:

```sh
omh setup
omh doctor
```

Then restart Hermes Agent.

## Install Options

### Skill Profiles: Core vs Full

`omh setup`, `omh install`, and `omh update` install one of two skill
profiles:

- **`core`** (opt-in via `--core`). Installs the doctor health floor (the router plus the
  `doctor`, `skill`, `cancel`, and `agent-ops-review` operator skills OMH needs
  to describe, diagnose, manage, and stop itself) plus the workflow skills a
  messenger-first user needs for a first chat/plan/status/handoff session
  (`plan` for planning and coding handoff, `gateway-intent-card` for chat
  delivery/status-update policy, `executor-runtime-readiness` for handoff
  readiness, and `ops-observability-card` for status questions). Everything
  else in the catalog stays opt-in.
- **`full` (default).** Installs every packaged skill, ULW engines included.
  This is what a plain `omh setup` does; `--full` remains for upgrading an
  install that previously chose core and for script compatibility:

```sh
omh setup            # full catalog
omh setup --core     # lightweight footprint instead
omh update --full    # widen an existing core install
```

Every skill OMH installs adds one index line to every Hermes request -- its
name and the first 57 characters of its description -- whether or not that
workflow is used. Its body costs about 8k characters each time the model loads
it, and a loaded body stays in the session's history until compaction. A `core`
install keeps that context weight bounded to the essentials; a `full` install
trades that weight for having every workflow's guidance available immediately,
with no `full` -> `core` skill left unpresented. Choose `full`
when a workspace already knows it will use the wider catalog (specialist
review, research, or ops workflows beyond the messenger-first core); otherwise
`core` is the smaller, faster default.

Machine-readable install output makes this checkable: `install_skill_pack`
always records `skill_profile` (`"core"` or `"full"`) in the install/setup
result and in `~/.omh/manifest.json`, and a `full` install additionally
includes a `context_cost_warning` (`omh_skill_profile_context_cost_warning/v1`)
with the installed skill count, the core-profile skill count, and the extra
skill count so a wrapper or CI check can flag an unintentional `full` install
without parsing prose:

```sh
omh install --full --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["context_cost_warning"])'
```

The warning reports skill *counts*. To see the actual bytes behind them, run
the context-cost report, which measures the `SKILL.md` bodies (loaded per skill
view) for both profiles and shows how much of it is text repeated verbatim across skills
rather than guidance specific to one workflow:

```sh
omh docs skill-context-cost          # human-readable table
omh docs skill-context-cost --json   # omh_skill_context_cost/v1
```

Repetition is derived, not hand-classified: for each `##` heading the report
counts occurrences, distinct bodies, and the duplicate bytes an install pays
for the second and later copies. Policy shared by every generated workflow
skill lives once in `skills/omh-routing/references/skill-common-rail.md`
(progressive disclosure, loaded on demand) rather than inside each body; that
reference ships with the always-installed `oh-my-hermes` skill, so both
profiles resolve it. Reference bytes are reported separately from the
skill-body total because they load only when a skill points a reader at them.

A `core` install still passes `omh doctor` because the core profile installs
a superset of the doctor health-floor skills.

### Reconciling An Existing Full Install Back To Core

`omh setup`, `omh install`, and `omh update` are non-destructive: they never
delete an installed skill directory, so reinstalling with the default `core`
profile after a `--full` install leaves every full-only skill on disk. The
recorded profile then says `core` while the effective context weight -- index
lines on every request, bodies on every load -- is still that of a `full`
install.

Two commands make that gap visible and fixable:

```sh
omh skill-profile status                          # read-only; mutates nothing
omh skill-profile reconcile --to core --dry-run   # preview the removals
omh skill-profile reconcile --to core             # apply
```

`omh skill-profile status` reports the requested profile (what the last
install recorded), the effective profile (what is actually on disk), the
installed/core/full skill counts, and the skills that would be reconciled.
`omh skill-profile reconcile` is the only OMH path that deletes managed skill
directories, and it never runs as part of setup, install, or update.

Reconcile removes a skill only when it is both **OMH-managed** (recorded in
`~/.omh/manifest.json`) and **unmodified** (every file under the skill
directory is byte-identical to the rendered catalog templates, with no extra
or missing files). Everything else stays on disk and is reported as a
retained exception with its reason:

- `locally modified vs. the rendered catalog templates` for an edited skill.
- `not an OMH catalog skill` for a directory OMH does not ship.
- `no OMH install-manifest record; not OMH-managed` for an unmanaged copy.
- `skill directory is not plainly readable managed content` for symlinked or
  unreadable directories.

Because retained exceptions can survive a reconcile, the manifest records a
`skill_profile_state` block (`omh_skill_profile_state/v1`) on every install
and reconcile so status output is not misleading:

| Field | Meaning |
| --- | --- |
| `requested_profile` | The profile the last install/reconcile recorded. |
| `effective_profile` | `core`, `full`, `mixed`, or `none`, derived from disk. |
| `matches_requested_profile` | Whether the two agree. |
| `full_only_installed_skills` | Full-only skills still installed. |
| `retained_exception` | `true` when `core` was requested but full-only skills remain. |
| `next_action` | The reconcile command to run, or empty. |

```sh
omh skill-profile status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["profile_state"])'
```

A `core` reconcile keeps the doctor health floor, so `omh doctor` still passes
afterwards. Restart or reload Hermes Agent so it picks up the smaller skill
set.

### Hermes Setup Guide Skills (Full Profile)

A `full` install adds four conversational setup guides. Each one is a Hermes
chat skill, not a new CLI command: the normal way to use them is to describe
the outcome in chat and let Hermes run the guide.

| Audience | Chat intent | What the guide covers |
| --- | --- | --- |
| Person using Hermes | Ask Hermes to set up your models. | Walks through the `main` model alias and the per-category model chains, provider connection, and session model switching. |
| Person using Hermes | Ask Hermes to make web search cheaper. | Walks through a provider API key and the web search and extract backend or free-tier choice as two separate reviewed diffs. |
| Person using Hermes | Ask Hermes to connect mail and calendar for a morning brief. | Walks through read/draft-only mail and calendar access for an on-demand morning brief. Mail Send permission is never enabled, and any token pasted by the user is never stored. |
| Person using Hermes | Ask Hermes to check it is up to date. | Reports whether the installed Hermes/parallel-tools version is current and, if not, the update command to run. |

Every guide follows the same five-step contract: check prerequisites (marking
unmet ones "not applicable" and skipping them), read a config file or version
read-only, walk the person through any manual step they must perform
themselves (such as OAuth or token issuance), show a diff and apply it only
after explicit approval, then re-verify. These skills install with the `full`
profile; they are not part of the `core` default.

Record the optional MCP bridge preference during setup:

```sh
omh setup --with-mcp
omh mcp manifest
omh mcp config-recipe --host codex
```

Use project-local OMH/Hermes paths during setup:

```sh
omh setup --scope project
```

Install one or more optional Hermes agent/profile packs explicitly when a
wrapper or team wants visible Hermes role files in addition to the generated
skill workflows. These packs are never installed by default and the first-run
wizard no longer asks for them:

```sh
omh setup --profile-pack cto-loop --profile-pack startup-delivery
```

The `cto-loop` pack is an optional CTO, PM, Dev, QA, Security, and Ops
team-shaped preset. It is not installed by default; use it only when the target
Hermes workspace benefits from visible role files.

Pin a durable coding-owner preference (optional — interactive setup never
asks; by default Hermes asks at the first coding request):

```sh
omh setup --default-executor claude-code
```

Supported values are `choose`, `hermes`, `codex`, `claude-code`, `generic`,
`omx-runtime`, `pi-family-runtime`, and `omc-runtime`. This flag exists for
wrappers, scripts, and users who want a standing default instead of the
per-request question. Legacy `OMH_SETUP_PROFILES=1,3` still maps to setup
profile categories for automation that already uses it, but new scripts should
prefer `OMH_DEFAULT_EXECUTOR`.

Record a Hermes-facing operating model only when a specific profile should
start from that collaboration posture:

```sh
omh setup --operating-model coding-runtime-team
```

Operating models are explicit advanced defaults, not installed workers and not
first-run wizard choices. They tell Hermes how to bias routing and status
narration for a particular profile; most users should let Hermes choose the
right pattern per request:

| ID | Use when |
| --- | --- |
| `solo-operator` | One operator wants safe defaults and explicit executor choice. |
| `small-team` | A small team wants product, technical, QA, and release ownership to be visible in chat. |
| `research-ops` | Hermes should favor research, strategy, and meeting preparation instead of coding. |
| `coding-runtime-team` | Hermes should prepare Hermes, OMX, pi-family, and OMC runtime handoffs with runtime templates and observed ladder status. |

Inspect the available models with:

```sh
omh profile list
omh profile inspect coding-runtime-team
omh profile inspect cto-loop
```

Use a profile pack only when you also want visible role files installed under
Hermes. The setup profile persists the stable `operating_model_id` and resolves
the catalog entry when rendering summaries, so catalog copy can evolve without
rewriting user state. Operating models alone do not install role files and do
not prove any runtime execution.

Choose installer/setup output language during bootstrap:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_LANG=ja sh
```

Supported values are `en`, `ko`, `ja`, and `zh`. The same setting can be passed
directly to setup with `omh setup --language zh`.

Skip Hermes config registration during setup:

```sh
omh setup --skip-apply
```

Advanced one-shot compatibility mode can run setup from the installer, but it
is not the default download path:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_RUN_SETUP=1 OMH_RUN_DOCTOR=0 sh
```

Use the active Python environment instead of the default isolated venv:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_INSTALL_MODE=python OMH_PIP_ARGS= sh
```

Customize the isolated install locations:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_VENV_DIR="$HOME/.local/share/omh/venv" OMH_BIN_DIR="$HOME/.local/bin" sh
```

Pass current `omh setup` flags only when that advanced one-shot mode is
explicitly enabled:

```sh
curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_RUN_SETUP=1 OMH_SETUP_ARGS="--dry-run" sh
```

`OMH_SETUP_ARGS` is an advanced escape hatch. Normal install recipes should run
`omh setup ...` as a separate command.

## Uninstall

Remove OMH-managed local state and Hermes integration files:

```sh
omh uninstall
```

### Removing with the installer, when `omh` is not on PATH

The installer can run the removal for you. It looks for the installed command on
PATH first, then where it puts the command itself (`OMH_BIN_DIR`, the `current`
generation's venv under the managed root, the installer's venv), and runs
`omh uninstall` with it:

```sh
curl -fsSL https://omher.app/install | sh -s -- --uninstall
curl -fsSL https://omher.app/install | sh -s -- --uninstall --dry-run   # preview, writes nothing
curl -fsSL https://omher.app/install | sh -s -- --uninstall --purge     # omh uninstall --all
```

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.ps1))) --uninstall
```

`--purge` and `--dry-run` are accepted only with `--uninstall`, and `--uninstall`
cannot be combined with `omher`; any other argument prints the usage and
exits 2 without writing anything. `OMH_LANG` is passed on as `--language`.

What it does not do: it downloads and installs nothing, deletes no file itself,
and adds no removal rules of its own, so everything below (the manifest-owned
files, the shared-store guards, the nonzero exit when a guard holds something
back) is `omh uninstall` speaking, and its output and exit code are shown
unchanged. It never passes `--force`. If no `omh` command is found it names the
places it looked, says the OMH home and the Hermes registration may still be
there, and exits nonzero; it does not reinstall to uninstall. Remove those by
hand with the steps in this section.

From the primary Hermes home this unregisters managed skill directories,
reverses recorded config changes, and removes manifest-owned plugin, team and
legacy display artifacts from that home and its bot profiles. A named-profile
invocation targets only that profile. Store deletion is conditional on the
persisted reference inventory described below, not on the spelling of the command.

`omh uninstall` leaves Agent Skills trees (`.agents/skills/`,
`.claude/skills/`) in place; [Agent Skills removal](AGENT-SKILLS.md#removal)
covers them.

Command cleanup recognizes both the installer-owned legacy venv and real
`generations` venvs, including their `current` pointer and managed launcher.
A named-profile uninstall retains the shared command. `--keep-command` preserves
command files in every scope. Foreign commands, unrelated venvs, package-manager
roots, unrelated stores and user files are not attributed by layout names alone.

Before destructive store cleanup, OMH inventories persisted primary/sibling
home settings and skill registrations. A targeted profile using a shared store
gets a profile-local detach: its managed integration is removed, but the store,
records and shared command remain. `--all` / `--purge` are full-cleanup aliases,
not overrides for this guard; from the primary home they include its profiles.
`--remove-files` uses the same store guard without full integration cleanup.
A genuinely unshared store can be removed. Full primary cleanup detaches children
before deleting shared roots, then re-reads the actual retained references. A
readable config is not proof that its guarded rewrite will succeed: if a child
refuses detach (including a readable symlinked config), the store, records and
shared command remain and the result is partial/nonzero. User-edited retained
bindings or skill registrations also protect the store and command.
`--dry-run --json` writes nothing and conservatively keeps roots still referenced
by children; it does not assume planned detach succeeded. Inspect `store_removal`,
`kept_paths`, `hermes_profiles` and `would_remove`.

An unreadable config, invalid UTF-8, unreadable profile inventory, or a persisted
`.env` naming `OMH_HOME` without a winning config binding makes ownership unknown.
OMH reports `unreadable_reference_inventory`, exits nonzero and leaves config,
store and managed artifacts untouched for that blocked cleanup. Repair the named
home or record its intended absolute `plugins.entries.omh.settings.omh_home`
before retrying; do not delete a store manually to bypass the refusal. Inventory
does not count another home's transient process environment as a persisted
reference, and cannot prove that no external process is using the store.

### What a full uninstall takes back out of `config.yaml`

`omh setup` writes `skills.external_dirs`,
`auxiliary.compression.fallback_chain`, `plugins.enabled`, `memory.provider`
and, when unset, `plugins.entries.omh.settings.omh_home` for both the implicit
default and a custom store binding.
Earlier versions also wrote `display.interface`, `display.skin` and
`display.sections`. A full uninstall reverses them, in the primary home and in
every bot profile when invoked from the primary home, or only the targeted
profile for a named-profile invocation.

It reverses a key only while the value there is still the one OMH wrote.
Setup records that at write time, per config path, in
`$OMH_HOME/runtime/state.json`. Change `memory.provider` to another product
afterwards and uninstall keeps your value and names the key it left alone.
A display value that consent let an earlier version migrate you off
(`display.interface`, `display.skin`) is put back rather than removed. Once
`omh setup` or `omh update` has released the display keys
([Returning `hermes` to stock Hermes](#returning-hermes-to-stock-hermes)),
uninstall reads every display value as yours and leaves it.

An install made before OMH kept that record, and not yet migrated, gets the
honest subset.
`display.skin: omh`, `plugins.enabled` containing `omh` and
`memory.provider: omh` name OMH by construction and are reversed anyway.
`display.interface: tui`, the `display.sections` children and the compression
fallback chain are values you could equally have chosen yourself, so they are
left in place and the uninstall output says which and why.

`--registration-only` reverses none of this; it removes the registration, and
the section the registration was the only occupant of, and nothing else,
because that scope exists to leave a working install unregistered. A `skills:`
the write record says you already had is left with you even when OMH's entry
was the last thing in it. `--dry-run` lists every key it would reverse and writes nothing.
A `config.yaml` that reversal empties is left in place: OMH does not delete a
file in your Hermes home.
If `omh` still runs after uninstall, that means the command package is still on
`PATH`; remove it with the installer-managed venv, pip, or pipx environment
that installed it.

### Package-manager command removal

Removing the command package preserves OMH state, including `~/.omh`, reviewed
memory, installed skills, and Hermes registration. Use the matching native
command when only the CLI package should be removed:

| Installed with | Remove command |
| --- | --- |
| Homebrew | `brew uninstall omh` |
| Bun | `bun remove -g oh-my-hermes` |
| npm | `npm uninstall -g oh-my-hermes` |

For complete removal, preview `omh uninstall --all --dry-run --json` from the
primary home, inspect retained stores and failures, then run `omh uninstall --all`.
Remove the package-manager command only after confirming other homes no longer
need it; `--all` is not a bypass for shared-store or unreadable-inventory guards.

The npm/Bun launcher keeps the current exact wheel plus the two most recently used caches
and removes abandoned staging directories after 24 hours. `OMH_CACHE_DIR`
overrides these defaults:

- macOS: `~/Library/Caches/oh-my-hermes/npm`
- Linux: `$XDG_CACHE_HOME/oh-my-hermes/npm`, falling back to
  `~/.cache/oh-my-hermes/npm`
- Windows: `%LOCALAPPDATA%\oh-my-hermes\Cache\npm`

The package manager and `omh uninstall --all` preserve this external launcher
cache. After all `omh` processes stop, remove the platform directory manually
when complete removal must include cached wheels.

Preview the cleanup first:

```sh
omh uninstall --dry-run
```

Only remove the Hermes config registration:

```sh
omh uninstall --registration-only
```

Legacy cleanup for just the registration plus managed `~/.omh` directory:

```sh
omh uninstall --remove-files
```

`omh uninstall --all` and `omh uninstall --purge` are explicit aliases for the
default full cleanup. Add `--force` only when you intentionally want to remove
an unmanaged `~/.hermes/plugins/omh` directory. Add `--keep-command` when you
want to keep the install.sh-managed command venv/link while removing Hermes
state.
**Local proofreader (optional external dependency):** on macOS with Homebrew:

```sh
brew install languagetool
brew services start languagetool
```

The formula is singular `languagetool`; its service listens on port 8081 and
Homebrew installs Java transitively (`openjdk@17` in the current formula).
On other platforms, run your own local LanguageTool server, for example
`java -cp languagetool-server.jar org.languagetool.server.HTTPServer --port 8081`.
Keep it bound to loopback; do not enable public access. OMH does not install or
start Java or LanguageTool. Launch OMH with
`OMH_PROOFREAD_URL=http://127.0.0.1:8081/v2/check` (the default) and optionally
`OMH_PROOFREAD_LANGUAGE=en-US` (default `auto`). Press Alt+P on an eligible draft
to check it. The first successful Alt+P check saves automatic checking in
`$OMH_HOME/proofread/config.json` when the file is absent and shows a one-time
notice once saved. You can keep typing while the setting loads or saves.
Main and clarify free-text fields then check
after 600 ms quiet across restarts and underline issues
without interrupting typing. Move the cursor onto an
underlined issue and press Alt+P, then pick a replacement with arrows and Enter,
or Cancel/Esc to close. With an OMH home, a spelling issue on one word of
letters (not one with an apostrophe or hyphen, such as `don't` or `e-mail`)
also offers Add to dictionary, which hides that word's spelling marks in every
OMH TUI on that home; grammar corrections stay. Press Alt+P on the saved word
and choose Remove from dictionary to restore them. Alt+P checks immediately if results are missing,
and never opens an unrelated issue elsewhere in the draft. Corrections use normal Ctrl+_
undo and never send. Missing servers leave the draft unchanged and show a quiet
inline status, with bounded retry/backoff (Alt+P retries immediately).
If the check is refused locally or LanguageTool is unavailable or returns an
error, the config is not written and automatic checking is not enabled yet.
To disable automatic checks, stop OMH, set `{"enabled": false}` in that config,
and restart. Alt+P remains available. Before any preference is saved,
`OMH_PROOFREAD=1` remains the per-process fallback; passive startup and idle do
not create the config.
Masked fields, command lines, code, images and paste-chip contents are
excluded. See [proofreading boundary](OMH-TUI-BOUNDARY.md#proofreading).
