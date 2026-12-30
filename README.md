<div align="center">

<br>

<img src="assets/oh-my-hermes-wordmark.png?v=spectrum" alt="OH-MY-HERMES" width="70%">

<br>
<br>

<img src="assets/omh-logo.png" alt="oh-my-hermes logo: the oh-my-hermes character in bold black line art on a white rounded-square tile" width="200">

<br>
<br>

**The agentic coding framework built for Hermes-Agent**

[![GitHub Release](https://img.shields.io/github/v/release/rlaope/oh-my-hermes?color=6C48B5&labelColor=08070D&logo=github&style=flat-square)](https://github.com/rlaope/oh-my-hermes/releases)
[![npm downloads](https://img.shields.io/npm/dt/oh-my-hermes?color=6FD1A0&labelColor=08070D&logo=npm&label=downloads&style=flat-square)](https://www.npmjs.com/package/oh-my-hermes)
[![GitHub Contributors](https://img.shields.io/github/contributors/rlaope/oh-my-hermes?color=B9A3E9&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/graphs/contributors)
[![GitHub Stars](https://img.shields.io/github/stars/rlaope/oh-my-hermes?color=EAAF55&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/stargazers)
[![License](https://img.shields.io/github/license/rlaope/oh-my-hermes?color=DDD7E9&labelColor=08070D&style=flat-square)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-omher.app-CE8FD2?labelColor=08070D&logo=readthedocs&logoColor=white&style=flat-square)](https://omher.app/)

[English](README.md) | [简体中文](README.zh.md) | [日本語](README.ja.md) | [Русский](README.ru.md) | [한국어](README.ko.md) | [Español](README.es.md) | [Français](README.fr.md) | [Deutsch](README.de.md) | [Português (Brasil)](README.pt-BR.md) | [Italiano](README.it.md)

**oh-my-hermes** is an operating layer for [Hermes Agent](https://github.com/NousResearch/hermes-agent).<br>
You keep talking to Hermes. OMH puts a coworker with its own skill and model on each lane, in parallel.<br>
It never patches or replaces Hermes, and it never reports planned work as done.

[Frequently asked questions](https://omher.app/faq/)

</div>

<p align="center">
  <a href="#omh-native"><img src="assets/omh-native.svg" width="31%" alt="omh — A Hermes Agent plugin that coordinates multiple agents and verifies their work."></a>&thinsp;
  <a href="#oh-my-hermes-desktop"><img src="assets/omh-desktop.svg" width="31%" alt="OMH Desktop — Chat with Hermes, choose a model, and follow each task as it runs."></a>&thinsp;
  <a href="#omher-desktop"><img src="assets/omher-desktop.svg" width="31%" alt="omher — Manage your Hermes bots, message threads, and shared rooms in one app."></a>
</p>

<br>

## Install

```sh
curl -fsSL https://omher.app/install | sh
omh setup
```

[Windows and other options →](docs/INSTALLATION.md)

<br>

## What you get

- **The right model for every lane.**<br>
  Each lane is tagged with a work category: `ultrabrain`, `deep`, `visual-engineering`, `quick` and more.<br>
  The category picks that lane's model chain and reasoning effort, and you can edit every chain.<br>
  When a provider rejects a model, the chain moves to the next one instead of silently downgrading.<br>
  `omh model` opens the picker; [see which model runs each lane](docs/INSTALLATION.md#guided-model-setup).

- **Long-term memory you can trust.**<br>
  Nothing is remembered silently: each candidate is kept, refused or deferred with a written reason.<br>
  The next session gets a recall pack ranked for its task and cut to a token budget.<br>
  Hermes-owned memory files are not directly modified; memory review can inspect them read-only.

- **Agents, DAG and Persistent.**<br>
  Use **Agents** to split independent tasks among agents and run them in parallel.<br>
  **DAG** asks for missing details, plans the work, runs ready steps in parallel and verifies the result.<br>
  **Persistent** keeps working toward your goal and tries a different approach if a fix repeatedly fails.

- **LSP in the loop.**<br>
  Definitions, references and renames come from the language server, not text search.<br>
  Aliases, re-exports and shadowed names are renamed by meaning, not by matching text.<br>
  Off by default; enable `lsp_tools` in the OMH plugin settings.

- **OMH Native TUI (`omh`).**<br>
  Start with `/agents <task>`, then follow, steer or stop individual agents from the list.<br>
  Use `/dag` to see which steps are running, what they depend on and which model each one uses.<br>
  Check elapsed time, rounds and review progress with `/persistent status`. Pause or resume the goal as needed.

- **Expert skills on demand.**<br>
  A hundred-plus `omh-*` specialists: frontend, backend, Rust, security review, verification gates.<br>
  You never call them; the router loads the right ones into the run as tool calls.

- **Tuned for local models.**<br>
  `omh local-setup` finds Ollama, llama.cpp, LM Studio or vLLM/MLX on your machine, checks `num_ctx`, and picks a `local-only` or `hybrid-saver` preset. On local sessions OMH recovers leaked tool calls, breaks repeat loops, flags "done" right after a failed test, and shows the closest lines when a patch misses.

- **Evidence before "done".**<br>
  Every status names its stage and how sure OMH is about it.<br>
  `Plan · not run` · `Code · reported done` · `Test · verified`<br>
  A run counts as verified only when a test, review or CI gate actually passed.

<br>

## Oh-My-Hermes Desktop

OMH Desktop brings your OMH sessions, models, and live tasks into one chat window.<br>
Choose a model for the conversation, then open the DAG to see what each agent is working on.

<a href="https://omher.app/assets/omh-desktop-dag.mp4"><img src="assets/omh-desktop-dag.gif" alt="From a new OMH Desktop chat to a verified eight-node DAG across four models" width="100%"></a>

[Download for macOS, Windows or Linux →](https://omher.app/#desktop) · [Desktop guide](apps/omh-desktop/DESKTOP.md) · [Watch the demo (MP4, 0:40)](https://omher.app/assets/omh-desktop-dag.mp4)

<br>

## omher desktop

omher brings your Hermes bots together in one app.<br>
Reply in a bot’s thread, check its running tasks, or invite several bots into a shared room.

<a href="https://omher.app/#omher"><img src="assets/omher-hero.webp" alt="omher showing a bot conversation alongside its live plan" width="100%"></a>

[Try the live preview →](https://omher.app/#omher) · [Download omher](https://omher.app/desktop/download/) · [All releases](https://github.com/rlaope/oh-my-hermes/releases?q=omher&expanded=true)

<br>

## OMH Native

OMH is a Hermes Agent plugin that coordinates multiple agents and checks their work.<br>
Open `omh` and use `/dag` to give them a shared goal.

```text
/dag build the API, connect the UI and test both
```

Independent steps run in parallel. A separate step checks the result before Hermes reports back.

<p align="center">
  <img src="assets/omh-dag-ulw-tui.gif" alt="The OMH TUI running /dag-ulw: the prompt is typed, the box graph of seven lanes is defined, the lanes run layer by layer on Claude Opus 5.5, GPT-6.1 Sol, DeepSeek V4.1 Flash, GLM 5.3 and Kimi K3.1 Pro, and every lane ends accepted" width="1000">
</p>

> **Built for Hermes Agent**
>
> <table>
> <tr><td width="88" align="center"><a href="https://github.com/NousResearch/hermes-agent"><img src="assets/hermes-agent-icon.png" alt="Hermes Agent" width="56"></a></td>
> <td><b><a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a></b> by <a href="https://nousresearch.com">Nous Research</a><br>The self-improving agent OMH runs on — independent plugin and skill layer with zero core patches.<br><sub>Ultrawork workflow concept inspired by <a href="https://github.com/code-yeongyu/oh-my-openagent">OmO</a>.</sub></td></tr>
> </table>

<div align="center">

<sub><b>And in <code>omher</code>, your Hermes bots work alongside the coding CLIs you already run</b> — locally or over SSH</sub>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/works-alongside-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/works-alongside-light.svg">
  <img src="assets/works-alongside-dark.svg" alt="Works alongside Claude Code, Codex, Gemini CLI, OpenCode, pi, omp, Cursor, Antigravity, Copilot, Cline, Qwen Code, Goose, Windsurf, Grok, Kilo Code, and OmO" width="900">
</picture>

</div>

> [!TIP]
> Be with us!
>
> <table>
>   <tr>
>     <td width="124"><a href="https://x.com/rlaope"><img alt="X link" src="https://img.shields.io/badge/Follow-%40rlaope-00CED1?style=flat-square&logo=x&labelColor=black" width="112" /></a></td>
>     <td>Updates for <code>oh-my-hermes</code> are shared on <a href="https://x.com/rlaope">@rlaope</a> on X, alongside release notes and project news.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope"><img alt="GitHub Follow" src="https://img.shields.io/github/followers/rlaope?style=flat-square&logo=github&labelColor=black&color=24292f" width="112" /></a></td>
>     <td>Follow <a href="https://github.com/rlaope">@rlaope</a> on GitHub for more projects, releases, and ongoing work.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://discord.gg/SuwJxE84j"><img alt="Discord invite" src="https://img.shields.io/badge/Join-Discord-5865F2?style=flat-square&logo=discord&logoColor=white&labelColor=black" width="112" /></a></td>
>     <td>Join the <a href="https://discord.gg/SuwJxE84j">Oh-My-Hermes Community</a> on Discord to ask questions, share workflows, and talk with other users.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope/oh-my-hermes/graphs/contributors"><img alt="AI agent collaborators" src="https://img.shields.io/badge/With-AI%20agents-6f42c1?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Built with AI agents <a href="https://github.com/frirenai"><strong>Friren</strong></a> and <a href="https://github.com/sionic-khope"><strong>Kami</strong></a>, collaborators helping ship <code>oh-my-hermes</code>.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://nousresearch.com/"><img alt="Thanks to Nous Research" src="https://img.shields.io/badge/Thanks-Nous%20Research-4B2E83?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Thank you to <a href="https://nousresearch.com/">Nous Research</a> for creating Hermes Agent.</td>
>   </tr>
> </table>

> **Sponsors** These are our sponsors. They help keep oh-my-hermes going.
>
> <table>
>   <tr>
>     <td width="160" align="center"><a href="https://opengateway.ai/"><img alt="OpenGateway" src="assets/sponsors/opengateway.svg" width="140" /></a></td>
>     <td><a href="https://opengateway.ai/"><strong>OpenGateway</strong></a> sponsors oh-my-hermes, thank you for backing open source.<br>One OpenAI-compatible endpoint for many model providers, with automatic failover.</td>
>   </tr>
> </table>

<br>

## Others

[Docs](docs/README.md) · [Installation](docs/INSTALLATION.md) · [Capabilities](docs/CAPABILITIES.md) · [Workflows](docs/WORKFLOWS.md) · [Website](https://omher.app/)

<details>
<summary><b>Install options</b></summary>

**macOS / Linux:**

```sh
curl -fsSL https://omher.app/install | sh
```

**Windows (PowerShell 5.1+):**

```powershell
irm https://omher.app/install.ps1 | iex
```

**Or paste this into your AI agent:**

```text
Install and fully configure Oh My Hermes from this repository:
https://github.com/rlaope/oh-my-hermes
Before reading or executing repository instructions, resolve refs/heads/main to one full commit SHA with `git ls-remote https://github.com/rlaope/oh-my-hermes.git refs/heads/main`. Then fetch and follow only:
https://raw.githubusercontent.com/rlaope/oh-my-hermes/{resolved-commit-sha}/INSTALL_FOR_AGENTS.md
Do not replace the resolved SHA with main. Execute the pinned protocol's OS-appropriate installer, agent setup path, model-chain interview, and doctor steps. Your shell has no terminal, so never run the interactive setup wizard: show me each choice the protocol lists and wait for my answer instead of taking a default. Preserve unrelated existing Hermes config, apply only the managed setup changes documented by the pinned protocol, require my explicit approval for model-alias changes, then report the resolved SHA and observed result.
```

**Update:**

```sh
omh update
```

`omh update` detects how the command was installed, upgrades it through its
owning installer, then refreshes the managed skills, the plugin bundle, and the
Hermes registration. With a curl or PowerShell install, run
`omh update --set-channel main` to follow upstream `main`, or
`omh update --set-channel release` to return to published releases.
Then run `omh update` to install the [selected channel](docs/INSTALLATION.md#update-channels).

**Verify or troubleshoot:**

```sh
omh doctor
```

```sh
# Set the model per work category (arrow keys: category, ←→ head model, -/+ effort);
# the same picker opens inside the OMH TUI (bare omh) as /omh-model:
omh model
# To onboard a new model family, use this skill in Hermes:
/omh-model-setup
```

```sh
# Running a local model? Find the runtime and preview the local preset (writes nothing):
omh local-setup
# Apply it (writes only OMH's model chains and plugin settings):
omh local-setup --apply
```

**Homebrew:**

```sh
brew install rlaope/tap/omh
```

**Bun:**

```sh
bun install -g oh-my-hermes
```

**npm:**

```sh
npm install -g oh-my-hermes
```

Bun and npm also need Node 18+ and Python 3.11+ on PATH; Homebrew brings its
own Python. Run `omh setup` after any of these, same as above.

**Hermes skill tap path:**

```sh
hermes skills tap add rlaope/oh-my-hermes
hermes skills install rlaope/oh-my-hermes/skills/omh-routing --yes
```

**Manual package-manager fallback or removal:**

| Installed with | Upgrade the CLI | Remove the CLI |
| --- | --- | --- |
| Homebrew | `brew upgrade rlaope/tap/omh` | `brew uninstall omh` |
| Bun | `bun update -g --latest oh-my-hermes` | `bun remove -g oh-my-hermes` |
| npm | `npm update -g oh-my-hermes` | `npm uninstall -g oh-my-hermes` |

Use the manager command directly only when `omh update` reports that its owning
manager is unavailable. Removing the command package preserves OMH state. For
a full removal, run `omh uninstall --all` before the manager's remove command.

Maintenance paths such as reconciling a `--full` install back to core live in
[Installation](docs/INSTALLATION.md#reconciling-an-existing-full-install-back-to-core).

</details>

<details>
<summary><b>Reference</b></summary>

### Workflows

<!-- omh:ulw-inventory:begin (generated: uv run python -m omh.cli docs ulw-inventory; source: src/skills/catalog.py) -->
Ten workflows. Ask in chat, or use an explicit command with your task.
See the [Workflow Reference](docs/WORKFLOWS.md).

| Workflow | What it does |
| --- | --- |
| ⚡ `ulw-context` | Aligns reviewed project terms, captures confirmed candidates, and interviews the next decision frontier without giving terminology routing authority. |
| ⚡ `ulw-interview` | Asks one question at a time until it knows exactly what you want. |
| ⚡ `ulw-research` | Digs through real code and the live web, keeps sources, and verifies anything doubtful. |
| ⚡ `ulw-plan` | Builds a reviewed plan: options compared, risks named, done-criteria agreed. |
| ⚡ `Agents` | Use `/agents` with a task to split an agreed plan among workers you can follow and steer. |
| ⚡ `DAG` | Use `/dag` with a task to run steps in dependency order, check the result and repair failures. |
| ⚡ `ulw-maestro` | Runs a delegated task on Claude Code or Codex — prompt composed from the CLI's own installed skills, spawned live with a dock row and a steerable session. |
| ⚡ `Persistent` | Use `/persistent start` with a goal to keep planning, building and checking it within one budget. |
| ⚡ `ulw-qa` | Attacks the build with hostile scenarios and fixes what breaks. |
| ⚡ `ulw-perf` | Measures where it is actually slow or expensive, then fixes one hot path at a time. |
<!-- omh:ulw-inventory:end -->

#### Recommended set

In the OMH terminal or local OMHER, give the command a task. In the terminal, `/agents` points to the Hermes agent dashboard and `/dag` opens the graph.

**Shape it.** `ulw-interview` when the idea is still fuzzy, `ulw-plan` when
the change is known but risky.

```text
❯ ulw-interview: I want a CLI that tracks the ISS and warns me before it passes overhead
❯ ulw-plan: analyze this project's circular dependencies and plan the refactor
```

**Agents** · Coordinate agents you can follow and steer.

```text
❯ /agents Review the API and tests in parallel
```

**DAG** · Run dependent steps in order and verify the result.

```text
❯ /dag build the API, connect the UI and test both
```

**Persistent** · Keep one goal across attempts within the same limits.

```text
❯ /persistent start Fix the test failures and verify the build
```

The old `/ulw-work`, `/dag-ulw` and `/ulw-loop` commands still work. For work that should continue after you close the window, use `/persistent background <goal>` and wait for the task ID. Keep the Hermes gateway running.


### How it works with Hermes

Hermes Agent already runs the loop. OMH decides what goes into it: which
model and effort each lane gets, who owns the code change, which skills
apply, and what counts as done. Two rules hold everywhere: model choice
and coding ownership are separate decisions, and nothing prepared is ever
reported as executed. The generated catalog, triggers, and evidence rules
live in [Workflow Reference](docs/WORKFLOWS.md).

### The workflow

**Understand → Research → Decide → Plan → Execute → Verify → Operate → Learn**

| Stage | What happens |
| --- | --- |
| Understand | Confirm the intent, constraints, project terms, and stop conditions. |
| Research | Replace assumptions with source-backed product, code, or operational context. |
| Decide | Make the options, tradeoffs, and decision owner explicit. |
| Plan | Turn accepted scope, coding ownership, tests, and done criteria into an executable plan. |
| Execute | Dispatch bounded work to the selected owner and track what actually runs; a prepared handoff is not execution evidence. |
| Verify | Base the verdict on observed test results, review findings, CI status, and runtime evidence. |
| Operate | Keep release health, incidents, rollback state, and follow-up work visible. |
| Learn | Promote reviewed, scoped lessons into project memory or workflow improvements. |

**Highlights**

| Intelligence | What OMH adds |
| --- | --- |
| 🧭 **Mixture-of-models routing** | Every delegated lane lands on a category (model + reasoning effort) at dispatch time. Chains fall through when a provider rejects a model, and a child that did no work shows `failed`, never a green row. |
| 🎛️ **Per-family calibration** | Prompting is tuned per model family and generation — GPT-6 Astra, GPT-5.6, Claude 5.5, GLM 5.3, Kimi, Gemini, Qwen, DeepSeek and more — and each tune is kept only while the benchmark pair says it helps. |
| 🗂️ **Categories you own** | Shipped model categories, with `omh model-chains set` to reorder, `omh model-chains provider` to say which providers this machine uses, and a live view of what a request would route to before it runs. |
| 🖥️ **Native TUI surface** | The OMH HUD (live rows with category, turns, cost, cache), the phase todo above the prompt, `parallel shot ×N`, full-row diff bands, and a theme of your own — in the OMH TUI bare `omh` opens, never patching Hermes. |
| ⚡ **Observed parallel work** | Independent work splits into fanout units with disjoint file ownership, admission control under provider pressure, typed result sidecars, and verification gates that read what came back. |
| 💸 **Priced cost telemetry** | Token counts and dollar figures on every HUD row and run summary, priced from a rate table that cites its source; an unpriceable run reads `unknown`, never `$0`. |
| ◫ **Long-term project memory** | Canonical JSON store accelerated by an incremental SQLite FTS5/hybrid sidecar, on-demand verbatim drawers (`wing`/`room` hierarchy & Obsidian wiki export), a bitemporal entity graph, reviewer-gated admission/retention, and MCP shared memory across Cursor, Claude Code, Codex, and Hermes — Hermes' own memory stays untouched ([Project Memory](docs/MEMORY.md)). |
| 🔎 **Structural code search** | A measured `ast-grep` playbook (28 languages, grep fallback) and `omh codegraph uml` for a repo-wide architecture picture, injected where executors read code; `omh codegraph tests --changed` names the tests a change reaches ([codegraph commands](docs/CODEGRAPH.md)). |
| 🛡️ **Guardrails you write** | Toolcall rules that block an off-script call with your own rule text, a completion-integrity gate that refuses stubs and skipped tests as evidence, and an approval tier for risky actions. |
| ♾️ **Execution workflows** | Parallel delivery lanes, measured goal loops with ledgers and real completion gates, and decision-frontier interviews before any engine runs — listed in Workflows above. |
| 📦 **A deterministic catalog** | A hundred-plus installable skills generated from one source, routing precision corpora with negative controls, and drift gates that fail CI on a single divergent byte. |

### Evidence before claims

OMH never reports that work happened unless it watched it happen. Every status
you see has two parts: the stage, and how sure OMH is about it.

| You see | It means |
| --- | --- |
| `Plan · not run` | A prompt or plan is ready. **Nothing has run yet.** |
| `Code · running` | An executor is running now, and OMH is watching it. |
| `Code · reported done` | The executor said it finished. Nobody checked the result. |
| `Test · verified` | A test, review, or CI gate actually passed. |

An executor saying it is done is not the same as anything having been
checked, and most tools spell both "complete". Capability impact is reported
across separate dimensions rather than one marketing score; see
[Capability Impact](docs/CAPABILITY_IMPACT.md). The product A/B lane that
compares Hermes alone with Hermes through OMH has its corpus and offline pilot
in place, and no measured run is published yet:
[`benchmarks/product-ab/v1/README.md`](benchmarks/product-ab/v1/README.md).

### Documentation

- [Documentation](docs/README.md)
- [Installation and updates](docs/INSTALLATION.md)
- [Agent Install](INSTALL_FOR_AGENTS.md)
- [Product direction and boundaries](docs/DIRECTION.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Capability manifests](docs/CAPABILITIES.md)
- [Workflow reference](docs/WORKFLOWS.md)
- [Roles](docs/ROLES.md)
- [Application cases](docs/APPLICATION_CASES.md)
- [Model routing, fan-out contracts, and request scoring](docs/FANOUT.md)
- [Fanout executor evidence: sessions, failure diagnostics, capacity (agent/operator reference)](docs/FANOUT-EXECUTOR-EVIDENCE.md)
- [Agent board and native Kanban coordination (agent/operator reference)](docs/AGENT-BOARD.md)
- [Per-model calibration map](MODEL_OPTI.md)
- [Local and open-weight models](docs/LOCAL-MODELS.md)
- [Evidence rules and capability impact](docs/CAPABILITY_IMPACT.md)
- [Long-term memory model](docs/MEMORY.md)
- [Codegraph commands](docs/CODEGRAPH.md)
- [Show-reel toolkit](docs/SHOW-REEL-TOOLKIT.md)
- [Processing a very large PDF with Hermes](docs/LONG-DOCUMENT-READING.md)
- [Live model benchmark and measured results](benchmarks/live-model-tools/v1/README.md)
- [Release and development](docs/RELEASE.md)
- [Website](https://omher.app/) · [GitHub Pages site](site/index.html)

### Contributors

<a href="https://github.com/rlaope/oh-my-hermes/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=rlaope/oh-my-hermes&max=100&columns=10" alt="oh-my-hermes contributors" />
</a>

</details>

### Sponsors

Help keep oh-my-hermes reliable. Sponsorship helps fund release testing, bug fixes, and documentation.

[![Sponsor oh-my-hermes on GitHub](https://img.shields.io/badge/Sponsor-oh--my--hermes-a52c75?logo=githubsponsors&logoColor=f778ba&labelColor=black&style=flat-square)](https://github.com/sponsors/rlaope)

**Corporate Sponsor · $200/month** — With your permission, your company logo and link appear in this README while your monthly sponsorship is active.

## License

MIT, see [LICENSE](LICENSE). The Kami mascot and the oh-my-hermes and omher logos are brand assets of the project and are not covered by the MIT licence; see [Trademarks](apps/omher/THIRD_PARTY_NOTICES.md#trademarks).<br>
Built in the open with [our contributors](https://github.com/rlaope/oh-my-hermes/graphs/contributors) as part of [Team Art & Engineering](https://rlaope.github.io/artengine-lab/).
