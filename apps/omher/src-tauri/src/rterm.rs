//! A TERMINALS row on another computer (BOUNDARY rule 68): a terminal on a computer the person added under Remote
//! machines (rule 31), or on the server of remote-only mode (rule 47), kept in a tmux session there.
//!
//! omher starts, in a local pseudo-terminal like any TERMINALS row, the person's own `ssh` with a fixed argv
//! ([`start_args`]): the peer link's fixed options, a few more that turn off what would make this start do something
//! other than open that terminal ([`EXTRA_OPTIONS`], `-x`, `-a`), `-t`, the peer's checked host and port, and one fixed
//! remote command ([`attach_command`]) that attaches to, or creates, the tmux session `omher-<id>`. The id is the
//! row's own link id (10 characters of lowercase base32, [`valid_id`]), checked before it is put into that one
//! constant string; nothing typed by anyone and nothing a bot says reaches the argv. Because the session lives in tmux
//! there, the row comes back after a dropped connection, a closed laptop or an omher restart by running the same argv
//! again (the page's reconnect, `src/sessions/rterm.ts`).
//!
//! The person's ssh config applies, as for any `ssh` they run. Before each start the shell runs `ssh -G` with every
//! word of that start (forward.rs's `read_config`: nothing contacted, bounded in time and size) and refuses, naming the
//! setting, when the config would still add a forward, a tunnel, a fork into the background, a remote command, a
//! session type, a null stdin, agent or X11 forwarding or a local command after the arguments above
//! ([`config_refusal`]). How `ssh` reaches and logs in to the host (`ProxyCommand`, `ProxyJump`, `Match exec`, known
//! hosts, keys) stays the config's.
//!
//! When tmux is not there, the remote command exits with [`NO_TMUX`] and starts nothing else: the row says tmux is
//! needed and does not try again. "End the session" is a second fixed argv ([`end_args`]): `tmux kill-session -t
//! =omher-<id>` there, on the person's own click, after the same `ssh -G` look ([`end`]).

use std::ffi::OsStr;
use std::io::{BufRead, BufReader, Read};
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;

use crate::peers::{read_peers, sh_quote, valid_host, valid_port, SSH_OPTIONS};

/// The tmux session's name is this and the row's id.
pub const SESSION_PREFIX: &str = "omher-";
/// The id's length (a TERMINALS row's link id, termLink.ts).
pub const ID_LEN: usize = 10;
/// Options added to the peer link's own ([`SSH_OPTIONS`], which already turn a shared master connection off: its
/// forwards would come with it): no agent or X11 forwarding, no `LocalCommand`, every forward of the config cleared,
/// no tunnel, and no `RemoteCommand` of the config's in place of omher's own. Each is understood by OpenSSH 7.6 and
/// later; the options only later versions know (`ForkAfterAuthentication`, `SessionType`, `StdinNull`) are checked
/// by the look instead, so an older `ssh` still starts.
pub const EXTRA_OPTIONS: [&str; 6] = [
    "ForwardAgent=no",
    "ForwardX11=no",
    "PermitLocalCommand=no",
    "ClearAllForwardings=yes",
    "Tunnel=no",
    "RemoteCommand=none",
];
/// Folders the remote command also looks in for tmux, after the `PATH` the person's login shell gives a command
/// (`ssh host cmd` runs no profile, so a Homebrew or MacPorts tmux is not on it there).
pub const TMUX_DIRS: &str = "/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin";
/// Standard user and package-manager CLI install folders added when running or probing remote harnesses.
pub const REMOTE_CLI_DIRS: &str = "/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin:$HOME/.local/bin:$HOME/.bun/bin:$HOME/.cargo/bin:$HOME/.volta/bin:$HOME/.fnm/current/bin:$HOME/.npm-global/bin:/Applications/Codex.app/Contents/Resources:/Applications/ChatGPT.app/Contents/Resources";
/// Longest remote working directory accepted.
pub const REMOTE_CWD_MAX: usize = 1024;
/// How long a remote probe (`rterm_probe` / `rterm_probe_host`) may take, connect included.
pub const PROBE_WAIT: Duration = Duration::from_secs(8);
/// Cap on bytes read from a remote probe's stdout.
pub const PROBE_MAX_BYTES: usize = 8192;
/// The remote command's exit code when tmux is not on the other computer (still used by End session).
pub const NO_TMUX: u32 = 97;
/// End session's exit code when tmux there has no session of that name (or no server): nothing to end. Its own code,
/// since 1 is also what a login shell that cannot run the script gives (`/bin/false`, nologin, no `sh`).
pub const NO_SESSION: u32 = 98;
/// What only OpenSSH 8.7 and later know. Older `ssh` refuses an unknown `-o` keyword, so these are set at the start
/// only when the look shows this `ssh` knows them ([`knows_later_keys`]); an older one's config cannot set them.
pub const LATER_OPTIONS: [&str; 3] = ["ForkAfterAuthentication=no", "SessionType=default", "StdinNull=no"];
/// How long `ssh -G` may take (forward.rs's own wait).
pub const LOOK_WAIT: Duration = crate::forward::CONFIG_WAIT;
/// How long "End the session" may take, connect included.
pub const END_WAIT: Duration = Duration::from_secs(20);
/// The keys [`config_refusal`] looks at (lower case, as `ssh -G` prints them).
pub const LOOKED_AT: [&str; 12] = [
    "localforward",
    "remoteforward",
    "dynamicforward",
    "tunnel",
    "forkafterauthentication",
    "remotecommand",
    "sessiontype",
    "stdinnull",
    "forwardagent",
    "forwardx11",
    "permitlocalcommand",
    "controlmaster",
];

// ---------------------------------------------------------------------------------------------
// Pure parts
// ---------------------------------------------------------------------------------------------

/// Exactly [`ID_LEN`] characters of lowercase base32 (`a`-`z`, `2`-`7`): a TERMINALS row's link id, never anything a
/// person typed. The only value that goes into the remote command.
pub fn valid_id(id: &str) -> bool {
    id.len() == ID_LEN && id.bytes().all(|b| b.is_ascii_lowercase() || (b'2'..=b'7').contains(&b))
}

/// Where a row runs: a computer of Remote machines by its id, or the server of remote-only mode.
#[derive(Debug, Clone, PartialEq)]
pub enum On {
    Peer(String),
    Server,
}

/// `server`, or a peer id as rule 31 checks it.
pub fn parse_on(on: &str) -> Option<On> {
    if on == "server" {
        return Some(On::Server);
    }
    crate::peers::valid_id(on).then(|| On::Peer(on.to_string()))
}

/// One allow-listed coding agent omher may launch in a remote terminal (fixed metadata; never from the page).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RemoteAgentSpec {
    pub id: &'static str,
    pub program: &'static str,
    pub label: &'static str,
    pub install: &'static str,
}

/// Every allow-listed terminal-capable agent from `sessions::AGENTS` and `acp_agents::ACP_LIST`.
pub const REMOTE_AGENTS: [RemoteAgentSpec; 14] = [
    RemoteAgentSpec { id: "claude", program: "claude", label: "Claude Code", install: "npm i -g @anthropic-ai/claude-code" },
    RemoteAgentSpec { id: "codex", program: "codex", label: "Codex", install: "npm i -g @openai/codex" },
    RemoteAgentSpec { id: "omo", program: "omo", label: "OmO", install: "npm i -g omo-ai" },
    RemoteAgentSpec { id: "omh", program: "omh", label: "oh-my-hermes", install: "curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh" },
    RemoteAgentSpec { id: "pi", program: "pi", label: "pi", install: "npm i -g --ignore-scripts @earendil-works/pi-coding-agent" },
    RemoteAgentSpec { id: "omp", program: "omp", label: "oh-my-pi", install: "curl -fsSL https://omp.sh/install | sh" },
    RemoteAgentSpec { id: "grok", program: "grok", label: "Grok", install: "curl -fsSL https://x.ai/cli/install.sh | bash" },
    RemoteAgentSpec { id: "opencode", program: "opencode", label: "OpenCode", install: "npm install -g opencode-ai" },
    RemoteAgentSpec { id: "gemini", program: "gemini", label: "Gemini CLI", install: "npm install -g @google/gemini-cli" },
    RemoteAgentSpec { id: "qwen", program: "qwen", label: "Qwen Code", install: "npm install -g @qwen-code/qwen-code@latest" },
    RemoteAgentSpec { id: "kimi", program: "kimi", label: "Kimi Code", install: "npm install -g @moonshot-ai/kimi-code" },
    RemoteAgentSpec { id: "copilot", program: "copilot", label: "Copilot CLI", install: "npm install -g @github/copilot" },
    RemoteAgentSpec { id: "cline", program: "cline", label: "Cline", install: "npm install -g cline" },
    RemoteAgentSpec { id: "agy", program: "agy", label: "Antigravity", install: "curl -fsSL https://antigravity.google/cli/install.sh | bash" },
];

/// Look up an allow-listed remote terminal agent by id (`None` for unknown or non-terminal agents).
pub fn remote_agent_spec(id: &str) -> Option<&'static RemoteAgentSpec> {
    REMOTE_AGENTS.iter().find(|a| a.id == id)
}

/// Validate a remote working directory (`~`, `~/...`, or `/...`): bounded, no control chars, `\`, `!`, `.` or `..`
/// segments, or empty path components.
pub fn valid_remote_cwd(cwd: &str) -> bool {
    if cwd == "~" || cwd == "/" {
        return true;
    }
    if cwd.is_empty() || cwd.len() > REMOTE_CWD_MAX || cwd.ends_with('/') {
        return false;
    }
    if cwd.chars().any(|c| c.is_control() || c == '\\' || c == '!') {
        return false;
    }
    let rest = if let Some(r) = cwd.strip_prefix("~/") {
        r
    } else if let Some(r) = cwd.strip_prefix('/') {
        r
    } else {
        return false;
    };
    !rest.is_empty() && rest.split('/').all(|p| !p.is_empty() && p != "." && p != "..")
}

/// What a read-only remote environment probe returns (`rterm_probe` / `rterm_probe_host`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct RemoteProbe {
    pub home: String,
    pub os: String,
    pub arch: String,
    pub has_tmux: bool,
    pub agents: Vec<String>,
}

/// POSIX shell snippet that augments `PATH` with common CLI install directories and nvm node bins.
fn remote_path_setup() -> String {
    format!(
        "if [ -n \"${{ZSH_VERSION:-}}\" ]; then setopt NULL_GLOB; fi; \
         PATH=\"$PATH:{REMOTE_CLI_DIRS}\"; for _d in \"$HOME\"/.nvm/versions/node/*/bin; do [ -d \"$_d\" ] && PATH=\"$_d:$PATH\"; done; export PATH"
    )
}

/// Wrap a POSIX `sh` body so a POSIX login shell (`zsh`, `bash`, `sh`, `dash`, `ksh`, `ash`) loads login profiles
/// first, while a non-POSIX `$SHELL` (e.g., `fish`, `csh`) still executes the POSIX snippet via `sh`.
fn run_in_login_shell(inner: &str) -> String {
    let q = sh_quote(inner);
    format!("_s=\"${{SHELL:-/bin/sh}}\"; case \"$_s\" in */zsh|*/bash|*/sh|*/dash|*/ksh|*/ash) exec \"$_s\" -l -c {q} ;; *) exec sh -c {q} ;; esac")
}

/// The one script the other computer's `sh` runs, with only the checked id put in: `tmux` on the `PATH` or in
/// [`TMUX_DIRS`], else exit [`NO_TMUX`]; then `then`, fixed words with the id in them.
pub(crate) fn script(id: &str, then: &str) -> Option<String> {
    valid_id(id).then(|| format!("PATH=\"$PATH:{TMUX_DIRS}\"; command -v tmux >/dev/null 2>&1 || exit {NO_TMUX}; {then}"))
}

/// The remote command that opens a row: attaches to or creates tmux session `omher-<id>` when tmux is installed, or
/// prints a single notice and opens a plain login shell over the SSH PTY when tmux is missing. Optionally changes to
/// a validated remote folder and runs an allow-listed agent program (falling back to the remote login shell with an
/// install hint when that program is missing).
pub fn attach_command_with(id: &str, agent: Option<&str>, cwd: Option<&str>) -> Option<String> {
    if !valid_id(id) {
        return None;
    }
    let spec = match agent {
        Some(a) if !a.is_empty() => Some(remote_agent_spec(a)?),
        _ => None,
    };
    let dir = match cwd.map(str::trim) {
        Some("") | Some("~") | None => None,
        Some(d) => {
            if !valid_remote_cwd(d) {
                return None;
            }
            Some(d)
        }
    };
    let no_tmux_msg = "printf '\\033[33m[omher] tmux is not installed here; opening a plain SSH session (ends on disconnect; brew install tmux).\\033[0m\\n'";
    let outer = if spec.is_none() && dir.is_none() {
        format!(
            "PATH=\"$PATH:{TMUX_DIRS}\"; if command -v tmux >/dev/null 2>&1; then exec tmux new-session -A -s {SESSION_PREFIX}{id}; else {no_tmux_msg}; exec \"${{SHELL:-/bin/sh}}\" -l; fi"
        )
    } else {
        let mut inner = remote_path_setup();
        if let Some(d) = dir {
            let cd_target = if let Some(rel) = d.strip_prefix("~/") {
                format!("\"$HOME\"/{}", sh_quote(rel))
            } else {
                sh_quote(d)
            };
            inner.push_str(&format!(
                "; cd -- {cd_target} 2>/dev/null || printf '\\033[33m[omher] Folder not found on this computer, starting in home: %s\\033[0m\\n' {}",
                sh_quote(d)
            ));
        }
        if let Some(a) = spec {
            inner.push_str(&format!(
                "; if command -v {} >/dev/null 2>&1; then {}; else printf '\\033[33m[omher] %s (%s) is not installed on this computer.\\033[0m\\n\\033[2mInstall: %s\\033[0m\\n\\n' {} {} {}; fi",
                a.program,
                a.program,
                sh_quote(a.label),
                sh_quote(a.program),
                sh_quote(a.install)
            ));
        }
        inner.push_str("; exec \"${SHELL:-/bin/sh}\" -l");
        let login = run_in_login_shell(&inner);
        format!(
            "PATH=\"$PATH:{TMUX_DIRS}\"; if command -v tmux >/dev/null 2>&1; then exec tmux new-session -A -s {SESSION_PREFIX}{id} {}; else {no_tmux_msg}; {login}; fi",
            sh_quote(&login)
        )
    };
    Some(format!("sh -c {}", sh_quote(&outer)))
}

/// The remote command that opens a plain shell row: attach to `omher-<id>`, or create it (`new-session -A`), falling
/// back to a login shell when tmux is not installed. `None` for an id that is not one.
pub fn attach_command(id: &str) -> Option<String> {
    attach_command_with(id, None, None)
}

/// Fixed read-only remote command that checks `$HOME`, OS/arch, `tmux`, and allow-listed agent binaries.
pub fn probe_command() -> String {
    let checks: Vec<String> = REMOTE_AGENTS
        .iter()
        .map(|a| format!("command -v {} >/dev/null 2>&1 && _a=\"$_a {}\"", a.program, a.id))
        .collect();
    let inner = format!(
        "{}; _t=0; command -v tmux >/dev/null 2>&1 && _t=1; _a=''; {}; printf 'OMHER_PROBE_HOME %s\\nOMHER_PROBE_OS %s\\nOMHER_PROBE_ARCH %s\\nOMHER_PROBE_TMUX %s\\nOMHER_PROBE_AGENTS%s\\n' \"$HOME\" \"$(uname -s 2>/dev/null || echo unknown)\" \"$(uname -m 2>/dev/null || echo unknown)\" \"$_t\" \"$_a\"",
        remote_path_setup(),
        checks.join("; ")
    );
    format!("sh -c {}", sh_quote(&run_in_login_shell(&inner)))
}

/// Parse the tagged lines printed by [`probe_command`]. Unknown agent ids or control characters are dropped.
pub fn parse_probe(text: &str) -> Option<RemoteProbe> {
    let mut home = None;
    let mut os = String::new();
    let mut arch = String::new();
    let mut has_tmux = false;
    let mut agents = Vec::new();
    let clean = |s: &str, max: usize| -> String {
        s.trim().chars().filter(|c| !c.is_control()).take(max).collect()
    };
    for line in text.lines() {
        if let Some(v) = line.strip_prefix("OMHER_PROBE_HOME ") {
            let h = clean(v, REMOTE_CWD_MAX);
            if !h.is_empty() {
                home = Some(h);
            }
        } else if let Some(v) = line.strip_prefix("OMHER_PROBE_OS ") {
            os = clean(v, 40);
        } else if let Some(v) = line.strip_prefix("OMHER_PROBE_ARCH ") {
            arch = clean(v, 40);
        } else if let Some(v) = line.strip_prefix("OMHER_PROBE_TMUX ") {
            has_tmux = v.trim() == "1";
        } else if let Some(v) = line.strip_prefix("OMHER_PROBE_AGENTS") {
            for tok in v.split_whitespace() {
                if remote_agent_spec(tok).is_some() && !agents.iter().any(|x| x == tok) {
                    agents.push(tok.to_string());
                }
            }
        }
    }
    Some(RemoteProbe {
        home: home?,
        os: if os.is_empty() { "unknown".into() } else { os },
        arch: if arch.is_empty() { "unknown".into() } else { arch },
        has_tmux,
        agents,
    })
}

/// The remote command that ends it: `kill-session` on the exact name ("If the session name is prefixed with an '=',
/// only an exact match is accepted", tmux(1)), so no other session whose name starts the same is touched; when tmux
/// has no such session, exit [`NO_SESSION`] instead (`has-session`: "Report an error and exit with 1 if the specified
/// session does not exist").
pub fn end_command(id: &str) -> Option<String> {
    let name = format!("={SESSION_PREFIX}{id}");
    script(id, &format!("tmux has-session -t {name} 2>/dev/null || exit {NO_SESSION}; exec tmux kill-session -t {name}")).map(|s| format!("sh -c {}", sh_quote(&s)))
}

/// Whether `ssh -G`'s output shows this `ssh` knows the keys of [`LATER_OPTIONS`] (it prints each with its value).
pub fn knows_later_keys(text: &str) -> bool {
    text.lines().any(|l| {
        let k = l.trim().split(char::is_whitespace).next().unwrap_or("").to_ascii_lowercase();
        matches!(k.as_str(), "forkafterauthentication" | "sessiontype" | "stdinnull")
    })
}

/// `args` (a start's or End session's) with [`LATER_OPTIONS`] after the fixed options.
pub fn with_later(args: &[String]) -> Vec<String> {
    let at = 2 * (SSH_OPTIONS.len() + EXTRA_OPTIONS.len());
    let mut a = args[..at.min(args.len())].to_vec();
    for o in LATER_OPTIONS {
        a.push("-o".into());
        a.push(o.into());
    }
    a.extend_from_slice(&args[at.min(args.len())..]);
    a
}

/// The `ssh` this computer runs for these rows, so the look, the start and End session all run that one file (Rust's
/// own search puts the application folder and System32 first on Windows, the pseudo-terminal's search `PATH`): the
/// first folder of `path` that is absolute *for `os`* (read from the text, never from the computer the code runs on)
/// holding a program [`ssh_names`] names, as that full path. Pure apart from `is_program`, so both shapes of input are
/// tested on every platform.
pub fn find_ssh<X: Fn(&str) -> bool>(path: Option<&str>, pathext: Option<&str>, os: crate::bridge::Os, is_program: X) -> Option<String> {
    let windows = os == crate::bridge::Os::Windows;
    let names = ssh_names(pathext, os);
    path?
        .split(if windows { ';' } else { ':' })
        .map(str::trim)
        .filter(|d| absolute_for(d, os))
        .flat_map(|d| {
            let d = d.trim_end_matches(if windows { &['\\', '/'][..] } else { &['/'][..] }).to_string();
            names.iter().map(move |n| if windows { format!("{d}\\{n}") } else { format!("{d}/{n}") }).collect::<Vec<_>>()
        })
        .find(|p| is_program(p))
}

/// The file names that start `ssh`: `ssh` on macOS and Linux; on Windows `ssh` with each extension of `PATHEXT` in its
/// order (`.COM;.EXE` when it is unset), keeping only `.com` and `.exe`: a `.bat` or `.cmd` shim would run through
/// `cmd.exe`, which reads the remote command's quotes its own way.
pub fn ssh_names(pathext: Option<&str>, os: crate::bridge::Os) -> Vec<String> {
    if os != crate::bridge::Os::Windows {
        return vec!["ssh".into()];
    }
    pathext
        .filter(|v| !v.trim().is_empty())
        .unwrap_or(".COM;.EXE")
        .split(';')
        .map(|e| e.trim().to_ascii_lowercase())
        .filter(|e| e == ".exe" || e == ".com")
        .map(|e| format!("ssh{e}"))
        .collect()
}

/// A folder written as an absolute one for `os`: `/…` on macOS and Linux; on Windows a drive (`C:\…`, `C:/…`) or a share
/// (`\\server\share`), never a drive-relative `C:x` or a rooted `\x`.
fn absolute_for(d: &str, os: crate::bridge::Os) -> bool {
    if os != crate::bridge::Os::Windows {
        return d.starts_with('/');
    }
    let b = d.as_bytes();
    (b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && (b[2] == b'\\' || b[2] == b'/')) || d.starts_with("\\\\")
}

/// [`find_ssh`] on this computer's `PATH`, or why not.
pub fn ssh_here() -> Result<std::path::PathBuf, String> {
    let (path, pathext) = (std::env::var("PATH").ok(), std::env::var("PATHEXT").ok());
    find_ssh(path.as_deref(), pathext.as_deref(), crate::bridge::Os::current(), |p| crate::sessions::is_program_file(Path::new(p)))
        .map(std::path::PathBuf::from)
        .ok_or_else(|| "ssh is not on this computer".to_string())
}

pub(crate) fn options(a: &mut Vec<String>) {
    for o in SSH_OPTIONS.iter().chain(EXTRA_OPTIONS.iter()) {
        a.push("-o".into());
        a.push((*o).into());
    }
}

pub(crate) fn target_words(a: &mut Vec<String>, host: &str, port: Option<u16>) {
    if let Some(p) = port {
        a.push("-p".into());
        a.push(p.to_string());
    }
    a.push("--".into());
    a.push(host.into());
}

/// The whole argv after `ssh` for the row: fixed words, the checked host and port, and the remote command with the
/// checked id, optional allow-listed agent and optional checked working directory. `-t`: a terminal there; `-x`, `-a`:
/// no X11 or agent forwarding.
pub fn start_args_with(host: &str, port: Option<u16>, id: &str, agent: Option<&str>, cwd: Option<&str>) -> Option<Vec<String>> {
    if !valid_host(host) || !valid_port(port) {
        return None;
    }
    let cmd = attach_command_with(id, agent, cwd)?;
    let mut a = Vec::new();
    options(&mut a);
    a.push("-t".into());
    a.push("-x".into());
    a.push("-a".into());
    target_words(&mut a, host, port);
    a.push(cmd);
    Some(a)
}

/// The whole argv after `ssh` for a plain shell row.
pub fn start_args(host: &str, port: Option<u16>, id: &str) -> Option<Vec<String>> {
    start_args_with(host, port, id, None, None)
}

/// The argv after `ssh` for the read-only remote environment probe: the same options, no terminal (`-T`), and
/// [`probe_command`].
pub fn probe_args(host: &str, port: Option<u16>) -> Option<Vec<String>> {
    if !valid_host(host) || !valid_port(port) {
        return None;
    }
    let mut a = Vec::new();
    options(&mut a);
    a.push("-T".into());
    a.push("-x".into());
    a.push("-a".into());
    target_words(&mut a, host, port);
    a.push(probe_command());
    Some(a)
}

/// The argv after `ssh` for "End the session": the same options, no terminal (`-T`), and [`end_command`].
pub fn end_args(host: &str, port: Option<u16>, id: &str) -> Option<Vec<String>> {
    if !valid_host(host) || !valid_port(port) {
        return None;
    }
    let cmd = end_command(id)?;
    let mut a = Vec::new();
    options(&mut a);
    a.push("-T".into());
    a.push("-x".into());
    a.push("-a".into());
    target_words(&mut a, host, port);
    a.push(cmd);
    Some(a)
}

/// The look before a start: `-G` and every word of that start, the remote command included, so a `Match` on how
/// `ssh` was started decides as it will for the start. `-G` prints the configuration and contacts no host.
pub fn look_args(start: &[String]) -> Vec<String> {
    std::iter::once("-G".to_string()).chain(start.iter().cloned()).collect()
}

/// The config's spelling of a key `ssh -G` prints in lower case.
fn key_name(k: &str) -> &'static str {
    match k {
        "localforward" => "LocalForward",
        "remoteforward" => "RemoteForward",
        "dynamicforward" => "DynamicForward",
        "tunnel" => "Tunnel",
        "forkafterauthentication" => "ForkAfterAuthentication",
        "remotecommand" => "RemoteCommand",
        "sessiontype" => "SessionType",
        "stdinnull" => "StdinNull",
        "forwardagent" => "ForwardAgent",
        "forwardx11" => "ForwardX11",
        "permitlocalcommand" => "PermitLocalCommand",
        _ => "ControlMaster",
    }
}

/// Why `ssh -G`'s output (for the start, arguments included) rules the start out, `None` when it does not. What the
/// arguments turned off must read off (a forward, a tunnel other than `false`, a remote command other than `none`,
/// agent or X11 forwarding, a local command, a master connection), and what only later versions can turn off by
/// argument must be at its default where that version prints it: `ForkAfterAuthentication no`, `SessionType
/// default`, `StdinNull no` (an older `ssh` prints none of them, and its config cannot set them). Output with no
/// `host` line (not `ssh -G`'s, or empty) refuses too.
pub fn config_refusal(text: &str) -> Option<String> {
    let mut host = false;
    for line in text.lines() {
        let line = line.trim();
        let (k, v) = line.split_once(char::is_whitespace).map_or((line, ""), |(k, v)| (k, v.trim()));
        let k = k.to_ascii_lowercase();
        if !LOOKED_AT.contains(&k.as_str()) {
            host |= k == "host";
            continue;
        }
        let off = |want: &[&str]| want.iter().any(|w| v.eq_ignore_ascii_case(w));
        let bad = match k.as_str() {
            "tunnel" => !off(&["false", "no"]),
            "remotecommand" => !v.is_empty() && !off(&["none"]),
            "sessiontype" => !off(&["default"]),
            "forkafterauthentication" | "stdinnull" | "forwardagent" | "forwardx11" | "permitlocalcommand" => !off(&["no"]),
            "controlmaster" => !off(&["false", "no"]),
            _ => true, // any forward still there
        };
        if bad {
            let said = format!(
                "your ssh config for this computer sets {} {v}; omher opens a terminal there only for a host whose config adds no forward, tunnel, fork, remote command or session type of its own",
                key_name(&k)
            );
            return Some(crate::forward::failure_line(&[said], ""));
        }
    }
    (!host).then(|| "ssh -G printed no config for this computer".to_string())
}

/// The host and port of `on`: a computer's row of `~/.omher/peers.json` (checked on read, rule 31) while omher runs
/// on this computer, or the server of `~/.omher/remote.json` (checked on read, rule 47) while it runs on one.
pub fn target(home: &Path, remote_active: bool, on: &str) -> Result<(String, Option<u16>), String> {
    match parse_on(on).ok_or("not a computer omher knows")? {
        On::Server => {
            if !remote_active {
                return Err("omher does not run on a server now".into());
            }
            let m = crate::remote::read_mode(home).ok_or("omher does not run on a server now")?;
            Ok((m.host, m.port))
        }
        On::Peer(id) => {
            if remote_active {
                return Err("remote machines are off while omher runs on a server; use this computer first".into());
            }
            let p = read_peers(home).into_iter().find(|p| p.id == id).ok_or("that computer is no longer under Remote machines")?;
            Ok((p.host, p.port))
        }
    }
}

/// What "End the session" came to, from the remote command's exit code: `true`, ended (0); `false`, nothing to end
/// there ([`NO_SESSION`]: tmux has no such session, or no tmux server runs); no tmux; `ssh`'s own failure (255, a
/// signal) with its last line; and any other code, the script could not run there (1 from `/bin/false`, a nologin
/// shell or no `sh`), with its code and last line.
pub fn end_outcome(code: Option<i32>, last: &str) -> Result<bool, String> {
    match code {
        Some(0) => Ok(true),
        Some(c) if c == NO_SESSION as i32 => Ok(false),
        Some(c) if c == NO_TMUX as i32 => Err("tmux is not on that computer".into()),
        Some(255) | None => Err(crate::forward::failure_line(&[last.to_string()], "ssh could not reach that computer")),
        Some(c) => Err(crate::forward::failure_line(&[last.to_string()], &format!("the command could not run on that computer (exit {c})"))),
    }
}

/// The look for `args`, and the args the start then takes: refused for what [`config_refusal`] names; when this `ssh`
/// knows [`LATER_OPTIONS`]' keys they are added and the very words of the start are looked at once more.
pub(crate) fn looked(program: &OsStr, args: Vec<String>, wait: Duration) -> Result<Vec<String>, String> {
    let config = crate::forward::read_config(program, &look_args(&args), wait)?;
    if let Some(why) = config_refusal(&config) {
        return Err(why);
    }
    if !knows_later_keys(&config) {
        return Ok(args);
    }
    let args = with_later(&args);
    let config = crate::forward::read_config(program, &look_args(&args), wait)?;
    if let Some(why) = config_refusal(&config) {
        return Err(why);
    }
    Ok(args)
}

// ---------------------------------------------------------------------------------------------
// The starts
// ---------------------------------------------------------------------------------------------

/// The argv after `ssh` for row `id` on `on` (with optional allow-listed agent and checked remote folder), after the
/// look found nothing that would make the start do something else; why not in one line.
pub fn prepare_with(program: &OsStr, home: &Path, remote_active: bool, on: &str, id: &str, agent: Option<&str>, cwd: Option<&str>, wait: Duration) -> Result<Vec<String>, String> {
    if !valid_id(id) {
        return Err("not a session id omher made".into());
    }
    if let Some(a) = agent {
        if !a.is_empty() && remote_agent_spec(a).is_none() {
            return Err("unknown agent".into());
        }
    }
    if let Some(d) = cwd.map(str::trim) {
        if !d.is_empty() && !valid_remote_cwd(d) {
            return Err("not a remote folder omher can use".into());
        }
    }
    let (host, port) = target(home, remote_active, on)?;
    let args = start_args_with(&host, port, id, agent, cwd).ok_or("not a host omher can use")?;
    looked(program, args, wait)
}

/// The argv after `ssh` for a plain shell row `id` on `on`.
pub fn prepare(program: &OsStr, home: &Path, remote_active: bool, on: &str, id: &str, wait: Duration) -> Result<Vec<String>, String> {
    prepare_with(program, home, remote_active, on, id, None, None, wait)
}

/// "End the session" of row `id` on `on`, on the person's own click: the look (at most `look_wait`), then `ssh` with
/// [`end_args`] (fixed argv, no shell, nothing on stdin, its own process group, at most `wait`, only its last error line
/// kept).
pub fn end(program: &OsStr, home: &Path, remote_active: bool, on: &str, id: &str, look_wait: Duration, wait: Duration) -> Result<bool, String> {
    if !valid_id(id) {
        return Err("not a session id omher made".into());
    }
    let (host, port) = target(home, remote_active, on)?;
    let args = end_args(&host, port, id).ok_or("not a host omher can use")?;
    let args = looked(program, args, look_wait)?;
    let (code, _out, last) = run_ssh_once(program, &args, wait, 0)?;
    end_outcome(code, &last)
}

/// Read-only probe of a saved remote computer (`on`): `$HOME`, OS/arch, `tmux`, and installed allow-listed agents.
pub fn probe(program: &OsStr, home: &Path, remote_active: bool, on: &str, look_wait: Duration, wait: Duration) -> Result<RemoteProbe, String> {
    let (host, port) = target(home, remote_active, on)?;
    probe_host(program, &host, port, look_wait, wait)
}

/// Read-only probe of a checked SSH target (`host`, `port`): runs `ssh -G` look first, then the fixed [`probe_args`].
pub fn probe_host(program: &OsStr, host: &str, port: Option<u16>, look_wait: Duration, wait: Duration) -> Result<RemoteProbe, String> {
    let args = probe_args(host, port).ok_or("not a host omher can use")?;
    let args = looked(program, args, look_wait)?;
    let (code, out, last) = run_ssh_once(program, &args, wait, PROBE_MAX_BYTES)?;
    match code {
        Some(0) => parse_probe(&out).ok_or_else(|| "could not read that computer's environment".into()),
        Some(255) | None => Err(crate::forward::failure_line(&[last], "ssh could not reach that computer")),
        Some(c) => Err(crate::forward::failure_line(&[last], &format!("could not inspect that computer (exit {c})"))),
    }
}

/// The ONE place this module spawns `ssh` (End session and read-only remote probe). Captures up to `max_stdout` bytes
/// of stdout (0 = `/dev/null`) and the last non-empty stderr line, bounded by `wait`.
fn run_ssh_once(program: &OsStr, args: &[String], wait: Duration, max_stdout: usize) -> Result<(Option<i32>, String, String), String> {
    crate::session_end::may_start()?; // nothing new starts while omher is quitting
    let mut cmd = Command::new(program);
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(if max_stdout > 0 { Stdio::piped() } else { Stdio::null() })
        .stderr(Stdio::piped());
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
    crate::bridge::no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    let mut child = cmd.spawn().map_err(|e| {
        if e.kind() == std::io::ErrorKind::NotFound {
            "ssh is not on this computer".to_string()
        } else {
            format!("could not start ssh: {e}")
        }
    })?;
    let out_buf: Arc<Mutex<Vec<u8>>> = Arc::new(Mutex::new(Vec::new()));
    if max_stdout > 0 {
        if let Some(mut stdout) = child.stdout.take() {
            let b = Arc::clone(&out_buf);
            thread::spawn(move || {
                let mut chunk = [0u8; 1024];
                let mut total = 0usize;
                while let Ok(n) = stdout.read(&mut chunk) {
                    if n == 0 {
                        break;
                    }
                    if total < max_stdout {
                        let take = n.min(max_stdout - total);
                        b.lock().unwrap().extend_from_slice(&chunk[..take]);
                        total += take;
                    }
                }
            });
        }
    }
    let last: Arc<Mutex<String>> = Arc::new(Mutex::new(String::new()));
    if let Some(err) = child.stderr.take() {
        let l = Arc::clone(&last);
        thread::spawn(move || {
            for line in BufReader::new(err).lines().map_while(Result::ok) {
                if !line.trim().is_empty() {
                    *l.lock().unwrap() = line;
                }
            }
        });
    }
    let deadline = Instant::now() + wait;
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(20)),
            _ => {
                stop(child);
                return Err("that computer did not answer in time".into());
            }
        }
    };
    thread::sleep(Duration::from_millis(50)); // the readers' last bytes
    let out = String::from_utf8_lossy(&out_buf.lock().unwrap()).into_owned();
    let line = last.lock().unwrap().clone();
    Ok((status.code(), out, line))
}

/// Stop a hung end's `ssh` and its group, and wait for it.
fn stop(mut child: Child) {
    #[cfg(unix)]
    {
        let group = child.id() as libc::pid_t;
        // SAFETY: kill(2) on the group this module made for the child; no memory is touched
        unsafe { libc::kill(-group, libc::SIGKILL) };
    }
    let _ = child.kill();
    let _ = child.wait();
}

// ---------------------------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    const ID: &str = "abcd2345wx";
    /// The wait a test gives a stand-in that answers: long enough for a loaded machine (several builds at once, a slow
    /// runner), so only the tests about a timeout meet one, and those make the stand-in block for certain.
    const ANSWERS: Duration = Duration::from_secs(60);
    const OPTS: [&str; 26] = [
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=5", "-o",
        "ServerAliveCountMax=3", "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "ForwardAgent=no", "-o", "ForwardX11=no",
        "-o", "PermitLocalCommand=no", "-o", "ClearAllForwardings=yes", "-o", "Tunnel=no", "-o", "RemoteCommand=none",
    ];
    const ATTACH: &str = "sh -c 'PATH=\"$PATH:/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin\"; if command -v tmux >/dev/null 2>&1; then exec tmux new-session -A -s omher-abcd2345wx; else printf '\"'\"'\\033[33m[omher] tmux is not installed here; opening a plain SSH session (ends on disconnect; brew install tmux).\\033[0m\\n'\"'\"'; exec \"${SHELL:-/bin/sh}\" -l; fi'";
    const KILL: &str = "sh -c 'PATH=\"$PATH:/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin\"; command -v tmux >/dev/null 2>&1 || exit 97; tmux has-session -t =omher-abcd2345wx 2>/dev/null || exit 98; exec tmux kill-session -t =omher-abcd2345wx'";

    #[test]
    fn the_id_is_ten_characters_of_lowercase_base32_and_nothing_else() {
        for ok in ["abcd2345wx", "aaaaaaaaaa", "2222277777", "zzzzzzzzzz"] {
            assert!(valid_id(ok), "{ok}");
        }
        for bad in [
            "", "abcd2345w", "abcd2345wxy", "ABCD2345WX", "abcd2345w1", "abcd2345w8", "abcd2345w0", "abcd 345wx", "abcd;345wx", "abcd'345wx",
            "abcd-345wx", "abcd$345wx", "abcd\n345wx", "abcd2345wé", "../../etc/", "abcd2345w\0",
        ] {
            assert!(!valid_id(bad), "{bad:?}");
        }
    }

    #[test]
    fn where_a_row_runs_is_the_server_or_a_peer_id() {
        assert_eq!(parse_on("server"), Some(On::Server));
        assert_eq!(parse_on("mac-mini"), Some(On::Peer("mac-mini".into())));
        for bad in ["", "Server", "-oProxyCommand=x", "mini box", "fold", "agent", "a/b", &"a".repeat(33)] {
            assert_eq!(parse_on(bad), None, "{bad}");
        }
    }

    #[test]
    fn the_remote_commands_are_one_constant_string_with_only_the_id_put_in() {
        assert_eq!(attach_command(ID).unwrap(), ATTACH);
        assert_eq!(end_command(ID).unwrap(), KILL);
        // another id changes only the id
        assert_eq!(attach_command("zzzzzzzzzz").unwrap(), ATTACH.replace(ID, "zzzzzzzzzz"));
        for bad in ["", "x'; rm -rf ~; '", "ABCDEFGHIJ", "abcd2345w"] {
            assert_eq!(attach_command(bad), None, "{bad}");
            assert_eq!(end_command(bad), None, "{bad}");
        }
    }

    #[test]
    fn the_start_argv_is_fixed_apart_from_host_port_and_id() {
        let a = start_args("demo@mini", Some(2222), ID).unwrap();
        let mut want = s(&OPTS);
        want.extend(s(&["-t", "-x", "-a", "-p", "2222", "--", "demo@mini", ATTACH]));
        assert_eq!(a, want);
        let b = start_args("mini", None, ID).unwrap();
        let mut want = s(&OPTS);
        want.extend(s(&["-t", "-x", "-a", "--", "mini", ATTACH]));
        assert_eq!(b, want);
        // the remote command is one word, the last, after the host; nothing forwards, forks or skips the command
        assert_eq!(b[b.len() - 3], "--");
        for w in ["-L", "-R", "-D", "-f", "-N", "-n", "-g", "-W", "-w", "-A", "-X", "-Y", "-s", "-M", "-S"] {
            assert!(!a.iter().any(|x| x == w), "{w}");
        }
        // a host or port omher would not use, and an id that is not one, give no argv
        assert_eq!(start_args("-oProxyCommand=x", None, ID), None);
        assert_eq!(start_args("mini;reboot", None, ID), None);
        assert_eq!(start_args("mini", Some(0), ID), None);
        assert_eq!(start_args("mini", None, "abc"), None);
    }

    #[test]
    fn the_end_argv_is_the_same_options_with_no_terminal_and_the_kill() {
        let a = end_args("demo@mini", Some(2222), ID).unwrap();
        let mut want = s(&OPTS);
        want.extend(s(&["-T", "-x", "-a", "-p", "2222", "--", "demo@mini", KILL]));
        assert_eq!(a, want);
        assert_eq!(end_args("mini", None, "nope"), None);
        assert_eq!(end_args("bad host", None, ID), None);
    }

    #[test]
    fn remote_agents_and_cwd_are_strictly_validated() {
        for ok in ["claude", "codex", "omo", "omh", "agy", "grok", "opencode", "gemini", "qwen", "kimi", "copilot", "cline", "pi", "omp"] {
            assert!(remote_agent_spec(ok).is_some(), "{ok}");
            let cmd = attach_command_with(ID, Some(ok), Some("~/work/app")).unwrap();
            assert!(cmd.contains("omher-abcd2345wx"), "{ok}");
            assert!(cmd.contains("is not installed on this computer"), "{ok}");
            assert!(cmd.contains("tmux is not installed here"), "{ok}");
        }
        for bad in ["dsh", "rm -rf /", "claude;id", "$(whoami)", "unknown", "shell"] {
            assert_eq!(remote_agent_spec(bad), None, "{bad}");
            assert_eq!(attach_command_with(ID, Some(bad), None), None, "{bad}");
        }
        for ok in ["~", "/", "~/work", "~/work/my app", "/Users/demo/code"] {
            assert!(valid_remote_cwd(ok), "{ok}");
        }
        assert!(!valid_remote_cwd(""));
        for bad in ["work", "../etc", "~/../etc", "/a//b", "/a/./b", "/a/", "/a\\b", "/a!b", "/a\nb"] {
            assert!(!valid_remote_cwd(bad), "{bad:?}");
            assert_eq!(attach_command_with(ID, Some("claude"), Some(bad)), None, "{bad:?}");
        }
    }

    #[cfg(unix)]
    #[test]
    fn remote_path_setup_handles_absent_and_installed_nvm_bins() {
        let home = std::env::temp_dir().join(format!("omher-nvm-{}", std::process::id()));
        std::fs::create_dir(&home).unwrap();
        let bin = home.join(".nvm/versions/node/v24/bin");
        for installed in [false, true] {
            if installed {
                std::fs::create_dir_all(&bin).unwrap();
            }
            for shell in ["/bin/sh", "/bin/zsh"] {
                if !std::path::Path::new(shell).is_file() {
                    continue;
                }
                let mut command = std::process::Command::new(shell);
                if shell.ends_with("zsh") {
                    command.arg("-f");
                }
                let result = command.env_clear().env("HOME", &home).env("PATH", "/usr/bin:/bin")
                    .args(["-c", &format!(r#"{}; printf '%s' "$PATH""#, remote_path_setup())]).output().unwrap();
                assert!(result.status.success(), "{shell}: {}", String::from_utf8_lossy(&result.stderr));
                let path = String::from_utf8(result.stdout).unwrap();
                assert_eq!(std::env::split_paths(&path).any(|p| p == bin), installed);
            }
        }
        std::fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn probe_parses_tagged_output_and_filters_unknown_agents() {
        let raw = "banner noise\nOMHER_PROBE_HOME /Users/demo\nOMHER_PROBE_OS Darwin\nOMHER_PROBE_ARCH arm64\nOMHER_PROBE_TMUX 1\nOMHER_PROBE_AGENTS claude agy omh evil_bin claude\n";
        let got = parse_probe(raw).unwrap();
        assert_eq!(got.home, "/Users/demo");
        assert_eq!(got.os, "Darwin");
        assert_eq!(got.arch, "arm64");
        assert!(got.has_tmux);
        assert_eq!(got.agents, vec!["claude", "agy", "omh"]);
        assert_eq!(parse_probe("no home line here"), None);
    }

    #[test]
    fn the_look_is_the_start_with_g_in_front() {
        let a = start_args("demo@mini", Some(2222), ID).unwrap();
        let l = look_args(&a);
        assert_eq!(l[0], "-G");
        assert_eq!(l[1..], a[..]);
    }

    /// `ssh -G` (OpenSSH 10.3) for a host whose config sets forwards, a remote command, agent and X11 forwarding, a
    /// tunnel, a local command and a master, printed with the start's arguments: all of them read off (abridged).
    const CLEARED: &str = "host bad\nhostname 192.0.2.1\nbatchmode yes\ncontrolmaster false\nclearallforwardings yes\nforwardx11 no\n\
permitlocalcommand no\nrequesttty true\nsessiontype default\nstdinnull no\nforkafterauthentication no\ntunnel false\n\
localcommand echo hi\nforwardagent no\nproxycommand ssh -W %h:%p jump\n";

    #[test]
    fn a_config_the_arguments_turned_off_passes() {
        assert_eq!(config_refusal(CLEARED), None);
        // an older ssh prints no forkafterauthentication, sessiontype or stdinnull line
        assert_eq!(config_refusal("host mini\ntunnel false\nforwardagent no\nforwardx11 no\n"), None);
        assert_eq!(config_refusal("host mini\nremotecommand none\ncontrolmaster no\n"), None);
    }

    #[test]
    fn what_the_arguments_cannot_turn_off_or_did_not_refuses() {
        for (line, name) in [
            ("forkafterauthentication yes", "ForkAfterAuthentication yes"),
            ("sessiontype none", "SessionType none"),
            ("sessiontype subsystem", "SessionType subsystem"),
            ("stdinnull yes", "StdinNull yes"),
            ("localforward 9001 [10.0.0.5]:22", "LocalForward 9001 [10.0.0.5]:22"),
            ("remoteforward 9002 [localhost]:22", "RemoteForward 9002 [localhost]:22"),
            ("dynamicforward 9003", "DynamicForward 9003"),
            ("tunnel point-to-point", "Tunnel point-to-point"),
            ("remotecommand uptime", "RemoteCommand uptime"),
            ("forwardagent yes", "ForwardAgent yes"),
            ("forwardx11 yes", "ForwardX11 yes"),
            ("permitlocalcommand yes", "PermitLocalCommand yes"),
            ("controlmaster auto", "ControlMaster auto"),
        ] {
            let why = config_refusal(&format!("{CLEARED}{line}\n")).unwrap_or_else(|| panic!("{line} passed"));
            assert!(why.starts_with(&format!("your ssh config for this computer sets {name};")), "{why}");
            assert!(config_refusal(&format!("{line}\n{CLEARED}")).is_some(), "{line}");
        }
        // a secret in a remote command is masked in the line shown
        let why = config_refusal("host mini\nremotecommand curl -H token=ghp_abcdefghijklmnopqrstuvwxyz0123456789\n").unwrap();
        assert!(!why.contains("ghp_abcdefghijklmnopqrstuvwxyz0123456789"), "{why}");
        assert_eq!(config_refusal("").as_deref(), Some("ssh -G printed no config for this computer"));
        assert!(config_refusal("usage: ssh [-46AaCfGgKkMNnqsTtVvXxYy]\n").is_some());
    }

    #[test]
    fn the_end_says_what_came_of_it() {
        assert_eq!(end_outcome(Some(0), ""), Ok(true));
        // tmux there has no such session (or no server): nothing to end, and the page says so
        assert_eq!(end_outcome(Some(98), ""), Ok(false));
        // no such session there, or no tmux server: nothing to end
        // 1 is a shell that could not run the script there (`/bin/false`, nologin, no `sh`): never "ended"
        assert_eq!(end_outcome(Some(1), "This account is currently not available."), Err("This account is currently not available.".into()));
        assert_eq!(end_outcome(Some(1), ""), Err("the command could not run on that computer (exit 1)".into()));
        assert_eq!(end_outcome(Some(126), ""), Err("the command could not run on that computer (exit 126)".into()));
        assert_eq!(end_outcome(Some(97), ""), Err("tmux is not on that computer".into()));
        assert_eq!(end_outcome(Some(255), "demo@mini: Permission denied (publickey)."), Err("demo@mini: Permission denied (publickey).".into()));
        assert_eq!(end_outcome(None, ""), Err("ssh could not reach that computer".into()));
    }

    #[test]
    fn a_row_runs_only_on_a_computer_of_its_mode() {
        let home = std::env::temp_dir().join(format!("omher-rterm-target-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        std::fs::create_dir_all(&home).unwrap();
        crate::peers::write_peers(&home, &[crate::peers::Peer { id: "mini".into(), label: "Mac mini".into(), host: "demo@mini".into(), port: Some(2222), mode: crate::peers::PeerMode::Hermes, bootstrap: crate::peers::Bootstrap::Posix }]).unwrap();
        assert_eq!(target(&home, false, "mini"), Ok(("demo@mini".into(), Some(2222))));
        assert!(target(&home, false, "box").unwrap_err().contains("no longer under Remote machines"));
        assert!(target(&home, true, "mini").unwrap_err().starts_with("remote machines are off"));
        assert!(target(&home, false, "server").is_err());
        // remote-only mode: the server of remote.json
        crate::remote::write_mode(&home, &crate::remote::RemoteMode::new("Server", "demo@srv", None).unwrap()).unwrap();
        assert_eq!(target(&home, true, "server"), Ok(("demo@srv".into(), None)));
        assert!(target(&home, false, "server").is_err());
        assert!(target(&home, true, "-oProxyCommand=x").is_err());
        let _ = std::fs::remove_dir_all(home);
    }

    // ---- against a stand-in `ssh` -----------------------------------------------------------------------------

    /// A stand-in for `ssh`. As `ssh -G` it writes its argv next to itself and prints a clean config, or the setting its
    /// host name asks for (`fork`, `sess`, `null`, `lf`, `rc`), fails (`gfail`) or hangs (`ghang`); as the end's `ssh`
    /// it writes its argv and exits with the code its host asks for (`end0`, `end1`, `end97`, `denied`) or hangs.
    #[cfg(unix)]
    const FAKE: &str = r#"#!/bin/sh
for a in "$@"; do last="$a"; done
host=""; prev=""; for a in "$@"; do [ "$prev" = "--" ] && host="$a"; prev="$a"; done
if [ "$1" = "-G" ]; then
  { for a in "$@"; do printf '%s\n' "$a"; done; } > "$0.$$.g"
  case "$host" in
    *gfail*) echo "ssh: Could not resolve hostname gfail: nodename nor servname provided" >&2; exit 255;;
    *ghang*) exec sleep 60;;
  esac
  echo "host $host"; echo "tunnel false"
  case "$host" in *@old) ;; *) echo "forkafterauthentication no"; echo "sessiontype default"; echo "stdinnull no";; esac
  case "$host" in
    *@fork) echo "forkafterauthentication yes";;
    *@sess) echo "sessiontype none";;
    *@null) echo "stdinnull yes";;
    *@lf) echo "localforward 9001 [10.0.0.5]:22";;
    *@rc) echo "remotecommand uptime";;
  esac
  exit 0
fi
{ for a in "$@"; do printf '%s\n' "$a"; done; } > "$0.$$.run"
case "$host" in
  *@end0) exit 0;;
  *@end1) echo "can't find session: omher-x" >&2; exit 1;;
  *@end97) exit 97;;
  *@end98) exit 98;;
  *@denied) echo "demo@denied: Permission denied (publickey)." >&2; exit 255;;
  *@hang) exec sleep 60;;
esac
exit 0
"#;

    #[cfg(unix)]
    fn fake_ssh(name: &str) -> (std::path::PathBuf, std::path::PathBuf) {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("omher-rterm-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let prog = dir.join("ssh");
        std::fs::write(&prog, FAKE).unwrap();
        std::fs::set_permissions(&prog, std::fs::Permissions::from_mode(0o755)).unwrap();
        (dir, prog)
    }

    #[cfg(unix)]
    fn written(dir: &std::path::Path, ext: &str) -> Vec<Vec<String>> {
        let mut out = Vec::new();
        for e in std::fs::read_dir(dir).unwrap().flatten() {
            if e.path().extension().is_some_and(|x| x == ext) {
                out.push(std::fs::read_to_string(e.path()).unwrap().lines().map(String::from).collect());
            }
        }
        out
    }

    #[cfg(unix)]
    fn home_with(dir: &std::path::Path, hosts: &[(&str, &str)]) -> std::path::PathBuf {
        let home = dir.join("home");
        std::fs::create_dir_all(&home).unwrap();
        let peers: Vec<crate::peers::Peer> = hosts.iter().map(|(id, host)| crate::peers::Peer { id: (*id).into(), label: (*id).into(), host: (*host).into(), port: None, mode: crate::peers::PeerMode::Hermes, bootstrap: crate::peers::Bootstrap::Posix }).collect();
        crate::peers::write_peers(&home, &peers).unwrap();
        home
    }

    #[cfg(unix)]
    #[test]
    fn the_look_runs_with_every_word_of_the_start_and_a_clean_config_passes() {
        let (dir, prog) = fake_ssh("look");
        let home = home_with(&dir, &[("mini", "demo@mini")]);
        let args = prepare(prog.as_os_str(), &home, false, "mini", ID, ANSWERS).unwrap();
        // this ssh prints ForkAfterAuthentication, SessionType and StdinNull, so it knows them: the start sets them too
        for o in ["ForkAfterAuthentication=no", "SessionType=default", "StdinNull=no"] {
            assert!(args.iter().any(|a| a == o), "{o}: {args:?}");
        }
        let looks = written(&dir, "g");
        // looked at again with the very words of the start
        assert_eq!(looks.len(), 2);
        assert!(looks.iter().any(|l| *l == look_args(&args)));
        // the start itself is not run here: it is the terminal's (sessions.rs)
        assert!(written(&dir, "run").is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[cfg(unix)]
    #[test]
    fn an_ssh_that_does_not_know_the_later_keys_starts_without_them_after_one_look() {
        let (dir, prog) = fake_ssh("old");
        let home = home_with(&dir, &[("mini", "demo@old")]);
        let args = prepare(prog.as_os_str(), &home, false, "mini", ID, ANSWERS).unwrap();
        assert_eq!(args, start_args("demo@old", None, ID).unwrap());
        let looks = written(&dir, "g");
        assert_eq!(looks, vec![look_args(&args)]);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn the_later_options_go_after_the_fixed_ones_and_nowhere_else() {
        let a = start_args("demo@mini", Some(2222), ID).unwrap();
        let b = with_later(&a);
        let mut want = s(&OPTS);
        want.extend(s(&["-o", "ForkAfterAuthentication=no", "-o", "SessionType=default", "-o", "StdinNull=no", "-t", "-x", "-a", "-p", "2222", "--", "demo@mini", ATTACH]));
        assert_eq!(b, want);
        assert!(knows_later_keys("host mini\nforkafterauthentication no\n"));
        assert!(knows_later_keys("host mini\nSessionType default\n"));
        assert!(!knows_later_keys("host mini\ntunnel false\nforwardagent no\n"));
    }

    #[test]
    fn ssh_is_found_once_on_the_path_as_an_absolute_file() {
        // the same tests on every platform: absolute is read for the `os` given, never for the computer running them
        use crate::bridge::Os;
        let has = |set: &'static [&'static str]| move |p: &str| set.contains(&p);
        // macOS and Linux: `:` between folders, `ssh`, the first absolute folder that has it
        assert_eq!(find_ssh(Some("/opt/x/bin:/usr/bin:/bin"), None, Os::Unix, has(&["/usr/bin/ssh", "/bin/ssh"])), Some("/usr/bin/ssh".into()));
        assert_eq!(find_ssh(Some("bin::./x:/usr/bin/"), None, Os::Unix, has(&["bin/ssh", "./x/ssh", "/usr/bin/ssh"])), Some("/usr/bin/ssh".into()));
        assert_eq!(find_ssh(Some("bin"), None, Os::Unix, has(&["bin/ssh"])), None);
        assert_eq!(find_ssh(None, None, Os::Unix, has(&["/usr/bin/ssh"])), None);
        // a Windows-shaped folder is not absolute on macOS and Linux
        assert_eq!(find_ssh(Some("C:\\Windows\\System32\\OpenSSH"), None, Os::Unix, has(&["C:\\Windows\\System32\\OpenSSH/ssh"])), None);
        // Windows: `;` between folders, the PATH order decides (Git's before System32's), `ssh.exe`
        let path = "C:\\Program Files\\Git\\usr\\bin;C:\\Windows\\System32\\OpenSSH";
        let both = has(&["C:\\Program Files\\Git\\usr\\bin\\ssh.exe", "C:\\Windows\\System32\\OpenSSH\\ssh.exe"]);
        assert_eq!(find_ssh(Some(path), None, Os::Windows, both), Some("C:\\Program Files\\Git\\usr\\bin\\ssh.exe".into()));
        assert_eq!(find_ssh(Some(path), None, Os::Windows, has(&["C:\\Windows\\System32\\OpenSSH\\ssh.exe"])), Some("C:\\Windows\\System32\\OpenSSH\\ssh.exe".into()));
        // a trailing separator, `/` written in a drive path, and a share are absolute; `C:x`, `\\x` and `x\\y` are not
        assert_eq!(find_ssh(Some("C:/Tools/;D:\\ssh\\"), None, Os::Windows, has(&["C:/Tools\\ssh.exe"])), Some("C:/Tools\\ssh.exe".into()));
        assert_eq!(find_ssh(Some("\\\\srv\\tools"), None, Os::Windows, has(&["\\\\srv\\tools\\ssh.exe"])), Some("\\\\srv\\tools\\ssh.exe".into()));
        assert_eq!(find_ssh(Some("C:x;\\x;x\\y"), None, Os::Windows, has(&["C:x\\ssh.exe", "\\x\\ssh.exe", "x\\y\\ssh.exe"])), None);
        // a Unix-shaped folder is not absolute on Windows
        assert_eq!(find_ssh(Some("/usr/bin"), None, Os::Windows, has(&["/usr/bin\\ssh.exe"])), None);
        // PATHEXT: its order, `.com` and `.exe` only (a `.cmd` or `.bat` shim is never run); `.COM;.EXE` when unset
        assert_eq!(ssh_names(Some(".CMD;.EXE;.BAT;.COM"), Os::Windows), vec!["ssh.exe", "ssh.com"]);
        assert_eq!(ssh_names(None, Os::Windows), vec!["ssh.com", "ssh.exe"]);
        assert_eq!(ssh_names(Some(" "), Os::Windows), vec!["ssh.com", "ssh.exe"]);
        assert_eq!(ssh_names(Some(".EXE"), Os::Unix), vec!["ssh"]);
        assert_eq!(find_ssh(Some("C:\\bin"), Some(".BAT;.CMD"), Os::Windows, has(&["C:\\bin\\ssh.cmd", "C:\\bin\\ssh.bat"])), None);
        assert_eq!(find_ssh(Some("C:\\bin"), Some(".CMD;.EXE"), Os::Windows, has(&["C:\\bin\\ssh.cmd", "C:\\bin\\ssh.exe"])), Some("C:\\bin\\ssh.exe".into()));
    }

    /// On the computer the tests run on: the lookup finds a real program by its absolute path, through this computer's
    /// own separators (and on Windows `PATHEXT`), as `ssh_here` does.
    #[test]
    fn the_lookup_finds_a_real_file_here_by_its_absolute_path() {
        let os = crate::bridge::Os::current();
        let dir = std::env::temp_dir().join(format!("omher-rterm-find-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let name = if os == crate::bridge::Os::Windows { "ssh.exe" } else { "ssh" };
        let file = dir.join(name);
        std::fs::write(&file, b"").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
        let sep = if os == crate::bridge::Os::Windows { ";" } else { ":" };
        let path = format!("relative{sep}{}", dir.display());
        let got = find_ssh(Some(&path), Some(".COM;.EXE;.BAT;.CMD"), os, |p| crate::sessions::is_program_file(Path::new(p))).unwrap();
        assert!(Path::new(&got).is_absolute(), "{got}");
        assert_eq!(std::fs::canonicalize(&got).unwrap(), std::fs::canonicalize(&file).unwrap());
        let _ = std::fs::remove_dir_all(dir);
    }


    #[cfg(unix)]
    #[test]
    fn a_config_that_would_fork_skip_the_command_or_forward_starts_nothing() {
        let (dir, prog) = fake_ssh("refuse");
        let home = home_with(&dir, &[("fork", "demo@fork"), ("sess", "demo@sess"), ("null", "demo@null"), ("lf", "demo@lf"), ("rc", "demo@rc"), ("gfail", "demo@gfail"), ("ghang", "demo@ghang")]);
        for (id, set) in [
            ("fork", "ForkAfterAuthentication yes"),
            ("sess", "SessionType none"),
            ("null", "StdinNull yes"),
            ("lf", "LocalForward 9001 [10.0.0.5]:22"),
            ("rc", "RemoteCommand uptime"),
        ] {
            let err = prepare(prog.as_os_str(), &home, false, id, ID, ANSWERS).unwrap_err();
            assert!(err.starts_with(&format!("your ssh config for this computer sets {set};")), "{id}: {err}");
            // the end is refused by the same look before its ssh runs
            let err = end(prog.as_os_str(), &home, false, id, ID, ANSWERS, ANSWERS).unwrap_err();
            assert!(err.starts_with(&format!("your ssh config for this computer sets {set};")), "{id}: {err}");
        }
        assert_eq!(prepare(prog.as_os_str(), &home, false, "gfail", ID, ANSWERS).unwrap_err(), "ssh: Could not resolve hostname gfail: nodename nor servname provided");
        assert_eq!(prepare(prog.as_os_str(), &home, false, "ghang", ID, Duration::from_millis(300)).unwrap_err(), "ssh -G did not answer within 300 ms");
        // a bad id or an unknown computer runs not even the look
        let before = written(&dir, "g").len();
        assert!(prepare(prog.as_os_str(), &home, false, "mini", "x'; reboot", ANSWERS).is_err());
        assert!(prepare(prog.as_os_str(), &home, false, "nobody", ID, ANSWERS).is_err());
        assert!(prepare(prog.as_os_str(), &home, true, "fork", ID, ANSWERS).is_err());
        assert_eq!(written(&dir, "g").len(), before);
        assert!(written(&dir, "run").is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[cfg(unix)]
    #[test]
    fn the_end_runs_its_fixed_argv_and_says_what_came_of_it() {
        let (dir, prog) = fake_ssh("end");
        let home = home_with(&dir, &[("a", "demo@end0"), ("b", "demo@end1"), ("c", "demo@end97"), ("d", "demo@denied"), ("e", "demo@hang"), ("f", "demo@end98")]);
        assert_eq!(end(prog.as_os_str(), &home, false, "a", ID, ANSWERS, ANSWERS), Ok(true));
        assert_eq!(end(prog.as_os_str(), &home, false, "f", ID, ANSWERS, ANSWERS), Ok(false));
        // exit 1 is what a shell that could not run the script gives (`/bin/false`, nologin, no `sh`): not "ended"
        assert!(end(prog.as_os_str(), &home, false, "b", ID, ANSWERS, ANSWERS).is_err());
        assert_eq!(end(prog.as_os_str(), &home, false, "c", ID, ANSWERS, ANSWERS), Err("tmux is not on that computer".into()));
        assert_eq!(end(prog.as_os_str(), &home, false, "d", ID, ANSWERS, ANSWERS), Err("demo@denied: Permission denied (publickey).".into()));
        assert_eq!(end(prog.as_os_str(), &home, false, "e", ID, ANSWERS, Duration::from_millis(400)), Err("that computer did not answer in time".into()));
        let runs = written(&dir, "run");
        assert_eq!(runs.len(), 6);
        // this ssh knows the later keys: End session sets them too
        assert!(runs.iter().any(|r| *r == with_later(&end_args("demo@end0", None, ID).unwrap())));
        let _ = std::fs::remove_dir_all(dir);
    }

    // ---- the fixed tmux command, on this computer, without ssh -----------------------------------------------------

    /// The attach and kill scripts as the other computer's `sh` runs them, here: a terminal closed (as a dropped
    /// connection or omher's Close leaves it) keeps the tmux session, the same command attaches to it again rather
    /// than making a second, and the end removes exactly it. Runs in a tmux server of its own (`TMUX_TMPDIR` in a
    /// temporary folder, so the person's own server is never touched), which the test kills. Without tmux on this
    /// computer it checks only the missing-tmux exit (which it checks everywhere).
    #[cfg(unix)]
    #[test]
    fn the_fixed_tmux_command_keeps_the_session_across_a_closed_terminal() {
        use std::os::unix::process::ExitStatusExt;
        let dir = std::env::temp_dir().join(format!("omher-rterm-tmux-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let inner = |cmd: &str| -> String {
            // `sh -c '<script>'`: the script, unquoted as the other computer's sh gets it
            let q = cmd.strip_prefix("sh -c '").unwrap().strip_suffix('\'').unwrap();
            q.replace("'\"'\"'", "'")
        };
        let tmpdir = dir.join("sock");
        std::fs::create_dir_all(&tmpdir).unwrap();
        // no tmux anywhere it looks: end_command exits NO_TMUX (97), while attach_command prints a notice and falls
        // back to the login shell rather than refusing to open
        let empty = dir.join("empty");
        std::fs::create_dir_all(&empty).unwrap();
        let end_script = inner(&end_command(ID).unwrap()).replace(TMUX_DIRS, &empty.to_string_lossy());
        let st = Command::new("/bin/sh").arg("-c").arg(end_script).env("PATH", &empty).env("TMUX_TMPDIR", &tmpdir).status().unwrap();
        assert_eq!(st.code(), Some(NO_TMUX as i32));
        assert!(st.signal().is_none());
        let attach_script = inner(&attach_command(ID).unwrap()).replace(TMUX_DIRS, &empty.to_string_lossy());
        let out = Command::new("/bin/sh")
            .arg("-c")
            .arg(attach_script)
            .stdin(Stdio::null())
            .env("PATH", &empty)
            .env("SHELL", "/bin/sh")
            .env("TMUX_TMPDIR", &tmpdir)
            .output()
            .unwrap();
        assert!(out.status.success(), "{:?}", out.status);
        assert!(String::from_utf8_lossy(&out.stdout).contains("tmux is not installed here"));
        let has_tmux = Command::new("/bin/sh").arg("-c").arg(format!("PATH=\"$PATH:{TMUX_DIRS}\"; command -v tmux")).env("PATH", "/usr/bin:/bin").stdout(Stdio::null()).status().unwrap().success();
        if !has_tmux {
            eprintln!("no tmux on this computer: only the missing-tmux exit was checked");
            let _ = std::fs::remove_dir_all(dir);
            return;
        }
        let path = format!("/usr/bin:/bin:{TMUX_DIRS}");
        // the server's windows run a plain `sh` in a home of the test's own, so no rc file of this computer's runs there
        let env = [
            ("TMUX_TMPDIR".to_string(), tmpdir.to_string_lossy().into_owned()),
            ("PATH".to_string(), path.clone()),
            ("SHELL".to_string(), "/bin/sh".to_string()),
            ("HOME".to_string(), dir.to_string_lossy().into_owned()),
        ];
        let tmux = |args: &[&str]| Command::new("tmux").args(args).env("TMUX_TMPDIR", &tmpdir).env("PATH", &path).env("SHELL", "/bin/sh").env("HOME", &dir).env_remove("TMUX").output().unwrap();
        /// The test's own tmux server goes when the test ends, a failed assertion included.
        struct KillServer(std::path::PathBuf, String);
        impl Drop for KillServer {
            fn drop(&mut self) {
                let _ = Command::new("tmux").arg("kill-server").env("TMUX_TMPDIR", &self.0).env("PATH", &self.1).env_remove("TMUX").output();
            }
        }
        let _server = KillServer(tmpdir.clone(), path.clone());
        let sessions = || String::from_utf8_lossy(&tmux(&["list-sessions", "-F", "#{session_name}"]).stdout).lines().map(String::from).collect::<Vec<_>>();
        let attached = || String::from_utf8_lossy(&tmux(&["list-clients", "-F", "#{session_name}"]).stdout).lines().count();
        let wait_for = |what: &dyn Fn() -> bool| {
            let until = Instant::now() + Duration::from_secs(30);
            while Instant::now() < until && !what() {
                thread::sleep(Duration::from_millis(50));
            }
            what()
        };
        let sessions_pty = crate::sessions::Sessions::new();
        let argv = || vec![std::ffi::OsString::from("/bin/sh"), "-c".into(), inner(&attach_command(ID).unwrap()).into()];
        // a decoy whose name starts the same: the exact-name kill must leave it
        assert!(tmux(&["new-session", "-d", "-s", &format!("{SESSION_PREFIX}{ID}x")]).status.success());
        // a window runs a program that never reads its terminal: an interactive shell started under this test harness
        // (not under sshd) sometimes stops on job control and ends, which is not what is tested here
        assert!(tmux(&["set", "-g", "default-command", "exec sleep 600"]).status.success());
        let first = sessions_pty.spawn(argv(), &dir, None, &env, 80, 24, |_| {}).unwrap();
        assert!(wait_for(&|| sessions().contains(&format!("{SESSION_PREFIX}{ID}")) && attached() == 1), "{:?}", sessions());
        // the terminal goes (Close, a dropped connection): the session stays, detached
        sessions_pty.close(first);
        assert!(wait_for(&|| attached() == 0));
        assert!(sessions().contains(&format!("{SESSION_PREFIX}{ID}")));
        // the same command again attaches to it: still one such session
        let again = sessions_pty.spawn(argv(), &dir, None, &env, 80, 24, |_| {}).unwrap();
        assert!(wait_for(&|| attached() == 1));
        assert_eq!(sessions().iter().filter(|s| s.starts_with(SESSION_PREFIX)).count(), 2, "{:?}", sessions());
        sessions_pty.close(again);
        assert!(wait_for(&|| attached() == 0));
        // the end: only that session goes
        let st = Command::new("/bin/sh").arg("-c").arg(inner(&end_command(ID).unwrap())).env("TMUX_TMPDIR", &tmpdir).env("PATH", &path).env_remove("TMUX").status().unwrap();
        assert!(st.success(), "{st:?} {:?}", sessions());
        assert_eq!(sessions(), vec![format!("{SESSION_PREFIX}{ID}x")]);
        // a second end finds nothing to end: its own exit code, not "ended"
        let st = Command::new("/bin/sh").arg("-c").arg(inner(&end_command(ID).unwrap())).env("TMUX_TMPDIR", &tmpdir).env("PATH", &path).env_remove("TMUX").status().unwrap();
        assert_eq!(st.code(), Some(NO_SESSION as i32));
        assert_eq!(end_outcome(st.code(), ""), Ok(false));
        drop(_server);
        let _ = std::fs::remove_dir_all(dir);
    }
}
