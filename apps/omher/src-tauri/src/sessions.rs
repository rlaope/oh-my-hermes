//! Agent sessions: omher starts one agent program from a FIXED list (the built-ins `claude`, `codex`, `omo`, `dsh`,
//! `omh`, `pi`, `omp`, `grok`, `opencode`, and the generic ACP agents of [`crate::acp_agents::ACP_LIST`]) in a pseudo-terminal (its own terminal UI) or, for a chat, through [`crate::agent_chat`], in a folder the person picked, and stops it when the session is closed or
//! the app quits.
//!
//! The UI only ever names an agent id. The program, its path and its arguments are decided here: an id that
//! is not in [`AGENTS`] is refused, and there is no way to pass a command line or extra arguments from the
//! UI beyond a conversation id to continue ([`resume_args`]). Agent discovery looks on `PATH` plus the usual install folders, because an app started from the Dock
//! or the Start menu gets a much shorter `PATH` than a terminal does.

use std::collections::HashMap;
use std::ffi::OsString;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender, TrySendError};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use portable_pty::{native_pty_system, Child, ChildKiller, CommandBuilder, MasterPty, PtyPair, PtySize, SlavePty};
use serde::Serialize;

use crate::acp_agents::{self, AcpEntry};
use crate::bridge::Os;

/// One agent program omher may start.
#[derive(Debug, PartialEq, Eq)]
pub struct Agent {
    /// What the UI sends (`session_start(agent: "claude", …)`).
    pub id: &'static str,
    /// The program looked up on `PATH` and in the install folders.
    pub program: &'static str,
    pub label: &'static str,
    /// How a new session opens: a chat driven through the agent's structured mode, the omher chat on
    /// Hermes (omh, through the bridge), or the agent's own terminal UI.
    pub mode: Mode,
}

/// How a session of an agent opens.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    /// The agent's structured mode (see [`chat_args`]), shown as an omher chat.
    Chat,
    /// oh-my-hermes: a Hermes chat through the bridge, no new program.
    Hermes,
    /// The agent's own terminal UI in a pseudo-terminal.
    Terminal,
}

/// The built-in agents. With [`crate::acp_agents::ACP_LIST`] this is the whole allow-list ([`agent`]); adding a
/// program to either is a boundary change (docs/OMHER-BOUNDARY.md rule 11). Claude Code, Codex and OmO are the main
/// agents (their own adapters); the UI names that tier (`main` in src/sessions/agents.ts).
pub const AGENTS: [Agent; 9] = [
    Agent { id: "claude", program: "claude", label: "Claude Code", mode: Mode::Chat },
    Agent { id: "codex", program: "codex", label: "Codex", mode: Mode::Chat },
    // OmO (`omo-ai`, oh-my-openagent on the senpi engine) speaks pi's RPC: `omo --mode rpc`, checked against omo
    // 5.0.0-beta.65 (get_state, prompt, agent_end; `--session <id>` continues a conversation).
    Agent { id: "omo", program: "omo", label: "OmO", mode: Mode::Chat },
    // DSH is DeepSeek Harness (deepseek-ai/deepseek-harness), found only where the harness installs its CLI
    // ([`dsh_harness`]), never another `dsh` on PATH. It ships no terminal profile, so its chat runs one
    // `dsh --profile headless --json` per message ([`dsh_turn_args`], crate::dsh_chat), continued by `--session-id`.
    Agent { id: "dsh", program: "dsh", label: "DSH", mode: Mode::Chat },
    Agent { id: "omh", program: "omh", label: "oh-my-hermes", mode: Mode::Hermes },
    Agent { id: "pi", program: "pi", label: "pi", mode: Mode::Chat },
    Agent { id: "omp", program: "omp", label: "oh-my-pi", mode: Mode::Chat },
    // Grok's headless stream is read-only (approvals need ACP, `grok agent stdio`), and grok is not on this
    // machine to verify against, so it keeps the terminal view.
    Agent { id: "grok", program: "grok", label: "Grok", mode: Mode::Terminal },
    // OpenCode (`opencode-ai`) speaks the Agent Client Protocol (`opencode acp`, crate::acp_chat), checked against 1.19.5.
    Agent { id: "opencode", program: "opencode", label: "OpenCode", mode: Mode::Chat },
];

/// Claude Code's structured mode: one long-lived `-p` process reading and writing stream-json, with tool
/// approvals sent to us over the same stream (`--permission-prompt-tool stdio`) instead of a TUI prompt, and each
/// message the person sent echoed back when Claude Code takes it (`--replay-user-messages`), so a message sent
/// while a turn runs shows as waiting until then.
pub const CLAUDE_CHAT_ARGS: [&str; 10] = [
    "-p",
    "--input-format",
    "stream-json",
    "--output-format",
    "stream-json",
    "--verbose",
    "--include-partial-messages",
    "--permission-prompt-tool",
    "stdio",
    "--replay-user-messages",
];

/// The fixed arguments that start agent `id` in its structured mode, or `None` when it has none here. These
/// are the only arguments omher ever adds besides a conversation id ([`resume_args`]). A generic ACP agent's are
/// its row in [`crate::acp_agents::ACP_LIST`] (`acp` or `--acp`).
pub fn chat_args(id: &str) -> Option<&'static [&'static str]> {
    if let Some(e) = acp_agents::entry(id) {
        return Some(e.args);
    }
    match agent(id)?.mode {
        Mode::Chat => Some(match id {
            "claude" => &CLAUDE_CHAT_ARGS[..],
            "codex" => &["app-server"][..],
            "pi" | "omp" | "omo" => &["--mode", "rpc"][..],
            "opencode" => &["acp"][..],
            _ => return None,
        }),
        _ => None,
    }
}

/// The argument that continues a conversation: `--resume <id>` for Claude Code (so its terminal view and its
/// chat continue one conversation), `--session <id>` for OmO (the session id it reported), `--session-id <id>`
/// for DSH (the `session-<uuid>` DeepSeek Harness reported). The id must be a UUID (DSH: `session-` and a UUID);
/// every other agent and any other text is refused.
pub fn resume_args(id: &str, session: &str) -> Result<Vec<OsString>, String> {
    let flag = match id {
        "claude" => "--resume",
        "omo" => "--session",
        "dsh" => "--session-id",
        _ => return Err(format!("{id} sessions cannot be resumed")),
    };
    let ok = if id == "dsh" { session.strip_prefix("session-").is_some_and(is_uuid) } else { is_uuid(session) };
    if !ok {
        return Err("not a conversation id".into());
    }
    Ok(vec![flag.into(), session.into()])
}

/// The overlay DSH's chat passes with `--patch`: DeepSeek Harness's shipped headless profile turns off its own
/// saved-credentials store, and these three rows (upstream dsh-headless README, "Credentials") turn it back on
/// for that one run, so the harness uses the keys and sign-in saved in its own app. omher writes this fixed text
/// to [`dsh_patch_path`] and never reads a key; the person's `~/.dsh` is not changed.
pub const DSH_HEADLESS_PATCH: &str = "# omher: DeepSeek Harness's headless runs use the harness's own saved credentials\n\
- id: credentials\n  disabled: false\n- id: authorization\n  disabled: false\n- id: deepseek-account\n  disabled: false\n";

/// `<home>/.omher/dsh/headless.patch.yml`, the one file omher writes for DSH.
pub fn dsh_patch_path(home: &Path) -> PathBuf {
    home.join(".omher").join("dsh").join("headless.patch.yml")
}

/// The arguments of one DSH chat turn, all fixed apart from the overlay path and a checked session id:
/// `--profile headless --patch <overlay> --json [--session-id session-<uuid>] -` (the message goes on stdin).
pub fn dsh_turn_args(patch: &Path, session: Option<&str>) -> Result<Vec<OsString>, String> {
    let mut a: Vec<OsString> = vec!["--profile".into(), "headless".into(), "--patch".into(), patch.as_os_str().to_owned(), "--json".into()];
    if let Some(s) = session {
        a.extend(resume_args("dsh", s)?);
    }
    a.push("-".into());
    Ok(a)
}

/// The TERMINALS agents omher gives a new conversation's id with `--session-id <uuid>` (`new_session`), so the same
/// conversation can be continued after omher restarts, each by its own help or docs: Claude Code, Gemini CLI (0.68,
/// `--session-id`, a new session with that id), Qwen Code (0.27, a UUID), Grok (`-s, --session-id <UUID>`, a new
/// session only), Copilot CLI (`--session-id`: resumes the session with that id, else creates it) and pi (`--session-id`:
/// opens that id for the folder, else creates it).
pub const TERM_GIVES_ID: [&str; 6] = ["claude", "gemini", "qwen", "grok", "copilot", "pi"];

/// The argument before the id that continues agent `id`'s conversation in its own terminal UI: `--resume` (Claude
/// Code; Gemini CLI, Qwen Code and Grok, an id omher gave it), `resume` (Codex, a thread id it wrote), `--conversation`
/// (Antigravity CLI 1.5.18 `agy --help`: "Resume a previous conversation by ID", the id of the conversation file its
/// own process held open: [`Sessions::agy_conversation`]) or the chat-era `--session` (OmO). Copilot CLI and pi continue by the same
/// `--session-id` that started them; every other agent has none.
fn terminal_resume_flag(id: &str) -> Option<&'static str> {
    Some(match id {
        "claude" | "gemini" | "qwen" | "grok" => "--resume",
        "codex" => "resume",
        "agy" => "--conversation",
        "omo" => "--session",
        _ => return None,
    })
}

/// The arguments a TERMINALS session of agent `id` starts with, besides none: `--session-id <uuid>` for a new
/// conversation whose id omher made (`new_session`, the agents of [`TERM_GIVES_ID`]), or the agent's own flag and the
/// id to continue one (`resume`, [`terminal_resume_flag`]). Never both; every id must be a UUID (so none reads as an
/// option); any other agent or shape is refused.
pub fn terminal_args(id: &str, new_session: Option<&str>, resume: Option<&str>) -> Result<Vec<OsString>, String> {
    let (flag, conv) = match (new_session, resume) {
        (None, None) => return Ok(Vec::new()),
        (Some(_), Some(_)) => return Err("a new conversation or one to continue, not both".into()),
        (Some(s), None) => {
            if !TERM_GIVES_ID.contains(&id) {
                return Err(format!("{id} sessions are not given a conversation id"));
            }
            ("--session-id", s)
        }
        (None, Some(r)) => (terminal_resume_flag(id).ok_or_else(|| format!("{id} sessions cannot be resumed"))?, r),
    };
    if !is_uuid(conv) {
        return Err("not a conversation id".into());
    }
    Ok(vec![flag.into(), conv.into()])
}

/// The one variable a TERMINALS session gets besides the terminal's own and the account's: an oh-my-hermes (`omh`)
/// terminal, and a TERMINALS Shell row (`shell`: the person may type `omh` there), is told its omher row's link id as
/// `OMHER_TERMINAL_LINK=<link id>`, so the OMH TUI it runs can name this terminal and reopen the session it dropped here
/// after omher restarts. No other agent gets it, and an id that is not 10 lowercase base32 characters is refused.
pub fn terminal_env(id: &str, link: Option<&str>) -> Result<Vec<(String, String)>, String> {
    let Some(link) = link else { return Ok(Vec::new()) };
    if id != "omh" && id != "shell" {
        return Err(format!("{id} sessions are not given a terminal link"));
    }
    if !crate::term_link::is_link_id(link) {
        return Err("not a terminal link id".into());
    }
    Ok(vec![("OMHER_TERMINAL_LINK".into(), link.into())])
}

/// `8-4-4-4-12` hex digits, nothing else.
pub fn is_uuid(s: &str) -> bool {
    let parts: Vec<&str> = s.split('-').collect();
    parts.len() == 5
        && parts.iter().zip([8, 4, 4, 4, 12]).all(|(p, n)| p.len() == n && p.chars().all(|c| c.is_ascii_hexdigit()))
}

/// The allow-list entry for `id` (a built-in, else a generic ACP agent's row), or `None` for anything else (paths,
/// command lines, other programs, an agent omher no longer offers).
pub fn agent(id: &str) -> Option<&'static Agent> {
    AGENTS.iter().find(|a| a.id == id).or_else(|| acp_agents::entry(id).map(|e| &e.agent))
}

// ---------------------------------------------------------------------------------------------
// Discovery (pure: env, file check and OS are passed in, so both layouts are tested on any host)
// ---------------------------------------------------------------------------------------------

/// CLI folders that macOS desktop apps carry inside their bundle, relative to an Applications folder.
/// The ChatGPT app (and the Codex app) ship a signed-in Codex CLI there: `bin/codex` is a `/bin/sh`
/// wrapper that execs the sibling `CodexCLI.app/Contents/MacOS/codex`.
const APP_BUNDLE_CLI_DIRS: [&str; 2] =
    ["ChatGPT.app/Contents/Resources/codex-cli/bin", "Codex.app/Contents/Resources/codex-cli/bin"];

/// [`APP_BUNDLE_CLI_DIRS`] under `/Applications`, then under `~/Applications`. Both `search_dirs` (here and
/// in `accounts`) append these after every other folder, so a real install on PATH or in an install folder
/// wins. The folders only exist on macOS.
pub(crate) fn app_bundle_cli_dirs(home: Option<&str>) -> Vec<PathBuf> {
    let mut roots = vec![PathBuf::from("/Applications")];
    roots.extend(home.filter(|h| !h.trim().is_empty()).map(|h| Path::new(h).join("Applications")));
    roots.iter().flat_map(|r| APP_BUNDLE_CLI_DIRS.iter().map(move |d| r.join(d))).collect()
}

/// Folders to look in, in order: every `PATH` entry, then the usual per-user install folders
/// (`~/.local/bin` for Claude Code's installer, Homebrew, npm/pnpm/bun/cargo/volta globals, and on
/// Windows `%APPDATA%\npm`), then on macOS the CLI folders inside app bundles. Duplicates are dropped.
pub fn search_dirs<E: Fn(&str) -> Option<String>>(env: &E, os: Os) -> Vec<PathBuf> {
    let set = |k: &str| env(k).filter(|v| !v.trim().is_empty());
    let mut dirs: Vec<PathBuf> = Vec::new();
    if let Some(path) = set("PATH") {
        let sep = if os == Os::Windows { ';' } else { ':' };
        dirs.extend(path.split(sep).filter(|d| !d.trim().is_empty()).map(PathBuf::from));
    }
    let join = |base: &str, parts: &[&str]| parts.iter().fold(PathBuf::from(base), |p, c| p.join(c));
    match os {
        Os::Unix => {
            if let Some(home) = set("HOME") {
                for parts in [
                    &[".local", "bin"][..],
                    &[".bun", "bin"],
                    &[".cargo", "bin"],
                    &[".npm-global", "bin"],
                    &[".volta", "bin"],
                    &["Library", "pnpm"],
                    &[".local", "share", "pnpm"],
                    // the official installers' own folders, which only a shell's rc file puts on PATH: Grok
                    // (x.ai/cli/install.sh, `~/.grok/bin`) and pi's managed install (pi.dev/install.sh, `~/.pi/agent/bin`)
                    &[".grok", "bin"],
                    &[".pi", "agent", "bin"],
                ] {
                    dirs.push(join(&home, parts));
                }
            }
            if let Some(pnpm) = set("PNPM_HOME") {
                dirs.push(PathBuf::from(pnpm));
            }
            dirs.push(PathBuf::from("/opt/homebrew/bin"));
            dirs.push(PathBuf::from("/usr/local/bin"));
            dirs.extend(app_bundle_cli_dirs(set("HOME").as_deref()));
        }
        Os::Windows => {
            if let Some(appdata) = set("APPDATA") {
                dirs.push(join(&appdata, &["npm"]));
            }
            if let Some(profile) = set("USERPROFILE") {
                for parts in [&[".local", "bin"][..], &[".bun", "bin"], &[".cargo", "bin"], &[".volta", "bin"], &[".grok", "bin"], &[".pi", "agent", "bin"]] {
                    dirs.push(join(&profile, parts));
                }
            }
            if let Some(local) = set("LOCALAPPDATA") {
                dirs.push(join(&local, &["pnpm"]));
                // Antigravity's install.ps1 copies `agy.exe` here and adds it to the user PATH only for new shells
                dirs.push(join(&local, &["agy", "bin"]));
            }
            if let Some(pnpm) = set("PNPM_HOME") {
                dirs.push(PathBuf::from(pnpm));
            }
        }
    }
    let mut seen = std::collections::HashSet::new();
    dirs.retain(|d| seen.insert(d.clone()));
    dirs
}

/// File names that start `program`: the bare name on macOS/Linux; `.exe`, then the npm `.cmd` / `.bat`
/// shims on Windows (never `.ps1`, never the extension-less npm shell script).
pub fn file_names(program: &str, os: Os) -> Vec<String> {
    match os {
        Os::Unix => vec![program.to_string()],
        Os::Windows => ["exe", "cmd", "bat"].iter().map(|e| format!("{program}.{e}")).collect(),
    }
}

/// The first `dir/name` that `is_program` accepts.
pub fn resolve<X: Fn(&Path) -> bool>(program: &str, dirs: &[PathBuf], is_program: X, os: Os) -> Option<PathBuf> {
    let names = file_names(program, os);
    dirs.iter().flat_map(|d| names.iter().map(move |n| d.join(n))).find(|p| is_program(p))
}

/// Where DeepSeek Harness puts its CLI, in order: inside the macOS app (`/Applications`, then `~/Applications`),
/// inside the Windows app (its per-user NSIS install, `%LOCALAPPDATA%\\Programs\\DeepSeek Harness`). Linux has no
/// fixed place: the npm package `@deepseek-ai/dsh` on PATH ([`is_dsh_harness`]) is how it is found there.
pub fn dsh_app_clis<E: Fn(&str) -> Option<String>>(env: &E, os: Os) -> Vec<PathBuf> {
    let set = |k: &str| env(k).filter(|v| !v.trim().is_empty());
    let cli = |root: PathBuf, name: &str| ["Resources", "runtime", "cli", "bin", name].iter().fold(root, |p, c| p.join(c));
    match os {
        Os::Unix => {
            let mut roots = vec![PathBuf::from("/Applications")];
            roots.extend(set("HOME").map(|h| Path::new(&h).join("Applications")));
            roots.into_iter().map(|r| cli(r.join("DeepSeek Harness.app").join("Contents"), "dsh")).collect()
        }
        Os::Windows => set("LOCALAPPDATA")
            .map(|l| {
                let app = Path::new(&l).join("Programs").join("DeepSeek Harness");
                ["resources", "runtime", "cli", "bin", "dsh.cmd"].iter().fold(app, |p, c| p.join(c))
            })
            .into_iter()
            .collect(),
    }
}

/// Whether a `dsh` found on PATH is DeepSeek Harness: its real path (links followed) is inside the harness app
/// (`DeepSeek Harness.app`, or `DeepSeek Harness/resources/runtime/cli` on Windows, which is what the app's
/// "Manage dsh Command" installs) or inside the npm package `@deepseek-ai/dsh`; an npm `.cmd` shim counts when
/// that package sits next to it (`node_modules/@deepseek-ai/dsh`). Any other `dsh` (deepseek-bot's launcher in
/// `~/.local/bin` is one) is not.
pub fn is_dsh_harness<X: Fn(&Path) -> bool>(found: &Path, real: &Path, exists: X) -> bool {
    let parts: Vec<String> = real.components().map(|c| c.as_os_str().to_string_lossy().to_string()).collect();
    let has = |i: usize, s: &str| parts.get(i).is_some_and(|p| p.eq_ignore_ascii_case(s));
    let inside_app = parts.iter().any(|p| p == "DeepSeek Harness.app")
        || (0..parts.len()).any(|i| has(i, "DeepSeek Harness") && has(i + 1, "resources") && has(i + 2, "runtime") && has(i + 3, "cli"));
    let npm = parts.windows(2).any(|w| w[0] == "@deepseek-ai" && w[1] == "dsh");
    let shim = found.parent().is_some_and(|d| exists(&d.join("node_modules").join("@deepseek-ai").join("dsh").join("package.json")));
    inside_app || npm || shim
}

/// The DeepSeek Harness CLI on this machine: the app's own CLI first, then a `dsh` in `dirs` that
/// [`is_dsh_harness`] accepts. `real` resolves links. Never the first `dsh` on PATH just because it is first.
pub fn dsh_harness<E, X, R>(env: &E, dirs: &[PathBuf], is_program: X, real: R, os: Os) -> Option<PathBuf>
where
    E: Fn(&str) -> Option<String>,
    X: Fn(&Path) -> bool,
    R: Fn(&Path) -> PathBuf,
{
    if let Some(p) = dsh_app_clis(env, os).into_iter().find(|p| is_program(p)) {
        return Some(p);
    }
    let names = file_names("dsh", os);
    dirs.iter().flat_map(|d| names.iter().map(move |n| d.join(n))).find(|p| is_program(p) && is_dsh_harness(p, &real(p), |q| is_program(q) || q.is_file()))
}

/// Where an agent's official installs put its program, so a same-named other program earlier on PATH (Homebrew's
/// `grok` regex tool, a `pi` or `codex` of some other project) is not started as the agent. A found program
/// matches when its real path (links followed) holds one of these. DSH has its own check ([`is_dsh_harness`]);
/// oh-my-hermes has no row and is found as before.
pub struct Layout {
    pub id: &'static str,
    /// npm (or bun) packages: `node_modules/<package>` in the real path, or on Windows an npm `.cmd` shim with
    /// `node_modules/<package>/package.json` beside it.
    pub packages: &'static [&'static str],
    /// Folder names that follow each other anywhere in the real path (an app bundle, a Homebrew keg, an
    /// installer's own folder).
    pub inside: &'static [&'static [&'static str]],
    /// Folders a standalone installer copies the program itself into, under the home folder (`~`) or
    /// `%LOCALAPPDATA%`: the real path's folder must be one of them.
    pub folders: &'static [(&'static str, &'static [&'static str])],
    /// The install line omher shows for it (the same text as `INSTALL` in src/sessions/agents.ts).
    pub install: &'static str,
}

pub const LAYOUTS: [Layout; 6] = [
    Layout {
        id: "claude",
        packages: &["@anthropic-ai/claude-code"],
        // the native installer (`~/.local/bin/claude` -> `~/.local/share/claude/versions/<v>`), Homebrew's cask
        inside: &[&[".local", "share", "claude", "versions"], &["Caskroom", "claude-code"]],
        // Windows: the native installer's own `claude.exe`
        folders: &[("~", &[".local", "bin"])],
        install: "npm i -g @anthropic-ai/claude-code",
    },
    Layout {
        id: "codex",
        packages: &["@openai/codex"],
        // the CLI inside the ChatGPT or Codex app (APP_BUNDLE_CLI_DIRS), Homebrew's cask
        inside: &[&["ChatGPT.app", "Contents", "Resources", "codex-cli"], &["Codex.app", "Contents", "Resources", "codex-cli"], &["Caskroom", "codex"]],
        folders: &[],
        install: "npm i -g @openai/codex",
    },
    Layout {
        id: "omo",
        packages: &["omo-ai"],
        inside: &[],
        // get.omo.dev/install.sh and install.ps1 copy the binary into ~/.local/bin
        folders: &[("~", &[".local", "bin"])],
        install: "npm i -g omo-ai",
    },
    Layout {
        id: "pi",
        packages: &["@earendil-works/pi-coding-agent", "@mariozechner/pi-coding-agent"],
        // pi.dev/install.sh's managed install (its launcher `~/.pi/agent/bin/pi`, which a link in ~/.local/bin
        // or Homebrew's bin may lead to), Homebrew's formula
        inside: &[&[".pi", "agent", "bin"], &["Cellar", "pi-coding-agent"]],
        folders: &[],
        install: "npm i -g --ignore-scripts @earendil-works/pi-coding-agent",
    },
    Layout {
        id: "omp",
        packages: &["@oh-my-pi/pi-coding-agent"],
        // Homebrew's tap (can1357/tap/omp)
        inside: &[&["Cellar", "omp"]],
        // omp.sh/install's binary (~/.local/bin/omp; %LOCALAPPDATA%\\omp\\omp.exe on Windows)
        folders: &[("~", &[".local", "bin"]), ("LOCALAPPDATA", &["omp"])],
        install: "curl -fsSL https://omp.sh/install | sh",
    },
    Layout {
        id: "grok",
        packages: &["@xai-official/grok"],
        // x.ai/cli/install.sh: `~/.grok/bin/grok` -> `grok-<version>` (or into ~/.grok/downloads)
        inside: &[&[".grok", "bin"], &[".grok", "downloads"]],
        folders: &[],
        install: "curl -fsSL https://x.ai/cli/install.sh | bash",
    },
];

/// The [`LAYOUTS`] row of agent `id`.
pub fn layout(id: &str) -> Option<&'static Layout> {
    LAYOUTS.iter().find(|l| l.id == id)
}

/// A path's folder names, split on both separators so a Windows path reads the same on any host.
pub(crate) fn parts_of(p: &Path) -> Vec<String> {
    // (the `?` of a Windows `\\?\` canonical path is no folder)
    p.to_string_lossy().split(['/', '\\']).filter(|c| !c.is_empty() && *c != "?").map(str::to_string).collect()
}

pub(crate) fn holds(parts: &[String], seq: &[&str]) -> bool {
    !seq.is_empty() && parts.windows(seq.len()).any(|w| w.iter().zip(seq).all(|(a, b)| a.eq_ignore_ascii_case(b)))
}

/// Whether program `found` (real path `real`, links followed) sits where an official install of agent `id` puts it
/// ([`LAYOUTS`]). `exists` checks a file (the npm package beside a Windows shim). An agent without a row: false.
pub fn in_install_layout<E, X>(id: &str, found: &Path, real: &Path, env: &E, exists: X) -> bool
where
    E: Fn(&str) -> Option<String>,
    X: Fn(&Path) -> bool,
{
    let Some(l) = layout(id) else { return false };
    let parts = parts_of(real);
    let package = |pkg: &str| {
        let seq: Vec<&str> = std::iter::once("node_modules").chain(pkg.split('/')).collect();
        holds(&parts, &seq) || found.parent().is_some_and(|d| exists(&pkg.split('/').fold(d.join("node_modules"), |p, c| p.join(c)).join("package.json")))
    };
    let set = |k: &str| env(k).filter(|v| !v.trim().is_empty());
    let folder = |(base, rel): &(&str, &[&str])| {
        let root = if *base == "~" { set("HOME").or_else(|| set("USERPROFILE")) } else { set(base) };
        let Some(root) = root else { return false };
        let want: Vec<String> = parts_of(Path::new(&root)).into_iter().chain(rel.iter().map(|s| s.to_string())).collect();
        // the real path's folder (by both separators: `Path::parent` would not split a Windows path elsewhere)
        let have = &parts[..parts.len().saturating_sub(1)];
        have.len() == want.len() && have.iter().zip(&want).all(|(a, b)| a.eq_ignore_ascii_case(b))
    };
    l.packages.iter().any(|p| package(p)) || l.inside.iter().any(|seq| holds(&parts, seq)) || l.folders.iter().any(folder)
}

/// Program `program` of agent `id` in `dirs`: the first candidate that [`in_install_layout`] accepts, else (no row, or
/// no candidate in a known layout) the first candidate, as [`resolve`] finds it. A real install in a layout this
/// table does not know is therefore still found, never "Not installed".
pub fn find_in_layouts<E, X, R>(id: &str, program: &str, dirs: &[PathBuf], env: &E, is_program: X, real: R, os: Os) -> Option<PathBuf>
where
    E: Fn(&str) -> Option<String>,
    X: Fn(&Path) -> bool,
    R: Fn(&Path) -> PathBuf,
{
    let names = file_names(program, os);
    let found: Vec<PathBuf> = dirs.iter().flat_map(|d| names.iter().map(move |n| d.join(n))).filter(|p| is_program(p)).collect();
    found.iter().find(|p| in_install_layout(id, p, &real(p), env, |q| is_program(q) || q.is_file())).or(found.first()).cloned()
}

fn real_path(p: &Path) -> PathBuf {
    std::fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf())
}

/// Where allow-listed agent `a` is on this machine: [`find_in_layouts`] over `dirs`, except DSH ([`dsh_harness`]).
fn find_agent(a: &Agent, dirs: &[PathBuf]) -> Option<PathBuf> {
    if a.id == "dsh" {
        return dsh_harness(&host_env, dirs, is_program_file, real_path, Os::current());
    }
    find_in_layouts(a.id, a.program, dirs, &host_env, is_program_file, real_path, Os::current())
}

/// The program omher would start for agent `id` when it lies in none of that agent's install layouts ([`LAYOUTS`]),
/// so it may be another program with the same name; `None` when it is in one, or the agent has no row.
pub fn unrecognized_program(id: &str) -> Option<PathBuf> {
    let a = agent(id)?;
    layout(id)?;
    let path = find_agent(a, &host_dirs())?;
    (!in_install_layout(id, &path, &real_path(&path), &host_env, |q| is_program_file(q) || q.is_file())).then_some(path)
}

/// argv for a resolved program. A Windows `.cmd`/`.bat` shim runs through `cmd.exe /c`, because
/// CreateProcess does not start batch files on its own. No other argument is ever added.
pub fn argv_for(path: &Path, os: Os) -> Result<Vec<OsString>, String> {
    let ext = path.extension().and_then(|e| e.to_str()).map(|e| e.to_ascii_lowercase());
    if os == Os::Windows && matches!(ext.as_deref(), Some("cmd") | Some("bat")) {
        Ok(vec!["cmd.exe".into(), "/c".into(), cmd_path_arg(&path.to_string_lossy())?.into()])
    } else {
        Ok(vec![path.as_os_str().to_owned()])
    }
}

/// The shim path as `cmd.exe /c` must see it. cmd parses that line itself, so `&`, `|`, `<`, `>`, `^`,
/// `(`, `)` and `@` in a folder name would split or change the command. Without whitespace, the path
/// reaches cmd unquoted (portable-pty quotes only on whitespace), so each of those gets a `^` escape.
/// With whitespace it arrives in quotes, and cmd keeps quotes only when no such character is inside, so
/// that case is refused, as is `%` (variable expansion, which no escape stops on a `/c` line).
pub fn cmd_path_arg(path: &str) -> Result<String, String> {
    const META: &[char] = &['&', '|', '<', '>', '^', '(', ')', '@'];
    let refuse = || Err(format!("cannot start {path} through cmd.exe: its folder name has characters cmd treats as commands"));
    if path.contains('%') || path.contains('"') {
        return refuse();
    }
    if path.chars().any(char::is_whitespace) {
        return if path.contains(META) { refuse() } else { Ok(path.to_string()) };
    }
    let mut out = String::with_capacity(path.len() + 4);
    for c in path.chars() {
        if META.contains(&c) {
            out.push('^');
        }
        out.push(c);
    }
    Ok(out)
}

fn host_env(k: &str) -> Option<String> {
    std::env::var(k).ok()
}

#[cfg(unix)]
pub(crate) fn is_program_file(p: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(p).map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0).unwrap_or(false)
}

#[cfg(not(unix))]
pub(crate) fn is_program_file(p: &Path) -> bool {
    p.is_file()
}

/// `search_dirs` on this machine plus the newest nvm Node (`~/.nvm/versions/node/<v>/bin`), which npm
/// globals such as Codex live in when Node came from nvm. The nvm folders go before the app-bundle tail, so
/// an npm install still wins over the ChatGPT app's copy.
pub(crate) fn host_dirs() -> Vec<PathBuf> {
    let os = Os::current();
    let mut dirs = search_dirs(&host_env, os);
    if os == Os::Unix {
        if let Some(home) = host_env("HOME") {
            let nvm = Path::new(&home).join(".nvm").join("versions").join("node");
            if let Ok(rd) = std::fs::read_dir(&nvm) {
                let mut vs: Vec<PathBuf> = rd.flatten().map(|e| e.path().join("bin")).filter(|p| p.is_dir()).collect();
                vs.sort();
                vs.reverse();
                let bundles = app_bundle_cli_dirs(Some(&home));
                let at = dirs.len() - dirs.iter().rev().take_while(|d| bundles.contains(d)).count();
                dirs.splice(at..at, vs);
            }
        }
    }
    dirs
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct AgentInfo {
    pub id: &'static str,
    pub label: &'static str,
    pub mode: Mode,
    /// Where the program was found, or `None` when it is not installed.
    pub path: Option<String>,
    /// `hermes`: the oh-my-hermes row of a person who has Hermes but not `omh`. Its session is the same Hermes chat
    /// in the folder (through the bridge, no program), `path` is where Hermes was found, and it has no terminal view.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub via: Option<&'static str>,
    /// A generic ACP agent's row ([`crate::acp_agents::ACP_LIST`]): the UI's only copy of its arguments, sign-in and
    /// install lines, mark and whether it continues a conversation.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub acp: Option<&'static AcpEntry>,
}

/// What the oh-my-hermes row says the person has. Its session never runs `omh`: it is a Hermes chat in the folder
/// through the bridge, so Hermes alone is enough to open one. `omh` found: the row as always ("oh-my-hermes", its
/// path; the terminal view starts `omh`). Only Hermes (`hermes`, its Python): the row reads "Hermes" and is `via`
/// Hermes. Neither: not installed.
pub fn hermes_row(omh: Option<PathBuf>, hermes: Option<PathBuf>) -> AgentInfo {
    let a = agent("omh").expect("omh is on the allow-list");
    let info = |label, path: Option<PathBuf>, via| AgentInfo { id: a.id, label, mode: a.mode, path: path.map(|p| p.to_string_lossy().into_owned()), via, acp: None };
    match (omh, hermes) {
        (Some(p), _) => info(a.label, Some(p), None),
        (None, Some(h)) => info(HERMES_LABEL, Some(h), Some("hermes")),
        (None, None) => info(a.label, None, None),
    }
}

/// The oh-my-hermes row: `look` finds `omh` and Hermes' Python here, and runs only when this computer's Hermes is used.
pub fn omh_row(local_hermes: bool, look: impl FnOnce() -> (Option<PathBuf>, Option<PathBuf>)) -> AgentInfo {
    if !local_hermes {
        return hermes_row(None, None);
    }
    let (omh, hermes) = look();
    hermes_row(omh, hermes)
}

/// Whether starting agent `id` runs this computer's oh-my-hermes (`omh`, a Hermes Python launcher): refused in
/// remote-only mode (rule 47). Plain shells and the other CLIs are this computer's own programs and stay.
pub fn runs_local_hermes(id: &str) -> bool {
    agent(id).is_some_and(|a| a.mode == Mode::Hermes)
}

/// The oh-my-hermes row's name when only Hermes is there.
pub const HERMES_LABEL: &str = "Hermes";

/// Every allow-listed agent with where it was found on this machine: the built-ins, then the generic ACP agents,
/// each with its list row. `local_hermes` false (remote-only mode, rule 47): the oh-my-hermes row is not looked for
/// at all (no `omh`, no Hermes discovery) and reads as not on this computer.
pub fn agents_on_this_machine(local_hermes: bool) -> Vec<AgentInfo> {
    let dirs = host_dirs();
    let rows = AGENTS.iter().map(|a| (a, None)).chain(acp_agents::ACP_LIST.iter().map(|e| (&e.agent, Some(e))));
    rows.map(|(a, acp)| {
        if a.id == "omh" {
            // Hermes as the bridge finds it (the same look-up the first-run screen keys on)
            return omh_row(local_hermes, || (find_agent(a, &dirs), crate::bridge::discover_python(host_env, |p| p.is_file()).ok()));
        }
        let found = find_agent(a, &dirs);
        AgentInfo { id: a.id, label: a.label, mode: a.mode, path: found.map(|p| p.to_string_lossy().into_owned()), via: None, acp }
    })
    .collect()
}

/// What omher runs for agent `id`: the allow-list entry resolved on this machine, as argv, plus the
/// `PATH` the child gets (the program's own folder and the install folders first, so `#!/usr/bin/env node`
/// shims find Node even when the app was started from the Dock).
pub fn launch_for(id: &str) -> Result<(Vec<OsString>, OsString), String> {
    let a = agent(id).ok_or_else(|| format!("unknown agent \"{id}\""))?;
    let dirs = host_dirs();
    let path = find_agent(a, &dirs).ok_or_else(|| match a.id {
        "dsh" => "DeepSeek Harness is not installed (no DeepSeek Harness `dsh` found)".to_string(),
        _ => format!("{} is not installed (no `{}` found)", a.label, a.program),
    })?;
    let mut child_dirs: Vec<PathBuf> = path.parent().map(|p| vec![p.to_path_buf()]).unwrap_or_default();
    child_dirs.extend(dirs);
    let joined = std::env::join_paths(child_dirs.iter().filter(|d| d.is_dir())).map_err(|e| e.to_string())?;
    Ok((argv_for(&path, Os::current())?, joined))
}

// ---------------------------------------------------------------------------------------------
// The bottom terminal panel: the person's own login shell, nothing else
// ---------------------------------------------------------------------------------------------

/// The shells tried, in order, when `$SHELL` is not a usable login shell (macOS, Linux).
pub const SHELL_FALLBACKS: [&str; 2] = ["/bin/zsh", "/bin/bash"];

/// Windows PowerShell's fixed place under `%SystemRoot%`.
const POWERSHELL_UNDER_ROOT: &str = r"System32\WindowsPowerShell\v1.0\powershell.exe";

/// Does `/etc/shells` (its text) list `shell`? One absolute path per line; `#` starts a comment.
pub fn listed_in_etc_shells(etc_shells: &str, shell: &str) -> bool {
    etc_shells.lines().map(|l| l.split('#').next().unwrap_or("").trim()).any(|l| !l.is_empty() && l == shell)
}

/// The one program the terminal panel runs, as argv, decided here and never by the page:
/// - macOS / Linux: `[$SHELL, "-l"]` when `$SHELL` is an absolute path to an executable file that `/etc/shells`
///   lists; else `/bin/zsh -l`, else `/bin/bash -l`.
/// - Windows: `powershell.exe -NoLogo` (Windows PowerShell at its fixed place under `%SystemRoot%`); when it is
///   missing, `%COMSPEC%` (an absolute path to an existing file) with no arguments.
///
/// Pure: the environment, `/etc/shells`' text, the file check and the OS are passed in.
pub fn shell_argv<E, X>(env: &E, etc_shells: &str, is_program: X, os: Os) -> Result<Vec<OsString>, String>
where
    E: Fn(&str) -> Option<String>,
    X: Fn(&Path) -> bool,
{
    let set = |k: &str| env(k).filter(|v| !v.trim().is_empty());
    match os {
        Os::Unix => {
            if let Some(sh) = set("SHELL") {
                let p = Path::new(&sh);
                // absolute by Unix rules (a leading `/`), whatever OS the check runs on: `Path::is_absolute` on
                // Windows wants a drive letter
                if sh.starts_with('/') && listed_in_etc_shells(etc_shells, &sh) && is_program(p) {
                    return Ok(vec![OsString::from(sh), OsString::from("-l")]);
                }
            }
            SHELL_FALLBACKS
                .iter()
                .find(|s| is_program(Path::new(s)))
                .map(|s| vec![OsString::from(*s), OsString::from("-l")])
                .ok_or_else(|| "no login shell found (no usable $SHELL, /bin/zsh or /bin/bash)".to_string())
        }
        Os::Windows => {
            let root = set("SystemRoot").or_else(|| set("windir")).unwrap_or_else(|| r"C:\Windows".to_string());
            let ps = PathBuf::from(format!(r"{}\{POWERSHELL_UNDER_ROOT}", root.trim_end_matches('\\')));
            if is_program(&ps) {
                return Ok(vec![ps.into_os_string(), OsString::from("-NoLogo")]);
            }
            match set("COMSPEC") {
                Some(c) if is_windows_absolute(&c) && is_program(Path::new(&c)) => Ok(vec![OsString::from(c)]),
                _ => Err("no shell found (no Windows PowerShell and no %COMSPEC%)".to_string()),
            }
        }
    }
}

/// One shell a new Shell terminal may run: a stable id (the only thing the page sends back), the name shown, the
/// program's absolute path, and whether it is the one [`shell_argv`] picks. Its arguments are fixed here and never
/// leave Rust.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ShellEntry {
    pub id: String,
    pub label: String,
    pub path: String,
    pub default: bool,
    #[serde(skip)]
    pub args: Vec<&'static str>,
}

impl ShellEntry {
    fn argv(&self) -> Vec<OsString> {
        std::iter::once(OsString::from(&self.path)).chain(self.args.iter().map(OsString::from)).collect()
    }
}

/// The shells a Shell terminal may run on this machine, the default ([`shell_argv`]) first. Fixed candidates only,
/// each listed when its file is there:
/// - Windows: Windows PowerShell (`powershell`, `-NoLogo`), PowerShell 7 (`pwsh`, `%ProgramFiles%\PowerShell\7`,
///   `-NoLogo`), Command Prompt (`cmd`, `%COMSPEC%`), Git Bash (`gitbash`, `%ProgramFiles%\Git\bin\bash.exe --login -i`),
///   WSL (`wsl`, `%SystemRoot%\System32\wsl.exe`).
/// - macOS / Linux: the login shell, then every absolute path `/etc/shells` lists that is an executable file
///   (`unix:<path>`, each with `-l`).
///
/// Pure: the environment, `/etc/shells`' text, the file check and the OS are passed in.
pub fn shells_available<E, X>(env: &E, etc_shells: &str, is_program: X, os: Os) -> Vec<ShellEntry>
where
    E: Fn(&str) -> Option<String>,
    X: Fn(&Path) -> bool,
{
    let set = |k: &str| env(k).filter(|v| !v.trim().is_empty());
    let entry = |id: String, label: String, path: String, args: Vec<&'static str>| ShellEntry { id, label, path, default: false, args };
    let mut list: Vec<ShellEntry> = Vec::new();
    match os {
        Os::Unix => {
            let lines = etc_shells.lines().map(|l| l.split('#').next().unwrap_or("").trim()).filter(|l| l.starts_with('/'));
            let login = shell_argv(env, etc_shells, &is_program, os).ok().and_then(|a| a.first().map(|p| p.to_string_lossy().into_owned()));
            for p in login.into_iter().chain(lines.map(str::to_string)) {
                if list.iter().any(|e| e.path == p) || !is_program(Path::new(&p)) {
                    continue;
                }
                let label = p.rsplit('/').next().unwrap_or(&p).to_string();
                list.push(entry(format!("unix:{p}"), label, p, vec!["-l"]));
            }
        }
        Os::Windows => {
            let root = set("SystemRoot").or_else(|| set("windir")).unwrap_or_else(|| r"C:\Windows".to_string());
            let root = root.trim_end_matches('\\').to_string();
            let pf = set("ProgramFiles").unwrap_or_else(|| r"C:\Program Files".to_string());
            let pf = pf.trim_end_matches('\\').to_string();
            let comspec = set("COMSPEC").filter(|c| is_windows_absolute(c));
            let candidates: [(&str, &str, Option<String>, Vec<&'static str>); 5] = [
                ("powershell", "Windows PowerShell", Some(format!(r"{root}\{POWERSHELL_UNDER_ROOT}")), vec!["-NoLogo"]),
                ("pwsh", "PowerShell 7", Some(format!(r"{pf}\PowerShell\7\pwsh.exe")), vec!["-NoLogo"]),
                ("cmd", "Command Prompt", comspec, vec![]),
                ("gitbash", "Git Bash", Some(format!(r"{pf}\Git\bin\bash.exe")), vec!["--login", "-i"]),
                ("wsl", "WSL", Some(format!(r"{root}\System32\wsl.exe")), vec![]),
            ];
            for (id, label, path, args) in candidates {
                if let Some(p) = path.filter(|p| is_program(Path::new(p))) {
                    list.push(entry(id.to_string(), label.to_string(), p, args));
                }
            }
        }
    }
    // the default shell first, marked
    if let Ok(def) = shell_argv(env, etc_shells, &is_program, os) {
        if let Some(i) = list.iter().position(|e| e.argv() == def) {
            let mut d = list.remove(i);
            d.default = true;
            list.insert(0, d);
        }
    }
    list
}

/// When Windows WSL2 backend mode is active (`distro` valid) and `argv` launches `wsl.exe`, target that distro
/// explicitly (`-d <distro>`) unless `-d` is already present (BOUNDARY rule 136).
pub fn apply_wsl_distro(mut argv: Vec<OsString>, distro: Option<&str>) -> Vec<OsString> {
    let Some(distro) = distro.filter(|d| crate::wsl::valid_distro(d)) else {
        return argv;
    };
    let is_wsl = argv.first().and_then(|s| s.to_str()).is_some_and(|p| {
        let lower = p.to_ascii_lowercase();
        lower.ends_with("\\wsl.exe") || lower.ends_with("/wsl.exe") || lower == "wsl.exe"
    });
    if is_wsl && !argv.iter().any(|a| a == "-d" || a == "--distribution") {
        argv.push(OsString::from("-d"));
        argv.push(OsString::from(distro));
    }
    argv
}

/// What a Shell terminal runs for `id` (the page's choice, an id from [`shells_available`]): that entry's argv,
/// looked up again here. No id: the default shell ([`shell_argv`]). An id that is not on this machine's list (a
/// shell uninstalled since, or anything else) also gets the default, with the id's name back for the row's note.
pub fn shell_argv_for<E, X>(id: Option<&str>, env: &E, etc_shells: &str, is_program: X, os: Os) -> Result<(Vec<OsString>, Option<String>), String>
where
    E: Fn(&str) -> Option<String>,
    X: Fn(&Path) -> bool,
{
    let id = id.map(str::trim).filter(|i| !i.is_empty());
    if let Some(id) = id {
        if let Some(e) = shells_available(env, etc_shells, &is_program, os).into_iter().find(|e| e.id == id) {
            return Ok((e.argv(), None));
        }
    }
    let missing = id.map(shell_name_of_id);
    Ok((shell_argv(env, etc_shells, &is_program, os)?, missing))
}

/// The name a shell id reads as when its shell is gone: the Windows names, a Unix path's file name, else the id
/// itself (cut to 60 characters).
fn shell_name_of_id(id: &str) -> String {
    match id {
        "powershell" => "Windows PowerShell".to_string(),
        "pwsh" => "PowerShell 7".to_string(),
        "cmd" => "Command Prompt".to_string(),
        "gitbash" => "Git Bash".to_string(),
        "wsl" => "WSL".to_string(),
        _ => {
            let name = id.strip_prefix("unix:").map(|p| p.rsplit('/').next().unwrap_or(p)).unwrap_or(id);
            name.chars().filter(|c| !c.is_control()).take(60).collect()
        }
    }
}

/// `C:\…` or `\\server\…`: an absolute Windows path, whatever OS the check runs on.
fn is_windows_absolute(p: &str) -> bool {
    let b = p.as_bytes();
    (b.len() > 2 && b[0].is_ascii_alphabetic() && b[1] == b':' && (b[2] == b'\\' || b[2] == b'/')) || p.starts_with(r"\\")
}

/// Error prefix returned when a terminal's folder lives under an external or network volume that is
/// not currently mounted. Kept distinct from `"not a folder: "` so the UI preserves the row's
/// original folder and restore state instead of treating the folder as deleted.
pub const DRIVE_NOT_MOUNTED_PREFIX: &str = "drive not mounted: ";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum VolumeHost {
    Mac,
    Linux,
    Windows,
}

impl VolumeHost {
    const fn current() -> Self {
        #[cfg(target_os = "macos")]
        {
            Self::Mac
        }
        #[cfg(windows)]
        {
            Self::Windows
        }
        #[cfg(not(any(target_os = "macos", windows)))]
        {
            Self::Linux
        }
    }
}

fn posix_segments(raw: &str) -> Option<Vec<&str>> {
    let rest = raw.strip_prefix('/')?;
    let mut out = Vec::new();
    for seg in rest.split('/') {
        if seg.is_empty() {
            continue;
        }
        if seg == "." || seg == ".." {
            return None;
        }
        out.push(seg);
    }
    Some(out)
}

fn windows_volume_root(raw: &str) -> Option<String> {
    let b = raw.as_bytes();
    if b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && (b[2] == b'\\' || b[2] == b'/') {
        if raw[3..].split(['\\', '/']).any(|s| s == "..") {
            return None;
        }
        return Some(format!("{}:\\", (b[0] as char).to_ascii_uppercase()));
    }
    if let Some(rest) = raw.strip_prefix(r"\\") {
        let mut parts = rest.split(['\\', '/']).filter(|s| !s.is_empty());
        let server = parts.next()?;
        let share = parts.next()?;
        if server == "." || server == ".." || share == "." || share == ".." || parts.any(|s| s == "..") {
            return None;
        }
        return Some(format!(r"\\{server}\{share}\"));
    }
    None
}

fn unmounted_volume_with<D, S, E>(wanted: &str, host: VolumeHost, is_dir: D, same_dev: S, is_empty_dir: E) -> Option<PathBuf>
where
    D: Fn(&Path) -> bool,
    S: Fn(&Path, &Path) -> bool,
    E: Fn(&Path) -> bool,
{
    if wanted.is_empty() {
        return None;
    }
    if host == VolumeHost::Windows {
        let root = windows_volume_root(wanted)?;
        if is_dir(Path::new(wanted)) {
            return None;
        }
        let root_path = Path::new(&root);
        return (!is_dir(root_path)).then(|| root_path.to_path_buf());
    }
    let segs = posix_segments(wanted)?;
    let is_volume_candidate = match host {
        VolumeHost::Mac => segs.len() >= 2 && segs[0] == "Volumes",
        VolumeHost::Linux => {
            (segs.len() >= 4 && segs[0] == "run" && segs[1] == "media")
                || (segs.len() >= 2 && matches!(segs[0], "media" | "mnt"))
        }
        VolumeHost::Windows => unreachable!(),
    };
    if !is_volume_candidate || is_dir(Path::new(wanted)) {
        return None;
    }
    let check_mount = |parent: &Path, mount: &Path, wanted_is_mount: bool| -> Option<PathBuf> {
        if !is_dir(mount) {
            return Some(mount.to_path_buf());
        }
        if !wanted_is_mount && same_dev(parent, mount) && is_empty_dir(mount) {
            return Some(mount.to_path_buf());
        }
        None
    };
    match host {
        VolumeHost::Mac => {
            if segs.len() >= 2 && segs[0] == "Volumes" {
                let mount = PathBuf::from(format!("/Volumes/{}", segs[1]));
                return check_mount(Path::new("/Volumes"), &mount, segs.len() == 2);
            }
            None
        }
        VolumeHost::Linux => {
            if segs.len() >= 3 && segs[0] == "run" && segs[1] == "media" {
                if segs.len() == 3 {
                    return None;
                }
                let parent = PathBuf::from(format!("/run/media/{}", segs[2]));
                let mount = parent.join(segs[3]);
                if !is_dir(&parent) {
                    return Some(mount);
                }
                return check_mount(&parent, &mount, segs.len() == 4);
            }
            if segs.len() >= 2 && segs[0] == "media" {
                let first = PathBuf::from(format!("/media/{}", segs[1]));
                if !is_dir(&first) {
                    return Some(first);
                }
                if segs.len() >= 3 && same_dev(Path::new("/media"), &first) {
                    let mount = first.join(segs[2]);
                    return check_mount(&first, &mount, segs.len() == 3);
                }
                return None;
            }
            if segs.len() >= 2 && segs[0] == "mnt" {
                let mount = PathBuf::from(format!("/mnt/{}", segs[1]));
                return check_mount(Path::new("/mnt"), &mount, segs.len() == 2);
            }
            None
        }
        VolumeHost::Windows => unreachable!(),
    }
}

fn paths_same_dev(a: &Path, b: &Path) -> bool {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        match (std::fs::metadata(a), std::fs::metadata(b)) {
            (Ok(ma), Ok(mb)) => ma.dev() == mb.dev(),
            _ => false,
        }
    }
    #[cfg(not(unix))]
    {
        let _ = (a, b);
        false
    }
}

fn path_is_empty_dir(p: &Path) -> bool {
    std::fs::read_dir(p).ok().is_some_and(|mut it| it.next().is_none())
}

/// The unmounted external or network volume root that `wanted` lives under, if `wanted` does not exist
/// because that volume is not mounted; `None` when `wanted` exists or lives on a mounted volume.
pub fn unmounted_volume(wanted: &Path) -> Option<PathBuf> {
    let raw = wanted.to_str()?;
    unmounted_volume_with(raw, VolumeHost::current(), |p| p.is_dir(), paths_same_dev, path_is_empty_dir)
}

/// Where a terminal-panel shell starts: `wanted` when it is an absolute path to an existing folder, else `home`.
pub fn shell_cwd(wanted: Option<&str>, home: &Path) -> PathBuf {
    match wanted.map(Path::new) {
        Some(p) if p.is_absolute() && p.is_dir() => p.to_path_buf(),
        _ => home.to_path_buf(),
    }
}

/// Where a shell starts: `wanted` when it is an existing absolute folder; an error prefixed with
/// [`DRIVE_NOT_MOUNTED_PREFIX`] when `wanted` lives under an unmounted external or network volume;
/// otherwise `home` (matching [`shell_cwd`] for a folder that was really deleted).
pub fn resolve_shell_cwd(wanted: Option<&str>, home: &Path) -> Result<PathBuf, String> {
    if let Some(raw) = wanted.filter(|s| !s.is_empty()) {
        let p = Path::new(raw);
        if (p.is_absolute() || is_windows_absolute(raw)) && !p.is_dir() {
            if let Some(vol) = unmounted_volume(p) {
                return Err(format!("{DRIVE_NOT_MOUNTED_PREFIX}{}", vol.display()));
            }
        }
    }
    Ok(shell_cwd(wanted, home))
}

// ---------------------------------------------------------------------------------------------
// Live sessions
// ---------------------------------------------------------------------------------------------

/// What a session sends back: terminal bytes, then once, the exit (code; `None` when a signal ended it).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Output {
    Data(Vec<u8>),
    Exit(Option<u32>),
}

type Sink = Arc<Mutex<Box<dyn FnMut(Output) + Send>>>;

struct Live {
    master: Box<dyn MasterPty + Send>,
    /// Input for the session's writer thread. The PTY takes only about 1 KB before a write blocks, so the
    /// write happens there, never under the sessions lock.
    input: SyncSender<Vec<u8>>,
    /// Set by the writer thread when it ends.
    writer_done: Arc<AtomicBool>,
    killer: Box<dyn ChildKiller + Send + Sync>,
    pid: Option<u32>,
    exited: Arc<AtomicBool>,
    /// Its output on the way to the page.
    out: Arc<Out>,
    /// The account home variable it was started with (`account_env`): its Codex home, for
    /// [`Sessions::codex_conversation`].
    account_env: Vec<(String, String)>,
    /// A Shell row that may ask to be restarted: how it ended, for its record ([`crate::program_resume::TapState`]).
    resume: Option<Arc<crate::program_resume::TapState>>,
    /// ...and the token its program reports with, which crosses to the next omher with the row (rule 69)
    resume_token: Option<String>,
    /// A program this omher did not start (taken back from the keeper, rule 69): its start (microseconds since the
    /// epoch), so it is signalled only while its pid is still that program ([`still_ours`]); `None` for omher's own
    /// children, which it waits for.
    start: Option<i64>,
    /// A shell session (the bottom panel, a TERMINALS Shell row): the shell it started (its real path and the name it
    /// was started by), so the shell's own prompt is told from a program that replaced it by `exec`
    /// ([`crate::fg::Probe::other`]).
    shell: Option<Arc<crate::fg::ShellProgram>>,
    /// A TERMINALS Claude Code session: the conversation this shell started it with (its `--session-id` or `--resume`
    /// id, [`recorded_conv`]), the one a move to another computer may name (rule 70). None for anything else.
    conv: Option<String>,
    /// Canonical working folder this terminal was started in (for phone file-link containment and worktree checks).
    root: Option<PathBuf>,
}

/// The conversation a TERMINALS session of `agent_id` is started with, as [`terminal_args`] passes it: Claude Code's
/// new `--session-id` or the id it `--resume`s, in lower case; None for another agent or no id.
pub fn recorded_conv(agent_id: &str, new_session: Option<&str>, resume: Option<&str>) -> Option<String> {
    (agent_id == "claude").then(|| new_session.or(resume)).flatten().filter(|c| is_uuid(c)).map(str::to_ascii_lowercase)
}

/// A Shell row's part in Program Resume: its link id, the record store, and whether to bring back its record now.
pub struct ShellResume {
    pub key: String,
    pub store: Arc<crate::program_resume::Store>,
    pub take: bool,
}

/// A started shell: its id, its folder, the shell asked for that is missing, and the line that brings back the
/// program its row kept, with that program's name (escaped) for the row.
pub struct ShellStart {
    pub id: u32,
    pub cwd: PathBuf,
    pub missing: Option<String>,
    pub resume_line: Option<String>,
    pub resume_label: Option<String>,
}

impl Live {
    /// The process [`crate::fg::Probe`] reads: the terminal's foreground process group leader (unix: the program a
    /// shell runs now, else the shell), or on Windows the session's program (its tree is searched).
    fn foreground(&self) -> Option<u32> {
        #[cfg(unix)]
        return self.master.process_group_leader().map(|p| p as u32);
        #[cfg(not(unix))]
        return self.pid;
    }
}

/// Pending writes per session (keystrokes or whole pastes). A program that stops reading fills it, and
/// further writes fail at once instead of piling up.
pub(crate) const INPUT_QUEUE: usize = 256;

/// Reads from the PTY are merged into one message of up to this many bytes...
pub(crate) const COALESCE_BYTES: usize = 64 * 1024;
/// ...collected for at most this long after the first byte arrives.
pub(crate) const COALESCE_WINDOW: Duration = Duration::from_millis(4);

/// Skip the timer once for a small reply to a recent key or input-method commit. A large paste, an active
/// batch, or a program that did not echo the input should not disable coalescing for later output.
const ECHO_BYTES: usize = 256;
const ECHO_MAX_AGE: Duration = Duration::from_millis(100);

/// Output the page was handed and has not yet said it drew ([`Sessions::ack`]). At [`FLOW_HIGH`] the session's
/// reader stops reading the PTY, so the kernel holds the program back as a real terminal does, and at
/// [`FLOW_LOW`] it reads again. What a session can have undrawn is at most `FLOW_HIGH` plus two messages and one
/// read (the message that crossed the mark, the one being built, the read under way).
///
/// The pair is the smallest in `bench/pty/sweep.json` that feeds a fast page within 0.2% of what no limit does.
/// Measured under `yes` into a page model that draws 100 MB/s in slices of 12 ms and acknowledges once per slice,
/// as xterm does: 75.5 MB/s here against 75.7 with no limit, 72.9 at 2 MiB / 512 KiB, 71.3 at 1 MiB / 256 KiB,
/// 38.5 at 256 KiB / 64 KiB. One slice of that page is 1.2 MB, which is the likely reason: a high mark that holds less
/// than a slice, or a low mark more than a slice under the high one, leaves the page waiting for the reader.
/// What the size costs is what a page still has to draw after Ctrl+C: 1.0 to 1.7 MB here (six runs) against
/// 0.4 MB at 1 MiB / 256 KiB and 6.5 MB at 8 MiB / 2 MiB (220 MB with no limit). How long that takes is the
/// page's speed (`bench/pty/README.md`).
pub(crate) const FLOW_HIGH: u64 = 2 * 1024 * 1024;
pub(crate) const FLOW_LOW: u64 = 1024 * 1024;

/// Directory holding omher's own local state files (`~/.omher`, or `OMHER_HOME` in isolated tests).
pub(crate) fn omher_state_dir() -> Option<PathBuf> {
    if let Some(p) = std::env::var_os("OMHER_HOME").filter(|v| !v.is_empty()) {
        return Some(PathBuf::from(p)).filter(|dir| dir.is_absolute());
    }
    crate::user_home().ok().map(|h| h.join(".omher"))
}

fn publish_json(dir: &Path, filename: &str, bytes: &[u8], lease: bool) -> Result<Option<std::fs::File>, String> {
    if std::fs::symlink_metadata(dir).map(|m| m.file_type().is_symlink()).unwrap_or(false) {
        return Err("omher state directory is a symlink".into());
    }
    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700));
    }
    let target = dir.join(filename);
    if std::fs::symlink_metadata(&target).map(|m| m.file_type().is_symlink()).unwrap_or(false) {
        return Err(format!("{filename} is a symlink"));
    }
    let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let tmp = dir.join(format!(".{filename}.{}.{stamp}.tmp", std::process::id()));
    let mut opts = std::fs::OpenOptions::new();
    opts.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600).custom_flags(libc::O_NOFOLLOW);
    }
    let mut f = opts.open(&tmp).map_err(|e| e.to_string())?;
    if let Err(e) = std::io::Write::write_all(&mut f, bytes).and_then(|_| f.sync_all()) {
        drop(f);
        let _ = std::fs::remove_file(&tmp);
        return Err(e.to_string());
    }
    let held = if lease {
        if let Err(e) = f.try_lock() {
            drop(f);
            let _ = std::fs::remove_file(&tmp);
            return Err(e.to_string());
        }
        Some(f)
    } else {
        drop(f);
        None
    };
    if let Err(e) = std::fs::rename(&tmp, &target) {
        drop(held);
        let _ = std::fs::remove_file(&tmp);
        return Err(e.to_string());
    }
    Ok(held)
}

/// Write `~/.omher/active-roots.json` with current local session roots (with flock lease on Unix).
fn write_active_roots_to(dir: &Path, roots: &[PathBuf]) -> Result<Option<std::fs::File>, String> {
    let mut uniq: Vec<&str> = roots
        .iter()
        .filter(|p| p.parent().is_some() && p.is_dir() && p.canonicalize().is_ok_and(|real| real == **p))
        .filter_map(|p| p.to_str())
        .collect();
    uniq.sort_unstable();
    uniq.dedup();
    let updated_at = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let mut doc = serde_json::json!({
        "pid": std::process::id(),
        "updated_at": updated_at,
        "roots": uniq,
    });
    if cfg!(unix) {
        doc["lease"] = "flock".into();
    }
    let mut body = serde_json::to_vec(&doc).map_err(|e| e.to_string())?;
    body.push(b'\n');
    publish_json(dir, "active-roots.json", &body, cfg!(unix))
}

type LiveTable = Mutex<HashMap<u32, Live>>;

/// Serialize snapshot and publication together. Closing the previous descriptor revokes the old
/// grant even if the new snapshot cannot be saved. No filesystem operation holds the table lock.
#[derive(Default)]
struct WorkspaceRoots {
    published: Mutex<Option<std::fs::File>>,
    #[cfg(test)]
    dir: Option<PathBuf>,
}

impl WorkspaceRoots {
    fn sync(&self, live: &LiveTable, ending: Option<u32>) {
        #[cfg(test)]
        let dir = self.dir.clone().or_else(|| std::env::var_os("OMHER_HOME").filter(|p| !p.is_empty()).map(PathBuf::from));
        #[cfg(not(test))]
        let dir = omher_state_dir();
        let mut grant = self.published.lock().unwrap_or_else(|e| e.into_inner());
        let roots: Vec<PathBuf> = {
            let table = live.lock().unwrap_or_else(|e| e.into_inner());
            if ending.is_some_and(|id| table.get(&id).and_then(|l| l.root.as_ref()).is_none()) {
                return;
            }
            table.values().filter(|l| !l.exited.load(Ordering::SeqCst)).filter_map(|l| l.root.clone()).collect()
        };
        *grant = None;
        let Some(dir) = dir else { return };
        match write_active_roots_to(&dir, &roots) {
            Ok(f) => *grant = f,
            Err(error) => eprintln!("omher: cannot publish active workspaces: {error}"),
        }
    }
}

/// Every running session of this app. Dropped sessions are stopped; [`Sessions::close_all`] runs on exit.
pub struct Sessions {
    live: Arc<LiveTable>,
    roots: Arc<WorkspaceRoots>,
    next: AtomicU32,
    /// (high, low) of each new session's output credit
    marks: (u64, u64),
    /// The one foreground watcher's inbox ([`Sessions::watch_foreground`]).
    fg: Mutex<FgInbox>,
    /// Active Windows WSL2 backend distro, if WSL2 mode is enabled (BOUNDARY rule 136).
    wsl_distro: Mutex<Option<String>>,
    #[cfg(test)]
    fg_stats: FgStats,
}

impl Default for Sessions {
    fn default() -> Sessions {
        Sessions {
            live: Arc::default(),
            roots: Arc::default(),
            next: AtomicU32::new(0),
            marks: (FLOW_HIGH, FLOW_LOW),
            fg: Mutex::default(),
            wsl_distro: Mutex::new(None),
            #[cfg(test)]
            fg_stats: FgStats::default(),
        }
    }
}

/// Spawn a thread named `name` (they show by name in a profiler and in `ps -M`). Fails only as `thread::spawn` does.
fn named<F: FnOnce() + Send + 'static>(name: String, f: F) -> thread::JoinHandle<()> {
    thread::Builder::new().name(name).spawn(f).expect("failed to spawn thread")
}

/// Sessions handed to [`Sessions::watch_foreground`] that its thread has not taken yet, and whether that thread runs.
#[derive(Default)]
struct FgInbox {
    pending: Vec<FgWatch>,
    running: bool,
}

/// One watched session, owned by the foreground watcher thread.
struct FgWatch {
    id: u32,
    /// probed on the next tick of this length after its terminal had I/O...
    every: Duration,
    /// ...and at least this often without
    idle: Duration,
    on_change: Box<dyn FnMut(Option<&'static str>, bool, bool) + Send>,
    probe: crate::fg::Probe,
    last: Option<&'static str>,
    /// the last look found a program other than the session's own in front (a command its shell runs)
    other: bool,
    /// ...or, for a shell session, could not tell (`other` is true then too)
    unsure: bool,
    /// [`Out::io`] at the last probe, and when that was (`None`: not probed yet)
    io: u64,
    probed: Option<Instant>,
}

/// What the watcher did, for the tests.
#[cfg(test)]
#[derive(Default)]
struct FgStats {
    threads: AtomicU32,
    watched: AtomicU32,
    wakes: AtomicU64,
    probes: AtomicU64,
}

fn clamp_size(cols: u16, rows: u16) -> PtySize {
    PtySize { cols: cols.clamp(2, 1000), rows: rows.clamp(2, 500), pixel_width: 0, pixel_height: 0 }
}

/// A program running in a new pseudo-terminal, with both of the terminal's handles.
pub(crate) struct Started {
    pub master: Box<dyn MasterPty + Send>,
    pub reader: Box<dyn Read + Send>,
    pub writer: Box<dyn Write + Send>,
    pub child: Box<dyn Child + Send + Sync>,
}

/// Start a program in `pair` with `spawn`. The handles come first: one that cannot be had (no descriptor left) fails
/// the start before there is a program, which nobody would wait for.
pub(crate) fn start_in<F>(pair: PtyPair, spawn: F) -> Result<Started, anyhow::Error>
where
    F: FnOnce(&(dyn SlavePty + Send)) -> Result<Box<dyn Child + Send + Sync>, anyhow::Error>,
{
    let reader = pair.master.try_clone_reader()?;
    let writer = pair.master.take_writer()?;
    let child = spawn(&*pair.slave);
    drop(pair.slave); // only the child holds the terminal side, so its exit ends our reads
    Ok(Started { master: pair.master, reader, writer, child: child? })
}

impl Sessions {
    pub fn new() -> Arc<Sessions> {
        Arc::new(Sessions::default())
    }

    /// Sessions whose readers hold off at `high` and read again at `low` (the bench's sweep).
    #[cfg(all(test, unix))]
    pub(crate) fn with_marks(high: u64, low: u64) -> Arc<Sessions> {
        Arc::new(Sessions { marks: (high, low), ..Sessions::default() })
    }

    /// Start `argv` in a new pseudo-terminal in `cwd`. Crate-internal: the app reaches it only through
    /// [`Sessions::start_agent`], so argv always comes from the allow-list, and for a row on another computer through
    /// rterm.rs's fixed `ssh` argv (`rterm_start`, rule 68); tests use it directly.
    pub(crate) fn spawn<F>(
        &self,
        argv: Vec<OsString>,
        cwd: &Path,
        path_env: Option<OsString>,
        account_env: &[(String, String)],
        cols: u16,
        rows: u16,
        sink: F,
    ) -> Result<u32, String>
    where
        F: FnMut(Output) + Send + 'static,
    {
        self.spawn_cmd(command_for(argv, cwd, path_env, account_env), cwd, account_env, cols, rows, sink)
    }

    /// [`Sessions::spawn`] with the command already built (gh's sign-in: [`gh_login_command`]).
    fn spawn_cmd<F>(&self, cmd: CommandBuilder, cwd: &Path, account_env: &[(String, String)], cols: u16, rows: u16, sink: F) -> Result<u32, String>
    where
        F: FnMut(Output) + Send + 'static,
    {
        self.spawn_cmd_with(cmd, cwd, account_env, None, cols, rows, sink)
    }

    /// [`Sessions::spawn_cmd`] for a program that may ask to be restarted. `program`: the TERMINALS row's link id and the record store when it may ask to be restarted
    /// ([`crate::program_resume`]): its program gets a new `OSC7577_TOKEN` and its output is watched for reports.
    #[allow(clippy::too_many_arguments)]
    fn spawn_cmd_with<F>(&self, mut cmd: CommandBuilder, cwd: &Path, account_env: &[(String, String)], program: Option<(String, Arc<crate::program_resume::Store>)>, cols: u16, rows: u16, sink: F) -> Result<u32, String>
    where
        F: FnMut(Output) + Send + 'static,
    {
        crate::session_end::may_start()?; // nothing new starts while omher is quitting (session_end.rs)
        if !cwd.is_absolute() || !cwd.is_dir() {
            if cwd.is_absolute() {
                if let Some(vol) = unmounted_volume(cwd) {
                    return Err(format!("{DRIVE_NOT_MOUNTED_PREFIX}{}", vol.display()));
                }
            }
            return Err(format!("not a folder: {}", cwd.display()));
        }
        let folder_use = crate::worktrees::occupy(cwd)?;
        // the token stays here and in the program's environment: it is never handed to the page
        let program = program.filter(|_| crate::program_resume::supported()).and_then(|(key, store)| Some((crate::program_resume::new_token()?, key, store)));
        if let Some((token, ..)) = &program {
            cmd.env(crate::program_resume::TOKEN_ENV, token);
        }
        let pair = native_pty_system().openpty(clamp_size(cols, rows)).map_err(|e| e.to_string())?;
        let Started { master, reader, writer, mut child } = start_in(pair, |s| s.spawn_command(cmd)).map_err(|e| e.to_string())?;
        let killer = child.clone_killer();
        let pid = child.process_id();
        let exited = Arc::new(AtomicBool::new(false));
        let sink: Sink = Arc::new(Mutex::new(Box::new(sink)));

        let id = self.next.fetch_add(1, Ordering::SeqCst) + 1;
        let out = Out::new(self.marks);
        let resume_token = program.as_ref().map(|(token, ..)| token.clone());
        let resume = program.map(|(token, key, store)| {
            let state = Arc::new(crate::program_resume::TapState { end: std::sync::atomic::AtomicU8::new(crate::program_resume::LIVE), exited: exited.clone(), key: Some(key), run: crate::program_resume::new_run(), store });
            crate::program_resume::Tap::new(token, pid, state)
        });
        let resume_state = resume.as_ref().map(|t| t.state.clone());
        spawn_reader(id, reader, sink.clone(), out.clone(), resume);
        let (input, writer_done) = spawn_writer(id, writer, out.clone());
        let live_weak = Arc::downgrade(&self.live);
        let roots_weak = Arc::downgrade(&self.roots);
        self.live.lock().unwrap().insert(id, Live { master, input, writer_done, killer, pid, exited: exited.clone(), out: out.clone(), account_env: account_env.to_vec(), resume: resume_state.clone(), resume_token, start: None, shell: None, conv: None, root: None });
        {
            let (exited, out, resume) = (exited.clone(), out.clone(), resume_state.clone());
            named(format!("omher-pty-{id}-wait"), move || {
                let code = match child.wait() {
                    Ok(st) if st.signal().is_none() => Some(st.exit_code()),
                    _ => None,
                };
                drop(folder_use);
                exited.store(true, Ordering::SeqCst);
                if let (Some(roots), Some(live)) = (roots_weak.upgrade(), live_weak.upgrade()) {
                    roots.sync(&live, Some(id));
                }
                // the terminal ended for good (not omher quitting): its record goes
                if let Some(r) = &resume {
                    r.program_ended();
                }
                // what the program printed last is handed on before its exit is, whatever the page has drawn
                out.held_to_the_end();
                out.flow.drain(Duration::from_millis(120));
                if let Ok(mut f) = sink.lock() {
                    f(Output::Exit(code));
                }
            });
        }
        Ok(id)
    }

    /// Persist all live local session roots to `~/.omher/active-roots.json` (excluding `rterm_start` remote proxies
    /// and exited sessions; skipped in unit tests unless `OMHER_HOME` is set so tests never touch real `~/.omher`).
    fn sync_active_roots(&self) {
        self.roots.sync(&self.live, None);
    }

    /// Record or update the local workspace root of session `id` and rewrite `~/.omher/active-roots.json`.
    /// Refuses filesystem root `/` and crate-internal only (never exposed to remote phones).
    pub(crate) fn set_root(&self, id: u32, cwd: &Path) {
        if !cwd.is_absolute() || !cwd.is_dir() {
            return;
        }
        let Ok(canon) = std::fs::canonicalize(cwd) else { return };
        if canon.parent().is_none() {
            return;
        }
        let changed = {
            let mut g = self.live.lock().unwrap();
            if let Some(l) = g.get_mut(&id) {
                if l.exited.load(Ordering::SeqCst) {
                    false
                } else {
                    l.root = Some(canon);
                    true
                }
            } else {
                false
            }
        };
        if changed {
            self.sync_active_roots();
        }
    }

    /// Start allow-listed agent `agent` in `cwd`. Anything not in [`AGENTS`] is refused before a process
    /// exists. `account_env` is `accounts::session_env` for that agent: the chosen account's home variable,
    /// or nothing. `new_session` (the agents of [`TERM_GIVES_ID`]) names the new conversation, `resume` continues
    /// one in the agent's own terminal UI ([`terminal_args`]); `link` (oh-my-hermes only) is the row's link id,
    /// passed as `OMHER_TERMINAL_LINK` ([`terminal_env`]); `hooks` is Settings › Terminal "Claude Code hooks"
    /// (claude_hooks.rs, rule 66).
    #[allow(clippy::too_many_arguments)]
    pub fn start_agent<F>(
        &self,
        agent_id: &str,
        cwd: &Path,
        new_session: Option<&str>,
        resume: Option<&str>,
        link: Option<&str>,
        account_env: &[(String, String)],
        hooks: bool,
        cols: u16,
        rows: u16,
        sink: F,
    ) -> Result<u32, String>
    where
        F: FnMut(Output) + Send + 'static,
    {
        // DeepSeek Harness ships no terminal profile: DSH runs only as a chat
        if agent_id == "dsh" {
            return Err("DeepSeek Harness has no terminal view here".into());
        }
        let extra = terminal_args(agent_id, new_session, resume)?;
        let mut env = account_env.to_vec();
        env.extend(terminal_env(agent_id, link)?);
        let (mut argv, path_env) = launch_for(agent_id)?;
        argv.extend(extra);
        // Claude Code's status line runs omher's relay, which records the usage it reports and runs the person's own
        // status line unchanged (`claude_usage.rs`; Claude Code with the person's own status line, on macOS and Linux
        // outside an AppImage); with the hooks switch on, the same `--settings` also holds hooks that run omher's hook
        // relay (`claude_hooks.rs`, rule 66)
        let host = crate::claude_usage::RelayHost::current();
        argv.extend(crate::claude_hooks::with_hooks(crate::claude_usage::terminal_args(agent_id, cwd, account_env, &host), agent_id, hooks, &host));
        let id = self.spawn(argv, cwd, Some(path_env), &env, cols, rows, sink)?;
        // what this session's Claude Code holds, as this shell started it (rule 70's tie)
        if let Some(l) = self.live.lock().unwrap().get_mut(&id) {
            l.conv = recorded_conv(agent_id, new_session, resume);
        }
        self.set_root(id, cwd);
        Ok(id)
    }

    /// The conversation this shell started session `id`'s Claude Code with ([`recorded_conv`]), while it runs; None for
    /// a session it did not start that way (another agent, a Shell row, a row kept across an update) or one that ended.
    pub fn claude_conv(&self, id: u32) -> Option<String> {
        let g = self.live.lock().unwrap();
        g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst)).and_then(|l| l.conv.clone())
    }

    /// The conversation the Codex in the foreground of session `id` holds open ([`crate::fg::codex_conversation`]), in
    /// the Codex home the session started with (its account's, else the CLI's own: rule 30's
    /// [`crate::past_chats::cli_home`]); `None` while it holds none, or once the session ended. Only the id comes back.
    pub fn codex_conversation(&self, id: u32, user_home: &Path) -> Option<String> {
        let (fg, env) = {
            let g = self.live.lock().unwrap();
            let l = g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst))?;
            (l.foreground()?, l.account_env.clone())
        };
        let root = crate::past_chats::cli_home(user_home, "codex", &env, &|k| std::env::var(k).ok())?;
        crate::fg::codex_conversation(fg, &root)
    }

    /// What agent_state.rs needs of session `id` to read what its Claude Code or Codex (`agent`) is doing: the CLI home
    /// the session's account uses (rule 30's [`crate::past_chats::cli_home`]), that account variable, and its
    /// foreground process tree ([`crate::fg::tree`]). `None` once the session ended.
    pub fn agent_seen(&self, id: u32, agent: &str, user_home: &Path) -> Option<crate::agent_state::RowSeen> {
        let (fg, env) = {
            let g = self.live.lock().unwrap();
            let l = g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst))?;
            (l.foreground(), l.account_env.clone())
        };
        let home = crate::past_chats::cli_home(user_home, agent, &env, &|k| std::env::var(k).ok())?;
        Some(crate::agent_state::RowSeen { home, account_env: env, tree: fg.map(crate::fg::tree).unwrap_or_default() })
    }

    /// The pid of session `id`'s own program while it runs, the root of the process tree whose listening ports its row
    /// shows (ports.rs); `None` once it ended or when the system gave none.
    pub fn program_pid(&self, id: u32) -> Option<u32> {
        let g = self.live.lock().unwrap();
        g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst))?.pid.filter(|p| *p > 1)
    }

    /// The conversation the Claude Code in the foreground of session `id` (a Shell row where the person typed `claude`)
    /// runs ([`crate::fg::claude_conversation`]), in the Claude Code home the session started with (its account's,
    /// else the CLI's own: rule 30's [`crate::past_chats::cli_home`]); `None` while none is known, or once the session
    /// ended. Only the id comes back.
    pub fn claude_conversation(&self, id: u32, user_home: &Path) -> Option<String> {
        let (fg, env) = {
            let g = self.live.lock().unwrap();
            let l = g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst))?;
            (l.foreground()?, l.account_env.clone())
        };
        let root = crate::past_chats::cli_home(user_home, "claude", &env, &|k| std::env::var(k).ok())?;
        crate::fg::claude_conversation(fg, &root)
    }

    /// The conversation the Antigravity CLI in the foreground of session `id` (a TERMINALS `agy` row, or a Shell row
    /// with `agy` in front) holds open ([`crate::fg::agy_conversation`]): its own
    /// `<home>/.gemini/antigravity-cli/presence/<uuid>.lock` (or `<home>/.gemini/antigravity-cli/conversations/<uuid>.db`);
    /// `None` while it holds none, or once the session ended. Only the id comes back.
    pub fn agy_conversation(&self, id: u32, user_home: &Path) -> Option<String> {
        let fg = {
            let g = self.live.lock().unwrap();
            let l = g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst))?;
            l.foreground()?
        };
        crate::fg::agy_conversation(fg, user_home)
    }

    /// The executables of session `id`'s foreground process tree ([`crate::fg::front_programs`]), for file links
    /// (file_links.rs, rule 60); `None` once the session ended, or when that tree cannot be read whole.
    pub fn front_programs(&self, id: u32) -> Option<Vec<String>> {
        let fg = {
            let g = self.live.lock().unwrap();
            let l = g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst))?;
            l.foreground()?
        };
        crate::fg::front_programs(fg)
    }

    /// Folders verified by this host for one live terminal. The folder reported by a phone
    /// is untrusted and cannot grant access to another session's working tree.
    pub(crate) fn file_folders(&self, id: u32) -> Option<(Option<PathBuf>, Option<PathBuf>)> {
        let (root, pid) = {
            let g = self.live.lock().ok()?;
            let live = g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst))?;
            (live.root.clone(), live.pid.filter(|&pid| pid > 1))
        };
        #[cfg(target_os = "linux")]
        let current = pid.and_then(|pid| std::fs::read_link(format!("/proc/{pid}/cwd")).ok());
        #[cfg(not(target_os = "linux"))]
        let current: Option<PathBuf> = { let _ = pid; None };
        Some((root, current.filter(|p| p.parent().is_some() && p.is_absolute())))
    }

    /// Active workspace roots and live OS working directories (`/proc/<pid>/cwd` on Linux) for every running session,
    /// used by `worktrees::remove` to refuse removing a worktree that any running agent session occupies.
    pub fn active_roots_and_cwds(&self) -> Result<Vec<PathBuf>, String> {
        let mut paths = Vec::new();
        let mut pids: Vec<u32> = {
            let g = self.live.lock().map_err(|_| "sessions lock poisoned".to_string())?;
            let mut out = Vec::new();
            for l in g.values() {
                if l.exited.load(Ordering::SeqCst) {
                    continue;
                }
                if let Some(root) = &l.root {
                    paths.push(root.clone());
                }
                if let Some(pid) = l.pid.filter(|p| *p > 1) {
                    out.push(pid);
                }
                if let Some(fg) = l.foreground().filter(|p| *p > 1) {
                    out.push(fg);
                }
            }
            out
        };
        if let Ok(home) = crate::user_home() {
            let sock = crate::daemon::default_socket_path(&home);
            if sock.try_exists().unwrap_or(false) && crate::daemon::is_agent_cli_enabled(Some(&home)) {
                let rows = crate::daemon::list(&sock).map_err(|_| "cannot verify running sessions")?;
                for row in rows.into_iter().filter(|s| s.alive) {
                    paths.push(PathBuf::from(row.cwd));
                    pids.extend(row.pid.filter(|&pid| pid > 1));
                }
            }
        }
        #[cfg(target_os = "linux")]
        {
            let mut roots = pids;
            roots.push(std::process::id());
            for pid in crate::fg::descendants(&roots) {
                if let Ok(cwd) = std::fs::read_link(format!("/proc/{pid}/cwd")) {
                    if cwd.is_absolute() {
                        paths.push(cwd);
                    }
                }
            }
        }
        #[cfg(not(target_os = "linux"))]
        let _ = pids;
        Ok(paths)
    }

    /// Whether the shell of session `id` is itself in its terminal's foreground now, nothing it started in front and
    /// nothing in its place (a fresh look, not the last `session-fg`): unix, the pseudo-terminal's foreground process
    /// group is led by the shell's own process and that process still runs a shell (`exec ssh host` keeps the pid and
    /// the group: [`crate::fg::Probe::other`] reads its executable and, for an interpreter, its command line; process
    /// metadata only, nothing is started); Windows, no known CLI runs in the session's process tree and the shell has
    /// no child process (any command it runs, a background one too: Windows cannot tell them apart). `Some(false)`
    /// once the session ended or is gone; `None` when it cannot be told (the foreground, the pid or the program could
    /// not be read), which a caller never takes for the shell alone.
    pub fn shell_in_front(&self, id: u32) -> Option<bool> {
        let (fg, pid, shell) = {
            let g = self.live.lock().unwrap();
            let Some(l) = g.get(&id).filter(|l| !l.exited.load(Ordering::SeqCst)) else { return Some(false) };
            (l.foreground(), l.pid, l.shell.clone())
        };
        let (fg, pid) = (fg?, pid?);
        #[cfg(unix)]
        return {
            let mut probe = crate::fg::Probe::default();
            probe.argv_always = true;
            if fg == pid {
                // reads the program the shell's process runs now and its command line
                let _ = probe.agent(fg);
            }
            probe.other(Some(fg), Some(pid), shell.as_deref()).map(|other| !other)
        };
        // Windows has no foreground group: the shell is alone in front when no CLI runs under it and it has no child
        // process that is no console host (`Probe::other`, as `session-fg`'s `other` reads it)
        #[cfg(not(unix))]
        return {
            let _ = shell;
            let mut probe = crate::fg::Probe::default();
            Some(probe.agent(fg).is_none() && probe.other(None, None, None) == Some(false) && fg == pid)
        };
    }

    /// Session `id` runs shell `argv0` (its real path, else the path as given, and the file name it was started by):
    /// the foreground watcher and [`Sessions::shell_in_front`] tell the shell's own prompt from a program `exec` put in
    /// its place.
    fn mark_shell(&self, id: u32, argv: &[OsString]) {
        let Some(p) = argv.first().map(Path::new) else { return };
        let path = std::fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf());
        let name = p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        if let Some(l) = self.live.lock().unwrap().get_mut(&id) {
            l.shell = Some(Arc::new(crate::fg::ShellProgram { path, name }));
        }
    }

    /// Start the terminal panel's shell ([`shell_argv`]: the person's login shell, never a program the page names)
    /// in `cwd` when that is an existing folder, else in `home` ([`shell_cwd`]). It gets no account variable. The
    /// session is an ordinary PTY session: write, ack, resize and close as any other.
    /// Returns the session id and the folder it started in (the tab names it).
    /// `shell`: an id from [`shells_available`] (none: the default); one that is not on the list starts the default
    /// and its name comes back third, for the row's note. `link` (a TERMINALS Shell row only) is the row's link id,
    /// passed as `OMHER_TERMINAL_LINK` ([`terminal_env`]) so an `omh` typed there can reopen what it dropped.
    /// Set or clear the active Windows WSL2 distribution for new WSL terminal shells (rule 136).
    pub fn set_wsl_distro(&self, distro: Option<String>) {
        *self.wsl_distro.lock().unwrap() = distro;
    }

    fn effective_shell_id<'a>(&self, requested: Option<&'a str>) -> (Option<&'a str>, Option<String>) {
        let active = self.wsl_distro.lock().unwrap().clone();
        let effective = match requested.map(str::trim).filter(|s| !s.is_empty()) {
            Some(id) => Some(id),
            None if cfg!(windows) && active.is_some() => Some("wsl"),
            None => None,
        };
        (effective, active)
    }

    pub fn start_shell<F>(&self, cwd: Option<&str>, shell: Option<&str>, link: Option<&str>, home: &Path, cols: u16, rows: u16, sink: F) -> Result<(u32, PathBuf, Option<String>), String>
    where
        F: FnMut(Output) + Send + 'static,
    {
        let env = terminal_env("shell", link)?;
        let etc_shells = std::fs::read_to_string("/etc/shells").unwrap_or_default();
        let (shell, active_wsl) = self.effective_shell_id(shell);
        let (argv, missing) = shell_argv_for(shell, &host_env, &etc_shells, is_program_file, Os::current())?;
        let argv = apply_wsl_distro(argv, active_wsl.as_deref());
        let at = resolve_shell_cwd(cwd, home)?;
        let started = argv.clone();
        let id = self.spawn(argv, &at, None, &env, cols, rows, sink)?;
        self.mark_shell(id, &started);
        self.set_root(id, &at);
        Ok((id, at, missing))
    }

    /// [`Sessions::start_shell`] for a TERMINALS Shell row that may ask to be restarted ([`ShellResume`]): its shell
    /// gets an `OSC7577_TOKEN` and its reports are kept under the row's link id; with `take`, the record that row kept
    /// leaves the store before the shell starts, and the line that brings it back comes with the answer
    /// ([`crate::program_resume::typed_line`]: omher's own program and a one-use launch file, never the command).
    /// `integrate`: load omher's shell integration ([`crate::shell_init`]) when the shell is one it knows.
    #[allow(clippy::too_many_arguments)]
    pub fn start_shell_resumable<F>(&self, cwd: Option<&str>, shell: Option<&str>, link: Option<&str>, resume: Option<ShellResume>, integrate: bool, home: &Path, cols: u16, rows: u16, sink: F) -> Result<ShellStart, String>
    where
        F: FnMut(Output) + Send + 'static,
    {
        let env = terminal_env("shell", link)?;
        let etc_shells = std::fs::read_to_string("/etc/shells").unwrap_or_default();
        let (shell, active_wsl) = self.effective_shell_id(shell);
        let (argv, missing) = shell_argv_for(shell, &host_env, &etc_shells, is_program_file, Os::current())?;
        let argv = apply_wsl_distro(argv, active_wsl.as_deref());
        let at = resolve_shell_cwd(cwd, home)?;
        let mut line = None;
        if let Some(r) = resume.as_ref().filter(|r| r.take) {
            // one-shot: the record is out of the store before anything starts, whatever happens next
            if let Some(rec) = r.store.take(&r.key) {
                let typed = argv.first().is_some_and(|s| crate::program_resume::types_into(Path::new(s)));
                if let (true, Some(l)) = (typed, crate::program_resume::prepare(&rec, r.store.dir())) {
                    line = std::env::current_exe().ok().and_then(|exe| crate::program_resume::typed_line(&exe, &l.file)).map(|t| (t, l.label));
                    if line.is_none() {
                        let _ = std::fs::remove_file(&l.file);
                    }
                }
            }
        }
        let program = resume.map(|r| (r.key, r.store));
        // Shell integration (rule 67, `integrate`: Settings › Terminal): omher's own script loaded into this zsh, bash
        // or PowerShell by arguments and variables; any other shell, or a file that is not right, starts as before
        let init = if integrate { crate::shell_init::for_shell(&argv, home) } else { None };
        let started = init.as_ref().map_or(argv, |p| p.argv.clone());
        let mut cmd = command_for(started.clone(), &at, None, &env);
        if let Some(p) = &init {
            p.apply(&mut cmd);
        }
        let id = self.spawn_cmd_with(cmd, &at, &env, program, cols, rows, sink)?;
        self.mark_shell(id, &started);
        self.set_root(id, &at);
        let (resume_line, resume_label) = line.unzip();
        Ok(ShellStart { id, cwd: at, missing, resume_line, resume_label })
    }

    /// Settings › Accounts › GitHub "Sign in to another account": gh's own sign-in (`gh auth login`, or with
    /// `--hostname <host>`: gh_me::login_argv) in a pseudo-terminal in `home`, shown in the terminal panel. The program
    /// is the `gh` found on this computer, the arguments are those fixed words with at most a checked host, and
    /// nothing is typed into it: the person answers gh's own questions, and gh stores the login itself.
    pub fn start_gh_login<F>(&self, gh: &Path, args: Vec<String>, home: &Path, cols: u16, rows: u16, sink: F) -> Result<u32, String>
    where
        F: FnMut(Output) + Send + 'static,
    {
        self.spawn_cmd(gh_login_command(gh, args, home), home, &[], cols, rows, sink)
    }

    /// The shells a Shell terminal may run here ([`shells_available`] on this machine).
    pub fn shells(&self) -> Vec<ShellEntry> {
        let etc_shells = std::fs::read_to_string("/etc/shells").unwrap_or_default();
        shells_available(&host_env, &etc_shells, is_program_file, Os::current())
    }

    /// Queue `data` for session `id`'s writer thread. Never blocks: a program that is not reading its
    /// input makes this fail once the queue is full.
    pub fn write(&self, id: u32, data: &[u8]) -> Result<(), String> {
        let input = self.live.lock().unwrap().get(&id).ok_or("no such session")?.input.clone();
        match input.try_send(data.to_vec()) {
            Ok(()) => Ok(()),
            Err(TrySendError::Full(_)) => Err("the program is not reading its input".into()),
            Err(TrySendError::Disconnected(_)) => Err("the session's input is closed".into()),
        }
    }

    /// The page has drawn `bytes` more of session `id`'s output: credit for its reader ([`FLOW_HIGH`]). A session
    /// that is gone takes none.
    pub fn ack(&self, id: u32, bytes: u64) {
        if let Some(s) = self.live.lock().unwrap().get(&id) {
            s.out.flow.ack(bytes);
        }
    }

    pub fn resize(&self, id: u32, cols: u16, rows: u16) -> Result<(), String> {
        let g = self.live.lock().unwrap();
        let s = g.get(&id).ok_or("no such session")?;
        s.master.resize(clamp_size(cols, rows)).map_err(|e| e.to_string())
    }

    /// Stop the session's program (hang-up, then a hard kill after a grace period) and forget it. Its row was
    /// closed: a record its program kept goes.
    pub fn close(&self, id: u32) {
        let live = self.live.lock().unwrap().remove(&id);
        if let Some(s) = live {
            if s.root.is_some() {
                self.sync_active_roots();
            }
            if let Some(r) = &s.resume {
                r.closed();
            }
            named(format!("omher-pty-{id}-close"), move || stop(s, Duration::from_millis(1500)));
        }
    }

    /// Stop session `id` as [`Self::close`] does (the same signals and grace) and wait for its program to end, up to
    /// `more` after that grace: a conversation moving to another computer (rule 70) is read only once its CLI is gone.
    /// True when it ended; false when it is still there, or when no such session ran (nothing was stopped: the move,
    /// which asked for this one, is refused).
    pub fn close_wait(&self, id: u32, more: Duration) -> bool {
        let Some(s) = self.live.lock().unwrap().remove(&id) else { return false };
        if s.root.is_some() {
            self.sync_active_roots();
        }
        if let Some(r) = &s.resume {
            r.closed();
        }
        let exited = Arc::clone(&s.exited);
        stop(s, Duration::from_millis(1500));
        let until = Instant::now() + more;
        while !exited.load(Ordering::SeqCst) && Instant::now() < until {
            thread::sleep(Duration::from_millis(25));
        }
        exited.load(Ordering::SeqCst)
    }

    /// Stop every session now (the app is quitting).
    pub fn close_all(&self) {
        let all: Vec<(u32, Live)> = self.live.lock().unwrap().drain().collect();
        self.sync_active_roots();
        // omher is quitting (or its page reloaded): the records stay for the next start
        for (_, s) in &all {
            if let Some(r) = &s.resume {
                r.quitting();
            }
        }
        let handles: Vec<_> = all.into_iter().map(|(id, s)| named(format!("omher-pty-{id}-close"), move || stop(s, Duration::from_millis(400)))).collect();
        for h in handles {
            let _ = h.join();
        }
    }

    /// Restart to update keeps terminals (BOUNDARY rule 69, keep.rs): from now on what the programs of sessions `ids`
    /// print is held for the keeper instead of handed to the page, and this waits up to `limit` for the page to draw
    /// what it was already sent, so the terminal history it saves next ends exactly where the keeper begins. Sessions
    /// that ended, or whose input is gone, are left out. The ids held.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub fn hold(&self, ids: &[u32], limit: Duration) -> Vec<u32> {
        let outs: Vec<(u32, Arc<Out>)> = {
            let g = self.live.lock().unwrap();
            ids.iter().filter_map(|id| g.get(id).filter(|l| !l.exited.load(Ordering::SeqCst) && !l.writer_done.load(Ordering::SeqCst)).map(|l| (*id, l.out.clone()))).collect()
        };
        for (_, o) in &outs {
            o.hold.waking.store(true, Ordering::SeqCst);
            o.hold.on.store(true, Ordering::SeqCst);
            o.flow.hold(true);
        }
        let until = Instant::now() + limit;
        while Instant::now() < until && !outs.iter().all(|(_, o)| o.drawn()) {
            thread::sleep(Duration::from_millis(10));
        }
        outs.into_iter().map(|(id, _)| id).collect()
    }

    /// The install failed and omher runs on: the held sessions go back to the page, what they held first (their
    /// readers hand it on before anything newer; a reader blocked in a read is woken for it).
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub fn unhold(&self, ids: &[u32]) {
        let outs: Vec<Arc<Out>> = {
            let g = self.live.lock().unwrap();
            ids.iter().filter_map(|id| g.get(id).map(|l| l.out.clone())).collect()
        };
        for o in outs {
            o.hold.call_off();
            o.flow.hold(false);
            #[cfg(target_os = "macos")]
            o.hold.wake_until(|| o.hold.back.lock().unwrap().is_none(), Duration::from_millis(200));
            o.hold.waking.store(false, Ordering::SeqCst);
        }
    }

    /// The exit after the install (keep.rs): stop the readers of `rows` (session id, link id), hand their masters and
    /// what they held to `keeper`, and on its answer forget them without hanging them up (their writers are never
    /// dropped: a pty writer's drop types a newline and Ctrl+D into the program). Rows the keeper does not take, and
    /// every other session, are stopped by [`Sessions::close_all`] as at every quit. How many were handed over.
    #[cfg(target_os = "macos")]
    pub fn hand_over(&self, keeper: &mut crate::keep::Keeper, rows: &[(u32, String)]) -> usize {
        use crate::keep::{ResumeOf, Row, ShellOf};
        // each: the session, its row, its master and what it held
        type Picked = (u32, Row, std::os::fd::RawFd, Vec<u8>);
        let mut picked: Vec<Picked> = Vec::new();
        for (id, link) in rows {
            let out = {
                let g = self.live.lock().unwrap();
                match g.get(id).filter(|l| !l.exited.load(Ordering::SeqCst) && l.out.hold.on.load(Ordering::SeqCst)) {
                    Some(l) => l.out.clone(),
                    None => continue,
                }
            };
            out.hold.waking.store(true, Ordering::SeqCst);
            out.hold.stop.store(true, Ordering::SeqCst);
            if !out.hold.wake_until(|| out.hold.ended.load(Ordering::SeqCst), Duration::from_secs(1)) {
                continue;
            }
            let g = self.live.lock().unwrap();
            let Some(l) = g.get(id).filter(|l| !l.exited.load(Ordering::SeqCst)) else { continue };
            let (Some(pid), Some(fd), Ok(size)) = (l.pid, l.master.as_raw_fd(), l.master.get_size()) else { continue };
            // its start, which every later signal checks first (a row whose start cannot be read is left out)
            let Some(start) = crate::program_resume::proc_info(pid).map(|p| p.start).filter(|s| *s > 0) else { continue };
            let held = std::mem::take(&mut *l.out.hold.bytes.lock().unwrap());
            let shell = l.shell.as_ref().map(|s| ShellOf { path: s.path.to_string_lossy().into_owned(), name: s.name.clone() });
            let resume = match (&l.resume, &l.resume_token) {
                (Some(st), Some(token)) => st.key.clone().map(|key| ResumeOf { token: token.clone(), key, run: st.run }),
                _ => None,
            };
            let row = Row { link: link.clone(), pid, start, cols: size.cols.clamp(2, 1000), rows: size.rows.clamp(2, 500), env: l.account_env.clone(), shell, resume, out: held.len() as u32, ended: false };
            // a row that cannot cross (a field out of bounds, a link id twice) is left out alone: it stays here and the
            // quit stops it, and the others still cross
            if crate::keep::check_rows(std::slice::from_ref(&row), held.len(), 1).is_err() || picked.iter().any(|p| p.1.link == row.link) {
                continue;
            }
            picked.push((*id, row, fd, held));
        }
        if picked.is_empty() {
            return 0;
        }
        let out: Vec<u8> = picked.iter().flat_map(|p| p.3.iter().copied()).collect();
        let fds: Vec<std::os::fd::RawFd> = picked.iter().map(|p| p.2).collect();
        let rows: Vec<Row> = picked.iter().map(|p| p.1.clone()).collect();
        if !keeper.give(rows, &out, &fds) {
            return 0;
        }
        let mut g = self.live.lock().unwrap();
        for (id, ..) in &picked {
            if let Some(l) = g.remove(id) {
                // its record stays for the program that goes on (as at any quit)
                if let Some(r) = &l.resume {
                    r.quitting();
                }
                // nothing of it is dropped: its writer would type into the program, and the keeper holds the master now
                std::mem::forget(l);
            }
        }
        picked.len()
    }

    /// A terminal taken back from the keeper (rule 69): the session goes on with its program, which this omher did not
    /// start. What the keeper buffered is handed on first, then what the program prints; input, acknowledgement,
    /// resize, the foreground probe and close work as for any session (by its pid and the master's process group). Its
    /// end is seen by its pid going away (checked every 200 ms) and comes with no exit code. `store`: Program Resume's,
    /// so the reports of a Shell row's program still count.
    #[cfg(target_os = "macos")]
    pub fn adopt<F>(&self, taken: crate::keep::Taken, store: Option<Arc<crate::program_resume::Store>>, sink: F) -> Result<u32, String>
    where
        F: FnMut(Output) + Send + 'static,
    {
        let crate::keep::Taken { row, fd, out: buffered } = taken;
        let master: Box<dyn MasterPty + Send> = Box::new(crate::keep::AdoptedMaster::new(fd));
        let reader = master.try_clone_reader().map_err(|e| e.to_string())?;
        let reader: Box<dyn Read + Send> = Box::new(std::io::Cursor::new(buffered).chain(reader));
        let writer = master.take_writer().map_err(|e| e.to_string())?;
        let (pid, start) = (row.pid, row.start);
        let exited = Arc::new(AtomicBool::new(false));
        let sink: Sink = Arc::new(Mutex::new(Box::new(sink)));
        let id = self.next.fetch_add(1, Ordering::SeqCst) + 1;
        let out = Out::new(self.marks);
        let resume = match (row.resume, store) {
            (Some(r), Some(store)) if crate::program_resume::supported() => {
                let state = Arc::new(crate::program_resume::TapState { end: std::sync::atomic::AtomicU8::new(crate::program_resume::LIVE), exited: exited.clone(), key: Some(r.key), run: r.run, store });
                Some((r.token.clone(), crate::program_resume::Tap::new(r.token, Some(pid), state)))
            }
            _ => None,
        };
        let (resume_token, tap) = resume.map(|(t, tap)| (Some(t), Some(tap))).unwrap_or((None, None));
        let resume_state = tap.as_ref().map(|t| t.state.clone());
        spawn_reader(id, reader, sink.clone(), out.clone(), tap);
        let (input, writer_done) = spawn_writer(id, writer, out.clone());
        {
            let (exited, out, resume, ended) = (exited.clone(), out.clone(), resume_state.clone(), row.ended);
            named(format!("omher-pty-{id}-wait"), move || {
                // not this omher's child: its end is its pid going away, or becoming another process (the system reaps
                // it)
                while !ended && !crate::keep::program_gone(pid, start) {
                    thread::sleep(Duration::from_millis(200));
                }
                exited.store(true, Ordering::SeqCst);
                if let Some(r) = &resume {
                    r.program_ended();
                }
                out.held_to_the_end();
                out.flow.drain(Duration::from_millis(120));
                if let Ok(mut f) = sink.lock() {
                    f(Output::Exit(None));
                }
            });
        }
        let killer: Box<dyn ChildKiller + Send + Sync> = Box::new(crate::keep::PidKiller(pid, start));
        let shell = row.shell.map(|s| Arc::new(crate::fg::ShellProgram { path: PathBuf::from(s.path), name: s.name }));
        self.live.lock().unwrap().insert(id, Live { master, input, writer_done, killer, pid: Some(pid), exited, out, account_env: row.env, resume: resume_state, resume_token, start: Some(start), shell, conv: None, root: None });
        Ok(id)
    }

    /// Watch which agent CLI runs in session `id`'s foreground ([`crate::fg`]): `on_change` gets the agent id (or
    /// `None`: a shell, any other program) and whether any program other than the session's own is in front
    /// ([`crate::fg::Probe::other`]: a command its shell runs, an agent too), and whether, for a shell session, that
    /// could not be told (then the second is true as well), only when any differs from the last it got; it starts from
    /// `(None, false, false)`. The watch ends when the session ends or is closed, handing on `(None, false, false)` then
    /// if it had handed on anything else.
    ///
    /// One thread (`omher-fg`) watches every session; it starts with the first watch and ends when none is left. It
    /// wakes every `every` and looks at a session's foreground process only when its terminal had output or input since
    /// the last look, else every [`FG_IDLE_TICKS`] wakes: starting a CLI is typing its name and it prints as it starts,
    /// so the mark still shows within about `every`, while idle terminals cost no process reads. Whether a session
    /// ended is checked on every wake. Each wake takes the sessions lock once, to read the terminals' foreground
    /// process groups (unix) or the programs' pids (Windows); processes are read outside it.
    pub fn watch_foreground<F>(self: &Arc<Self>, id: u32, every: Duration, on_change: F)
    where
        F: FnMut(Option<&'static str>, bool, bool) + Send + 'static,
    {
        let w = FgWatch { id, every, idle: every * FG_IDLE_TICKS, on_change: Box::new(on_change), probe: crate::fg::Probe::default(), last: None, other: false, unsure: false, io: 0, probed: None };
        let mut inbox = self.fg.lock().unwrap();
        inbox.pending.push(w);
        if !inbox.running {
            inbox.running = true;
            let sessions = Arc::downgrade(self);
            named("omher-fg".into(), move || fg_watcher(sessions));
        }
    }

    #[cfg(test)]
    pub fn count(&self) -> usize {
        self.live.lock().unwrap().len()
    }

    /// How many bytes session `id` holds for the keeper now (keep.rs's tests).
    #[cfg(all(test, target_os = "macos"))]
    pub(crate) fn held_len(&self, id: u32) -> Option<usize> {
        let out = self.live.lock().unwrap().get(&id)?.out.clone();
        let n = out.hold.bytes.lock().unwrap().len();
        Some(n)
    }

    /// Session `id`'s master descriptor and its terminal's foreground process group (keep.rs's tests).
    #[cfg(all(test, target_os = "macos"))]
    pub(crate) fn master_of(&self, id: u32) -> Option<(std::os::fd::RawFd, Option<i32>)> {
        let g = self.live.lock().unwrap();
        let l = g.get(&id)?;
        Some((l.master.as_raw_fd()?, l.master.process_group_leader()))
    }

    /// Latest osc7501 status event reported by the program running in session `id`.
    pub fn osc7501_state(&self, id: u32) -> Option<crate::osc7501::Osc7501Event> {
        let out = self.live.lock().unwrap().get(&id)?.out.clone();
        let st = out.osc_state.lock().unwrap().clone();
        st
    }

    /// Bytes session `id`'s page was handed and has not acknowledged.
    #[cfg(all(test, unix))]
    pub(crate) fn unacked(&self, id: u32) -> Option<u64> {
        self.live.lock().unwrap().get(&id).map(|s| s.out.flow.state.lock().unwrap().unacked)
    }
}

/// A session with no terminal I/O since its foreground was last read is read again after this many watcher wakes.
pub(crate) const FG_IDLE_TICKS: u32 = 5;

/// The `omher-fg` thread ([`Sessions::watch_foreground`]).
fn fg_watcher(sessions: std::sync::Weak<Sessions>) {
    #[cfg(test)]
    if let Some(s) = sessions.upgrade() {
        s.fg_stats.threads.fetch_add(1, Ordering::SeqCst);
    }
    let mut watches: Vec<FgWatch> = Vec::new();
    // (the session ended or is gone, else its foreground pid, its own program's pid, its I/O count and the shell it
    // started), per watch, read under the lock
    let mut seen: Vec<Option<(Option<u32>, Option<u32>, u64, Option<Arc<crate::fg::ShellProgram>>)>> = Vec::new();
    loop {
        let Some(s) = sessions.upgrade() else { break };
        {
            let mut inbox = s.fg.lock().unwrap();
            watches.append(&mut inbox.pending);
            if watches.is_empty() {
                inbox.running = false;
                break;
            }
        }
        #[cfg(test)]
        s.fg_stats.watched.store(watches.len() as u32, Ordering::SeqCst);
        drop(s);
        let tick = watches.iter().map(|w| w.every).min().unwrap_or(Duration::from_secs(1));
        thread::sleep(tick);
        let Some(s) = sessions.upgrade() else { break };
        #[cfg(test)]
        s.fg_stats.wakes.fetch_add(1, Ordering::SeqCst);
        seen.clear();
        {
            let g = s.live.lock().unwrap();
            seen.extend(watches.iter().map(|w| match g.get(&w.id) {
                Some(l) if !l.exited.load(Ordering::SeqCst) => Some((l.foreground(), l.pid, l.out.io.load(Ordering::Relaxed), l.shell.clone())),
                _ => None,
            }));
        }
        let now = Instant::now();
        let mut i = 0;
        for at in seen.iter() {
            let Some((pid, own, io, shell)) = at else {
                let mut gone = watches.remove(i);
                if gone.last.is_some() || gone.other {
                    (gone.on_change)(None, false, false);
                }
                continue;
            };
            let (pid, own, io) = (*pid, *own, *io);
            let w = &mut watches[i];
            i += 1;
            // a little slack: a wake that comes a hair early still counts as the idle look
            let due = match w.probed {
                None => true,
                Some(t) => io != w.io || now.duration_since(t) + w.every / 2 >= w.idle,
            };
            if !due {
                continue;
            }
            w.io = io;
            w.probed = Some(now);
            #[cfg(test)]
            s.fg_stats.probes.fetch_add(1, Ordering::SeqCst);
            // a shell session's probe reads the command line of whatever is in front ([`crate::fg::Probe::other`])
            #[cfg(unix)]
            {
                w.probe.argv_always = shell.is_some();
            }
            let agent = pid.and_then(|p| w.probe.agent(p));
            // a shell session whose front cannot be told reads as another program in front, never as the shell
            // alone, and says it could not tell (a bot's prompt waits on that instead of being refused)
            let seen = w.probe.other(pid, own, shell.as_deref());
            let (other, unsure) = (seen.unwrap_or(true), seen.is_none());
            if agent != w.last || other != w.other || unsure != w.unsure {
                w.last = agent;
                w.other = other;
                w.unsure = unsure;
                (w.on_change)(agent, other, unsure);
            }
        }
        drop(s);
    }
    // the app is gone: every watch ends
    for mut w in watches {
        if w.last.is_some() || w.other {
            (w.on_change)(None, false, false);
        }
    }
    #[cfg(test)]
    if let Some(s) = sessions.upgrade() {
        s.fg_stats.watched.store(0, Ordering::SeqCst);
        s.fg_stats.threads.fetch_sub(1, Ordering::SeqCst);
    }
}

/// The command a session runs: `argv` in `cwd`, with the terminal variables, the child `PATH`, and the chosen
/// account's home variable (`account_env`, empty for the CLI's own login). Nothing else is added.
fn command_for(argv: Vec<OsString>, cwd: &Path, path_env: Option<OsString>, account_env: &[(String, String)]) -> CommandBuilder {
    let mut cmd = CommandBuilder::from_argv(argv);
    cmd.cwd(cwd);
    cmd.env("TERM", "xterm-256color");
    cmd.env("COLORTERM", "truecolor");
    cmd.env("TERM_PROGRAM", "omher");
    // what this omher paints (kitty Unicode placeholders from 1.1.4) is read off its version, as other terminals say it
    cmd.env("TERM_PROGRAM_VERSION", env!("CARGO_PKG_VERSION"));
    if let Some(p) = path_env {
        cmd.env("PATH", p);
    }
    #[cfg(unix)]
    if std::env::var_os("LANG").is_none() {
        // A Dock-started app has no locale; the agents' TUIs need UTF-8.
        cmd.env("LANG", "en_US.UTF-8");
    }
    for (k, v) in account_env {
        cmd.env(k, v);
    }
    crate::appimage::host_env(&mut cmd);
    // a token omher itself inherited is never passed on (spawn_cmd sets the terminal's own)
    cmd.env_remove(crate::program_resume::TOKEN_ENV);
    cmd.env_remove("OMHER_REMOTE_RELAY");
    cmd.env_remove("OMHER_REMOTE_COEXIST");
    cmd.env_remove("OMHER_HOST_TOKEN");
    cmd.env_remove("OMHER_PHONE_TOKEN");
    cmd
}

/// gh's sign-in as a terminal command: the `gh` found here, the fixed words, the home folder, and the terminal
/// variables every session gets, with any `GH_TOKEN` / `GITHUB_TOKEN` / enterprise token omher inherited taken out
/// (gh refuses to sign in while one is set: "The value of the GH_TOKEN environment variable is being used"), and
/// gh's debug and pager variables with them.
pub fn gh_login_command(gh: &Path, args: Vec<String>, home: &Path) -> CommandBuilder {
    let mut argv: Vec<OsString> = vec![gh.as_os_str().to_os_string()];
    argv.extend(args.into_iter().map(OsString::from));
    let mut cmd = command_for(argv, home, None, &[]);
    scrub_gh_env(&mut cmd);
    cmd
}

/// Take what gh_me.rs's children never get (`gh_me::SCRUB`: inherited tokens, gh's debug output and pager) out of a
/// terminal command's environment.
pub fn scrub_gh_env(cmd: &mut CommandBuilder) {
    for k in crate::gh_me::SCRUB {
        cmd.env_remove(k);
    }
}

/// Bytes every session's reader has taken from its PTY, for the bench (`pty_bench.rs`): read minus what the page
/// has drawn is what waits somewhere on the way.
#[cfg(all(test, unix))]
pub(crate) static PTY_READ_BYTES: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

/// One thread reads the PTY (macOS hands out at most 1 KB per read) into the session's [`Pipe`]; another takes one
/// message per [`COALESCE_WINDOW`] / [`COALESCE_BYTES`] out of it and hands it to the sink, so a big dump is a few
/// dozen Channel sends instead of one per KB. The reader holds off while the page is behind ([`Flow`]).
fn spawn_reader(id: u32, mut reader: Box<dyn Read + Send>, sink: Sink, out: Arc<Out>, mut resume: Option<crate::program_resume::Tap>) {
    {
        let h = named(format!("omher-pty-{id}-reader"), {
            let out = out.clone();
            move || {
                let mut buf = [0u8; 16 * 1024];
                let mut osc = crate::osc7501::Scanner::new();
                // Once the session is closed, what is left is read and dropped instead of handed on: closing a
                // pseudo-terminal can wait until its output has been read (ConPTY, documented for ClosePseudoConsole).
                let mut forward = true;
                // Program Resume reports are read here and nowhere else; the bytes go on to the page unchanged
                let mut hand_on = |b: &[u8], forward: bool| {
                    if let Some(t) = resume.as_mut() {
                        t.feed(b);
                    }
                    osc.feed(b, &mut |ev| {
                        let mut st = out.osc_state.lock().unwrap();
                        *st = if ev.clear { None } else { Some(ev) };
                    });
                    forward && out.pipe.push(b)
                };
                loop {
                    // rule 69: the hand-over to the keeper stops this reader for good; a hold called off gives back
                    // what it held, first
                    if out.hold.stop.load(Ordering::SeqCst) {
                        break;
                    }
                    if let Some(back) = out.hold.given_back() {
                        forward = hand_on(&back, forward);
                    }
                    forward = forward && out.flow.may_read();
                    let room = out.hold.room(buf.len());
                    if out.hold.stop.load(Ordering::SeqCst) {
                        break;
                    }
                    match reader.read(&mut buf[..room]) {
                        Ok(0) => break,
                        // a held session's reader is woken from its read by a signal (`Hold::wake_until`)
                        Err(e) if e.kind() == std::io::ErrorKind::Interrupted && out.hold.woken() => continue,
                        Err(_) => break,
                        Ok(n) => {
                            #[cfg(all(test, unix))]
                            PTY_READ_BYTES.fetch_add(n as u64, Ordering::SeqCst);
                            out.io.fetch_add(1, Ordering::Relaxed);
                            // held for the keeper (rule 69): not handed to the page, and read for Program Resume by
                            // whichever omher hands it on
                            if out.hold.take(&buf[..n]) {
                                continue;
                            }
                            // the hold was called off during this read: what it held was printed before
                            if let Some(back) = out.hold.given_back() {
                                forward = hand_on(&back, forward);
                            }
                            forward = hand_on(&buf[..n], forward);
                        }
                    }
                }
                // the output ended: what is still held goes to the page if the hold is called off
                out.held_to_the_end();
                if let Some(back) = out.hold.given_back() {
                    hand_on(&back, forward);
                }
                out.hold.ended.store(true, Ordering::SeqCst);
                out.pipe.end();
            }
        });
        *out.hold.thread.lock().unwrap() = Some(h);
    }
    named(format!("omher-pty-{id}-coalesce"), move || {
        while let Some(b) = out.pipe.take(COALESCE_WINDOW) {
            // counted before the sink has it: the acknowledgement may come back while the sink still runs
            out.flow.sent(b.len());
            if let Ok(mut f) = sink.lock() {
                f(Output::Data(b));
            }
        }
        out.flow.finished();
    });
}

/// One session's output on its way to the page: what was read and not yet handed on ([`Pipe`]), and how much the
/// page still has to draw ([`Flow`]).
struct Out {
    pipe: Pipe,
    flow: Flow,
    /// Bumped by every PTY read and every write: the foreground watcher looks again soon after a change.
    io: AtomicU64,
    /// Restart to update with terminals kept (rule 69): what the reader holds for the keeper instead of handing on.
    hold: Hold,
    /// Latest osc7501 status event observed in this session's PTY output stream.
    osc_state: Mutex<Option<crate::osc7501::Osc7501Event>>,
}

impl Out {
    fn new(marks: (u64, u64)) -> Arc<Out> {
        Arc::new(Out {
            pipe: Pipe::new(COALESCE_BYTES),
            flow: Flow::new(marks),
            io: AtomicU64::new(0),
            hold: Hold::default(),
            osc_state: Mutex::new(None),
        })
    }

    /// Everything handed on so far is drawn: nothing waits to go to the page and the page acknowledged it all.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    fn drawn(&self) -> bool {
        self.pipe.state.lock().unwrap().buf.is_empty() && self.flow.state.lock().unwrap().unacked == 0
    }

    /// Wait while the session is held for the keeper: until the hold is called off, the hand-over stops the reader or
    /// the session is closed. Returns at once without a hold.
    fn held_to_the_end(&self) {
        while self.hold.on.load(Ordering::SeqCst) && !self.hold.stop.load(Ordering::SeqCst) && !self.flow.state.lock().unwrap().closed {
            thread::sleep(Duration::from_millis(20));
        }
    }

    /// The session is closed: nothing more is handed on, and nothing holds the reader back.
    fn close(&self) {
        self.pipe.close();
        self.flow.close();
    }
}

/// A session's output held for the keeper (BOUNDARY rule 69, keep.rs) while Restart to update installs: from
/// [`Sessions::hold`] the reader puts what it reads here instead of handing it to the page (at most
/// [`crate::keep::OUT_CAP`]; past it the reader waits, so the program waits on its terminal as a paused page holds it
/// back). The hand-over stops the reader for good (`stop`); a hold called off gives the bytes back to the reader, which
/// hands them on before anything it reads later. Nothing of this runs unless a Restart to update keeps terminals.
#[derive(Default)]
struct Hold {
    on: AtomicBool,
    stop: AtomicBool,
    /// the reader thread has ended
    ended: AtomicBool,
    /// a hold or a stop is under way, so an interrupted read is the wake-up, not an error
    waking: AtomicBool,
    bytes: Mutex<Vec<u8>>,
    /// called off: these go to the page before anything read later
    back: Mutex<Option<Vec<u8>>>,
    /// the reader thread, so a signal can wake it from a blocked read (macOS); never joined, kept so its id stays valid
    /// while it is signalled
    thread: Mutex<Option<thread::JoinHandle<()>>>,
}

impl Hold {
    /// The reader read `b`: held when a hold is on (true), else the caller hands it on (false).
    fn take(&self, b: &[u8]) -> bool {
        let mut g = self.bytes.lock().unwrap();
        if !self.on.load(Ordering::SeqCst) {
            return false;
        }
        g.extend_from_slice(b);
        true
    }

    /// How much the next read may take, at most `n`: while a hold is on, only what still fits under
    /// [`crate::keep::OUT_CAP`], waiting while nothing does, so what is held reaches the cap exactly and never passes it
    /// (the hand-over refuses more) and the program waits on its terminal meanwhile, as at the keeper. Without a hold,
    /// `n` after one load. Never 0 unless a stop is under way (the reader then ends without reading).
    fn room(&self, n: usize) -> usize {
        loop {
            if !self.on.load(Ordering::SeqCst) || self.stop.load(Ordering::SeqCst) {
                return n;
            }
            let held = self.bytes.lock().unwrap().len();
            if held < crate::keep::OUT_CAP {
                return n.min(crate::keep::OUT_CAP - held);
            }
            thread::sleep(Duration::from_millis(20));
        }
    }

    fn woken(&self) -> bool {
        self.waking.load(Ordering::SeqCst)
    }

    /// The hold ends and the reader gets back what was held ([`Self::given_back`]).
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    fn call_off(&self) {
        let mut b = self.bytes.lock().unwrap();
        // given back before the hold ends: a reader past the end of the output looks once, as soon as it has
        *self.back.lock().unwrap() = Some(std::mem::take(&mut *b));
        self.on.store(false, Ordering::SeqCst);
    }

    /// What a hold called off gives back, once.
    fn given_back(&self) -> Option<Vec<u8>> {
        self.back.lock().unwrap().take().filter(|b| !b.is_empty())
    }

    /// Wake the reader from a blocked read (a no-op signal without `SA_RESTART`: the read returns `EINTR`), again every
    /// 2 ms until `done` or `limit`: a signal sent just before the thread entered its read would otherwise be lost.
    #[cfg(target_os = "macos")]
    fn wake_until(&self, done: impl Fn() -> bool, limit: Duration) -> bool {
        use std::os::unix::thread::JoinHandleExt;
        wake_handler();
        let t = self.thread.lock().unwrap().as_ref().map(|h| h.as_pthread_t());
        let until = Instant::now() + limit;
        while !done() {
            if Instant::now() >= until {
                return false;
            }
            if let Some(t) = t.filter(|_| !self.ended.load(Ordering::SeqCst)) {
                // SAFETY: the thread's handle is held (never joined or detached), so its id stays valid
                unsafe {
                    libc::pthread_kill(t, WAKE);
                }
            }
            thread::sleep(Duration::from_millis(2));
        }
        true
    }
}

/// The signal that wakes a held session's reader: SIGURG is ignored by default and nothing in omher uses it.
#[cfg(target_os = "macos")]
const WAKE: libc::c_int = libc::SIGURG;

/// A handler for [`WAKE`] that does nothing, installed without `SA_RESTART` so a blocked read returns `EINTR`; once,
/// at the first hold.
#[cfg(target_os = "macos")]
fn wake_handler() {
    extern "C" fn nothing(_: libc::c_int) {}
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| {
        // SAFETY: a zeroed sigaction with a handler that touches nothing
        unsafe {
            let mut sa: libc::sigaction = std::mem::zeroed();
            sa.sa_sigaction = nothing as extern "C" fn(libc::c_int) as usize;
            libc::sigaction(WAKE, &sa, std::ptr::null_mut());
        }
    });
}

/// The writer thread of session `id`: what `input` gets, written in order. Its end is reported in the flag.
fn spawn_writer(id: u32, mut writer: Box<dyn Write + Send>, out: Arc<Out>) -> (SyncSender<Vec<u8>>, Arc<AtomicBool>) {
    let (input, queued) = mpsc::sync_channel::<Vec<u8>>(INPUT_QUEUE);
    let writer_done = Arc::new(AtomicBool::new(false));
    let done = writer_done.clone();
    named(format!("omher-pty-{id}-writer"), move || {
        for chunk in queued {
            // The reader can see the echo before write_all returns. No input bytes are kept in the pipe.
            out.pipe.note_input(chunk.len());
            if writer.write_all(&chunk).and_then(|_| writer.flush()).is_err() {
                break;
            }
            out.io.fetch_add(1, Ordering::Relaxed);
        }
        drop(writer);
        done.store(true, Ordering::SeqCst);
    });
    (input, writer_done)
}

/// Bytes on their way from the thread that reads the PTY to the thread that hands messages to the sink. At most
/// `cap` of them wait here: a reader that is ahead waits for room. Reads go straight into the message being built
/// without a separate allocation per read.
pub(crate) struct Pipe {
    cap: usize,
    state: Mutex<PipeState>,
    /// a first byte came, the pipe filled up, or nothing more will come
    filled: Condvar,
    /// a message was taken: there is room again
    room: Condvar,
}

#[derive(Default)]
struct PipeState {
    buf: Vec<u8>,
    /// A sizing hint for the next burst. An idle terminal keeps no spare message buffer.
    last_len: usize,
    echo_until: Option<Instant>,
    /// the reading side is done: what is here is the last of it
    ended: bool,
    /// the session is closed: nothing more is taken
    closed: bool,
}

impl PipeState {
    fn append(&mut self, data: &[u8], cap: usize) {
        let needed = self.buf.len() + data.len();
        if needed > self.buf.capacity() {
            // Keep a small reply small. Once reads grow into another burst, use the previous
            // batch size as a hint, bounding Vec's usual doubling even for uneven reads.
            let limit = if needed <= ECHO_BYTES { cap.min(ECHO_BYTES) } else { cap };
            let target = needed.max(self.last_len).max(self.buf.capacity() * 2).min(limit);
            self.buf.reserve_exact(target - self.buf.len());
        }
        self.buf.extend_from_slice(data);
    }

    fn take_echo_hint(&mut self, now: Instant) -> bool {
        self.echo_until.take().is_some_and(|until| now <= until) && self.buf.len() <= ECHO_BYTES
    }
}

impl Pipe {
    pub(crate) fn new(cap: usize) -> Pipe {
        Pipe { cap, state: Mutex::default(), filled: Condvar::new(), room: Condvar::new() }
    }

    fn note_input(&self, len: usize) {
        let mut s = self.state.lock().unwrap();
        s.echo_until = (s.buf.is_empty() && (1..=ECHO_BYTES).contains(&len))
            .then(|| Instant::now() + ECHO_MAX_AGE);
    }

    /// Add `data`, in order, waiting while the pipe is full. False once the pipe is closed (the bytes are dropped).
    pub(crate) fn push(&self, mut data: &[u8]) -> bool {
        let mut s = self.state.lock().unwrap();
        while !data.is_empty() {
            while s.buf.len() >= self.cap && !s.closed {
                s = self.room.wait(s).unwrap();
            }
            if s.closed {
                return false;
            }
            let first = s.buf.is_empty();
            let n = data.len().min(self.cap - s.buf.len());
            s.append(&data[..n], self.cap);
            data = &data[n..];
            if first || s.buf.len() >= self.cap {
                self.filled.notify_one();
            }
        }
        true
    }

    /// The reading side is done.
    pub(crate) fn end(&self) {
        self.state.lock().unwrap().ended = true;
        self.filled.notify_one();
    }

    pub(crate) fn close(&self) {
        let mut s = self.state.lock().unwrap();
        s.closed = true;
        s.buf = Vec::new();
        self.filled.notify_all();
        self.room.notify_all();
    }

    /// The next message: waits for a first byte, then up to `window` while more arrive, and takes everything that
    /// is here (never more than `cap`). `None` when the reading side is done and nothing is left, or once closed.
    pub(crate) fn take(&self, window: Duration) -> Option<Vec<u8>> {
        let mut s = self.state.lock().unwrap();
        while s.buf.is_empty() && !s.ended && !s.closed {
            s = self.filled.wait(s).unwrap();
        }
        let now = Instant::now();
        let echo = s.take_echo_hint(now);
        let deadline = now + window;
        while !echo && s.buf.len() < self.cap && !s.ended && !s.closed {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break;
            }
            s = self.filled.wait_timeout(s, left).unwrap().0;
        }
        if s.closed || s.buf.is_empty() {
            return None;
        }
        let message = std::mem::take(&mut s.buf);
        s.last_len = message.len();
        self.room.notify_one();
        Some(message)
    }
}

/// A session's credit with the page: bytes handed to the sink minus bytes the page acknowledged.
struct Flow {
    high: u64,
    low: u64,
    state: Mutex<FlowState>,
    changed: Condvar,
}

#[derive(Default)]
struct FlowState {
    unacked: u64,
    /// set at `high`, cleared at `low`: the reader holds off while it is set
    paused: bool,
    /// the program has just ended: its last output is read whatever the page has drawn
    draining: bool,
    /// the session is closed
    closed: bool,
    /// the end of the program's output was read and all of it handed on
    done: bool,
    /// held for the keeper (rule 69): what is read does not go to the page, so the page's pace does not hold it back
    held: bool,
}

impl Flow {
    fn new((high, low): (u64, u64)) -> Flow {
        Flow { high, low, state: Mutex::default(), changed: Condvar::new() }
    }

    /// `n` more bytes are on their way to the page.
    fn sent(&self, n: usize) {
        let mut s = self.state.lock().unwrap();
        s.unacked += n as u64;
        if s.unacked >= self.high {
            s.paused = true;
        }
    }

    /// The page drew `n` bytes.
    fn ack(&self, n: u64) {
        let mut s = self.state.lock().unwrap();
        s.unacked = s.unacked.saturating_sub(n);
        if s.paused && s.unacked <= self.low {
            s.paused = false;
            self.changed.notify_all();
        }
    }

    /// The reader asks before every read, and waits here while the page is behind. False once the session is
    /// closed: the reader then reads on to the end without handing anything on.
    fn may_read(&self) -> bool {
        let mut s = self.state.lock().unwrap();
        while s.paused && !s.draining && !s.closed && !s.held {
            s = self.changed.wait(s).unwrap();
        }
        !s.closed
    }

    /// A hold for the keeper begins or is called off.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    fn hold(&self, on: bool) {
        self.state.lock().unwrap().held = on;
        self.changed.notify_all();
    }

    fn close(&self) {
        self.state.lock().unwrap().closed = true;
        self.changed.notify_all();
    }

    /// The end of the output was read and all of it handed to the sink.
    fn finished(&self) {
        self.state.lock().unwrap().done = true;
        self.changed.notify_all();
    }

    /// The program has ended: until all its output is handed on, and for `limit` at most (something it started
    /// may still hold the terminal), the reader is not held back.
    fn drain(&self, limit: Duration) {
        let mut s = self.state.lock().unwrap();
        s.draining = true;
        self.changed.notify_all();
        let deadline = Instant::now() + limit;
        while !s.done {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break;
            }
            s = self.changed.wait_timeout(s, left).unwrap().0;
        }
        s.draining = false;
    }
}

/// A chat session's stdout (crate::agent_chat, on pipes) is merged with this; a terminal session's PTY goes through
/// [`Pipe`] instead.
///
/// Wait for a chunk, then keep taking chunks until `max` bytes or `window` after that first chunk, and
/// emit them as one buffer. Returns when the sender is gone and everything was emitted.
pub(crate) fn coalesce(rx: Receiver<Vec<u8>>, max: usize, window: Duration, mut emit: impl FnMut(Vec<u8>)) {
    while let Ok(mut buf) = rx.recv() {
        let deadline = Instant::now() + window;
        let mut open = true;
        while buf.len() < max {
            let left = deadline.saturating_duration_since(Instant::now());
            match rx.recv_timeout(left) {
                Ok(more) => buf.extend_from_slice(&more),
                Err(RecvTimeoutError::Timeout) => break,
                Err(RecvTimeoutError::Disconnected) => {
                    open = false;
                    break;
                }
            }
        }
        emit(buf);
        if !open {
            return;
        }
    }
}

/// Hang up the program's process group, wait up to `grace`, then kill it hard. Dropping the master side
/// closes the terminal, which hangs up anything still attached to it. A writer thread stuck on a full PTY
/// is waited for only briefly: it ends once the terminal is gone, and nothing here waits on it for long.
fn stop(mut s: Live, grace: Duration) {
    s.out.close();
    // A program that already ended is not signalled: its pid may belong to someone else by now (for a program omher
    // did not start, also not once its pid is another process: `still_ours`).
    if !s.exited.load(Ordering::SeqCst) && still_ours(s.pid, s.start) {
        signal_group(s.pid, false);
        let _ = s.killer.kill();
    }
    let Live { master, input, writer_done, exited, pid, start, .. } = s;
    drop(input); // the writer thread ends after the write it is in, if any
    let wait = |flag: &AtomicBool, limit: Duration| {
        let deadline = Instant::now() + limit;
        while !flag.load(Ordering::SeqCst) && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(25));
        }
        flag.load(Ordering::SeqCst)
    };
    if !wait(&exited, grace) && still_ours(pid, start) {
        signal_group(pid, true);
    }
    drop(master);
    wait(&writer_done, Duration::from_millis(200));
}

/// Whether `pid` is still the session's own program: always for one omher started (it is omher's child, so its pid is
/// not reused before omher waited for it), and for one taken back from the keeper (`start`) only while the process with
/// that pid has that start.
fn still_ours(pid: Option<u32>, start: Option<i64>) -> bool {
    match (pid, start) {
        (Some(p), Some(st)) => crate::program_resume::proc_info(p).is_some_and(|i| i.start == st),
        _ => true,
    }
}

/// SIGHUP (or SIGKILL when `hard`) to the session's process group. The child is a session leader (the
/// PTY made it one), so its group id is its pid and helpers it started go too. Windows: the ConPTY close
/// and `TerminateProcess` from the killer end it.
#[cfg(unix)]
pub(crate) fn signal_group(pid: Option<u32>, hard: bool) {
    if let Some(pid) = pid.filter(|p| *p > 1) {
        let sig = if hard { libc::SIGKILL } else { libc::SIGHUP };
        unsafe {
            libc::kill(-(pid as i32), sig);
            if hard {
                libc::kill(pid as i32, sig);
            }
        }
    }
}

#[cfg(not(unix))]
pub(crate) fn signal_group(_pid: Option<u32>, _hard: bool) {}

/// Every process a chat's program started, so closing the chat (or the start deadline) stops all of them, not only
/// the program itself. Unix: the program leads its own process group (`process_group(0)` in the chat's command), so
/// the group is killed. Windows has no process groups, and an npm agent runs as `cmd.exe /c <shim>.cmd`, which starts
/// `node.exe`: killing `cmd.exe` leaves node running. There the program goes into a Job Object that kills every
/// process in it when [`ProcessTree::kill`] ends it or the last handle closes (also when omher itself ends);
/// processes it starts later join the job on their own.
pub(crate) struct ProcessTree {
    #[cfg(unix)]
    pid: u32,
    #[cfg(windows)]
    job: job::Handle,
}

#[cfg(windows)]
unsafe impl Send for ProcessTree {}
#[cfg(windows)]
unsafe impl Sync for ProcessTree {}

impl ProcessTree {
    /// The tree of `child`, or `None` when the system refuses one (the caller then kills `child` alone).
    #[cfg(unix)]
    pub(crate) fn adopt(child: &std::process::Child) -> Option<ProcessTree> {
        Some(ProcessTree { pid: child.id() }).filter(|t| t.pid > 1)
    }

    #[cfg(windows)]
    pub(crate) fn adopt(child: &std::process::Child) -> Option<ProcessTree> {
        use std::os::windows::io::AsRawHandle;
        unsafe {
            let h = job::CreateJobObjectW(std::ptr::null_mut(), std::ptr::null());
            if h.is_null() {
                return None;
            }
            let tree = ProcessTree { job: h };
            let mut info: job::ExtendedLimits = std::mem::zeroed();
            info.basic.limit_flags = job::KILL_ON_JOB_CLOSE;
            let size = std::mem::size_of::<job::ExtendedLimits>() as u32;
            if job::SetInformationJobObject(h, job::EXTENDED_LIMIT_INFORMATION, &mut info as *mut _ as *mut _, size) == 0 {
                return None;
            }
            if job::AssignProcessToJobObject(h, AsRawHandle::as_raw_handle(child) as job::Handle) == 0 {
                return None;
            }
            Some(tree)
        }
    }

    /// End every process in the tree now. Unix: SIGKILL to the group only, so it is safe after the program itself has
    /// ended and been reaped (the group id stays taken while any member lives; an empty group is ESRCH).
    pub(crate) fn kill(&self) {
        #[cfg(unix)]
        unsafe {
            libc::kill(-(self.pid as i32), libc::SIGKILL);
        }
        #[cfg(windows)]
        unsafe {
            job::TerminateJobObject(self.job, 1);
        }
    }
}

#[cfg(windows)]
impl Drop for ProcessTree {
    fn drop(&mut self) {
        // kill-on-close: whatever is still in the job ends here
        unsafe {
            job::CloseHandle(self.job);
        }
    }
}

/// The kernel32 calls and structures [`ProcessTree`] uses (winnt.h layout, 64-bit).
#[cfg(windows)]
mod job {
    use std::ffi::c_void;

    pub type Handle = *mut c_void;
    pub const EXTENDED_LIMIT_INFORMATION: i32 = 9; // JobObjectExtendedLimitInformation
    pub const KILL_ON_JOB_CLOSE: u32 = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE

    #[repr(C)]
    pub struct BasicLimits {
        pub per_process_user_time_limit: i64,
        pub per_job_user_time_limit: i64,
        pub limit_flags: u32,
        pub minimum_working_set_size: usize,
        pub maximum_working_set_size: usize,
        pub active_process_limit: u32,
        pub affinity: usize,
        pub priority_class: u32,
        pub scheduling_class: u32,
    }

    #[repr(C)]
    pub struct ExtendedLimits {
        pub basic: BasicLimits,
        pub io: [u64; 6],
        pub process_memory_limit: usize,
        pub job_memory_limit: usize,
        pub peak_process_memory_used: usize,
        pub peak_job_memory_used: usize,
    }

    #[link(name = "kernel32")]
    extern "system" {
        pub fn CreateJobObjectW(attributes: *mut c_void, name: *const u16) -> Handle;
        pub fn SetInformationJobObject(job: Handle, class: i32, info: *mut c_void, length: u32) -> i32;
        pub fn AssignProcessToJobObject(job: Handle, process: Handle) -> i32;
        pub fn TerminateJobObject(job: Handle, exit_code: u32) -> i32;
        pub fn CloseHandle(handle: Handle) -> i32;
    }
}

// ---------------------------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;

    fn env_of(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let m: HashMap<String, String> = pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
        move |k| m.get(k).cloned()
    }

    fn fs_of(files: &[&Path]) -> impl Fn(&Path) -> bool {
        let set: HashSet<PathBuf> = files.iter().map(|p| p.to_path_buf()).collect();
        move |p| set.contains(p)
    }

    /// A person with Hermes and no `omh` gets a usable "Hermes" row; with both, the row is as it always was; with
    /// neither, it is not installed. The row never names a program to start: `launch_for("omh")` still needs `omh`.
    #[test]
    fn in_remote_mode_the_omh_row_looks_for_nothing_here_and_only_omh_runs_local_hermes() {
        let off = omh_row(false, || panic!("Hermes was looked for on this computer in remote-only mode"));
        assert_eq!((off.id, off.label, off.path, off.via), ("omh", "oh-my-hermes", None, None));
        let py = PathBuf::from("/Users/k/.hermes/hermes-agent/venv/bin/python");
        let on = omh_row(true, || (None, Some(py.clone())));
        assert_eq!((on.label, on.via), (HERMES_LABEL, Some("hermes")));
        let only: Vec<&str> = AGENTS.iter().map(|a| a.id).filter(|id| runs_local_hermes(id)).collect();
        assert_eq!(only, ["omh"]);
        for other in ["claude", "codex", "shell", "pi", "grok", "", "hermes"] {
            assert!(!runs_local_hermes(other), "{other}");
        }
    }

    #[test]
    fn the_hermes_row_without_omh_with_both_and_with_neither() {
        let omh = PathBuf::from("/Users/k/.local/bin/omh");
        let py = PathBuf::from("/Users/k/.hermes/hermes-agent/venv/bin/python");
        let only = hermes_row(None, Some(py.clone()));
        assert_eq!((only.id, only.label, only.mode, only.via), ("omh", "Hermes", Mode::Hermes, Some("hermes")));
        assert_eq!(only.path.as_deref(), Some(py.to_str().unwrap()));
        let both = hermes_row(Some(omh.clone()), Some(py));
        assert_eq!((both.label, both.via, both.path.as_deref()), ("oh-my-hermes", None, Some(omh.to_str().unwrap())));
        let neither = hermes_row(None, None);
        assert_eq!((neither.label, neither.via, neither.path), ("oh-my-hermes", None, None));
        // the shell's JSON: `via` only on the Hermes row
        assert_eq!(serde_json::to_value(&only).unwrap()["via"], "hermes");
        assert!(serde_json::to_value(&both).unwrap().get("via").is_none());
        // `omh` on a dir list is found as before; nothing named `hermes` is ever looked up as a session program
        let dirs = [PathBuf::from("/Users/k/.local/bin")];
        assert_eq!(find_in_layouts("omh", "omh", &dirs, &env_of(&[]), fs_of(&[&omh]), |p: &Path| p.to_path_buf(), Os::Unix), Some(omh));
        assert!(AGENTS.iter().all(|a| a.program != "hermes"));
    }

    #[test]
    fn allow_list_is_the_nine_built_ins_and_the_acp_list() {
        let ids: Vec<&str> = AGENTS.iter().map(|a| a.id).collect();
        assert_eq!(ids, ["claude", "codex", "omo", "dsh", "omh", "pi", "omp", "grok", "opencode"]);
        let generic: Vec<&str> = crate::acp_agents::ACP_LIST.iter().map(|e| e.agent.id).collect();
        assert_eq!(generic, ["gemini", "qwen", "kimi", "copilot", "cline", "agy"]);
        for a in AGENTS.iter().chain(crate::acp_agents::ACP_LIST.iter().map(|e| &e.agent)) {
            assert_eq!(a.id, a.program, "the id is the program name; nothing else is ever run");
            assert_eq!(agent(a.id), Some(a), "{}", a.id);
        }
        // Kilo Code is no longer offered
        assert!(agent("kilo").is_none() && chat_args("kilo").is_none());
    }

    #[test]
    fn modes_and_the_fixed_chat_arguments() {
        let modes: Vec<(&str, Mode)> = AGENTS.iter().map(|a| (a.id, a.mode)).collect();
        assert_eq!(
            modes,
            [
                ("claude", Mode::Chat),
                ("codex", Mode::Chat),
                ("omo", Mode::Chat),
                ("dsh", Mode::Chat),
                ("omh", Mode::Hermes),
                ("pi", Mode::Chat),
                ("omp", Mode::Chat),
                ("grok", Mode::Terminal),
                ("opencode", Mode::Chat)
            ]
        );
        assert_eq!(
            chat_args("claude").unwrap(),
            ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--permission-prompt-tool", "stdio", "--replay-user-messages"]
        );
        assert_eq!(chat_args("codex").unwrap(), ["app-server"]);
        assert_eq!(chat_args("pi").unwrap(), ["--mode", "rpc"]);
        assert_eq!(chat_args("omp").unwrap(), ["--mode", "rpc"]);
        assert_eq!(chat_args("omo").unwrap(), ["--mode", "rpc"]);
        assert_eq!(chat_args("opencode").unwrap(), ["acp"]);
        // the generic ACP agents: the list drives both the allow-list row and the one argument that starts its ACP
        // server, as 0.2.8 had them (Gemini's `--experimental-acp` is deprecated)
        for (id, arg) in [("gemini", "--acp"), ("qwen", "--acp"), ("kimi", "acp"), ("copilot", "--acp"), ("cline", "--acp"), ("agy", "acp")] {
            let e = crate::acp_agents::entry(id).unwrap();
            assert_eq!(chat_args(id).unwrap(), [arg], "{id}");
            assert_eq!(chat_args(id).unwrap(), e.args, "{id}");
            assert_eq!(agent(id).map(|a| (a.label, a.mode)), Some((e.agent.label, Mode::Chat)), "{id}");
        }
        // DSH's chat takes its arguments per message (dsh_turn_args), not here; Kilo Code is gone
        for none in ["omh", "grok", "dsh", "sh", "", "claude -p", "kilo"] {
            assert!(chat_args(none).is_none(), "{none}");
        }
        let p = Path::new("/h/.omher/dsh/headless.patch.yml");
        assert_eq!(dsh_turn_args(p, None).unwrap(), ["--profile", "headless", "--patch", "/h/.omher/dsh/headless.patch.yml", "--json", "-"].map(OsString::from));
        let sid = "session-8c11e2bc-9f55-4bcb-a597-19ea472184e8";
        assert_eq!(
            dsh_turn_args(p, Some(sid)).unwrap(),
            ["--profile", "headless", "--patch", "/h/.omher/dsh/headless.patch.yml", "--json", "--session-id", sid, "-"].map(OsString::from)
        );
        for bad in ["", "8c11e2bc-9f55-4bcb-a597-19ea472184e8", "session-x", "session-8c11e2bc-9f55-4bcb-a597-19ea472184e8 --approval-policy", "--from-default-profile"] {
            assert!(dsh_turn_args(p, Some(bad)).is_err(), "{bad:?}");
        }
        // no turn argument widens permissions, names another profile or touches the harness's own setup
        for a in dsh_turn_args(p, Some(sid)).unwrap() {
            let a = a.to_string_lossy();
            assert!(!a.contains("permission") && !a.contains("approval") && !a.contains("plugin") && !a.contains("default-profile"), "{a}");
        }
        // no allow-listed argument can run a shell, skip permissions or load extra config
        for a in AGENTS.iter().chain(crate::acp_agents::ACP_LIST.iter().map(|e| &e.agent)).filter_map(|a| chat_args(a.id)).flatten() {
            assert!(!a.contains("dangerously") && !a.contains("bypass") && !a.contains("config") && !a.contains("mcp"), "{a}");
        }
    }

    #[test]
    fn resume_takes_only_a_claude_uuid() {
        let id = "eee5079a-c52e-4526-b633-f3d8cb7d6394";
        assert_eq!(resume_args("claude", id).unwrap(), [OsString::from("--resume"), OsString::from(id)]);
        for bad in ["", "x", "--dangerously-skip-permissions", "eee5079a-c52e-4526-b633-f3d8cb7d639", "eee5079a-c52e-4526-b633-f3d8cb7d6394 --x", "../eee5079a-c52e-4526-b633-f3d8cb7d6394", "eee5079a_c52e_4526_b633_f3d8cb7d6394"] {
            assert!(resume_args("claude", bad).is_err(), "{bad:?}");
        }
        assert!(resume_args("codex", id).is_err());
        // OmO continues with --session, only with a UUID
        assert_eq!(resume_args("omo", id).unwrap(), [OsString::from("--session"), OsString::from(id)]);
        // DSH continues DeepSeek Harness's own `session-<uuid>` with --session-id; a bare UUID (a 0.2.4 deepseek-bot
        // conversation id) is refused
        let sid = format!("session-{id}");
        assert_eq!(resume_args("dsh", &sid).unwrap(), [OsString::from("--session-id"), OsString::from(&sid)]);
        assert!(resume_args("dsh", id).is_err());
        for agent in ["omo", "dsh"] {
            for bad in ["", "default", "--yolo", "eee5079a-c52e-4526-b633-f3d8cb7d6394 --x", "../x"] {
                assert!(resume_args(agent, bad).is_err(), "{agent} {bad:?}");
            }
        }
        // OpenCode continues over its protocol (session/resume), never by an argument
        for agent in ["pi", "omp", "grok", "omh", "opencode", "kilo", "gemini", "qwen", "kimi", "copilot", "cline", "agy"] {
            assert!(resume_args(agent, id).is_err(), "{agent}");
        }
        let s = Sessions::default();
        assert!(s.start_agent("claude", &std::env::temp_dir(), None, Some("--yolo"), None, &[], false, 80, 24, |_| {}).is_err());
        assert_eq!(s.count(), 0);
    }

    /// The DeepSeek Harness CLI is found where the harness installs it, never as "the first `dsh` on PATH":
    /// deepseek-bot's launcher in ~/.local/bin, first on PATH, is skipped.
    #[test]
    fn dsh_is_deepseek_harness_not_the_first_dsh_on_path() {
        let env = env_of(&[("PATH", "/Users/k/.local/bin:/usr/bin"), ("HOME", "/Users/k")]);
        let dirs = search_dirs(&env, Os::Unix);
        let bot = PathBuf::from("/Users/k/.local/bin/dsh");
        let app = PathBuf::from("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh");
        let user_app = PathBuf::from("/Users/k/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh");
        let same = |p: &Path| p.to_path_buf();
        // the plain lookup would start deepseek-bot
        assert_eq!(resolve("dsh", &dirs, fs_of(&[&bot, &app]), Os::Unix), Some(bot.clone()));
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot, &app]), same, Os::Unix), Some(app.clone()));
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot, &user_app]), same, Os::Unix), Some(user_app));
        // deepseek-bot alone: DSH is not installed
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot]), same, Os::Unix), None);
        // the app's "Manage dsh Command" link in /usr/local/bin and the npm package count, by where they lead
        let link = PathBuf::from("/usr/local/bin/dsh");
        let to_app = |p: &Path| if p == link { app.clone() } else { p.to_path_buf() };
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot, &link]), to_app, Os::Unix), Some(link.clone()));
        let npm = PathBuf::from("/opt/homebrew/bin/dsh");
        let to_npm = |p: &Path| if p == npm { PathBuf::from("/opt/homebrew/lib/node_modules/@deepseek-ai/dsh/lib/bin.js") } else { p.to_path_buf() };
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot, &npm]), to_npm, Os::Unix), Some(npm));
        // a `dsh` that leads anywhere else is not the harness
        let other = |p: &Path| if p == link { PathBuf::from("/Users/k/Desktop/deepseek-bot/dist/tui/main.js") } else { p.to_path_buf() };
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot, &link]), other, Os::Unix), None);
        // Linux: npm only (no app folder)
        let lin = env_of(&[("PATH", "/home/k/.local/bin:/home/k/.npm-global/bin"), ("HOME", "/home/k")]);
        let ldirs = search_dirs(&lin, Os::Unix);
        let lnpm = PathBuf::from("/home/k/.npm-global/bin/dsh");
        let lbot = PathBuf::from("/home/k/.local/bin/dsh");
        let to_lnpm = |p: &Path| if p == lnpm { PathBuf::from("/home/k/.npm-global/lib/node_modules/@deepseek-ai/dsh/lib/bin.js") } else { p.to_path_buf() };
        assert_eq!(dsh_harness(&lin, &ldirs, fs_of(&[&lbot, &lnpm]), to_lnpm, Os::Unix), Some(lnpm));
    }

    #[test]
    fn dsh_on_windows_is_the_app_cli_or_the_npm_shim() {
        let env = env_of(&[("PATH", r"C:\Users\k\.local\bin;C:\Users\k\AppData\Roaming\npm"), ("LOCALAPPDATA", r"C:\Users\k\AppData\Local"), ("APPDATA", r"C:\Users\k\AppData\Roaming"), ("USERPROFILE", r"C:\Users\k")]);
        let dirs = search_dirs(&env, Os::Windows);
        let app = dsh_app_clis(&env, Os::Windows);
        assert_eq!(app, [Path::new(r"C:\Users\k\AppData\Local").join("Programs").join("DeepSeek Harness").join("resources").join("runtime").join("cli").join("bin").join("dsh.cmd")]);
        let same = |p: &Path| p.to_path_buf();
        let bot = Path::new(r"C:\Users\k\.local\bin").join("dsh.cmd");
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot, &app[0]]), same, Os::Windows), Some(app[0].clone()));
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot]), same, Os::Windows), None);
        // the npm shim counts when @deepseek-ai/dsh sits next to it
        let npm_dir = Path::new(r"C:\Users\k\AppData\Roaming\npm");
        let shim = npm_dir.join("dsh.cmd");
        let pkg = npm_dir.join("node_modules").join("@deepseek-ai").join("dsh").join("package.json");
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot, &shim, &pkg]), same, Os::Windows), Some(shim.clone()));
        assert_eq!(dsh_harness(&env, &dirs, fs_of(&[&bot, &shim]), same, Os::Windows), None);
        // and DeepSeek Harness never opens in a terminal session
        let s = Sessions::default();
        assert!(s.start_agent("dsh", &std::env::temp_dir(), None, None, None, &[], false, 80, 24, |_| {}).is_err());
        assert_eq!(s.count(), 0);
    }

    #[test]
    fn refuses_anything_not_on_the_allow_list() {
        assert!(agent("claude").is_some());
        for bad in ["", "sh", "bash", "/bin/sh", "claude --dangerously-skip-permissions", "claude;rm -rf ~", "CLAUDE", " claude", "../claude", "codex.cmd", "kilo", "gemini --acp"] {
            assert!(agent(bad).is_none(), "{bad:?} must be refused");
            assert!(launch_for(bad).is_err(), "{bad:?} must not launch");
        }
    }

    /// A New session may open any agent as its terminal (the person picks Chat or Terminal), so `start_agent` takes
    #[test]
    fn terminal_args_take_only_a_checked_id_each_agent_starts_or_continues_with() {
        let id = "0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f70";
        let x = "01a1d060-4ab7-72b2-b02b-1dbee1d5f52c";
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        assert_eq!(terminal_args("claude", None, None).unwrap(), Vec::<OsString>::new());
        assert_eq!(terminal_args("claude", Some(id), None).unwrap(), os(&["--session-id", id]));
        assert_eq!(terminal_args("claude", None, Some(id)).unwrap(), os(&["--resume", id]));
        assert_eq!(terminal_args("codex", None, Some(x)).unwrap(), os(&["resume", x]));
        assert_eq!(terminal_args("agy", None, Some(id)).unwrap(), os(&["--conversation", id]));
        assert_eq!(terminal_args("omo", None, Some(id)).unwrap(), os(&["--session", id]));
        // Gemini CLI, Qwen Code and Grok start under an id omher made and continue it with --resume; Copilot CLI and
        // pi open (or create) it by the same --session-id
        for agent in ["gemini", "qwen", "grok"] {
            assert_eq!(terminal_args(agent, Some(id), None).unwrap(), os(&["--session-id", id]), "{agent}");
            assert_eq!(terminal_args(agent, None, Some(id)).unwrap(), os(&["--resume", id]), "{agent}");
        }
        for agent in ["copilot", "pi"] {
            assert_eq!(terminal_args(agent, Some(id), None).unwrap(), os(&["--session-id", id]), "{agent}");
            assert!(terminal_args(agent, None, Some(id)).is_err(), "{agent}");
        }
        // never both, and a new id only for those six
        for agent in TERM_GIVES_ID {
            assert!(terminal_args(agent, Some(id), Some(id)).is_err(), "{agent}");
        }
        for agent in ["codex", "agy", "omo", "omp", "omh", "opencode", "kimi", "cline", "dsh", "shell", "kilo", ""] {
            assert!(terminal_args(agent, Some(id), None).is_err(), "{agent}");
        }
        // no conversation to continue by an argument: OpenCode, Kimi Code, Cline and oh-my-pi take an id omher can
        // neither give nor learn, and the rest have none
        for agent in ["omp", "omh", "opencode", "kimi", "cline", "dsh", "shell", "kilo", "copilot", "pi", ""] {
            assert!(terminal_args(agent, None, Some(id)).is_err(), "{agent}");
        }
        for bad in ["", "--yolo", "-c", "x", "0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f7", "0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f70 --yolo", "../0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f70", "0e2c5a8e6c1b4f7e9a3d2b1c4d5e6f70", "--resume=0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f70", "0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f7g"] {
            for agent in TERM_GIVES_ID {
                assert!(terminal_args(agent, Some(bad), None).is_err(), "{agent} {bad:?}");
            }
            for agent in ["claude", "codex", "agy", "omo", "gemini", "qwen", "grok"] {
                assert!(terminal_args(agent, None, Some(bad)).is_err(), "{agent} {bad:?}");
            }
        }
        let s = Sessions::default();
        assert!(s.start_agent("claude", &std::env::temp_dir(), Some("--dangerously-skip-permissions"), None, None, &[], false, 80, 24, |_| {}).is_err());
        assert!(s.start_agent("codex", &std::env::temp_dir(), None, Some("--yolo"), None, &[], false, 80, 24, |_| {}).is_err());
        assert_eq!(s.count(), 0);
    }

    /// An oh-my-hermes terminal and a TERMINALS Shell row get their row's link id as `OMHER_TERMINAL_LINK` (OMH reopens
    /// the session it dropped in this terminal); no other agent gets it, and a link that is not 10 lowercase base32
    /// characters is refused.
    #[test]
    fn terminal_env_gives_only_omh_and_a_shell_row_their_checked_link_id() {
        assert_eq!(terminal_env("omh", None).unwrap(), Vec::<(String, String)>::new());
        assert_eq!(terminal_env("claude", None).unwrap(), Vec::<(String, String)>::new());
        assert_eq!(terminal_env("omh", Some("abcdefgh23")).unwrap(), vec![("OMHER_TERMINAL_LINK".to_string(), "abcdefgh23".to_string())]);
        // a TERMINALS Shell row too: the person may type `omh` in it
        assert_eq!(terminal_env("shell", Some("abcdefgh23")).unwrap(), vec![("OMHER_TERMINAL_LINK".to_string(), "abcdefgh23".to_string())]);
        assert_eq!(terminal_env("shell", None).unwrap(), Vec::<(String, String)>::new());
        for agent in ["claude", "codex", "omo", "dsh", "pi", "omp", "grok", "opencode", "gemini", "Shell", "bash"] {
            assert!(terminal_env(agent, Some("abcdefgh23")).is_err(), "{agent}");
        }
        for bad in ["", "abcdefgh2", "abcdefgh234", "ABCDEFGH23", "abcdefgh18", "abcdefgh2 ", "abc/efgh23", "abcdefgh2\n", "abcdéfgh23"] {
            assert!(terminal_env("omh", Some(bad)).is_err(), "{bad:?}");
            assert!(terminal_env("shell", Some(bad)).is_err(), "{bad:?}");
        }
        // refused before a program is looked up or a process exists
        let s = Sessions::default();
        let tmp = std::env::temp_dir();
        assert_eq!(s.start_agent("claude", &tmp, None, None, Some("abcdefgh23"), &[], false, 80, 24, |_| {}).unwrap_err(), "claude sessions are not given a terminal link");
        assert_eq!(s.start_agent("omh", &tmp, None, None, Some("NOT-A-LINK"), &[], false, 80, 24, |_| {}).unwrap_err(), "not a terminal link id");
        assert_eq!(s.count(), 0);
    }

    /// A terminal says it is omher and which omher, so a TUI asks for kitty placeholders only from one that paints them.
    #[test]
    fn a_terminal_names_omher_and_its_version() {
        let cmd = command_for(vec![OsString::from("/x/omh")], &std::env::temp_dir(), None, &[]);
        let env: Vec<(String, String)> = cmd.iter_extra_env_as_str().map(|(k, v)| (k.to_string(), v.to_string())).collect();
        assert!(env.contains(&("TERM_PROGRAM".to_string(), "omher".to_string())));
        assert!(env.contains(&("TERM_PROGRAM_VERSION".to_string(), env!("CARGO_PKG_VERSION").to_string())));
    }

    /// The link variable is added beside the account's and the terminal's own, and nothing else changes.
    #[test]
    fn the_link_is_the_one_variable_an_omh_terminal_adds() {
        let cwd = std::env::temp_dir();
        let argv = || vec![OsString::from("/x/omh")];
        let extra = |cmd: &CommandBuilder| -> Vec<(String, String)> {
            cmd.iter_extra_env_as_str().map(|(k, v)| (k.to_string(), v.to_string())).collect()
        };
        let base = extra(&command_for(argv(), &cwd, None, &[]));
        let cmd = command_for(argv(), &cwd, None, &terminal_env("omh", Some("q2w3e4r5t6")).unwrap());
        let mut added: Vec<_> = extra(&cmd).into_iter().filter(|p| !base.contains(p)).collect();
        added.sort();
        assert_eq!(added, vec![("OMHER_TERMINAL_LINK".to_string(), "q2w3e4r5t6".to_string())]);
        assert_eq!(cmd.get_argv(), &argv(), "the link changes no argument");
    }

    /// every allow-listed id except `dsh` (DeepSeek Harness ships no terminal profile). The folder is relative, so
    /// `spawn` refuses it after the program is resolved and no process ever starts, installed or not.
    #[test]
    fn start_agent_accepts_every_allow_listed_agent_for_a_terminal_except_dsh() {
        let s = Sessions::default();
        for a in AGENTS.iter().chain(crate::acp_agents::ACP_LIST.iter().map(|e| &e.agent)) {
            let err = s.start_agent(a.id, Path::new("relative/dir"), None, None, None, &[], false, 80, 24, |_| {}).unwrap_err();
            if a.id == "dsh" {
                assert!(err.contains("no terminal view"), "{err}");
            } else {
                assert!(!err.contains("unknown agent") && !err.contains("no terminal view"), "{}: {err}", a.id);
                assert!(err.contains("not installed") || err.contains("not a folder"), "{}: {err}", a.id);
            }
        }
        assert_eq!(s.count(), 0);
    }

    #[test]
    fn start_agent_refuses_an_unknown_id_before_any_process() {
        let s = Sessions::default();
        let tmp = std::env::temp_dir();
        for bad in ["/bin/sh", "kilo"] {
            let err = s.start_agent(bad, &tmp, None, None, None, &[], false, 80, 24, |_| {}).unwrap_err();
            assert_eq!(err, format!("unknown agent \"{bad}\""));
        }
        assert_eq!(s.count(), 0);
    }

    #[test]
    fn unix_dirs_are_path_then_install_folders_without_duplicates() {
        let env = env_of(&[("PATH", "/usr/bin:/bin:/opt/homebrew/bin"), ("HOME", "/Users/k")]);
        let dirs = search_dirs(&env, Os::Unix);
        assert_eq!(dirs[0], PathBuf::from("/usr/bin"));
        assert!(dirs.contains(&PathBuf::from("/Users/k/.local/bin")));
        assert!(dirs.contains(&PathBuf::from("/usr/local/bin")));
        assert_eq!(dirs.iter().filter(|d| **d == PathBuf::from("/opt/homebrew/bin")).count(), 1);
        // the folders Grok's and pi's official installers use, which only a shell rc file puts on PATH
        assert!(dirs.contains(&PathBuf::from("/Users/k/.grok/bin")));
        assert!(dirs.contains(&PathBuf::from("/Users/k/.pi/agent/bin")));
        let grok = PathBuf::from("/Users/k/.grok/bin/grok");
        let pi = PathBuf::from("/Users/k/.pi/agent/bin/pi");
        let short = env_of(&[("PATH", "/usr/bin:/bin"), ("HOME", "/Users/k")]);
        let sdirs = search_dirs(&short, Os::Unix);
        assert_eq!(resolve("grok", &sdirs, fs_of(&[&grok]), Os::Unix), Some(grok));
        assert_eq!(resolve("pi", &sdirs, fs_of(&[&pi]), Os::Unix), Some(pi));
        let win = env_of(&[("USERPROFILE", r"C:\Users\k")]);
        let wdirs = search_dirs(&win, Os::Windows);
        assert!(wdirs.contains(&Path::new(r"C:\Users\k").join(".grok").join("bin")));
        assert!(wdirs.contains(&Path::new(r"C:\Users\k").join(".pi").join("agent").join("bin")));
    }

    /// Antigravity's official installers: install.sh copies one native `agy` (no link, no package) into
    /// `~/.local/bin` (seen with 1.5.16), install.ps1 copies `agy.exe` into `%LOCALAPPDATA%\agy\bin` and puts that on
    /// the user PATH only for shells started later, so a Dock- or Start-menu-started omher finds it in either place
    /// with a bare PATH.
    #[test]
    fn antigravity_is_found_where_its_installers_put_agy() {
        let agy = crate::acp_agents::entry("agy").unwrap();
        assert_eq!((agy.agent.program, agy.args), ("agy", &["acp"][..]));
        let mac = PathBuf::from("/Users/k/.local/bin/agy");
        let short = env_of(&[("PATH", "/usr/bin:/bin"), ("HOME", "/Users/k")]);
        let sdirs = search_dirs(&short, Os::Unix);
        assert_eq!(resolve("agy", &sdirs, fs_of(&[&mac]), Os::Unix), Some(mac.clone()));
        assert_eq!(find_in_layouts("agy", "agy", &sdirs, &short, fs_of(&[&mac]), |p: &Path| p.to_path_buf(), Os::Unix), Some(mac));
        let win = env_of(&[("PATH", r"C:\Windows\System32"), ("USERPROFILE", r"C:\Users\k"), ("LOCALAPPDATA", r"C:\Users\k\AppData\Local")]);
        let wdirs = search_dirs(&win, Os::Windows);
        let exe = Path::new(r"C:\Users\k\AppData\Local").join("agy").join("bin").join("agy.exe");
        assert!(wdirs.contains(&Path::new(r"C:\Users\k\AppData\Local").join("agy").join("bin")));
        assert_eq!(resolve("agy", &wdirs, fs_of(&[&exe]), Os::Windows), Some(exe));
        // no layout row: nothing else is named agy, so the first `agy` found is it
        assert!(layout("agy").is_none());
    }

    /// H1: a same-named other program earlier on PATH (the QA report's shadow stubs; Homebrew's `grok` regex tool)
    /// is passed over for the agent's own install; with no install in a known layout, the first one is still found.
    #[test]
    fn agents_are_found_in_their_install_layout_not_as_the_first_same_name_on_path() {
        let env = env_of(&[("PATH", "/Users/k/shadow:/opt/homebrew/bin:/usr/bin"), ("HOME", "/Users/k")]);
        let dirs = search_dirs(&env, Os::Unix);
        // (agent, its real install as found on PATH or in an install folder, where that leads)
        let real_installs: [(&str, &str, &str); 12] = [
            ("claude", "/Users/k/.local/bin/claude", "/Users/k/.local/share/claude/versions/2.1.322"),
            ("claude", "/opt/homebrew/bin/claude", "/opt/homebrew/Caskroom/claude-code/2.1.311/claude"),
            ("codex", "/Users/k/.local/bin/codex", "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
            ("codex", "/opt/homebrew/bin/codex", "/opt/homebrew/lib/node_modules/@openai/codex/bin/codex.js"),
            ("omo", "/Users/k/.local/bin/omo", "/Users/k/.local/bin/omo"),
            ("omo", "/opt/homebrew/bin/omo", "/opt/homebrew/lib/node_modules/omo-ai/bin/omo.js"),
            ("pi", "/opt/homebrew/bin/pi", "/opt/homebrew/lib/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"),
            ("pi", "/Users/k/.local/bin/pi", "/Users/k/.pi/agent/bin/pi"),
            ("omp", "/Users/k/.bun/bin/omp", "/Users/k/.bun/install/global/node_modules/@oh-my-pi/pi-coding-agent/dist/cli.js"),
            ("omp", "/Users/k/.local/bin/omp", "/Users/k/.local/bin/omp"),
            ("grok", "/Users/k/.grok/bin/grok", "/Users/k/.grok/bin/grok-1.0.77"),
            ("grok", "/usr/local/bin/grok", "/Users/k/.grok/downloads/grok-1.0.77"),
        ];
        for (id, found, leads_to) in real_installs {
            let shadow = PathBuf::from(format!("/Users/k/shadow/{id}"));
            let found = PathBuf::from(found);
            let real = |p: &Path| if p == found { PathBuf::from(leads_to) } else { p.to_path_buf() };
            // the plain lookup starts the shadow, the layout check the agent
            assert_eq!(resolve(id, &dirs, fs_of(&[&shadow, &found]), Os::Unix), Some(shadow.clone()), "{id}");
            assert_eq!(find_in_layouts(id, id, &dirs, &env, fs_of(&[&shadow, &found]), real, Os::Unix), Some(found.clone()), "{id} {leads_to}");
            assert!(in_install_layout(id, &found, Path::new(leads_to), &env, |_| false), "{id} {leads_to}");
            assert!(!in_install_layout(id, &shadow, &shadow, &env, |_| false), "{id}");
            // only the shadow: still found (a real install in a layout the table does not know never reads "Not installed")
            assert_eq!(find_in_layouts(id, id, &dirs, &env, fs_of(&[&shadow]), real, Os::Unix), Some(shadow.clone()), "{id}");
        }
        // Homebrew's `grok` (jordansissel/grok, a regex tool) is not Grok
        let brew = PathBuf::from("/opt/homebrew/bin/grok");
        assert!(!in_install_layout("grok", &brew, Path::new("/opt/homebrew/Cellar/grok/0.9.2/bin/grok"), &env, |_| false));
        // another agent's package is not this one: oh-my-pi's npm package is not pi
        assert!(!in_install_layout("pi", &brew, Path::new("/x/node_modules/@oh-my-pi/pi-coding-agent/dist/cli.js"), &env, |_| false));
        // a standalone installer's folder counts only for the program itself, not for anything below it
        assert!(!in_install_layout("omo", &brew, Path::new("/Users/k/.local/bin/x/omo"), &env, |_| false));
        // oh-my-hermes has no row: found as before
        let omh = PathBuf::from("/Users/k/shadow/omh");
        assert_eq!(find_in_layouts("omh", "omh", &dirs, &env, fs_of(&[&omh]), |p: &Path| p.to_path_buf(), Os::Unix), Some(omh));
    }

    #[test]
    fn windows_agents_are_found_in_their_install_layout() {
        let env = env_of(&[
            ("PATH", r"C:\tools;C:\Users\k\AppData\Roaming\npm"),
            ("APPDATA", r"C:\Users\k\AppData\Roaming"),
            ("USERPROFILE", r"C:\Users\k"),
            ("LOCALAPPDATA", r"C:\Users\k\AppData\Local"),
        ]);
        let same = |p: &Path| p.to_path_buf();
        let npm = Path::new(r"C:\Users\k\AppData\Roaming\npm");
        // an npm shim counts when its package sits beside it
        let shim = npm.join("codex.cmd");
        let pkg = npm.join("node_modules").join("@openai").join("codex").join("package.json");
        assert!(in_install_layout("codex", &shim, &shim, &env, fs_of(&[&pkg])));
        assert!(!in_install_layout("codex", &shim, &shim, &env, fs_of(&[])));
        // the official installers' own folders
        for (id, path) in [
            ("grok", r"C:\Users\k\.grok\bin\grok.exe"),
            ("pi", r"C:\Users\k\.pi\agent\bin\pi.cmd"),
            ("omp", r"C:\Users\k\AppData\Local\omp\omp.exe"),
            ("omo", r"C:\Users\k\.local\bin\omo.exe"),
            ("claude", r"C:\Users\k\.local\bin\claude.exe"),
        ] {
            assert!(in_install_layout(id, Path::new(path), Path::new(path), &env, fs_of(&[])), "{path}");
        }
        let dirs = search_dirs(&env, Os::Windows);
        let shadow = Path::new(r"C:\tools").join("grok.exe");
        let grok = Path::new(r"C:\Users\k").join(".grok").join("bin").join("grok.exe");
        assert_eq!(find_in_layouts("grok", "grok", &dirs, &env, fs_of(&[&shadow, &grok]), same, Os::Windows), Some(grok));
    }

    /// The install line omher names when a program does not look like the agent is the one the menu shows.
    #[test]
    fn layout_install_lines_are_the_menus() {
        let ts = std::fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("../src/sessions/agents.ts")).unwrap();
        for l in &LAYOUTS {
            assert!(ts.contains(&format!("  {}: \"{}\",", l.id, l.install)), "{} {}", l.id, l.install);
            assert!(agent(l.id).is_some_and(|a| a.mode == Mode::Chat || a.mode == Mode::Terminal), "{}", l.id);
        }
        assert!(layout("dsh").is_none() && layout("omh").is_none());
    }

    #[test]
    fn unix_dirs_end_with_the_cli_folders_inside_app_bundles() {
        let env = env_of(&[("PATH", "/usr/bin:/Applications/Codex.app/Contents/Resources/codex-cli/bin"), ("HOME", "/Users/k")]);
        let dirs = search_dirs(&env, Os::Unix);
        assert_eq!(dirs[..2], [PathBuf::from("/usr/bin"), PathBuf::from("/Applications/Codex.app/Contents/Resources/codex-cli/bin")]);
        // the PATH copy is kept where PATH put it, not repeated in the tail
        assert_eq!(
            dirs[dirs.len() - 3..],
            [
                PathBuf::from("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin"),
                PathBuf::from("/Users/k/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin"),
                PathBuf::from("/Users/k/Applications/Codex.app/Contents/Resources/codex-cli/bin"),
            ]
        );
        let unique: HashSet<&PathBuf> = dirs.iter().collect();
        assert_eq!(unique.len(), dirs.len());
        // a real install wins over the ChatGPT app's copy; the copy is found when it is the only one
        let bundled = PathBuf::from("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex");
        let npm = PathBuf::from("/opt/homebrew/bin/codex");
        assert_eq!(resolve("codex", &dirs, &fs_of(&[&bundled, &npm]), Os::Unix), Some(npm));
        assert_eq!(resolve("codex", &dirs, &fs_of(&[&bundled]), Os::Unix), Some(bundled));
        let home_only = env_of(&[("HOME", "/Users/k"), ("USERPROFILE", "C:/Users/k")]);
        assert!(!search_dirs(&home_only, Os::Windows).iter().any(|d| d.to_string_lossy().contains(".app")));
    }

    #[test]
    fn finds_claude_in_local_bin_when_the_app_path_is_short() {
        // A Dock-started app sees PATH=/usr/bin:/bin; Claude Code's installer puts it in ~/.local/bin.
        let env = env_of(&[("PATH", "/usr/bin:/bin"), ("HOME", "/Users/k")]);
        let dirs = search_dirs(&env, Os::Unix);
        let claude = PathBuf::from("/Users/k/.local/bin/claude");
        let codex = PathBuf::from("/opt/homebrew/bin/codex");
        let fs = fs_of(&[&claude, &codex]);
        assert_eq!(resolve("claude", &dirs, &fs, Os::Unix), Some(claude.clone()));
        assert_eq!(resolve("codex", &dirs, &fs, Os::Unix), Some(codex));
        assert_eq!(resolve("pi", &dirs, &fs, Os::Unix), None);
        assert_eq!(argv_for(&claude, Os::Unix).unwrap(), vec![OsString::from(claude.as_os_str())]);
    }

    #[test]
    fn windows_finds_npm_shims_and_runs_them_through_cmd() {
        let env = env_of(&[
            ("PATH", "C:/Windows/System32;C:/Program Files/nodejs"),
            ("APPDATA", "C:/Users/k/AppData/Roaming"),
            ("USERPROFILE", "C:/Users/k"),
        ]);
        let dirs = search_dirs(&env, Os::Windows);
        assert!(dirs.contains(&PathBuf::from("C:/Users/k/AppData/Roaming").join("npm")));
        let shim = PathBuf::from("C:/Users/k/AppData/Roaming").join("npm").join("codex.cmd");
        let script = PathBuf::from("C:/Users/k/AppData/Roaming").join("npm").join("codex");
        let exe = PathBuf::from("C:/Users/k").join(".local").join("bin").join("claude.exe");
        let fs = fs_of(&[&shim, &script, &exe]);
        // never the extension-less shell script npm also writes
        assert_eq!(resolve("codex", &dirs, &fs, Os::Windows), Some(shim.clone()));
        assert_eq!(resolve("claude", &dirs, &fs, Os::Windows), Some(exe.clone()));
        assert_eq!(argv_for(&shim, Os::Windows).unwrap(), vec![OsString::from("cmd.exe"), OsString::from("/c"), shim.into_os_string()]);
        assert_eq!(argv_for(&exe, Os::Windows).unwrap(), vec![exe.into_os_string()]);
        assert_eq!(file_names("omp", Os::Windows), ["omp.exe", "omp.cmd", "omp.bat"]);
    }

    #[test]
    fn windows_shim_paths_are_escaped_for_cmd() {
        // no whitespace: reaches cmd unquoted, so cmd's operators get a ^
        assert_eq!(cmd_path_arg(r"C:\Users\A&B\npm\codex.cmd").unwrap(), r"C:\Users\A^&B\npm\codex.cmd");
        assert_eq!(cmd_path_arg(r"C:\x^y\a|b\(1)\<c>@\codex.cmd").unwrap(), r"C:\x^^y\a^|b\^(1^)\^<c^>^@\codex.cmd");
        assert_eq!(cmd_path_arg(r"C:\Users\k\AppData\Roaming\npm\codex.cmd").unwrap(), r"C:\Users\k\AppData\Roaming\npm\codex.cmd");
        // whitespace only: quoted by the PTY layer, and cmd keeps those quotes
        assert_eq!(cmd_path_arg(r"C:\Users\Demo User\npm\codex.cmd").unwrap(), r"C:\Users\Demo User\npm\codex.cmd");
        // whitespace plus an operator, or %: cmd would split it, so refuse
        for bad in [r"C:\Users\A & B\npm\codex.cmd", r"C:\Program Files (x86)\npm\codex.cmd", r"C:\%PATH%\codex.cmd", r"C:\a\b%c\codex.cmd"] {
            assert!(cmd_path_arg(bad).is_err(), "{bad}");
        }
        let shim = PathBuf::from(r"C:\Users\A&B\npm\codex.cmd");
        assert_eq!(argv_for(&shim, Os::Windows).unwrap()[2], OsString::from(r"C:\Users\A^&B\npm\codex.cmd"));
        assert!(argv_for(Path::new(r"C:\A & B\codex.bat"), Os::Windows).is_err());
        // an .exe never goes through cmd, so its path is left alone
        let exe = PathBuf::from(r"C:\A & B\claude.exe");
        assert_eq!(argv_for(&exe, Os::Windows).unwrap(), vec![exe.into_os_string()]);
    }

    #[test]
    fn coalesce_merges_reads_up_to_the_size_cap() {
        let (tx, rx) = mpsc::channel();
        for _ in 0..200 {
            tx.send(vec![b'a'; 1024]).unwrap();
        }
        drop(tx);
        let mut out = Vec::new();
        coalesce(rx, 64 * 1024, Duration::from_secs(5), |b| out.push(b.len()));
        assert_eq!(out.iter().sum::<usize>(), 200 * 1024);
        assert_eq!(out, [64 * 1024, 64 * 1024, 64 * 1024, 8 * 1024]);
    }

    #[test]
    fn coalesce_sends_a_lone_keystroke_after_the_window() {
        let (tx, rx) = mpsc::channel();
        let (got_tx, got) = mpsc::channel();
        let t = thread::spawn(move || coalesce(rx, 64 * 1024, Duration::from_millis(4), |b| got_tx.send((b, Instant::now())).unwrap()));
        let sent = Instant::now();
        tx.send(b"k".to_vec()).unwrap();
        let (b, at) = got.recv_timeout(Duration::from_secs(2)).expect("a lone chunk must not wait for more");
        assert_eq!(b, b"k");
        assert!(at - sent < Duration::from_millis(100), "{:?}", at - sent);
        drop(tx);
        t.join().unwrap();
    }

    #[test]
    fn the_pipe_merges_reads_up_to_the_size_cap() {
        let pipe = Arc::new(Pipe::new(64 * 1024));
        let p = pipe.clone();
        let t = thread::spawn(move || {
            for _ in 0..200 {
                assert!(p.push(&[b'a'; 1024]));
            }
            p.end();
        });
        let mut out = Vec::new();
        while let Some(b) = pipe.take(Duration::from_secs(5)) {
            out.push(b.len());
        }
        t.join().unwrap();
        assert_eq!(out.iter().sum::<usize>(), 200 * 1024);
        assert_eq!(out, [64 * 1024, 64 * 1024, 64 * 1024, 8 * 1024]);
    }

    #[test]
    fn the_pipe_releases_a_flood_buffer_before_idle_or_a_small_echo() {
        let pipe = Pipe::new(COALESCE_BYTES);
        for _ in 0..3 {
            assert!(pipe.push(&vec![b'f'; COALESCE_BYTES]));
            assert_eq!(pipe.take(Duration::ZERO).unwrap().len(), COALESCE_BYTES);
            assert_eq!(pipe.state.lock().unwrap().buf.capacity(), 0, "an idle terminal held the last batch's allocation");
        }
        pipe.note_input(1);
        assert!(pipe.push(b"k"));
        let key = pipe.take(Duration::ZERO).unwrap();
        assert_eq!(key, b"k");
        assert!(key.capacity() <= ECHO_BYTES, "one byte kept the flood's capacity");
    }

    #[test]
    fn the_pipe_recognizes_a_flood_split_into_small_reads() {
        let pipe = Pipe::new(COALESCE_BYTES);
        let data = vec![b'f'; COALESCE_BYTES];
        assert!(pipe.push(&data));
        assert_eq!(pipe.take(Duration::ZERO).unwrap(), data);
        assert!(pipe.push(&data[..ECHO_BYTES]));
        assert!(pipe.state.lock().unwrap().buf.capacity() <= ECHO_BYTES);
        assert!(pipe.push(&data[ECHO_BYTES..2 * ECHO_BYTES]));
        assert_eq!(pipe.state.lock().unwrap().buf.capacity(), COALESCE_BYTES, "lost the flood sizing hint");
        assert!(pipe.push(&data[2 * ECHO_BYTES..]));
        assert_eq!(pipe.take(Duration::ZERO).unwrap(), data);
    }

    #[test]
    fn the_pipe_keeps_uneven_reads_within_its_allocation_cap() {
        let pipe = Pipe::new(COALESCE_BYTES);
        let data = vec![b'x'; COALESCE_BYTES];
        for read in data.chunks(9 * 1024) {
            assert!(pipe.push(read));
        }
        let batch = pipe.take(Duration::ZERO).unwrap();
        assert_eq!(batch, data);
        assert!(batch.capacity() <= COALESCE_BYTES, "allocated {} bytes", batch.capacity());
    }

    #[test]
    fn the_pipe_flushes_one_small_reply_without_waiting_for_a_batch() {
        let pipe = Arc::new(Pipe::new(COALESCE_BYTES));
        let p = pipe.clone();
        let (tx, rx) = mpsc::channel();
        let t = thread::spawn(move || tx.send(p.take(Duration::from_secs(10))).unwrap());
        // Keep this independent of how soon the test runner schedules the consumer.
        pipe.state.lock().unwrap().echo_until = Some(Instant::now() + Duration::from_secs(10));
        assert!(pipe.push("한".as_bytes()));
        let result = rx.recv_timeout(Duration::from_secs(2));
        pipe.end();
        t.join().unwrap();
        assert_eq!(result.unwrap().unwrap(), "한".as_bytes());
        assert!(pipe.state.lock().unwrap().echo_until.is_none());
    }

    #[test]
    fn echo_hints_expire_and_do_not_split_pastes_or_batches() {
        let pipe = Pipe::new(COALESCE_BYTES);
        let hint = |now| pipe.state.lock().unwrap().take_echo_hint(now);
        let now = Instant::now();
        pipe.note_input(3);
        assert!(pipe.push("한".as_bytes()));
        assert!(hint(now));
        assert!(!hint(now), "only one message is expedited");
        assert!(pipe.take(Duration::ZERO).is_some());
        pipe.note_input(1);
        let expired = Instant::now() + ECHO_MAX_AGE + Duration::from_secs(1);
        assert!(!hint(expired));
        pipe.note_input(1);
        pipe.note_input(ECHO_BYTES + 1);
        assert!(!hint(Instant::now()), "a paste supersedes the last key");

        pipe.note_input(1);
        assert!(pipe.push(&[0; ECHO_BYTES + 1]));
        assert!(!hint(Instant::now()), "large replies still batch");
        assert!(pipe.state.lock().unwrap().echo_until.is_none());
        assert!(pipe.take(Duration::ZERO).is_some());
        assert!(pipe.push(b"existing output"));
        pipe.note_input(1);
        assert!(!hint(Instant::now()), "an active batch keeps its window");
    }

    #[test]
    fn the_pipe_hands_on_a_lone_keystroke_after_the_window() {
        let pipe = Arc::new(Pipe::new(COALESCE_BYTES));
        let (got_tx, got) = mpsc::channel();
        let p = pipe.clone();
        let t = thread::spawn(move || {
            while let Some(b) = p.take(COALESCE_WINDOW) {
                got_tx.send((b, Instant::now())).unwrap();
            }
        });
        let sent = Instant::now();
        assert!(pipe.push(b"k"));
        let (b, at) = got.recv_timeout(Duration::from_secs(2)).expect("a lone chunk must not wait for more");
        assert_eq!(b, b"k");
        assert!(at - sent < Duration::from_millis(100), "{:?}", at - sent);
        pipe.end();
        t.join().unwrap();
    }

    /// 50 MB of a counter (every 8 bytes are their own position) through the bounded pipe, pushed in reads of
    /// every size up to 16 KB while the taking side now and then falls behind: every byte arrives once and in
    /// order, and never more than the cap waits.
    #[test]
    fn the_pipe_never_drops_or_reorders_bytes() {
        use std::hash::Hasher;
        const TOTAL: usize = 50 * 1024 * 1024;
        const CAP: usize = 64 * 1024;
        let pipe = Arc::new(Pipe::new(CAP));
        let p = pipe.clone();
        let producer = thread::spawn(move || {
            let mut sent = std::collections::hash_map::DefaultHasher::new();
            let mut buf = vec![0u8; 16 * 1024];
            let (mut at, mut k) = (0usize, 0usize);
            while at < TOTAL {
                let n = (1 + (k * 7919) % buf.len()).min(TOTAL - at);
                for (i, b) in buf[..n].iter_mut().enumerate() {
                    *b = (((at + i) / 8) as u64).to_le_bytes()[(at + i) % 8];
                }
                sent.write(&buf[..n]);
                assert!(p.push(&buf[..n]));
                at += n;
                k += 1;
            }
            p.end();
            sent.finish()
        });
        let mut got = std::collections::hash_map::DefaultHasher::new();
        let (mut total, mut messages, mut full) = (0usize, 0usize, 0usize);
        while let Some(b) = pipe.take(Duration::from_micros(200)) {
            assert!(!b.is_empty() && b.len() <= CAP, "{}", b.len());
            got.write(&b);
            total += b.len();
            messages += 1;
            full += (b.len() == CAP) as usize;
            if messages % 64 == 0 {
                thread::sleep(Duration::from_millis(1)); // the producer runs into the cap and waits
            }
        }
        assert_eq!(total, TOTAL);
        assert_eq!(got.finish(), producer.join().unwrap(), "bytes were dropped, repeated or reordered");
        assert!(full > 0, "the pipe never filled, so its limit was not exercised");
    }

    #[test]
    fn a_terminal_handle_that_cannot_be_had_leaves_no_program_behind() {
        for fails in [Some("reader"), Some("writer"), None] {
            let fake = fake_pty::Fake { fails, ..Default::default() };
            let pair = PtyPair { slave: Box::new(fake.clone()), master: Box::new(fake.clone()) };
            let got = start_in(pair, |s| s.spawn_command(CommandBuilder::new("x")));
            assert_eq!(got.as_ref().err().map(|e| e.to_string()), fails.map(|f| format!("no {f}")));
            let left = fake.spawned.load(Ordering::SeqCst) - fake.waited.load(Ordering::SeqCst);
            assert_eq!(left, u32::from(got.is_ok()), "programs nobody waits for when there is no {fails:?}");
        }
    }

    /// What a session's reads do, in order: each fills the buffer or fails (none left: the end of the output). It gets
    /// the session's output and what the page has so far.
    type Step = Box<dyn FnMut(&Out, &Mutex<Vec<u8>>, &mut [u8]) -> std::io::Result<usize> + Send>;
    struct Script(Arc<Out>, Arc<Mutex<Vec<u8>>>, std::vec::IntoIter<Step>);

    impl Read for Script {
        fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
            self.2.next().map_or(Ok(0), |mut step| step(&self.0, &self.1, b))
        }
    }

    /// The output of a session whose reads are `steps`, held from the start when `held`: its reader's state and what
    /// the page gets.
    fn scripted(held: bool, steps: Vec<Step>) -> (Arc<Out>, Arc<Mutex<Vec<u8>>>) {
        let out = Out::new((FLOW_HIGH, FLOW_LOW));
        out.hold.on.store(held, Ordering::SeqCst);
        out.hold.waking.store(held, Ordering::SeqCst);
        let page = Arc::new(Mutex::new(Vec::new()));
        let to = page.clone();
        let sink: Sink = Arc::new(Mutex::new(Box::new(move |ev| {
            if let Output::Data(b) = ev {
                to.lock().unwrap().extend(b);
            }
        })));
        spawn_reader(0, Box::new(Script(out.clone(), page.clone(), steps.into_iter())), sink, out.clone(), None);
        (out, page)
    }

    /// Everything the page got, once the output has ended.
    fn all(out: &Out, page: &Mutex<Vec<u8>>) -> String {
        out.flow.drain(Duration::from_secs(5));
        assert!(out.flow.state.lock().unwrap().done, "the output never ended");
        String::from_utf8(page.lock().unwrap().clone()).unwrap()
    }

    fn put(b: &mut [u8], text: &str) -> std::io::Result<usize> {
        b[..text.len()].copy_from_slice(text.as_bytes());
        Ok(text.len())
    }

    #[test]
    fn a_hold_called_off_during_a_read_hands_on_what_it_held_before_that_read() {
        // one status report split between the two reads: it is understood only when both come in order
        const A: &str = "A\x1b]7501;state=do";
        const B: &str = "ne\x07B";
        for held in [false, true] {
            let (out, page) = scripted(held, vec![
                Box::new(|_, _, b| put(b, A)),
                Box::new(move |out, _, b| {
                    if held {
                        out.hold.call_off();
                    }
                    put(b, B)
                }),
            ]);
            assert_eq!(all(&out, &page), format!("{A}{B}"), "held: {held}");
            assert_eq!(out.osc_state.lock().unwrap().as_ref().map(|e| e.state), Some(crate::osc7501::Status::Done), "held: {held}");
        }
    }

    #[test]
    fn a_hold_called_off_with_nothing_more_to_read_still_hands_on_what_it_held_once() {
        use std::io::{Error, ErrorKind};
        // the reader is woken from a read that brings nothing: the page has it before the next read ends
        let (out, page) = scripted(true, vec![
            Box::new(|_, _, b| put(b, "A")),
            Box::new(|out, _, _| {
                out.hold.call_off();
                Err(Error::from(ErrorKind::Interrupted))
            }),
            Box::new(|_, page, b| {
                let until = Instant::now() + Duration::from_secs(5);
                while page.lock().unwrap().is_empty() && Instant::now() < until {
                    thread::sleep(Duration::from_millis(5));
                }
                let n = page.lock().unwrap().len();
                put(b, &n.to_string())
            }),
        ]);
        assert_eq!(all(&out, &page), "A1");
        // that read is the output's end, or fails
        for last in [None, Some(ErrorKind::Other)] {
            let (out, page) = scripted(true, vec![
                Box::new(|_, _, b| put(b, "A")),
                Box::new(move |out, _, _| {
                    out.hold.call_off();
                    last.map_or(Ok(0), |k| Err(Error::from(k)))
                }),
            ]);
            assert_eq!(all(&out, &page), "A", "{last:?}");
        }
        // the output ended while it was still held
        let (out, page) = scripted(true, vec![Box::new(|_, _, b| put(b, "A"))]);
        thread::sleep(Duration::from_millis(100));
        assert_eq!(page.lock().unwrap().len(), 0, "held");
        out.hold.call_off();
        assert_eq!(all(&out, &page), "A", "ended while held");
    }

    #[test]
    fn empty_env_still_has_system_folders() {
        let dirs = search_dirs(&env_of(&[]), Os::Unix);
        assert!(dirs.contains(&PathBuf::from("/opt/homebrew/bin")));
        assert!(search_dirs(&env_of(&[]), Os::Windows).is_empty());
    }

    #[cfg(unix)]
    fn collect(s: &Sessions, argv: &[&str], cols: u16, rows: u16) -> (u32, Arc<Mutex<Vec<u8>>>, Arc<Mutex<Option<Option<u32>>>>) {
        let out = Arc::new(Mutex::new(Vec::new()));
        let exit = Arc::new(Mutex::new(None));
        let (o, x) = (out.clone(), exit.clone());
        let id = s
            .spawn(argv.iter().map(OsString::from).collect(), &std::env::temp_dir().canonicalize().unwrap(), None, &[], cols, rows, move |ev| match ev {
                Output::Data(b) => o.lock().unwrap().extend(b),
                Output::Exit(c) => *x.lock().unwrap() = Some(c),
            })
            .unwrap();
        (id, out, exit)
    }

    #[cfg(unix)]
    fn wait_for(cond: impl Fn() -> bool) -> bool {
        wait_for_within(Duration::from_secs(10), cond)
    }

    #[cfg(unix)]
    fn wait_for_within(timeout: Duration, cond: impl Fn() -> bool) -> bool {
        let deadline = Instant::now() + timeout;
        while Instant::now() < deadline {
            if cond() {
                return true;
            }
            thread::sleep(Duration::from_millis(20));
        }
        false
    }

    #[cfg(unix)]
    #[test]
    fn pty_runs_in_the_folder_with_the_size_and_reports_exit() {
        let s = Sessions::default();
        let (_id, out, exit) = collect(&s, &["/bin/sh", "-c", "pwd; stty size; exit 3"], 91, 27);
        assert!(wait_for(|| exit.lock().unwrap().is_some()), "no exit");
        let text = String::from_utf8_lossy(&out.lock().unwrap()).to_string();
        assert!(text.contains("27 91"), "{text:?}");
        assert!(text.contains(&std::env::temp_dir().canonicalize().unwrap().to_string_lossy().to_string()), "{text:?}");
        assert_eq!(*exit.lock().unwrap(), Some(Some(3)));
    }

    #[cfg(unix)]
    #[test]
    fn pty_runs_the_chatgpt_apps_codex_wrapper() {
        // the layout and wrapper the ChatGPT app ships: bin/codex is a sh script that resolves its own folder
        // and execs ../CodexCLI.app/Contents/MacOS/codex with the arguments
        let root = std::env::temp_dir().canonicalize().unwrap().join(format!("omher-bundle-{}", std::process::id()));
        let bin = root.join("ChatGPT.app/Contents/Resources/codex-cli/bin");
        let real = root.join("ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS");
        std::fs::create_dir_all(&bin).unwrap();
        std::fs::create_dir_all(&real).unwrap();
        let wrapper = "#!/bin/sh\nset -eu\nentry=\"$0\"\nwhile [ -L \"$entry\" ]; do\n  parent=$(CDPATH= cd -P -- \"$(dirname -- \"$entry\")\" && pwd)\n  entry=$(readlink \"$entry\")\n  case \"$entry\" in /*) ;; *) entry=\"$parent/$entry\" ;; esac\ndone\nbin_dir=$(CDPATH= cd -P -- \"$(dirname -- \"$entry\")\" && pwd)\nexec \"$bin_dir/../CodexCLI.app/Contents/MacOS/codex\" \"$@\"\n";
        for (p, body) in [(bin.join("codex"), wrapper), (real.join("codex"), "#!/bin/sh\necho \"bundled codex $*\"\n")] {
            crate::test_program::write(&p, body);
        }
        let path = resolve("codex", &[bin.clone()], is_program_file, Os::Unix).expect("wrapper found");
        let argv = argv_for(&path, Os::Unix).unwrap();
        assert_eq!(argv, vec![OsString::from(bin.join("codex"))]);
        let s = Sessions::default();
        let (out, exit) = (Arc::new(Mutex::new(Vec::new())), Arc::new(Mutex::new(None)));
        let (o, x) = (out.clone(), exit.clone());
        let mut argv = argv;
        argv.push("--version".into());
        s.spawn(argv, &root, Some(OsString::from("/usr/bin:/bin")), &[], 80, 24, move |ev| match ev {
            Output::Data(b) => o.lock().unwrap().extend(b),
            Output::Exit(c) => *x.lock().unwrap() = Some(c),
        })
        .unwrap();
        assert!(wait_for(|| exit.lock().unwrap().is_some()), "no exit");
        let text = String::from_utf8_lossy(&out.lock().unwrap()).to_string();
        assert!(text.contains("bundled codex --version"), "{text:?}");
        assert_eq!(*exit.lock().unwrap(), Some(Some(0)));
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn typing_reaches_the_program_and_close_stops_it() {
        let s = Sessions::default();
        let (id, out, exit) = collect(&s, &["/bin/cat"], 80, 24);
        s.write(id, b"ping\r").unwrap();
        assert!(wait_for(|| String::from_utf8_lossy(&out.lock().unwrap()).matches("ping").count() >= 2), "cat did not echo");
        s.resize(id, 100, 30).unwrap();
        s.close(id);
        assert_eq!(s.count(), 0);
        assert!(wait_for(|| exit.lock().unwrap().is_some()), "close did not stop cat");
        assert!(s.write(id, b"x").is_err());
    }

    /// A folder with a fake `claude` (`#!/bin/sh` running `body`) for a session's PATH.
    #[cfg(unix)]
    fn fake_claude(tag: &str, body: &str) -> PathBuf {
        let dir = std::env::temp_dir().canonicalize().unwrap().join(format!("omher-fg-{tag}-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let p = dir.join("claude");
        crate::test_program::write(&p, format!("#!/bin/sh\n{body}\n"));
        dir
    }

    /// What a foreground watch handed on, in order.
    #[cfg(unix)]
    type FgSeen = Arc<Mutex<Vec<Option<&'static str>>>>;

    /// Start `sh -c <script>` with `dir` first on PATH and record what the foreground watch hands on.
    #[cfg(unix)]
    fn watch(s: &Arc<Sessions>, dir: Option<&Path>, script: &str) -> (u32, FgSeen, Arc<AtomicBool>) {
        let path = dir.map(|d| OsString::from(format!("{}:/usr/bin:/bin", d.display())));
        let exited = Arc::new(AtomicBool::new(false));
        let x = exited.clone();
        let argv = vec!["/bin/sh".into(), "-c".into(), script.into()];
        let id = s
            .spawn(argv, &std::env::temp_dir().canonicalize().unwrap(), path, &[], 80, 24, move |ev| {
                if let Output::Exit(_) = ev {
                    x.store(true, Ordering::SeqCst);
                }
            })
            .unwrap();
        let seen = Arc::new(Mutex::new(Vec::new()));
        let o = seen.clone();
        s.watch_foreground(id, Duration::from_millis(50), move |a, _, _| o.lock().unwrap().push(a));
        (id, seen, exited)
    }

    #[cfg(unix)]
    #[test]
    fn a_command_its_shell_runs_is_another_program_in_front_until_it_ends() {
        let s = Sessions::new();
        let argv = vec!["/bin/sh".into(), "-c".into(), "set -m; sleep 1; sleep 2".into()];
        let id = s.spawn(argv, &std::env::temp_dir().canonicalize().unwrap(), None, &[], 80, 24, |_| {}).unwrap();
        let seen = Arc::new(Mutex::new(Vec::new()));
        let o = seen.clone();
        s.watch_foreground(id, Duration::from_millis(50), move |a, other, _| o.lock().unwrap().push((a, other)));
        thread::sleep(Duration::from_millis(800));
        // a shell with job control hands the terminal to the command it runs: no agent, another program in front
        assert_eq!(seen.lock().unwrap().first(), Some(&(None, true)));
        s.close(id);
        thread::sleep(Duration::from_millis(300));
        // the watch ends handing on nothing in front
        assert_eq!(seen.lock().unwrap().last(), Some(&(None, false)));
    }

    #[cfg(unix)]
    #[test]
    fn a_plain_program_in_the_foreground_is_no_agent() {
        let s = Sessions::new();
        let (id, seen, _) = watch(&s, None, "exec sleep 3");
        thread::sleep(Duration::from_millis(800));
        s.close(id);
        thread::sleep(Duration::from_millis(200));
        assert_eq!(*seen.lock().unwrap(), Vec::<Option<&str>>::new());
    }

    #[cfg(unix)]
    #[test]
    fn a_claude_on_path_in_the_foreground_is_claude() {
        // the script stays the foreground process (it waits for its own `sleep`): /bin/sh running …/claude
        let dir = fake_claude("on", "sleep 3");
        let s = Sessions::new();
        let (id, seen, _) = watch(&s, Some(&dir), "exec claude");
        assert!(wait_for(|| seen.lock().unwrap().contains(&Some("claude"))), "{:?}", seen.lock().unwrap());
        thread::sleep(Duration::from_millis(300));
        assert_eq!(*seen.lock().unwrap(), vec![Some("claude")], "sent once, not once a tick");
        // closing the session hands on null
        s.close(id);
        assert!(wait_for(|| seen.lock().unwrap().len() == 2), "{:?}", seen.lock().unwrap());
        assert_eq!(*seen.lock().unwrap(), vec![Some("claude"), None]);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[cfg(unix)]
    #[test]
    fn the_watch_sends_each_change_once() {
        // shell (none) -> claude -> claude execs sleep (none) -> the program ends
        let dir = fake_claude("seq", "sleep 1; exec sleep 1");
        let s = Sessions::new();
        let (_id, seen, exited) = watch(&s, Some(&dir), "sleep 0.5; exec claude");
        assert!(wait_for(|| exited.load(Ordering::SeqCst)), "the program did not end");
        thread::sleep(Duration::from_millis(200));
        assert_eq!(*seen.lock().unwrap(), vec![Some("claude"), None]);
        let _ = std::fs::remove_dir_all(dir);
    }

    /// Every watched session shares the one `omher-fg` thread.
    #[cfg(unix)]
    #[test]
    fn sessions_share_one_foreground_watcher() {
        let s = Sessions::new();
        let ids: Vec<u32> = (0..6).map(|_| watch(&s, None, "exec sleep 5").0).collect();
        assert!(wait_for(|| s.fg_stats.watched.load(Ordering::SeqCst) == 6), "watched {}", s.fg_stats.watched.load(Ordering::SeqCst));
        thread::sleep(Duration::from_millis(200));
        assert_eq!(s.fg_stats.threads.load(Ordering::SeqCst), 1);
        s.close_all();
        assert!(wait_for(|| s.fg_stats.threads.load(Ordering::SeqCst) == 0));
        assert_eq!(ids.len(), 6);
    }

    /// A terminal with no I/O is looked at once per FG_IDLE_TICKS wakes' worth of time; output brings it back to every
    /// wake. Counted against the wakes and the time that really passed, so a loaded machine's late wakes do not fail it.
    #[cfg(unix)]
    #[test]
    fn an_idle_session_is_probed_less_often_until_it_has_output() {
        let s = Sessions::new();
        let (id, _, _) = watch(&s, None, "stty -echo; read x; while :; do echo .; sleep 0.01; done");
        let probes = || s.fg_stats.probes.load(Ordering::SeqCst);
        let wakes = || s.fg_stats.wakes.load(Ordering::SeqCst);
        assert!(wait_for(|| probes() >= 1));
        thread::sleep(Duration::from_millis(300));
        // the shell prints nothing: one look per 250 ms (5 wakes of 50 ms) at most, however late the wakes come
        let (p0, w0, t0) = (probes(), wakes(), Instant::now());
        thread::sleep(Duration::from_millis(2000));
        let (idle, idle_wakes) = (probes() - p0, wakes() - w0);
        let most = (t0.elapsed().as_millis() / 200) as u64 + 1;
        assert!(idle >= 1 && idle <= most, "{idle} looks in {:?} idle ({idle_wakes} wakes)", t0.elapsed());
        // late wakes on a loaded machine each cover more time, so each is more often due: fewer looks than wakes,
        // not a fixed ratio (CI saw 7 looks in 13 wakes over 2 s, inside the time bound above)
        assert!(idle < idle_wakes, "{idle} looks for {idle_wakes} wakes while idle");
        // it prints every 10 ms: a look on (almost) every wake
        s.write(id, b"go\r").unwrap();
        thread::sleep(Duration::from_millis(300));
        let (p1, w1) = (probes(), wakes());
        thread::sleep(Duration::from_millis(2000));
        let (busy, busy_wakes) = (probes() - p1, wakes() - w1);
        assert!(busy_wakes >= 5 && busy * 10 >= busy_wakes * 7, "{busy} looks for {busy_wakes} wakes with output");
        s.close(id);
    }

    /// The watcher ends with the last watched session and starts again with the next one.
    #[cfg(unix)]
    #[test]
    fn the_watcher_ends_with_the_last_session() {
        let s = Sessions::new();
        let (a, _, _) = watch(&s, None, "exec sleep 5");
        let (b, _, _) = watch(&s, None, "exec sleep 5");
        assert!(wait_for(|| s.fg_stats.watched.load(Ordering::SeqCst) == 2));
        s.close(a);
        thread::sleep(Duration::from_millis(300));
        assert_eq!(s.fg_stats.threads.load(Ordering::SeqCst), 1, "one session is still watched");
        s.close(b);
        assert!(wait_for(|| s.fg_stats.threads.load(Ordering::SeqCst) == 0), "the watcher outlived its sessions");
        let (c, _, _) = watch(&s, None, "exec sleep 5");
        assert!(wait_for(|| s.fg_stats.threads.load(Ordering::SeqCst) == 1 && s.fg_stats.watched.load(Ordering::SeqCst) == 1));
        s.close(c);
        assert!(wait_for(|| s.fg_stats.threads.load(Ordering::SeqCst) == 0));
    }

    /// This process's thread count (`ps -M`, macOS) or `/proc/self/task` (Linux).
    #[cfg(unix)]
    fn thread_count() -> usize {
        if let Ok(rd) = std::fs::read_dir("/proc/self/task") {
            return rd.count();
        }
        let out = std::process::Command::new("ps").args(["-M", "-p", &std::process::id().to_string()]).output().unwrap();
        String::from_utf8_lossy(&out.stdout).lines().count().saturating_sub(1)
    }

    /// The numbers for the handoff: 20 idle login shells watched at the app's 1 s for 10 s; the threads they add and
    /// the foreground looks they cost (`FG_BENCH_SECS`, default 10). `cargo test --lib fg_bench_20_idle_shells -- --ignored --nocapture --test-threads=1`
    #[cfg(unix)]
    #[test]
    #[ignore]
    fn fg_bench_20_idle_shells() {
        let s = Sessions::new();
        let before = thread_count();
        let argv = || vec![OsString::from("/bin/sh")];
        let ids: Vec<u32> = (0..20)
            .map(|_| {
                let id = s.spawn(argv(), &std::env::temp_dir().canonicalize().unwrap(), None, &[], 80, 24, |_| {}).unwrap();
                s.watch_foreground(id, Duration::from_secs(1), |_, _, _| {});
                id
            })
            .collect();
        thread::sleep(Duration::from_secs(2)); // the prompts are printed and looked at once
        let threads = thread_count() - before;
        let (p0, w0) = (s.fg_stats.probes.load(Ordering::SeqCst), s.fg_stats.wakes.load(Ordering::SeqCst));
        let secs: u64 = std::env::var("FG_BENCH_SECS").ok().and_then(|v| v.parse().ok()).unwrap_or(10);
        thread::sleep(Duration::from_secs(secs));
        let looks = s.fg_stats.probes.load(Ordering::SeqCst) - p0;
        let wakes = s.fg_stats.wakes.load(Ordering::SeqCst) - w0;
        println!("FG_BENCH sessions={} threads_added={threads} secs={secs} watcher_wakes={wakes} probes={looks}", ids.len());
        s.close_all();
    }

    #[cfg(unix)]
    #[test]
    fn close_all_kills_a_program_that_ignores_hangup() {
        let s = Sessions::default();
        let (_id, out, exit) = collect(&s, &["/bin/sh", "-c", "trap '' HUP; echo ready; while :; do sleep 1; done"], 80, 24);
        assert!(wait_for(|| String::from_utf8_lossy(&out.lock().unwrap()).contains("ready")));
        s.close_all();
        assert!(wait_for(|| exit.lock().unwrap().is_some()), "SIGHUP-ignoring program survived close_all");
    }

    #[cfg(unix)]
    #[test]
    fn a_big_write_to_a_program_that_never_reads_blocks_nothing() {
        let s = Sessions::default();
        let (id, out, exit) = collect(&s, &["/bin/sh", "-c", "stty raw -echo; echo ready; sleep 60"], 80, 24);
        let (other, other_out, _) = collect(&s, &["/bin/cat"], 80, 24);
        assert!(wait_for(|| String::from_utf8_lossy(&out.lock().unwrap()).contains("ready")));
        // 1 MB in 64 KB pastes: the PTY takes about 1 KB, the rest must not hold anything up
        let started = Instant::now();
        for _ in 0..16 {
            s.write(id, &vec![b'x'; 64 * 1024]).unwrap();
        }
        assert!(started.elapsed() < Duration::from_millis(500), "write blocked: {:?}", started.elapsed());
        // other sessions keep working while that one is stuck
        s.write(other, b"pong\r").unwrap();
        s.resize(other, 100, 30).unwrap();
        assert!(wait_for(|| String::from_utf8_lossy(&other_out.lock().unwrap()).contains("pong")), "other session stalled");
        let t = Instant::now();
        s.close_all();
        assert!(t.elapsed() < Duration::from_secs(2), "close_all took {:?}", t.elapsed());
        assert_eq!(s.count(), 0);
        assert!(wait_for(|| exit.lock().unwrap().is_some()), "the stuck program survived close_all");
    }

    #[cfg(unix)]
    #[test]
    fn a_large_dump_arrives_in_few_messages() {
        let s = Sessions::default();
        let events = Arc::new(Mutex::new(Vec::<usize>::new()));
        let exit = Arc::new(Mutex::new(None));
        let (e, x) = (events.clone(), exit.clone());
        s.spawn(
            ["/bin/sh", "-c", "head -c 524288 /dev/zero | tr '\\0' a"].iter().map(OsString::from).collect(),
            &std::env::temp_dir().canonicalize().unwrap(),
            None,
            &[],
            80,
            24,
            move |ev| match ev {
                Output::Data(b) => e.lock().unwrap().push(b.len()),
                Output::Exit(c) => *x.lock().unwrap() = Some(c),
            },
        )
        .unwrap();
        assert!(wait_for(|| exit.lock().unwrap().is_some()));
        let ev = events.lock().unwrap();
        let total: usize = ev.iter().sum();
        assert!(total >= 524288, "{total}");
        // 1 KB per read would be over 500 messages
        assert!(ev.len() < 64, "{} messages for {total} bytes", ev.len());
    }

    /// What the sink of a flow test was handed. It acknowledges nothing by itself.
    #[cfg(unix)]
    #[derive(Default)]
    struct Seen {
        bytes: std::sync::atomic::AtomicU64,
        exit: AtomicBool,
    }

    #[cfg(unix)]
    fn flood(s: &Sessions, argv: &[&str]) -> (u32, Arc<Seen>) {
        let seen = Arc::new(Seen::default());
        let w = seen.clone();
        let id = s
            .spawn(argv.iter().map(OsString::from).collect(), &std::env::temp_dir().canonicalize().unwrap(), None, &[], 80, 24, move |ev| match ev {
                Output::Data(b) => {
                    w.bytes.fetch_add(b.len() as u64, Ordering::SeqCst);
                }
                Output::Exit(_) => w.exit.store(true, Ordering::SeqCst),
            })
            .unwrap();
        (id, seen)
    }

    /// Wait until the sink has been handed at least `least` bytes and then nothing more for 300 ms; the count then.
    #[cfg(unix)]
    fn held_at(seen: &Seen, least: u64) -> u64 {
        assert!(wait_for(|| seen.bytes.load(Ordering::SeqCst) >= least), "only {} of {least} bytes came", seen.bytes.load(Ordering::SeqCst));
        let deadline = Instant::now() + Duration::from_secs(10);
        loop {
            let before = seen.bytes.load(Ordering::SeqCst);
            thread::sleep(Duration::from_millis(300));
            if seen.bytes.load(Ordering::SeqCst) == before {
                return before;
            }
            assert!(Instant::now() < deadline, "the output never stopped");
        }
    }

    /// What can still reach the page once the high mark is crossed: the message that crossed it, the one being
    /// built, and the read under way.
    #[cfg(unix)]
    const OVER_HIGH: u64 = 2 * COALESCE_BYTES as u64 + 16 * 1024;

    #[cfg(unix)]
    #[test]
    fn the_reader_pauses_above_the_high_mark_and_resumes_below_the_low_mark() {
        let s = Sessions::default();
        let (id, seen) = flood(&s, &["/usr/bin/yes"]);
        // nothing is acknowledged: the page is handed the high mark and what was already on its way, no more
        let first = held_at(&seen, FLOW_HIGH);
        assert!(first < FLOW_HIGH + OVER_HIGH, "{first}");
        assert_eq!(s.unacked(id), Some(first));
        assert!(!seen.exit.load(Ordering::SeqCst), "the program is held back, not ended");
        // one byte above the low mark: still held
        s.ack(id, first - FLOW_LOW - 1);
        assert_eq!(s.unacked(id), Some(FLOW_LOW + 1));
        assert_eq!(held_at(&seen, first), first);
        // at the low mark it reads again, up to the high mark
        s.ack(id, 1);
        assert!(wait_for(|| seen.bytes.load(Ordering::SeqCst) > first), "did not read again at the low mark");
        let second = held_at(&seen, first + FLOW_HIGH - FLOW_LOW);
        let unacked = s.unacked(id).unwrap();
        assert_eq!(unacked, FLOW_LOW + (second - first));
        assert!((FLOW_HIGH..FLOW_HIGH + OVER_HIGH).contains(&unacked), "{unacked}");
        assert!(!seen.exit.load(Ordering::SeqCst));
        s.close_all();
    }

    #[cfg(unix)]
    #[test]
    fn close_stops_a_program_whose_page_never_acknowledged() {
        let s = Sessions::default();
        // held at the high mark, the program blocked in its write
        let (id, seen) = flood(&s, &["/usr/bin/yes"]);
        held_at(&seen, FLOW_HIGH);
        let t = Instant::now();
        s.close(id);
        assert!(wait_for(|| seen.exit.load(Ordering::SeqCst)), "close did not stop it");
        // inside close's grace (1.5 s): the hang-up reached it, no hard kill was needed
        assert!(t.elapsed() < Duration::from_millis(1500), "the hang-up took {:?}", t.elapsed());
        // one that ignores the hang-up goes when the grace is over, no later
        let (id, seen) = flood(&s, &["/bin/sh", "-c", "trap '' HUP; exec /usr/bin/yes"]);
        held_at(&seen, FLOW_HIGH);
        let t = Instant::now();
        s.close(id);
        assert!(wait_for(|| seen.exit.load(Ordering::SeqCst)), "close did not stop the one that ignores the hang-up");
        assert!(t.elapsed() < Duration::from_millis(1500 + 1500), "{:?}", t.elapsed());
        assert_eq!(s.count(), 0);
    }

    /// The app quits, or the page was loaded again (`session_close_all`), while a session waits for a page that
    /// never acknowledged: it stops at once, and the session the page starts next has its own full credit.
    #[cfg(unix)]
    #[test]
    fn close_all_stops_a_program_whose_page_never_acknowledged_and_the_next_session_starts_clean() {
        let s = Sessions::default();
        let (old, seen) = flood(&s, &["/usr/bin/yes"]);
        held_at(&seen, FLOW_HIGH);
        let t = Instant::now();
        s.close_all();
        assert!(t.elapsed() < Duration::from_secs(2), "close_all took {:?}", t.elapsed());
        assert_eq!(s.count(), 0);
        assert!(wait_for(|| seen.exit.load(Ordering::SeqCst)), "the held program survived close_all");
        let (id, out, exit) = collect(&s, &["/bin/sh", "-c", "echo fresh"], 80, 24);
        assert!(wait_for(|| exit.lock().unwrap().is_some()), "no exit");
        assert!(String::from_utf8_lossy(&out.lock().unwrap()).contains("fresh"));
        // an acknowledgement still on its way for the session that is gone changes nothing
        s.ack(old, u64::MAX);
        assert_eq!(s.unacked(old), None);
        assert_eq!(s.unacked(id), Some(out.lock().unwrap().len() as u64));
    }

    #[cfg(unix)]
    #[test]
    fn a_lone_keystroke_still_echoes_within_the_window() {
        let s = Sessions::default();
        let (tx, rx) = mpsc::channel();
        let id = s
            .spawn(
                ["/bin/sh", "-c", "stty raw -echo; echo ready; exec /bin/cat"].iter().map(OsString::from).collect(),
                &std::env::temp_dir().canonicalize().unwrap(),
                None,
                &[],
                80,
                24,
                move |ev| {
                    if let Output::Data(b) = ev {
                        let _ = tx.send((b, Instant::now()));
                    }
                },
            )
            .unwrap();
        let mut text = Vec::new();
        while !text.windows(5).any(|w| w == b"ready") {
            text.extend(rx.recv_timeout(Duration::from_secs(10)).expect("the program did not start").0);
        }
        thread::sleep(Duration::from_millis(300));
        while rx.try_recv().is_ok() {}
        let mut fastest = Duration::MAX;
        for key in *b"abcde" {
            let sent = Instant::now();
            s.write(id, &[key]).unwrap();
            let (b, at) = rx.recv_timeout(Duration::from_secs(2)).expect("no echo");
            assert_eq!(b, [key], "a keystroke's echo is its own message");
            fastest = fastest.min(at - sent);
            thread::sleep(Duration::from_millis(40));
        }
        // Allow for scheduling on loaded machines. The pipe test checks the timer bypass separately.
        assert!(fastest < Duration::from_millis(100), "{fastest:?}");
        s.close_all();
    }

    /// Six high marks of output through a real session whose page acknowledges only when the output has stopped:
    /// the reader pauses and reads again several times, and every byte still arrives once and in order.
    #[cfg(unix)]
    #[test]
    fn output_arrives_whole_and_in_order_across_pauses() {
        use std::fmt::Write as _;
        // a counter in decimal with no newline in it (the terminal would add a byte to each)
        let total = 6 * FLOW_HIGH as usize;
        let mut want = String::with_capacity(total + 16);
        let mut n = 0u64;
        while want.len() < total {
            write!(want, "{n:08} ").unwrap();
            n += 1;
        }
        let file = std::env::temp_dir().canonicalize().unwrap().join(format!("omher-flow-{}.txt", std::process::id()));
        std::fs::write(&file, &want).unwrap();
        let s = Sessions::default();
        let (id, out, exit) = collect(&s, &["/bin/cat", file.to_str().unwrap()], 80, 24);
        let mut pauses = 0;
        let mut last = (0usize, Instant::now());
        let deadline = Instant::now() + Duration::from_secs(60);
        while out.lock().unwrap().len() < want.len() {
            assert!(Instant::now() < deadline, "stuck with {} of {} bytes", out.lock().unwrap().len(), want.len());
            thread::sleep(Duration::from_millis(5));
            let len = out.lock().unwrap().len();
            if len != last.0 {
                last = (len, Instant::now());
            } else if last.1.elapsed() > Duration::from_millis(100) {
                // nothing for 100 ms: the reader is held (or the machine was busy); the page draws all it has
                let owed = s.unacked(id).unwrap();
                pauses += (owed >= FLOW_HIGH) as usize;
                s.ack(id, owed);
                last.1 = Instant::now();
            }
        }
        assert!(wait_for(|| exit.lock().unwrap().is_some()), "no exit");
        let _ = std::fs::remove_file(&file);
        let got = out.lock().unwrap();
        assert_eq!(got.len(), want.len());
        assert!(*got == want.as_bytes(), "bytes were dropped, repeated or reordered");
        assert!(pauses >= 3, "only {pauses} pauses: the credit was not exercised");
    }

    /// The page sends one size once a drag has settled (sessions.ts); whatever sizes came before it, the program
    /// has the last one.
    #[cfg(unix)]
    #[test]
    fn a_burst_of_resizes_leaves_the_program_with_the_last_size() {
        let s = Sessions::default();
        let (id, out, exit) = collect(&s, &["/bin/sh", "-c", "echo ready; read x; stty size"], 80, 24);
        assert!(wait_for(|| String::from_utf8_lossy(&out.lock().unwrap()).contains("ready")));
        for (cols, rows) in [(100, 30), (61, 17), (132, 43), (90, 20), (117, 38)] {
            s.resize(id, cols, rows).unwrap();
        }
        s.write(id, b"\r").unwrap();
        assert!(wait_for(|| exit.lock().unwrap().is_some()), "no exit");
        let text = String::from_utf8_lossy(&out.lock().unwrap()).to_string();
        assert!(text.contains("38 117"), "{text:?}");
    }

    #[test]
    fn refuses_a_cwd_that_is_not_a_folder() {
        let s = Sessions::default();
        assert!(s.spawn(vec!["x".into()], Path::new("relative/dir"), None, &[], 80, 24, |_| {}).is_err());
        assert!(s.spawn(vec!["x".into()], &std::env::temp_dir().join("omher-no-such-dir-x9"), None, &[], 80, 24, |_| {}).is_err());
    }

    /// A temp home whose `active.json` picks `active` for claude, with that account's folder made.
    fn home_with_claude(name: &str, active: &str) -> PathBuf {
        let home = std::env::temp_dir().join(format!("omher-sess-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        let root = home.join(".omher").join("accounts");
        std::fs::create_dir_all(root.join("claude").join("work")).unwrap();
        std::fs::write(root.join("active.json"), format!(r#"{{"claude":"{active}"}}"#)).unwrap();
        home
    }

    #[test]
    fn a_claude_session_carries_the_stacked_account_home_and_this_computer_carries_none() {
        let cwd = std::env::temp_dir();
        let argv = || vec![OsString::from("/x/claude")];
        let extra = |cmd: &CommandBuilder| -> Vec<(String, String)> {
            cmd.iter_extra_env_as_str().map(|(k, v)| (k.to_string(), v.to_string())).collect()
        };
        let base = extra(&command_for(argv(), &cwd, None, &[]));

        let home = home_with_claude("stacked", "work");
        let env = crate::accounts::session_env(&home, "claude");
        let cmd = command_for(argv(), &cwd, None, &env);
        let work = home.join(".omher").join("accounts").join("claude").join("work");
        assert_eq!(cmd.get_env("CLAUDE_CONFIG_DIR"), Some(work.as_os_str()));
        assert_eq!(cmd.get_argv(), &argv(), "the account changes no argument");
        // the chosen account's home is the only thing added
        let mut added: Vec<_> = extra(&cmd).into_iter().filter(|p| !base.contains(p)).collect();
        added.sort();
        assert_eq!(added, vec![("CLAUDE_CONFIG_DIR".to_string(), work.to_string_lossy().into_owned())]);

        let mine = home_with_claude("this-computer", "default");
        let cmd = command_for(argv(), &cwd, None, &crate::accounts::session_env(&mine, "claude"));
        assert_eq!(extra(&cmd), base);
        assert!(!extra(&cmd).iter().any(|(k, _)| k == "CLAUDE_CONFIG_DIR"));
        let _ = (std::fs::remove_dir_all(home), std::fs::remove_dir_all(mine));
    }

    #[cfg(unix)]
    #[test]
    fn the_account_home_reaches_the_program() {
        let home = home_with_claude("pty", "work");
        let s = Sessions::default();
        let out = Arc::new(Mutex::new(Vec::new()));
        let exit = Arc::new(Mutex::new(None));
        let (o, x) = (out.clone(), exit.clone());
        let argv = ["/bin/sh", "-c", "echo \"cfg=${CLAUDE_CONFIG_DIR-unset}\""].iter().map(OsString::from).collect();
        s.spawn(argv, &std::env::temp_dir().canonicalize().unwrap(), None, &crate::accounts::session_env(&home, "claude"), 80, 24, move |ev| match ev {
            Output::Data(b) => o.lock().unwrap().extend(b),
            Output::Exit(c) => *x.lock().unwrap() = Some(c),
        })
        .unwrap();
        assert!(wait_for(|| exit.lock().unwrap().is_some()));
        let text = String::from_utf8_lossy(&out.lock().unwrap()).to_string();
        let work = home.join(".omher").join("accounts").join("claude").join("work");
        assert!(text.contains(&format!("cfg={}", work.display())), "{text:?}");
        let _ = std::fs::remove_dir_all(home);
    }

    /// The rows this machine's shell would send. Ignored by default (reads the real machine): a machine without
    /// `omh` is simulated with `env -i HOME=<scratch home> PATH=/usr/bin:/bin OMHER_HERMES_PYTHON=<hermes python>`,
    /// `cargo test real_rows_without_omh -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn real_rows_without_omh() {
        let row = agents_on_this_machine(true).into_iter().find(|a| a.id == "omh").unwrap();
        println!("omh row: {row:?}");
        assert_eq!((row.label, row.via), ("Hermes", Some("hermes")));
        assert!(launch_for("omh").is_err(), "no `omh` program to start");
    }

    /// The real check on a developer machine: `claude --version` / `codex --version` through the same
    /// discovery and PTY path a session uses. Ignored by default (needs the programs installed):
    /// `cargo test real_agents_print_their_version -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn real_agents_print_their_version() {
        let s = Sessions::default();
        let mut ran = 0;
        for info in agents_on_this_machine(true) {
            println!("{:<7} {}", info.id, info.path.as_deref().unwrap_or("not installed"));
            if !matches!(info.id, "claude" | "codex") || info.path.is_none() {
                continue;
            }
            let (mut argv, path_env) = launch_for(info.id).unwrap();
            argv.push("--version".into()); // test only: sessions never take arguments
            let out = Arc::new(Mutex::new(Vec::new()));
            let exit = Arc::new(Mutex::new(None));
            let (o, x) = (out.clone(), exit.clone());
            let home = PathBuf::from(host_env("HOME").or_else(|| host_env("USERPROFILE")).unwrap());
            s.spawn(argv, &home, Some(path_env), &[], 80, 24, move |ev| match ev {
                Output::Data(b) => o.lock().unwrap().extend(b),
                Output::Exit(c) => *x.lock().unwrap() = Some(c),
            })
            .unwrap();
            let deadline = Instant::now() + Duration::from_secs(30);
            while exit.lock().unwrap().is_none() && Instant::now() < deadline {
                thread::sleep(Duration::from_millis(50));
            }
            let text = String::from_utf8_lossy(&out.lock().unwrap()).to_string();
            println!("{} --version via PTY -> exit {:?}, output {:?}", info.id, *exit.lock().unwrap(), text.trim());
            assert_eq!(*exit.lock().unwrap(), Some(Some(0)));
            assert!(text.chars().any(|c| c.is_ascii_digit()), "{text:?}");
            ran += 1;
        }
        assert!(ran > 0, "neither claude nor codex is installed");
    }

    // ---- the terminal panel's shell -------------------------------------------------------------

    const ETC_SHELLS: &str = "# List of acceptable shells\n/bin/bash\n/bin/csh\n/bin/zsh   # the default\n/opt/homebrew/bin/fish\n";

    #[test]
    fn shell_argv_is_the_login_shell_from_shell_when_etc_shells_lists_it() {
        let all = fs_of(&[Path::new("/opt/homebrew/bin/fish"), Path::new("/bin/zsh"), Path::new("/bin/bash")]);
        let argv = shell_argv(&env_of(&[("SHELL", "/opt/homebrew/bin/fish")]), ETC_SHELLS, &all, Os::Unix).unwrap();
        assert_eq!(argv, vec![OsString::from("/opt/homebrew/bin/fish"), OsString::from("-l")]);
        let argv = shell_argv(&env_of(&[("SHELL", "/bin/bash")]), ETC_SHELLS, &all, Os::Unix).unwrap();
        assert_eq!(argv, vec![OsString::from("/bin/bash"), OsString::from("-l")]);
    }

    #[test]
    fn shell_argv_falls_back_to_zsh_then_bash_when_shell_is_not_usable() {
        let zsh_bash = fs_of(&[Path::new("/bin/zsh"), Path::new("/bin/bash"), Path::new("/tmp/evil"), Path::new("/usr/local/bin/nu")]);
        let zsh = vec![OsString::from("/bin/zsh"), OsString::from("-l")];
        // not listed in /etc/shells, relative, a command line, empty, unset, listed but missing
        for bad in [Some("/tmp/evil"), Some("zsh"), Some("bin/zsh"), Some("/bin/zsh -c id"), Some("/bin/zsh;id"), Some(""), None, Some("/usr/local/bin/nu")] {
            let env = env_of(&bad.map(|v| vec![("SHELL", v)]).unwrap_or_default());
            assert_eq!(shell_argv(&env, ETC_SHELLS, &zsh_bash, Os::Unix).unwrap(), zsh, "{bad:?}");
        }
        // listed in /etc/shells but not an executable file here
        assert_eq!(shell_argv(&env_of(&[("SHELL", "/bin/csh")]), ETC_SHELLS, &zsh_bash, Os::Unix).unwrap(), zsh);
        // no zsh: bash; neither: an error, no program
        let bash_only = fs_of(&[Path::new("/bin/bash")]);
        assert_eq!(shell_argv(&env_of(&[]), ETC_SHELLS, &bash_only, Os::Unix).unwrap(), vec![OsString::from("/bin/bash"), OsString::from("-l")]);
        assert!(shell_argv(&env_of(&[]), ETC_SHELLS, fs_of(&[]), Os::Unix).is_err());
        // an /etc/shells that cannot be read lists nothing
        assert_eq!(shell_argv(&env_of(&[("SHELL", "/bin/bash")]), "", &zsh_bash, Os::Unix).unwrap(), zsh);
    }

    #[test]
    fn etc_shells_matches_whole_lines_only() {
        assert!(listed_in_etc_shells(ETC_SHELLS, "/bin/zsh"));
        assert!(listed_in_etc_shells(ETC_SHELLS, "/opt/homebrew/bin/fish"));
        for no in ["", "/bin", "/bin/zs", "# List of acceptable shells", "the default", "/bin/zsh   # the default"] {
            assert!(!listed_in_etc_shells(ETC_SHELLS, no), "{no:?}");
        }
    }

    #[test]
    fn shell_argv_on_windows_is_powershell_nologo_else_comspec() {
        let ps = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe";
        let env = env_of(&[("SystemRoot", r"C:\Windows"), ("COMSPEC", r"C:\Windows\system32\cmd.exe"), ("SHELL", "/bin/zsh")]);
        let argv = shell_argv(&env, "", fs_of(&[Path::new(ps), Path::new(r"C:\Windows\system32\cmd.exe")]), Os::Windows).unwrap();
        assert_eq!(argv, vec![OsString::from(ps), OsString::from("-NoLogo")]);
        // no PowerShell: %COMSPEC% alone, no arguments
        let argv = shell_argv(&env, "", fs_of(&[Path::new(r"C:\Windows\system32\cmd.exe")]), Os::Windows).unwrap();
        assert_eq!(argv, vec![OsString::from(r"C:\Windows\system32\cmd.exe")]);
        // %COMSPEC% must be an absolute path to an existing file
        for bad in ["cmd.exe", r"cmd.exe /c calc", r"C:\nope\cmd.exe"] {
            let env = env_of(&[("SystemRoot", r"C:\Windows"), ("COMSPEC", bad)]);
            assert!(shell_argv(&env, "", fs_of(&[Path::new("cmd.exe")]), Os::Windows).is_err(), "{bad}");
        }
    }

    const WIN_PS: &str = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe";
    const WIN_PWSH: &str = r"C:\Program Files\PowerShell\7\pwsh.exe";
    const WIN_CMD: &str = r"C:\Windows\system32\cmd.exe";
    const WIN_GITBASH: &str = r"C:\Program Files\Git\bin\bash.exe";
    const WIN_WSL: &str = r"C:\Windows\System32\wsl.exe";

    fn win_env() -> impl Fn(&str) -> Option<String> {
        env_of(&[("SystemRoot", r"C:\Windows"), ("ProgramFiles", r"C:\Program Files"), ("COMSPEC", WIN_CMD), ("SHELL", "/bin/zsh")])
    }

    fn ids(list: &[ShellEntry]) -> Vec<&str> {
        list.iter().map(|e| e.id.as_str()).collect()
    }

    #[test]
    fn windows_shells_are_the_fixed_candidates_whose_files_exist_in_order() {
        let every = [WIN_PS, WIN_PWSH, WIN_CMD, WIN_GITBASH, WIN_WSL].map(Path::new);
        let list = shells_available(&win_env(), "", fs_of(&every), Os::Windows);
        assert_eq!(ids(&list), ["powershell", "pwsh", "cmd", "gitbash", "wsl"]);
        assert_eq!(list.iter().map(|e| e.label.as_str()).collect::<Vec<_>>(), ["Windows PowerShell", "PowerShell 7", "Command Prompt", "Git Bash", "WSL"]);
        assert_eq!(list.iter().map(|e| e.path.as_str()).collect::<Vec<_>>(), [WIN_PS, WIN_PWSH, WIN_CMD, WIN_GITBASH, WIN_WSL]);
        assert_eq!(list.iter().map(|e| e.default).collect::<Vec<_>>(), [true, false, false, false, false]);
        // the argv each id maps to at spawn
        let fs = fs_of(&every);
        let argv = |id: &str| shell_argv_for(Some(id), &win_env(), "", &fs, Os::Windows).unwrap();
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        assert_eq!(argv("powershell"), (os(&[WIN_PS, "-NoLogo"]), None));
        assert_eq!(argv("pwsh"), (os(&[WIN_PWSH, "-NoLogo"]), None));
        assert_eq!(argv("cmd"), (os(&[WIN_CMD]), None));
        assert_eq!(argv("gitbash"), (os(&[WIN_GITBASH, "--login", "-i"]), None));
        assert_eq!(argv("wsl"), (os(&[WIN_WSL]), None));
        // only the files that exist; without Windows PowerShell the default is %COMSPEC%, listed first
        let list = shells_available(&win_env(), "", fs_of(&[Path::new(WIN_GITBASH), Path::new(WIN_CMD)]), Os::Windows);
        assert_eq!(ids(&list), ["cmd", "gitbash"]);
        assert!(list[0].default && !list[1].default);
        // a relative %COMSPEC% is never listed
        let env = env_of(&[("SystemRoot", r"C:\Windows"), ("COMSPEC", "cmd.exe")]);
        assert_eq!(ids(&shells_available(&env, "", fs_of(&[Path::new("cmd.exe"), Path::new(WIN_WSL)]), Os::Windows)), ["wsl"]);
        // the arguments never go to the page
        let json = serde_json::to_value(&shells_available(&win_env(), "", fs_of(&every), Os::Windows)[3]).unwrap();
        assert_eq!(json, serde_json::json!({"id": "gitbash", "label": "Git Bash", "path": WIN_GITBASH, "default": false}));
    }

    #[test]
    fn unix_shells_are_the_login_shell_then_etc_shells_that_exist() {
        let etc = "# List of acceptable shells\n\n/bin/bash\n/bin/csh # gone here\n/bin/zsh   # the default\nnot/absolute\n/opt/homebrew/bin/fish\n/bin/zsh\n";
        let fs = fs_of(&[Path::new("/bin/bash"), Path::new("/bin/zsh"), Path::new("/opt/homebrew/bin/fish"), Path::new("not/absolute")]);
        let list = shells_available(&env_of(&[("SHELL", "/bin/zsh")]), etc, &fs, Os::Unix);
        assert_eq!(ids(&list), ["unix:/bin/zsh", "unix:/bin/bash", "unix:/opt/homebrew/bin/fish"]);
        assert_eq!(list.iter().map(|e| e.label.as_str()).collect::<Vec<_>>(), ["zsh", "bash", "fish"]);
        assert!(list[0].default && list[1..].iter().all(|e| !e.default));
        assert_eq!(
            shell_argv_for(Some("unix:/opt/homebrew/bin/fish"), &env_of(&[("SHELL", "/bin/zsh")]), etc, &fs, Os::Unix).unwrap(),
            (vec![OsString::from("/opt/homebrew/bin/fish"), OsString::from("-l")], None)
        );
        // $SHELL not usable: the fallback (/bin/zsh) is the default, still first
        let list = shells_available(&env_of(&[("SHELL", "/usr/local/bin/nope")]), "/bin/bash\n/bin/zsh\n", &fs, Os::Unix);
        assert_eq!(ids(&list), ["unix:/bin/zsh", "unix:/bin/bash"]);
        // no /etc/shells: the login shell alone
        assert_eq!(ids(&shells_available(&env_of(&[]), "", &fs, Os::Unix)), ["unix:/bin/zsh"]);
    }

    #[test]
    fn an_unknown_or_missing_shell_id_opens_the_default_and_says_which() {
        let fs = fs_of(&[Path::new("/bin/zsh"), Path::new("/bin/bash")]);
        let env = env_of(&[("SHELL", "/bin/zsh")]);
        let zsh = vec![OsString::from("/bin/zsh"), OsString::from("-l")];
        assert_eq!(shell_argv_for(None, &env, ETC_SHELLS, &fs, Os::Unix).unwrap(), (zsh.clone(), None));
        assert_eq!(shell_argv_for(Some(" "), &env, ETC_SHELLS, &fs, Os::Unix).unwrap(), (zsh.clone(), None));
        // fish is listed in /etc/shells but not installed here
        assert_eq!(shell_argv_for(Some("unix:/opt/homebrew/bin/fish"), &env, ETC_SHELLS, &fs, Os::Unix).unwrap(), (zsh.clone(), Some("fish".into())));
        // a command line, a path that is not on the list, a Windows id on Unix: never run, the default instead
        for bad in ["/bin/zsh -c 'rm -rf ~'", "unix:/tmp/evil", "unix:/bin/zsh -c x", "pwsh", "/bin/bash"] {
            let (argv, missing) = shell_argv_for(Some(bad), &env, ETC_SHELLS, &fs, Os::Unix).unwrap();
            assert_eq!(argv, zsh, "{bad}");
            assert!(missing.is_some(), "{bad}");
        }
        // Windows: Git Bash uninstalled since the row was made
        let fs = fs_of(&[Path::new(WIN_PS), Path::new(WIN_CMD)]);
        assert_eq!(
            shell_argv_for(Some("gitbash"), &win_env(), "", &fs, Os::Windows).unwrap(),
            (vec![OsString::from(WIN_PS), OsString::from("-NoLogo")], Some("Git Bash".into()))
        );
    }

    #[test]
    fn shell_cwd_is_the_folder_when_it_exists_else_home() {
        let home = std::env::temp_dir().join(format!("omher-shell-home-{}", std::process::id()));
        let dir = home.join("project");
        std::fs::create_dir_all(&dir).unwrap();
        let file = home.join("a-file");
        std::fs::write(&file, b"x").unwrap();
        assert_eq!(shell_cwd(Some(dir.to_str().unwrap()), &home), dir);
        for bad in [None, Some(""), Some("relative/dir"), Some(file.to_str().unwrap()), Some("/omher-no-such-dir-x9/deeper")] {
            assert_eq!(shell_cwd(bad, &home), home, "{bad:?}");
        }
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn detects_unmounted_volumes_across_macos_linux_and_windows_without_false_positives() {
        let none_dir = |_: &Path| false;
        let diff_dev = |_: &Path, _: &Path| false;
        let same_dev = |_: &Path, _: &Path| true;
        let empty = |_: &Path| true;
        let nonempty = |_: &Path| false;

        // macOS: missing /Volumes/<vol> or stale empty stub on the root fs is unmounted.
        assert_eq!(
            unmounted_volume_with("/Volumes/Ext/work/app", VolumeHost::Mac, none_dir, diff_dev, nonempty),
            Some(PathBuf::from("/Volumes/Ext"))
        );
        assert_eq!(
            unmounted_volume_with("/Volumes/Ext", VolumeHost::Mac, none_dir, diff_dev, nonempty),
            Some(PathBuf::from("/Volumes/Ext"))
        );
        assert_eq!(
            unmounted_volume_with("/Volumes/Ext/work", VolumeHost::Mac, |p| p == Path::new("/Volumes/Ext"), same_dev, empty),
            Some(PathBuf::from("/Volumes/Ext"))
        );
        // Mounted /Volumes/Ext (different device) with deleted subfolder -> really deleted, not unmounted.
        assert_eq!(
            unmounted_volume_with("/Volumes/Ext/deleted", VolumeHost::Mac, |p| p == Path::new("/Volumes/Ext"), diff_dev, empty),
            None
        );
        // Non-volume path on macOS -> really deleted, not unmounted.
        assert_eq!(
            unmounted_volume_with("/Users/alice/deleted", VolumeHost::Mac, none_dir, diff_dev, nonempty),
            None
        );

        // Linux: /run/media/<user>/<vol>, /media/<user>/<vol>, /media/<vol>, and /mnt/<vol>.
        assert_eq!(
            unmounted_volume_with("/run/media/alice/SSD/repo", VolumeHost::Linux, none_dir, diff_dev, nonempty),
            Some(PathBuf::from("/run/media/alice/SSD"))
        );
        assert_eq!(
            unmounted_volume_with(
                "/media/alice/SSD/repo",
                VolumeHost::Linux,
                |p| p == Path::new("/media/alice"),
                same_dev,
                nonempty
            ),
            Some(PathBuf::from("/media/alice/SSD"))
        );
        assert_eq!(
            unmounted_volume_with(
                "/media/alice/SSD/deleted",
                VolumeHost::Linux,
                |p| p == Path::new("/media/alice") || p == Path::new("/media/alice/SSD"),
                |a, b| a == Path::new("/media") && b == Path::new("/media/alice"),
                empty
            ),
            None
        );
        assert_eq!(
            unmounted_volume_with("/mnt/nas/repo", VolumeHost::Linux, none_dir, diff_dev, nonempty),
            Some(PathBuf::from("/mnt/nas"))
        );
        assert_eq!(
            unmounted_volume_with("/mnt/nas/repo", VolumeHost::Linux, |p| p == Path::new("/mnt/nas"), same_dev, empty),
            Some(PathBuf::from("/mnt/nas"))
        );
        assert_eq!(
            unmounted_volume_with("/home/alice/deleted", VolumeHost::Linux, none_dir, diff_dev, nonempty),
            None
        );

        // Windows: missing drive letter or UNC share is unmounted; mounted C:\ with deleted subfolder is not.
        assert_eq!(
            unmounted_volume_with(r"E:\work\app", VolumeHost::Windows, none_dir, diff_dev, nonempty),
            Some(PathBuf::from(r"E:\"))
        );
        assert_eq!(
            unmounted_volume_with(r"C:\deleted", VolumeHost::Windows, |p| p == Path::new(r"C:\"), diff_dev, nonempty),
            None
        );
        assert_eq!(
            unmounted_volume_with(r"\\nas\share\app", VolumeHost::Windows, none_dir, diff_dev, nonempty),
            Some(PathBuf::from(r"\\nas\share\"))
        );
        assert_eq!(
            unmounted_volume_with(r"\\nas\share\deleted", VolumeHost::Windows, |p| p == Path::new(r"\\nas\share\"), diff_dev, nonempty),
            None
        );
        // Traversal segments are never classified as an unmounted volume.
        assert_eq!(
            unmounted_volume_with("/Volumes/Ext/../Users/alice", VolumeHost::Mac, none_dir, diff_dev, nonempty),
            None
        );
    }

    #[cfg(unix)]
    #[test]
    fn start_shell_resumable_refuses_unmounted_drive_before_taking_program_resume_record() {
        use crate::program_resume as pr;
        let base = std::env::temp_dir().join(format!("omher-unmounted-pr-{}-{}", std::process::id(), pr::new_run()));
        let (home, store_dir) = (base.join("home"), base.join("store"));
        std::fs::create_dir_all(&home).unwrap();
        std::fs::create_dir_all(&store_dir).unwrap();
        let key = "abcdefghij".to_string();
        let rec = pr::Record {
            argv: vec!["vim".into()],
            cwd: Some(home.to_string_lossy().into_owned()),
            cwd_reported: false,
            pid: 1,
            start: 0,
            uid: 0,
            time: 1,
            run: 1,
        };
        let seed = serde_json::json!({ "records": { &key: &rec } });
        std::fs::write(store_dir.join("resume.json"), serde_json::to_vec(&seed).unwrap()).unwrap();
        let store = pr::Store::open(store_dir);

        #[cfg(target_os = "macos")]
        let missing = format!("/Volumes/omher-unmounted-{}/project", std::process::id());
        #[cfg(not(target_os = "macos"))]
        let missing = format!("/mnt/omher-unmounted-{}/project", std::process::id());

        let s = Sessions::default();
        let err = match s.start_shell_resumable(
            Some(&missing),
            None,
            Some(&key),
            Some(ShellResume { key: key.clone(), store: store.clone(), take: true }),
            false,
            &home,
            80,
            24,
            |_| {},
        ) {
            Ok(_) => panic!("unmounted drive must refuse before starting shell"),
            Err(e) => e,
        };
        assert!(err.starts_with(DRIVE_NOT_MOUNTED_PREFIX), "err: {err}");
        assert_eq!(s.count(), 0);
        // The Program Resume record must still be in the store for when the drive mounts.
        assert_eq!(store.take(&key), Some(rec));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn the_shell_is_not_an_agent_id_and_no_other_program_is_launchable() {
        // the panel's shell has its own start (`start_shell`) and is not on the agent allow-list
        let s = Sessions::default();
        for bad in ["shell", "zsh", "/bin/zsh", "bash -l", "powershell.exe", "cmd"] {
            assert!(agent(bad).is_none(), "{bad}");
            assert!(launch_for(bad).is_err(), "{bad}");
            assert!(s.start_agent(bad, &std::env::temp_dir(), None, None, None, &[], false, 80, 24, |_| {}).unwrap_err().contains("unknown agent"));
        }
        assert_eq!(s.count(), 0);
    }

    #[cfg(unix)]
    fn capture_output() -> (Arc<Mutex<Vec<u8>>>, impl FnMut(Output)) {
        let out = Arc::new(Mutex::new(Vec::<u8>::new()));
        let o = out.clone();
        let capture = move |ev| {
            if let Output::Data(b) = ev {
                o.lock().unwrap().extend(b);
            }
        };
        (out, capture)
    }

    /// The real start: a login shell in the folder (else home), echoing what is typed, stopped by close.
    #[cfg(unix)]
    #[test]
    fn start_shell_runs_a_login_shell_in_the_folder_or_home() {
        let base = std::env::temp_dir().join(format!("omher-shell-run-{}", std::process::id()));
        let (home, dir) = (base.join("home"), base.join("work"));
        std::fs::create_dir_all(&home).unwrap();
        std::fs::create_dir_all(&dir).unwrap();
        for (wanted, expect) in [(dir.to_str().unwrap().to_string(), &dir), (base.join("gone").to_str().unwrap().to_string(), &home)] {
            let s = Sessions::default();
            let (out, capture) = capture_output();
            let (id, at, missing) = s
                .start_shell(Some(&wanted), None, None, &home, 120, 24, capture)
                .unwrap();
            assert_eq!(&at, expect);
            assert_eq!(missing, None);
            assert_eq!(s.count(), 1);
            s.write(id, b"echo \"at:$(pwd -P)\"\r").unwrap();
            let want = format!("at:{}", std::fs::canonicalize(expect).unwrap().display());
            assert!(wait_for(|| String::from_utf8_lossy(&out.lock().unwrap()).contains(&want)), "{want}: {:?}", String::from_utf8_lossy(&out.lock().unwrap()));
            s.close(id);
            assert_eq!(s.count(), 0);
        }
        let _ = std::fs::remove_dir_all(&base);
    }

    /// Program Resume end to end: a script in a Shell row reports a command with the token only its shell was given;
    /// omher quits (the record stays) and starts again; the row's next shell takes the record out of the store once,
    /// starts in its folder, and the line it hands the page names omher and a launch file only; that file starts the
    /// command with each element one argument, so `$(touch pwned)` stays text.
    #[cfg(unix)]
    #[test]
    fn program_resume_a_reported_command_comes_back_once_after_a_restart() {
        use crate::program_resume as pr;
        let base = std::env::temp_dir().join(format!("omher-pr-live-{}-{}", std::process::id(), pr::new_run()));
        let (home, work, dir) = (base.join("home"), base.join("work"), base.join("resume"));
        std::fs::create_dir_all(&home).unwrap();
        std::fs::create_dir_all(&work).unwrap();
        let script = base.join("report.sh");
        let b = |x: &str| pr::b64(x);
        let body = format!("pid=$PPID:time=$(date +%s):argv={},{},{}:cwd={}", b("/usr/bin/touch"), b("came-back"), b("$(touch pwned)"), b(work.to_str().unwrap()));
        std::fs::write(
            &script,
            format!("[ -n \"$OSC7577_TOKEN\" ] || {{ echo NO-TOKEN; exit 1; }}\nbody=\"{body}\"\nm=$(printf '%s:%s' \"$body\" \"$OSC7577_TOKEN\" | (sha256sum 2>/dev/null || shasum -a 256) | cut -c1-64)\nprintf '\\033]7577;%s:mac=%s\\033\\\\' \"$body\" \"$m\"\necho REPORTED\n"),
        )
        .unwrap();
        let key = "q2w3e4r5t6";
        let s = Sessions::default();
        let store = pr::Store::open(dir.clone());
        let (out, capture) = capture_output();
        let started = s
            .start_shell_resumable(Some(work.to_str().unwrap()), None, Some(key), Some(ShellResume { key: key.into(), store: store.clone(), take: false }), false, &home, 120, 24, capture)
            .unwrap();
        assert!(started.resume_line.is_none());
        s.write(started.id, format!("sh '{}'\r", script.display()).as_bytes()).unwrap();
        assert!(wait_for(|| store.get(key).is_some()), "{:?}", String::from_utf8_lossy(&out.lock().unwrap()));
        assert_eq!(store.get(key).unwrap().argv, vec!["/usr/bin/touch".to_string(), "came-back".into(), "$(touch pwned)".into()]);
        // a copy of the report with another token never counts: the shell's environment holds the only one
        assert!(!String::from_utf8_lossy(&out.lock().unwrap()).contains("NO-TOKEN"));
        // omher quits: the record stays on disk
        s.close_all();
        drop(store);
        let store = pr::Store::open(dir.clone());
        assert!(store.get(key).is_some());
        // omher starts again; the row comes back and its shell is started to bring the record back
        let s = Sessions::default();
        let again = s.start_shell_resumable(None, None, Some(key), Some(ShellResume { key: key.into(), store: store.clone(), take: true }), false, &home, 120, 24, |_| {}).unwrap();
        // one-shot: gone from memory and from the file before it runs (opening the store also clears launch files, so
        // the file is read directly here)
        assert!(store.get(key).is_none());
        assert!(!std::fs::read_to_string(dir.join("resume.json")).unwrap().contains(key));
        let shell_name = shell_argv(&host_env, &std::fs::read_to_string("/etc/shells").unwrap_or_default(), is_program_file, Os::current()).unwrap()[0].clone();
        if pr::types_into(Path::new(&shell_name)) {
            let line = again.resume_line.clone().expect("a line for the page to type");
            assert_eq!(again.resume_label.as_deref(), Some("touch"));
            assert!(!line.contains("came-back") && !line.contains("pwned") && !line.contains("touch"), "{line}");
            let file = line.rsplit_once(" '").unwrap().1.trim_end_matches('\'');
            let (program, argv, cwd) = pr::exec_plan(Path::new(file), &dir, std::env::var_os("PATH").as_deref()).unwrap();
            assert!(pr::exec_command(&program, &argv, cwd.as_deref()).status().unwrap().success());
            assert!(work.join("came-back").exists() && work.join("$(touch pwned)").exists());
            assert!(!work.join("pwned").exists() && !base.join("pwned").exists() && !home.join("pwned").exists());
        }
        // a second start takes nothing: a failed or finished resume is not tried again
        let third = s.start_shell_resumable(None, None, Some(key), Some(ShellResume { key: key.into(), store: store.clone(), take: true }), false, &home, 120, 24, |_| {}).unwrap();
        assert!(third.resume_line.is_none());
        s.close_all();
        let _ = std::fs::remove_dir_all(&base);
    }

    /// The token a session gets is its own: omher's inherited one is never passed on, and a program that may not
    /// ask (no row link, the bottom panel) gets none.
    #[cfg(unix)]
    #[test]
    fn program_resume_token_is_new_per_start_and_never_inherited() {
        let cmd = command_for(vec!["/bin/sh".into()], &std::env::temp_dir(), None, &[]);
        assert!(cmd.get_env(crate::program_resume::TOKEN_ENV).is_none());
        let home = std::env::temp_dir();
        let dir = home.join(format!("omher-pr-tok-{}-{}", std::process::id(), crate::program_resume::new_run()));
        let store = crate::program_resume::Store::open(dir.clone());
        let s = Sessions::default();
        let grab = |r: Option<ShellResume>| {
            let (out, capture) = capture_output();
            let st = s
                .start_shell_resumable(None, None, Some("q2w3e4r5t6"), r, false, &home, 120, 24, capture)
                .unwrap();
            s.write(st.id, b"echo \"to\"\"k:[${OSC7577_TOKEN:-none}]\"\r").unwrap();
            assert!(wait_for(|| String::from_utf8_lossy(&out.lock().unwrap()).contains("tok:[")));
            let text = String::from_utf8_lossy(&out.lock().unwrap()).into_owned();
            let at = text.rfind("tok:[").unwrap() + 5;
            text[at..].split(']').next().unwrap().to_string()
        };
        let a = grab(Some(ShellResume { key: "q2w3e4r5t6".into(), store: store.clone(), take: false }));
        let b2 = grab(Some(ShellResume { key: "q2w3e4r5t6".into(), store: store.clone(), take: false }));
        assert_eq!(a.len(), 32, "{a}");
        assert_ne!(a, b2);
        assert_eq!(grab(None), "none");
        s.close_all();
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// A TERMINALS Shell row's shell is told its row's link (an `omh` typed there reopens what it dropped); a link that
    /// is not one is refused before a process exists.
    #[cfg(unix)]
    #[test]
    fn a_shell_row_is_told_its_checked_link() {
        let home = std::env::temp_dir();
        let s = Sessions::default();
        assert_eq!(s.start_shell(None, None, Some("NOT-A-LINK"), &home, 80, 24, |_| {}).unwrap_err(), "not a terminal link id");
        assert_eq!(s.count(), 0);
        let (out, capture) = capture_output();
        let (id, _, _) = s
            .start_shell(None, None, Some("q2w3e4r5t6"), &home, 120, 24, capture)
            .unwrap();
        s.write(id, b"echo \"link:$OMHER_TERMINAL_LINK:\"\r").unwrap();
        assert!(wait_for(|| String::from_utf8_lossy(&out.lock().unwrap()).contains("link:q2w3e4r5t6:")), "{:?}", String::from_utf8_lossy(&out.lock().unwrap()));
        // the shell is in front at its prompt; a program it runs in the foreground is not the shell
        assert!(wait_for(|| s.shell_in_front(id) == Some(true)));
        s.write(id, b"sleep 5\r").unwrap();
        assert!(wait_for(|| s.shell_in_front(id) == Some(false)));
        s.close(id);
        assert_eq!(s.shell_in_front(id), Some(false), "gone");
        assert_eq!(s.shell_in_front(9_999), Some(false));
    }

    /// A shell replaced by `exec` keeps its pid and its terminal's foreground group: replaced by another shell
    /// (`exec /bin/sh`) it is still the shell itself in front, replaced by any other program (`exec ssh host`, here
    /// `exec sleep`) it is not, and the foreground watcher says another program is in front (confirm review N1).
    #[cfg(unix)]
    #[test]
    fn a_shell_replaced_by_exec_is_the_shell_only_while_a_shell_runs_there() {
        let home = std::env::temp_dir();
        let s = Arc::new(Sessions::default());
        let (out, capture) = capture_output();
        let (id, _, _) = s
            .start_shell(None, None, None, &home, 120, 24, capture)
            .unwrap();
        let seen = Arc::new(Mutex::new(Vec::<bool>::new()));
        let w = seen.clone();
        s.watch_foreground(id, Duration::from_millis(50), move |_, other, _| w.lock().unwrap().push(other));
        let printed = |t: &str| String::from_utf8_lossy(&out.lock().unwrap()).contains(t);
        s.write(id, b"echo \"rea\"\"dy\"\r").unwrap();
        assert!(wait_for(|| printed("ready")));
        assert!(wait_for(|| s.shell_in_front(id) == Some(true)));
        // another shell in its place: still the shell itself
        s.write(id, b"exec /bin/sh\r").unwrap();
        // typed again until it prints, with a line feed: keys that reach the terminal while the old shell's line
        // editor still holds it raw keep their carriage return, which is no end of line to the new shell (Linux)
        let polls = std::sync::atomic::AtomicU32::new(0);
        assert!(wait_for(|| {
            if polls.fetch_add(1, std::sync::atomic::Ordering::Relaxed) % 25 == 0 {
                s.write(id, b"echo \"s\"\"h-in\"\n").unwrap();
            }
            printed("sh-in")
        }));
        assert!(wait_for(|| s.shell_in_front(id) == Some(true)));
        // a shell told to run commands has no prompt and no job control: what it runs stays in its own group
        // (second pass A1)
        s.write(id, b"exec /bin/sh -c 'sleep 30; :'\r").unwrap();
        assert!(wait_for(|| s.shell_in_front(id) == Some(false)));
        s.close(id);
    }

    /// The same, with a program that is no shell in the shell's place.
    #[cfg(unix)]
    #[test]
    fn a_shell_replaced_by_a_program_is_not_the_shell() {
        let home = std::env::temp_dir();
        let s = Arc::new(Sessions::default());
        let (out, capture) = capture_output();
        let (id, _, _) = s
            .start_shell(None, None, None, &home, 120, 24, capture)
            .unwrap();
        let seen = Arc::new(Mutex::new(Vec::<bool>::new()));
        let w = seen.clone();
        s.watch_foreground(id, Duration::from_millis(50), move |_, other, _| w.lock().unwrap().push(other));
        s.write(id, b"echo \"rea\"\"dy\"\r").unwrap();
        assert!(wait_for(|| String::from_utf8_lossy(&out.lock().unwrap()).contains("ready")));
        assert!(wait_for(|| s.shell_in_front(id) == Some(true)));
        // a program that is no shell in its place, same pid, same group: not the shell
        s.write(id, b"exec sleep 30\r").unwrap();
        assert!(wait_for(|| s.shell_in_front(id) == Some(false)));
        assert!(wait_for(|| seen.lock().unwrap().last() == Some(&true)), "{:?}", seen.lock().unwrap());
        s.close(id);
    }

    // Only a cursor query after this prompt's folder report signals PSReadLine is reading.
    // On macOS pwsh can enable application cursor keys before that query, or omit the query
    // altogether. Give it time to ask while the caller keeps answering within the same deadline.
    #[cfg(unix)]
    fn integrated_prompt_reads(out: &str, n: usize, pwsh: bool, keypad: &std::cell::OnceCell<Instant>, now: Instant) -> bool {
        let Some((at, _)) = out.match_indices("\x1b]7;file://").nth(n - 1) else { return false };
        let after = &out[at..];
        if !pwsh {
            return after.contains(crate::shell_init::MARK_B);
        }
        if after.contains("\x1b[6n") {
            return true;
        }
        after.split_once(crate::shell_init::MARK_B).is_some_and(|(_, tail)| tail.contains("\x1b[?1h"))
            && now.duration_since(*keypad.get_or_init(|| now)) >= Duration::from_millis(500)
    }

    #[cfg(unix)]
    #[test]
    fn pwsh_waits_for_editor_output_at_the_current_prompt() {
        let prompt = format!("\x1b[?1h\x1b=\x1b[6n\x1b]7;file://host/tmp\x07PS /tmp> {}", crate::shell_init::MARK_B);
        let start = Instant::now();
        let keypad = std::cell::OnceCell::new();
        let ready = |out: &str, ms| integrated_prompt_reads(out, 1, true, &keypad, start + Duration::from_millis(ms));
        assert!(!ready(&prompt, 0));
        assert!(!ready(&format!("{prompt}\x1b[?1"), 1000));
        let mode = format!("{prompt}\x1b[?1h");
        assert!(!ready(&mode, 2000));
        assert!(ready(&format!("{mode}\x1b[6n"), 2001));
        assert!(!ready(&mode, 2499));
        assert!(ready(&mode, 2500));
        let second = format!("{mode}\x1b[6n{prompt}");
        let next = std::cell::OnceCell::new();
        assert!(!integrated_prompt_reads(&second, 2, true, &next, start));
        assert!(integrated_prompt_reads(&format!("{second}\x1b[6n"), 2, true, &next, start));
    }

    /// A zsh and a bash started with omher's shell integration (rule 67: bash as `bash --posix -l` with its script in a
    /// variable, zsh with its folder) still read as the shell itself at their prompt, and still not once `exec` put a
    /// shell told to run a command or another program in their place: the foreground check of rule 11 gives the same
    /// answers as without it. pwsh, started `-l -NoExit -Command <omher's script>`, never reads as the shell itself (it
    /// has no job control; review M2 of wave 4), not even at its prompt. Each shell where `/etc/shells` lists it here
    /// (bash only from version 5.1).
    #[cfg(unix)]
    #[test]
    fn a_shell_with_omhers_integration_is_still_the_shell_only_at_its_prompt() {
        let home = std::env::temp_dir().join(format!("omher-si-fg-{}", std::process::id()));
        std::fs::create_dir_all(&home).unwrap();
        let s = Arc::new(Sessions::default());
        let mut ran = vec![];
        for e in s.shells() {
            // PowerShell: never the shell itself, at its prompt too. Each check prints LOADED-YES or LOADED-NO, so a
            // failure tells a missing function from a shell that never answered.
            let (loaded, replace, at_prompt) = match e.label.as_str() {
                "zsh" => ("typeset -f _omher_si_cwd >/dev/null && echo \"LOADED\"\"-YES\" || echo \"LOADED\"\"-NO\"", Some("exec /bin/sh -c 'sleep 30; :'"), true),
                "bash" => ("declare -F __omher_si_cwd >/dev/null && echo \"LOADED\"\"-YES\" || echo \"LOADED\"\"-NO\"", Some("exec sleep 30"), true),
                "pwsh" => ("if (Get-Command __omher_si_cwd -ErrorAction Ignore) { 'LOADED'+'-YES' } else { 'LOADED'+'-NO' }", None, false),
                _ => continue,
            };
            if crate::shell_init::for_shell(&e.argv(), &home).is_none() {
                continue; // macOS's /bin/bash 3.2: no integration
            }
            let (out, capture) = capture_output();
            let id = s
                .start_shell_resumable(None, Some(&e.id), None, None, true, &home, 120, 24, capture)
                .unwrap()
                .id;
            let text = || String::from_utf8_lossy(&out.lock().unwrap()).into_owned();
            // the terminal's answer to a cursor position request (PowerShell's line editor asks, and waits for it), as
            // xterm gives in omher
            let asked = std::sync::atomic::AtomicUsize::new(0);
            let answer = || {
                let t = text();
                let n = t.matches("\x1b[6n").count();
                while asked.load(std::sync::atomic::Ordering::SeqCst) < n {
                    let _ = s.write(id, b"\x1b[1;1R");
                    asked.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                }
                t
            };
            let transcript = || {
                let t = text();
                let tail: String = t.chars().rev().take(4000).collect::<Vec<_>>().into_iter().rev().collect();
                let failed = crate::shell_init::psreadline_failure(&t).map(|x| format!(" PSReadLine failed: {x};")).unwrap_or_default();
                format!("{}{failed} ({} bytes, last 4000 characters): {tail:?}", e.path, t.len())
            };
            let pwsh = e.label == "pwsh";
            // A cold pwsh can take over ten seconds to start or run its first line on macOS CI.
            // Give each interactive phase the same bound as shell_init's real-terminal test.
            let phase = Duration::from_secs(if pwsh { 30 } else { 10 });
            let wait_prompt = |n| {
                let keypad = std::cell::OnceCell::new();
                wait_for_within(phase, || integrated_prompt_reads(&answer(), n, pwsh, &keypad, Instant::now()))
            };
            assert!(wait_prompt(1), "the line editor never read at the first prompt: {}", transcript());
            if pwsh {
                // An early Enter can be dropped. A bare tilde can also appear in a path or a
                // history prediction. Wait for this run's trailing comment in the new output.
                let marker = format!("#~{}", std::process::id());
                let from = text().len();
                s.write(id, format!("{loaded} {marker}").as_bytes()).unwrap();
                assert!(wait_for_within(phase, || answer().get(from..).is_some_and(|echo| echo.contains(&marker))),
                    "no echo of the check: {}", transcript());
                s.write(id, b"\r").unwrap();
            } else {
                s.write(id, format!("{loaded}\r").as_bytes()).unwrap();
            }
            assert!(wait_for_within(phase, || answer().contains("LOADED-")), "no answer to the check: {}", transcript());
            assert!(text().contains("LOADED-YES"), "the shell has no omher function: {}", transcript());
            assert!(wait_for(|| { answer(); s.shell_in_front(id) == Some(at_prompt) }), "{}", transcript());
            if let Some(replace) = replace {
                assert!(wait_prompt(2), "the line editor never read at the second prompt: {}", transcript());
                s.write(id, format!("{replace}\r").as_bytes()).unwrap();
                assert!(wait_for(|| s.shell_in_front(id) == Some(false)), "{}", e.path);
            }
            s.close(id);
            ran.push(e.path.clone());
        }
        eprintln!("shells with the integration looked at: {ran:?} of {:?}", s.shells().iter().map(|e| &e.path).collect::<Vec<_>>());
        let _ = std::fs::remove_dir_all(&home);
    }
}

/// A pseudo-terminal and a program that are neither, for the tests of what starts one (here and in daemon.rs).
#[cfg(test)]
pub(crate) mod fake_pty {
    use super::*;
    use portable_pty::ExitStatus;

    /// Both sides of the terminal and its program. `fails`: the handle that cannot be had.
    #[derive(Debug, Clone, Default)]
    pub struct Fake {
        pub fails: Option<&'static str>,
        pub spawned: Arc<AtomicU32>,
        pub waited: Arc<AtomicU32>,
    }

    impl Fake {
        fn handle(&self, name: &'static str) -> Result<(), anyhow::Error> {
            if self.fails == Some(name) {
                return Err(anyhow::anyhow!("no {name}"));
            }
            Ok(())
        }
    }

    impl MasterPty for Fake {
        fn resize(&self, _: PtySize) -> Result<(), anyhow::Error> {
            Ok(())
        }
        fn get_size(&self) -> Result<PtySize, anyhow::Error> {
            Ok(PtySize::default())
        }
        fn try_clone_reader(&self) -> Result<Box<dyn Read + Send>, anyhow::Error> {
            self.handle("reader")?;
            Ok(Box::new(std::io::empty()))
        }
        fn take_writer(&self) -> Result<Box<dyn Write + Send>, anyhow::Error> {
            self.handle("writer")?;
            Ok(Box::new(std::io::sink()))
        }
        #[cfg(unix)]
        fn process_group_leader(&self) -> Option<libc::pid_t> {
            None
        }
        #[cfg(unix)]
        fn as_raw_fd(&self) -> Option<std::os::fd::RawFd> {
            None
        }
        #[cfg(unix)]
        fn tty_name(&self) -> Option<PathBuf> {
            None
        }
    }

    impl SlavePty for Fake {
        fn spawn_command(&self, _: CommandBuilder) -> Result<Box<dyn Child + Send + Sync>, anyhow::Error> {
            self.spawned.fetch_add(1, Ordering::SeqCst);
            Ok(Box::new(self.clone()))
        }
    }

    impl ChildKiller for Fake {
        fn kill(&mut self) -> std::io::Result<()> {
            Ok(())
        }
        fn clone_killer(&self) -> Box<dyn ChildKiller + Send + Sync> {
            Box::new(self.clone())
        }
    }

    impl Child for Fake {
        fn try_wait(&mut self) -> std::io::Result<Option<ExitStatus>> {
            Ok(None)
        }
        fn wait(&mut self) -> std::io::Result<ExitStatus> {
            self.waited.fetch_add(1, Ordering::SeqCst);
            Ok(ExitStatus::with_exit_code(0))
        }
        fn process_id(&self) -> Option<u32> {
            None
        }
        #[cfg(windows)]
        fn as_raw_handle(&self) -> Option<std::os::windows::io::RawHandle> {
            None
        }
    }

    #[test]
    fn apply_wsl_distro_targets_only_wsl_exe_and_valid_distros() {
        let wsl = vec![OsString::from(r"C:\Windows\System32\wsl.exe")];
        assert_eq!(
            apply_wsl_distro(wsl.clone(), Some("Ubuntu-24.04")),
            vec![OsString::from(r"C:\Windows\System32\wsl.exe"), OsString::from("-d"), OsString::from("Ubuntu-24.04")]
        );
        // already has -d: unchanged
        let with_d = vec![OsString::from("wsl.exe"), OsString::from("-d"), OsString::from("Debian")];
        assert_eq!(apply_wsl_distro(with_d.clone(), Some("Ubuntu")), with_d);
        // non-wsl shell: unchanged
        let ps = vec![OsString::from(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"), OsString::from("-NoLogo")];
        assert_eq!(apply_wsl_distro(ps.clone(), Some("Ubuntu")), ps);
        // invalid distro name rejected
        assert_eq!(apply_wsl_distro(wsl.clone(), Some("-e sh")), wsl);
        assert_eq!(apply_wsl_distro(wsl.clone(), None), wsl);
    }
}
