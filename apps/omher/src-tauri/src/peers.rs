//! SSH peers: Hermes bots that live on another computer, reached over the person's own `ssh` (BOUNDARY rule 31).
//!
//! A peer is one row of `~/.omher/peers.json` (id, label, host, optional port), written only by the confirm card's
//! Connect and checked on every read. omher stores no password or key: `ssh` runs with `BatchMode=yes`, so only a key
//! or the agent can log in, and a host that wants a password fails with a plain line naming `ssh-copy-id`.
//!
//! The link is one `ssh` child per peer with a fixed argv built here ([`ssh_args`]): a loopback forward
//! `127.0.0.1:<local>` -> the remote's `127.0.0.1:<remote>`, and a fixed POSIX (default) or Windows bootstrap whose
//! only inputs are numbers and hex this module made. On the remote it finds Hermes' Python the way the local shell
//! does (`OMHER_HERMES_PYTHON`, the PM launcher's interpreter, `venv`, `.venv`; on a Windows host reached through a
//! POSIX login shell, under `%LOCALAPPDATA%\hermes` as the Windows app installs it), keeps omher's own bridge script at
//! `~/.omher/peer/omher_bridge-<sha12>.py` (the only place it writes there; sent over stdin only when that file is
//! missing or does not match), and starts it with `--exit-on-stdin-eof`. Closing the child's stdin (peer removed, app
//! quit, this process gone) ends the remote bridge. The UI never supplies a command: it names a host the shell checks.

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use crate::bridge::{bridge_ws_url, hex, new_token, no_console_window, parse_ready_line};

/// The fixed `-o` options every link runs with: key or agent login only, a bounded connect, and an exit (not a
/// half-open tunnel) when the forward cannot be set up or the link goes quiet. A keepalive every 5 s ends a dead link
/// when the fourth goes unanswered: 19.9 s measured against a frozen far end (`bench/ssh`), where 15 s x 3 left a link
/// whose far end was gone reading as connected for about a minute.
///
/// The link never shares a connection, whatever the person's config says: `ssh_config(5)`, ControlPath: "the string
/// none to disable connection sharing". Measured with `bench/ssh`: under a person's `ControlMaster auto` with
/// `ControlPersist yes` the link rode (or started) a background master that kept running after the link was stopped,
/// its `-L` port still listening, one more per reconnect; under `ControlMaster auto` alone the link became the master
/// that the person's own later `ssh` rode, and stopping the link ended their session too. Each `ssh` here logs in on its
/// own (about 8 round trips, where riding a master would take 2).
pub const SSH_OPTIONS: [&str; 7] = [
    "BatchMode=yes",
    "ConnectTimeout=10",
    "ExitOnForwardFailure=yes",
    "ServerAliveInterval=5",
    "ServerAliveCountMax=3",
    "ControlMaster=no",
    "ControlPath=none",
];
/// How long a link may take from `ssh` start to the remote bridge's ready line (a first copy of the script included).
pub const READY_TIMEOUT: Duration = Duration::from_secs(45);
/// Port tries when a chosen port turns out to be taken (here or there).
const PORT_TRIES: u32 = 4;
const TAIL_LINES: usize = 8;
const MAX_PEERS: usize = 16;
/// A Check's tunnel closes by itself after this, if the card never closed it.
const CHECK_TTL: Duration = Duration::from_secs(180);

// ---------------------------------------------------------------------------------------------
// Validation (every read of peers.json, every value from the page)
// ---------------------------------------------------------------------------------------------

/// `^[a-z0-9][a-z0-9-]{0,31}$`, and not `fold` / `agent` (the UI's own chat-key prefixes).
pub fn valid_id(id: &str) -> bool {
    let b = id.as_bytes();
    !b.is_empty()
        && b.len() <= 32
        && (b[0].is_ascii_lowercase() || b[0].is_ascii_digit())
        && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'-')
        && id != "fold"
        && id != "agent"
}

/// 1 to 40 characters, no control characters, not blank.
pub fn valid_label(label: &str) -> bool {
    let n = label.chars().count();
    (1..=40).contains(&n) && !label.trim().is_empty() && !label.chars().any(char::is_control)
}

/// An ssh config alias or `[user@]host`: the user `^[A-Za-z0-9_][A-Za-z0-9._-]{0,31}$`, the host
/// `^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$` (a name, alias or IPv4 address). Nothing that could read as an option (no
/// leading `-`), no space, quote, colon or other shell character; a port is a separate number.
pub fn valid_host(host: &str) -> bool {
    let (user, name) = match host.split_once('@') {
        Some((u, h)) => (Some(u), h),
        None => (None, host),
    };
    let user_ok = user.map_or(true, |u| {
        let b = u.as_bytes();
        !b.is_empty()
            && b.len() <= 32
            && (b[0].is_ascii_alphanumeric() || b[0] == b'_')
            && b.iter().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'-'))
    });
    let n = name.as_bytes();
    user_ok
        && !n.is_empty()
        && n.len() <= 253
        && n[0].is_ascii_alphanumeric()
        && n.iter().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'-'))
}

pub fn valid_port(port: Option<u16>) -> bool {
    port.map_or(true, |p| p > 0)
}

/// Whether a remote machine runs Hermes (`hermes`, default: bridge link + bots + terminals) or is terminal-only
/// (`ssh`: no background bridge link; used for remote terminals and coding agents over SSH).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PeerMode {
    #[default]
    Hermes,
    Ssh,
}

impl PeerMode {
    pub fn is_hermes(&self) -> bool {
        matches!(self, PeerMode::Hermes)
    }
}

/// Login shell for the bridge, independent of whether this is a terminal-only peer.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Bootstrap {
    #[default]
    Posix,
    Windows,
}

impl Bootstrap {
    pub fn is_posix(&self) -> bool {
        *self == Self::Posix
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Peer {
    pub id: String,
    pub label: String,
    pub host: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub port: Option<u16>,
    #[serde(default, skip_serializing_if = "PeerMode::is_hermes")]
    pub mode: PeerMode,
    #[serde(default, skip_serializing_if = "Bootstrap::is_posix")]
    pub bootstrap: Bootstrap,
}

impl Peer {
    pub fn valid(&self) -> bool {
        (self.mode.is_hermes() || self.bootstrap.is_posix())
            && valid_id(&self.id) && valid_label(&self.label) && valid_host(&self.host) && valid_port(self.port)
    }
}

#[derive(Debug, Default, Serialize, Deserialize)]
struct PeersFile {
    peers: Vec<serde_json::Value>,
}

pub fn peers_path(home: &Path) -> PathBuf {
    home.join(".omher").join("peers.json")
}

/// The peers in `~/.omher/peers.json` that pass every check (a bad or duplicate row is skipped, never used).
pub fn read_peers(home: &Path) -> Vec<Peer> {
    let Ok(text) = std::fs::read_to_string(peers_path(home)) else { return Vec::new() };
    parse_peers(&text)
}

pub fn parse_peers(text: &str) -> Vec<Peer> {
    checked_peers(serde_json::from_str(text).unwrap_or_default())
}

/// A display can skip broken rows. An edit must preserve the file until every row can be read.
fn peers_for_edit(home: &Path) -> Result<Vec<Peer>, String> {
    let text = match std::fs::read_to_string(peers_path(home)) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(format!("could not read peers.json: {e}")),
    };
    let file: PeersFile = serde_json::from_str(&text).map_err(|e| format!("invalid peers.json: {e}"))?;
    let count = file.peers.len();
    let peers = checked_peers(file);
    if peers.len() != count {
        return Err("peers.json contains invalid or duplicate remote machines, or too many entries".into());
    }
    Ok(peers)
}

fn checked_peers(file: PeersFile) -> Vec<Peer> {
    let mut out: Vec<Peer> = Vec::new();
    for v in file.peers {
        let Ok(p) = serde_json::from_value::<Peer>(v) else { continue };
        if p.valid() && !out.iter().any(|o| o.id == p.id) && out.len() < MAX_PEERS {
            out.push(p);
        }
    }
    out
}

/// Write the list (each row checked again) through a temp file in the same folder.
pub fn write_peers(home: &Path, peers: &[Peer]) -> Result<(), String> {
    if peers.iter().any(|p| !p.valid()) {
        return Err("a remote machine in the list is not valid".into());
    }
    let path = peers_path(home);
    let dir = path.parent().ok_or("no folder for peers.json")?;
    std::fs::create_dir_all(dir).map_err(|e| format!("could not make {}: {e}", dir.display()))?;
    let body = serde_json::to_string_pretty(&serde_json::json!({ "peers": peers })).map_err(|e| e.to_string())?;
    let tmp = dir.join("peers.json.tmp");
    std::fs::write(&tmp, body + "\n").map_err(|e| format!("could not write {}: {e}", tmp.display()))?;
    std::fs::rename(&tmp, &path).map_err(|e| format!("could not write {}: {e}", path.display()))
}

/// What the terminal launcher calls the server of remote-only mode (`rterm::parse_on`) and this computer: never a new
/// peer's id. [`valid_id`] still takes them, so a row saved with one before still reads.
const RESERVED_IDS: [&str; 2] = ["server", "local"];

/// An id for a new peer from its label (`Mac mini` -> `mac-mini`), unique among `taken` and none of [`RESERVED_IDS`].
pub fn id_for(label: &str, taken: &[String]) -> String {
    let mut slug = String::new();
    for c in label.chars().flat_map(char::to_lowercase) {
        if c.is_ascii_alphanumeric() {
            slug.push(c);
        } else if !slug.ends_with('-') && !slug.is_empty() {
            slug.push('-');
        }
    }
    let mut base: String = slug.trim_matches('-').chars().take(24).collect();
    base = base.trim_matches('-').to_string();
    if !valid_id(&base) {
        base = "peer".into();
    }
    if !taken.contains(&base) && !RESERVED_IDS.contains(&base.as_str()) {
        return base;
    }
    (2..).map(|n| format!("{base}-{n}")).find(|c| !taken.contains(c)).unwrap()
}

/// The most of `~/.ssh/config` read: a larger file is not read at all (no suggestions, and only the text as typed
/// refuses a duplicate), so a cut-off config never resolves a host to the wrong computer.
const SSH_CONFIG_MAX: u64 = 1024 * 1024;

/// `~/.ssh/config`'s text for the host field's suggestions and the duplicate check (rule 31), or empty. Read only, and
/// only when the path, links resolved, is a regular file of at most [`SSH_CONFIG_MAX`]: a pipe, a device or a folder
/// there is never opened for reading. On macOS and Linux the file is opened non-blocking and checked again through
/// the open handle, so one swapped for a pipe between the check and the open still never blocks the read.
pub fn read_ssh_config(home: &Path) -> String {
    let path = home.join(".ssh").join("config");
    let regular = |m: std::io::Result<std::fs::Metadata>| m.is_ok_and(|m| m.is_file() && m.len() <= SSH_CONFIG_MAX);
    if !regular(std::fs::metadata(&path)) {
        return String::new();
    }
    let mut open = std::fs::OpenOptions::new();
    open.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.custom_flags(libc::O_NONBLOCK);
    }
    let Ok(f) = open.open(&path) else { return String::new() };
    if !regular(f.metadata()) {
        return String::new();
    }
    let mut buf = Vec::new();
    if f.take(SSH_CONFIG_MAX + 1).read_to_end(&mut buf).is_err() || buf.len() as u64 > SSH_CONFIG_MAX {
        return String::new();
    }
    String::from_utf8(buf).unwrap_or_default()
}

/// The `Host` aliases in an ssh config's text, for the host field's suggestions: wildcard and negated patterns
/// (`*`, `?`, `!`) are skipped, and so is anything [`valid_host`] would refuse. Read-only; `Include` is not followed.
pub fn ssh_config_hosts(text: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        let (key, rest) = match line.find(|c: char| c.is_whitespace() || c == '=') {
            Some(i) => (&line[..i], line[i..].trim_start_matches(|c: char| c.is_whitespace() || c == '=')),
            None => continue,
        };
        if !key.eq_ignore_ascii_case("host") {
            continue;
        }
        for name in rest.split_whitespace() {
            if name.starts_with('#') {
                break;
            }
            let name = name.trim_matches('"');
            if name.contains(['*', '?', '!']) || !valid_host(name) || out.iter().any(|o| o == name) {
                continue;
            }
            out.push(name.to_string());
        }
    }
    out
}

/// The host field's suggestions: the `~/.ssh/config` `Host` aliases (rule 31), then the MagicDNS names of online
/// Tailscale peers (rule 107) that no alias already reaches (the same name, or an alias whose `HostName` resolves to
/// it). A Tailscale name already in the list, or one [`valid_host`] refuses, is left out.
pub fn host_suggestions(config: &str, tailscale_peers: &[String]) -> Vec<String> {
    host_suggestions_for(config, tailscale_peers, &local_user())
}

/// [`host_suggestions`] with the local user ssh would default to (`local_user()`), injectable for tests.
pub fn host_suggestions_for(config: &str, tailscale_peers: &[String], user: &str) -> Vec<String> {
    let mut out = ssh_config_hosts(config);
    for name in tailscale_peers {
        let name = name.as_str();
        if !valid_host(name) || out.iter().any(|o| o.eq_ignore_ascii_case(name)) {
            continue;
        }
        if out.iter().any(|alias| same_target(config, user, (alias, None), (name, None))) {
            continue;
        }
        out.push(name.to_string());
    }
    out
}

// ---------------------------------------------------------------------------------------------
// The same computer under another name
// ---------------------------------------------------------------------------------------------

/// Where `ssh` would really go for a host: the user, the host name (lowercase, no trailing dot) and the port.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Target {
    pub user: String,
    pub name: String,
    pub port: u16,
}

/// `*` and `?` as ssh_config(5) reads them in a `Host` pattern, without case. One pass with a single backtrack
/// point (the last `*`), so a pattern full of `*` stays linear in practice.
fn glob(pattern: &[u8], text: &[u8]) -> bool {
    let (mut p, mut t) = (0, 0);
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        if p < pattern.len() && pattern[p] == b'*' {
            star = Some((p, t));
            p += 1;
        } else if p < pattern.len() && (pattern[p] == b'?' || pattern[p].eq_ignore_ascii_case(&text[t])) {
            p += 1;
            t += 1;
        } else if let Some((sp, st)) = star {
            p = sp + 1;
            t = st + 1;
            star = Some((sp, st + 1));
        } else {
            return false;
        }
    }
    pattern[p..].iter().all(|&c| c == b'*')
}

/// Where `ssh` would go for `host` (an alias or `user@host`) and `port`, from the ssh config's text, the way ssh
/// reads it: the lines before the first `Host` and every `Host` block whose patterns match the name (a matching `!`
/// pattern rules its block out) give values, and the first value for each of `HostName`, `User` and `Port` wins; a
/// `HostName` may name the alias as `%h`. With nothing set, the user is `local_user` (ssh's default) and the port 22.
///
/// `None` when the config could change the answer in a way read here cannot see: a `Match` or `Include` line anywhere
/// (a block read here cannot evaluate could still set any value, a route-changing one included), a `HostName` with
/// another `%` token, no local user name, or a key that changes the route (below). omher reads the file only; it runs
/// nothing and never asks `ssh -G`.
///
/// The keys treated as changing the route, each by its first value as ssh takes it: `ProxyJump` and `ProxyCommand`
/// (unless `none`), `ProxyUseFdpass` (`yes`), `BindAddress` and `BindInterface` (the connection leaves through another
/// address or interface), `CanonicalizeHostname` (unless `no`: ssh rewrites the name and reads the config again), and
/// `HostKeyAlias` (the person told ssh this name is its own machine). With one of them the same `HostName` does not
/// mean the same computer: `office-pi` with `HostName 192.168.1.10` and `ProxyJump office-gw` and `home-pi` with
/// `HostName 192.168.1.10` are two machines on two private networks. A private (RFC 1918) or link-local address is
/// only one computer as seen from here, so two aliases that resolve to the same such address are the same computer
/// only when neither has a route-changing key, which is exactly when this answers for both.
pub fn ssh_target(config: &str, host: &str, port: Option<u16>, local_user: &str) -> Option<Target> {
    let (user, name) = match host.split_once('@') {
        Some((u, h)) => (Some(u.to_string()), h),
        None => (None, host),
    };
    let alias = name.trim_end_matches('.').to_ascii_lowercase();
    let (mut host_name, mut cfg_user, mut cfg_port): (Option<String>, Option<String>, Option<u16>) = (None, None, None);
    // the route keys' first values (ssh's first value wins for these too, so a first `ProxyJump none` holds)
    let mut route: Vec<(String, String)> = Vec::new();
    let mut applies = true;
    for line in config.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let (key, rest) = match line.find(|c: char| c.is_whitespace() || c == '=') {
            Some(i) => (&line[..i], line[i..].trim_start_matches(|c: char| c.is_whitespace() || c == '=')),
            None => (line, ""),
        };
        let value = rest.split_whitespace().next().unwrap_or("").trim_matches('"');
        if key.eq_ignore_ascii_case("match") || key.eq_ignore_ascii_case("include") {
            return None;
        }
        if key.eq_ignore_ascii_case("host") {
            let mut hit = false;
            applies = true;
            for p in rest.split_whitespace().take_while(|p| !p.starts_with('#')) {
                let p = p.trim_matches('"');
                if let Some(neg) = p.strip_prefix('!') {
                    if glob(neg.as_bytes(), alias.as_bytes()) {
                        applies = false;
                    }
                } else if glob(p.as_bytes(), alias.as_bytes()) {
                    hit = true;
                }
            }
            applies &= hit;
            continue;
        }
        if !applies || value.is_empty() {
            continue;
        }
        if key.eq_ignore_ascii_case("hostname") && host_name.is_none() {
            host_name = Some(value.to_string());
        } else if key.eq_ignore_ascii_case("user") && cfg_user.is_none() {
            cfg_user = Some(value.to_string());
        } else if key.eq_ignore_ascii_case("port") && cfg_port.is_none() {
            cfg_port = Some(value.parse().ok()?);
        } else if ROUTE_KEYS.iter().any(|k| key.eq_ignore_ascii_case(k)) && !route.iter().any(|(k, _)| k.eq_ignore_ascii_case(key)) {
            route.push((key.to_ascii_lowercase(), value.to_ascii_lowercase()));
        }
    }
    let changes_route = |(k, v): &(String, String)| match k.as_str() {
        "proxyjump" | "proxycommand" => v != "none",
        "proxyusefdpass" => v == "yes",
        "canonicalizehostname" => v != "no",
        _ => true,
    };
    if route.iter().any(changes_route) {
        return None;
    }
    let name = match host_name {
        Some(h) => {
            let h = h.replace("%h", &alias);
            if h.contains('%') {
                return None;
            }
            h.trim_end_matches('.').to_ascii_lowercase()
        }
        None => alias,
    };
    let user = match user.or(cfg_user) {
        Some(u) => u,
        None if local_user.is_empty() => return None,
        None => local_user.to_string(),
    };
    Some(Target { user, name, port: port.or(cfg_port).unwrap_or(22) })
}

/// The ssh_config(5) keys [`ssh_target`] treats as changing the route to a host (see there for each one's rule).
const ROUTE_KEYS: [&str; 7] = ["ProxyJump", "ProxyCommand", "ProxyUseFdpass", "BindAddress", "BindInterface", "CanonicalizeHostname", "HostKeyAlias"];

/// True when `a` and `b` reach the same computer and account: the same text with the host name in any case, or
/// the same [`ssh_target`] (`mini` with `HostName mini.local` and `User me` is `me@mini.local`; no port is port 22).
/// Where either target is unknown (a jump host, a proxy, a `Match` or `Include`…) only the text as typed decides.
pub fn same_target(config: &str, local_user: &str, a: (&str, Option<u16>), b: (&str, Option<u16>)) -> bool {
    let plain = |(h, p): (&str, Option<u16>)| {
        let (u, n) = h.split_once('@').map_or((None, h), |(u, n)| (Some(u), n));
        (u.map(str::to_string), n.trim_end_matches('.').to_ascii_lowercase(), p)
    };
    if plain(a) == plain(b) {
        return true;
    }
    matches!(
        (ssh_target(config, a.0, a.1, local_user), ssh_target(config, b.0, b.1, local_user)),
        (Some(x), Some(y)) if x == y
    )
}

/// The name ssh logs in as when a host names no user: the account running omher.
fn local_user() -> String {
    let key = if cfg!(windows) { "USERNAME" } else { "USER" };
    std::env::var(key).unwrap_or_default()
}

// ---------------------------------------------------------------------------------------------
// The fixed command
// ---------------------------------------------------------------------------------------------

/// The first 12 hex characters of the bridge script's SHA-256: its file name on the remote.
pub fn script_sha12(script: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    hex(&Sha256::digest(script))[..12].to_string()
}

/// The POSIX sh script the remote runs. Its only inputs are the sha (hex), the script size and the remote port, all
/// made here. The token is not one of them: this text is an argument of ssh here and of the shells there, and `ps`
/// shows those. The bridge reads it from stdin once `OMHER_PEER_TOKEN` says that `head`, which may read past the
/// script, is done with the pipe. It holds no backslash, so the single-quote wrapping in [`ssh_args`] reads the same in
/// sh, bash, zsh and fish login shells.
pub fn remote_script(sha12: &str, size: usize, remote_port: u16) -> String {
    debug_assert!(sha12.len() == 12 && sha12.bytes().all(|c| c.is_ascii_hexdigit()));
    // no `!` anywhere (csh history), no backslash (fish single quotes)
    let check = r#"import hashlib,sys;h=hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()[:12];sys.exit(0 if h==sys.argv[2] else 1)"#;
    format!(
        r#"set -u
umask 077
{discover}
d="$HOME/.omher/peer"
f="$d/omher_bridge-{sha12}.py"
mkdir -p "$d" || exit 4
if [ -f "$f" ] && "$py" -c '{check}' "$f" {sha12}; then
  echo OMHER_PEER_HAVE
else
  echo OMHER_PEER_NEED
  t="$f.part.$$"
  if head -c {size} > "$t" && "$py" -c '{check}' "$t" {sha12}; then mv -f "$t" "$f"; else rm -f "$t"; echo OMHER_PEER_BAD_COPY; exit 5; fi
fi
echo OMHER_PEER_TOKEN
exec "$py" "$f" --port {remote_port} --app --token-stdin --exit-on-stdin-eof"#,
        discover = DISCOVER_PYTHON,
    )
}

/// Find Hermes' Python on the remote home, in the order the local shell uses (`bridge::discover_python_in`):
/// `OMHER_HERMES_PYTHON`, then the interpreter the PM launcher execs, then `venv`, then `.venv`. A `HERMES_HOME` that
/// names a profile is raised to its root. Prints `OMHER_PEER_PYTHON`, `OMHER_PEER_PYVER`, or `OMHER_PEER_NO_HERMES`
/// and exit 3.
///
/// On macOS and Linux the home is `~/.hermes`, the launcher `hermes-agent/.hermes/bin/hermes` (its `exec` line's first
/// word, unquoted or in single quotes) and the venv Python `bin/python`. On Windows, which an OpenSSH server reaches
/// through a POSIX login shell (Git Bash, MSYS2 or Cygwin as `DefaultShell`; `uname -s` says MINGW, MSYS or CYGWIN),
/// it is the home the Windows app uses, `%LOCALAPPDATA%\hermes`: the launcher is the distlib `hermes.exe` in
/// `hermes-agent/.hermes/bin` or `bin`, whose `#!<python.exe> -I` line names the interpreter, or the batch shim
/// `hermes.cmd` beside it, whose first command word is that interpreter; the venv Python is
/// `Scripts/python.exe`. The script holds no backslash and no `!`, so special bytes are built with `sprintf`.
pub const DISCOVER_PYTHON: &str = r#"wn=""
case "$(uname -s 2>/dev/null)" in MINGW*|MSYS*|CYGWIN*) wn=1 ;; esac
h="${HERMES_HOME:-}"
pin="${OMHER_HERMES_PYTHON:-}"
py=""
blocked=""
usable() {
  if [ -f "$1" ] && [ -x "$1" ]; then return 0; fi
  if [ -d "$1" ]; then blocked=1; fi
  return 1
}
if [ -n "$wn" ]; then
  trim() { printf %s "$1" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//'; }
  h=$(trim "$h")
  pin=$(trim "$pin")
fi
if [ -n "$pin" ]; then
  if usable "$pin"; then py="$pin"; else blocked=1; fi
fi
if [ -z "$wn" ]; then
  h="${h:-$HOME/.hermes}"
  case "$h" in */profiles/*) r="${h%/profiles/*}"; [ -f "$r/config.yaml" ] && h="$r" ;; esac
  l="$h/hermes-agent/.hermes/bin/hermes"
  if [ -z "$py" ] && [ -f "$l" ]; then
    w=$(sed -n "s/^exec //p" "$l" | head -n 1)
    case "$w" in
      "'"*) w="${w#?}"; w="${w%%"'"*}" ;;
      *) w="${w%% *}" ;;
    esac
    case "$w" in /*) usable "$w" && py="$w" ;; esac
  fi
  for v in venv .venv; do
    if [ -z "$py" ] && usable "$h/hermes-agent/$v/bin/python"; then py="$h/hermes-agent/$v/bin/python"; fi
  done
else
  # Read a bounded launcher as data. Numeric bytes keep the SSH command shell-neutral.
  interpreter() {
    [ "$(wc -c < "$1")" -le 4194304 ] || return
    if [ "$2" = exe ]; then
      # macOS awk truncates records at NUL. Map it to a non-path control byte,
      # and CR to LF. Build tr octal escapes without backslashes in the SSH word.
      octal() { awk -v n="$1" 'BEGIN { printf "%c%03o",92,n }'; }
      LC_ALL=C tr "$(octal 0)$(octal 13)" "$(octal 1)$(octal 10)" < "$1" | LC_ALL=C awk '
        BEGIN { marker=sprintf("%c%c",35,33); zip=sprintf("PK%c%c",3,4) }
        {
          if (path && index($0,zip)==1 && tolower(path) ~ /[.]exe$/) { print path; exit }
          if (length($0)==0) next
          path=""; i=index($0,marker)
          if (i && / -I$/) {
            path=substr($0,i+2,length($0)-i-4)
            if (path ~ /^".*"$/) path=substr(path,2,length(path)-2)
            if (path ~ /[[:cntrl:]"]/) path=""
          }
        }'
    else
      # Check the longer BOM first: UTF-32LE starts with the UTF-16LE signature.
      case $(od -An -N4 -tx1 "$1" | tr -d " ") in
        fffe0000|0000feff) iconv -f UTF-32 -t UTF-8 "$1" ;;
        fffe*|feff*) iconv -f UTF-16 -t UTF-8 "$1" ;;
        *) cat "$1" ;;
      esac | LC_ALL=C awk '
        NR == 1 {
          if (substr($0,1,3)==sprintf("%c%c%c",239,187,191)) $0=substr($0,4)
          gsub(/^[[:space:]]+|[[:space:]]+$/, "")
          if (tolower($0)=="@echo off") next
          exit
        }
        /[^[:space:]]/ {
          gsub(/^[[:space:]]+|[[:space:]]+$/, "")
          q=substr($0,1,1)
          if (q==sprintf("%c",39) || q==sprintf("%c",34)) {
            end=index(substr($0,2),q)+1
            if (end>2 && substr($0,end+1) ~ /^([[:space:]]|$)/) print substr($0,2,end-2)
          } else print $1
          exit
        }'
    fi
  }
  try_launcher() {
    if [ -d "$l" ]; then blocked=1; return 1; fi
    [ -f "$l" ] || return 1
    blocked=1
    w=$(interpreter "$l" "$1")
    case "$w" in [A-Za-z]:*|/*) if usable "$w"; then py="$w"; return 0; fi ;; esac
    return 1
  }
win_bins() {
  for b in "$h/hermes-agent/.hermes/bin" "$h/bin"; do
    l="$b/hermes.exe"
    try_launcher exe && return
    l="$b/hermes.cmd"
    try_launcher cmd && return
  done
}
  win_home() {
    [ -n "$1" ] || return
    h=$1
    win_bins
    x="Scripts/python.exe"
    for v in venv .venv; do
      if [ -z "$py" ] && usable "$h/hermes-agent/$v/$x"; then py="$h/hermes-agent/$v/$x"; fi
    done
  }
  base=$(trim "${LOCALAPPDATA:-}")
  legacy=""
  if [ -z "$base" ] && [ -n "${USERPROFILE:-}" ]; then
    base="$USERPROFILE/AppData/Local"
    legacy="${HOME:+$HOME/.hermes}"
  fi
  default="${base:+$base/hermes}"
  default="${default:-$HOME/.hermes}"
  h="${h:-$default}"
  root=$(printf %s "$h" | awk '{ gsub(sprintf("%c%c",92,92),"/"); sub("/+$", ""); if (tolower($0) ~ "/profiles/[^/]+$") {sub("/[^/]+/[^/]+$", ""); print} }')
  explicit=$h
  if [ -z "$py" ] && [ -n "$root" ]; then win_home "$root"; fi
  if [ -z "$py" ]; then win_home "$explicit"; fi
  if [ -z "$py" ]; then [ "$explicit" = "$default" ] || win_home "$default"; fi
  # Git Bash previously searched HOME when LOCALAPPDATA was unavailable.
  if [ -z "$py" ] && [ -n "$legacy" ]; then win_home "$legacy"; fi
  h=$explicit
fi
if [ -z "$py" ] && [ -n "$blocked" ]; then echo OMHER_PEER_PATH; exit 3; fi
if [ -z "$py" ]; then echo "OMHER_PEER_NO_HERMES $h"; exit 3; fi
echo "OMHER_PEER_PYTHON $py"
echo "OMHER_PEER_PYVER $("$py" -c "import sys;print(sys.version.split()[0])" 2>/dev/null)""#;

/// `script` as one single-quoted sh word (`'` becomes `'"'"'`).
pub fn sh_quote(script: &str) -> String {
    format!("'{}'", script.replace('\'', r#"'"'"'"#))
}

const WINDOWS_LOADER: &[u8] = include_bytes!("peer_windows.py");
const WINDOWS_COMMAND: &str = "powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand";

// Keep cmd.exe's command short. Only locally computed digests and numbers enter
// PowerShell. Python reads the verified loader and fresh token even on a cache hit.
fn windows_script(script: &[u8], port: u16) -> String {
    use sha2::{Digest, Sha256};
    include_str!("peer_windows.ps1")
        .replace("BOOT_SIZE", &WINDOWS_LOADER.len().to_string())
        .replace("BOOT_HASH", &hex(&Sha256::digest(WINDOWS_LOADER)))
        .replace("BRIDGE_SIZE", &script.len().to_string())
        .replace("BRIDGE_HASH", &hex(&Sha256::digest(script)))
        .replace("BRIDGE_PORT", &port.to_string())
}

/// The whole argv after `ssh`, fixed except for the checked host and port and the numbers and hex made here.
pub fn ssh_args(host: &str, port: Option<u16>, local_port: u16, remote_port: u16, remote: &str, bootstrap: Bootstrap) -> Vec<String> {
    let mut a: Vec<String> = Vec::new();
    for o in SSH_OPTIONS {
        a.push("-o".into());
        a.push(o.into());
    }
    a.push("-T".into());
    a.push("-L".into());
    a.push(format!("127.0.0.1:{local_port}:127.0.0.1:{remote_port}"));
    if let Some(p) = port {
        a.push("-p".into());
        a.push(p.to_string());
    }
    a.push("--".into());
    a.push(host.into());
    a.push(match bootstrap {
        Bootstrap::Posix => format!("sh -c {}", sh_quote(remote)),
        Bootstrap::Windows => {
            let bytes: Vec<u8> = remote.encode_utf16().flat_map(u16::to_le_bytes).collect();
            format!("{WINDOWS_COMMAND} {}", crate::session_files::base64(&bytes))
        }
    });
    a
}

/// The command as the confirm card shows it: every argument but the script, which the card shows under it.
pub fn shown_command(args: &[String]) -> String {
    let mut parts = vec!["ssh".to_string()];
    for (i, a) in args.iter().enumerate() {
        parts.push(if i + 1 != args.len() {
            a.clone()
        } else if a.starts_with(WINDOWS_COMMAND) {
            format!("{WINDOWS_COMMAND} <remote script>")
        } else {
            "sh -c '<remote script>'".to_string()
        });
    }
    parts.join(" ")
}

/// A free loopback port, by asking the OS for one (a later bind can still lose a race: the link then retries).
fn free_local_port() -> Result<u16, String> {
    let l = TcpListener::bind(("127.0.0.1", 0)).map_err(|e| format!("no free port on this computer: {e}"))?;
    l.local_addr().map(|a| a.port()).map_err(|e| e.to_string())
}

/// A remote port in 20000..60000 from the OS random source.
fn random_remote_port() -> u16 {
    let mut b = [0u8; 2];
    let _ = getrandom::fill(&mut b);
    20000 + (u16::from_le_bytes(b) % 40000)
}

// ---------------------------------------------------------------------------------------------
// Failures in plain words
// ---------------------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum FailKind {
    /// Key login refused: the person runs `ssh-copy-id` themselves.
    Auth,
    /// The host's key is not known yet (BatchMode cannot ask).
    HostKey,
    Unreachable,
    Timeout,
    NoHermes,
    HermesPath,
    NoSh,
    /// The bridge script did not arrive whole.
    BadCopy,
    /// The remote bridge exited before it was ready.
    Bridge,
    /// A port was taken: try again with others.
    Port,
    /// The link went away after it was up.
    Dropped,
    /// `ssh` is not on this computer.
    NoSsh,
}

impl FailKind {
    /// Kinds a retry cannot fix: the link waits for the person (Check again / Retry).
    pub fn permanent(self) -> bool {
        matches!(self, FailKind::Auth | FailKind::HostKey | FailKind::NoHermes | FailKind::HermesPath | FailKind::NoSh | FailKind::BadCopy | FailKind::NoSsh)
    }
}

/// Rank one diagnostic, not a concatenation of unrelated lines. Prefer explicit
/// bootstrap failures, then login failures, then actionable retry causes.
fn diagnostic(line: &str) -> (u8, FailKind) {
    let low = line.to_ascii_lowercase();
    if line == "OMHER_PEER_PATH" {
        (8, FailKind::HermesPath)
    } else if line.starts_with("OMHER_PEER_NO_HERMES") {
        (8, FailKind::NoHermes)
    } else if line.starts_with("OMHER_PEER_BAD_COPY") {
        (7, FailKind::BadCopy)
    } else if low.contains("permission denied (") || low.contains("permission denied, please try again")
        || low.contains("too many authentication failures")
    {
        (6, FailKind::Auth)
    } else if low.contains("host key verification failed") || low.contains("no ecdsa host key") || low.contains("host key for") {
        (5, FailKind::HostKey)
    } else if low.starts_with("'sh' is not recognized as an internal or external command")
        || low.starts_with("'sh'은(는) 내부 또는 외부 명령")
    {
        (4, FailKind::NoSh)
    } else if low.contains("address already in use") || low.contains("could not request local forwarding")
        // asyncio localizes the socket message on Windows. Retry a busy or
        // reserved loopback port, but not an unrelated access denial.
        || (low.contains("bind on address") && (low.contains("[winerror 10048]") || low.contains("[winerror 10013]")))
    {
        (4, FailKind::Port)
    } else if low.contains("timed out") {
        (3, FailKind::Timeout)
    } else if low.contains("could not resolve hostname")
        || low.contains("no route to host")
        || low.contains("connection refused")
        || low.contains("network is unreachable")
        || low.contains("name or service not known")
    {
        (2, FailKind::Unreachable)
    } else {
        (u8::from(low.contains("permission denied")), FailKind::Bridge)
    }
}

pub fn classify(lines: &[String], ready: bool) -> FailKind {
    match lines.iter().map(|line| diagnostic(line)).max_by_key(|d| d.0) {
        Some((_, kind)) if kind != FailKind::Bridge => kind,
        _ if ready => FailKind::Dropped,
        _ => FailKind::Bridge,
    }
}

/// Prefer the strongest visible cause. For ties, show the newest line.
pub fn last_line(lines: &[String]) -> String {
    if matches!(classify(lines, false), FailKind::NoSh | FailKind::HermesPath) {
        return String::new(); // the translated cause replaces the raw shell line
    }
    lines
        .iter()
        .map(|l| l.trim())
        .filter(|l| !l.is_empty() && !l.starts_with("OMHER_"))
        .max_by_key(|l| diagnostic(l).0)
        .unwrap_or("")
        .chars()
        .take(300)
        .collect()
}

// ---------------------------------------------------------------------------------------------
// Reconnect plan (pure, unit tested)
// ---------------------------------------------------------------------------------------------

/// Wait before reconnect attempt `attempt` (1-based): 2, 4, 8, 16, 32, then 60 s.
pub fn backoff(attempt: u32) -> Duration {
    Duration::from_secs(2u64.saturating_pow(attempt.clamp(1, 6)).min(60))
}

/// A link that stayed up at least this long was healthy, and its drop starts the count again. One that ended sooner
/// had a short life: the remote bridge printed its ready line and died (a broken Hermes there, a full disk), and
/// reconnecting at once would only run the remote script again, every few seconds, for as long as omher is open.
pub const HEALTHY_LIFE: Duration = Duration::from_secs(30);
/// The attempt a short life counts as at least: [`backoff`] 3 is 8 s, so short lives in a row wait 8, 16, 32, 60 s.
const SHORT_LIFE_ATTEMPT: u32 = 3;

#[derive(Debug, Clone, PartialEq)]
pub enum Plan {
    Retry { attempt: u32, wait: Duration },
    Stop,
}

/// What follows a link that ended with `kind` after `attempt` failed tries in a row. `lived` is how long the link
/// had been up, `None` when the try never came up.
///
/// A permanent failure stops and waits for the person. Anything else tries again, and the streak decides when:
/// - a try that never came up counts one more: 2, 4, 8, 16, 32, then 60 s;
/// - a link that lived [`HEALTHY_LIFE`] or more resets the streak, so its drop (a wifi blip, a laptop lid) is tried
///   again after 2 s as the first failure;
/// - a link that died sooner keeps the streak and counts as attempt 3 at least, so short lives in a row wait 8, 16,
///   32, then 60 s. A connect alone never resets the streak: only a link that stayed up does.
pub fn after_exit(kind: FailKind, attempt: u32, lived: Option<Duration>) -> Plan {
    if kind.permanent() {
        return Plan::Stop;
    }
    let next = match lived {
        Some(up) if up >= HEALTHY_LIFE => 1,
        Some(_) => attempt.saturating_add(1).max(SHORT_LIFE_ATTEMPT),
        None => attempt.saturating_add(1),
    };
    Plan::Retry { attempt: next, wait: backoff(next) }
}

// ---------------------------------------------------------------------------------------------
// One link
// ---------------------------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Found {
    pub python: String,
    pub pyver: String,
    /// The command as shown on the card, and the remote script it runs.
    pub command: String,
    pub script: String,
}

#[derive(Debug)]
pub struct Up {
    pub url: String,
    pub found: Found,
    /// The checked host and port this link reaches.
    pub host: String,
    pub port: Option<u16>,
    bootstrap: Bootstrap,
    child: Child,
    stdin: Option<ChildStdin>,
    tail: Arc<Mutex<Vec<String>>>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Failure {
    pub kind: FailKind,
    pub line: String,
}

// Bound allocation even for a remote process that prints forever without
// a newline. Never interpret a fragment of a discarded line as a handshake.
fn output_lines(input: impl Read) -> impl Iterator<Item = String> {
    const LIMIT: u64 = 8192;
    let mut reader = BufReader::new(input);
    std::iter::from_fn(move || {
        let mut bytes = Vec::new();
        match reader.by_ref().take(LIMIT + 1).read_until(b'\n', &mut bytes).ok()? {
            0 => None,
            n if n as u64 > LIMIT => {
                if !bytes.ends_with(b"\n") {
                    reader.skip_until(b'\n').ok()?;
                }
                Some("[oversized ssh output omitted]".into())
            }
            // Korean cmd.exe: recognize the CP949 missing-sh prefix before lossy UTF-8 decoding.
            _ if bytes.starts_with(b"'sh'\xc0\xba(\xb4\xc2) \xb3\xbb\xba\xce \xb6\xc7\xb4\xc2 \xbf\xdc\xba\xce \xb8\xed\xb7\xc9") => {
                Some("'sh'은(는) 내부 또는 외부 명령".into())
            }
            _ => Some(String::from_utf8_lossy(&bytes).trim_end_matches(['\r', '\n']).to_string()),
        }
    })
}

fn push_tail(tail: &Mutex<Vec<String>>, line: String) {
    let mut t = tail.lock().unwrap();
    t.push(line);
    if t.len() > TAIL_LINES {
        // Fold the two oldest entries into one slot for the strongest cause;
        // the remaining slots are the unmodified recent tail.
        let keep_first = diagnostic(&t[0]).0 > diagnostic(&t[1]).0;
        t.remove(usize::from(keep_first));
    }
}

/// The ONE place a process is started for peers: `ssh` with the argv from [`ssh_args`].
fn spawn_ssh(args: &[String]) -> std::io::Result<Child> {
    crate::session_end::may_start().map_err(std::io::Error::other)?; // nothing new starts while omher is quitting
    let mut cmd = Command::new("ssh");
    cmd.args(args).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
    no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    cmd.spawn()
}

// Transfer the pipe to a writer only for this frame. The owner can still kill ssh
// at the deadline if the other side stops reading; on success Up keeps stdin open.
fn send_frame(stdin: &mut Option<ChildStdin>, bytes: Vec<u8>, deadline: Instant) -> Result<(), FailKind> {
    let mut pipe = stdin.take().ok_or(FailKind::BadCopy)?;
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        if pipe.write_all(&bytes).and_then(|_| pipe.flush()).is_ok() {
            let _ = tx.send(pipe);
        }
    });
    *stdin = Some(rx.recv_timeout(deadline.saturating_duration_since(Instant::now())).map_err(|e| match e {
        mpsc::RecvTimeoutError::Timeout => FailKind::Timeout,
        mpsc::RecvTimeoutError::Disconnected => FailKind::BadCopy,
    })?);
    Ok(())
}

/// Bring one link up: start `ssh`, copy the bridge script when the remote asks for it, and wait for the remote
/// bridge's ready line. A taken port is tried again with new ports.
pub fn connect(host: &str, port: Option<u16>, script: &[u8], bootstrap: Bootstrap) -> Result<Up, Failure> {
    if !valid_host(host) || !valid_port(port) {
        return Err(Failure { kind: FailKind::Unreachable, line: "not a host omher can use".into() });
    }
    let mut last = Failure { kind: FailKind::Port, line: String::new() };
    for _ in 0..PORT_TRIES {
        match connect_once(host, port, script, bootstrap) {
            Err(f) if f.kind == FailKind::Port => last = f,
            other => return other,
        }
    }
    Err(last)
}

fn connect_once(host: &str, port: Option<u16>, script: &[u8], bootstrap: Bootstrap) -> Result<Up, Failure> {
    let fail = |kind, line: String| Failure { kind, line };
    let local = free_local_port().map_err(|e| fail(FailKind::Port, e))?;
    let remote_port = random_remote_port();
    let token = new_token().map_err(|e| fail(FailKind::Bridge, e.to_string()))?;
    let remote = match bootstrap {
        Bootstrap::Posix => remote_script(&script_sha12(script), script.len(), remote_port),
        Bootstrap::Windows => windows_script(script, remote_port),
    };
    let args = ssh_args(host, port, local, remote_port, &remote, bootstrap);
    let mut child = spawn_ssh(&args).map_err(|e| {
        if e.kind() == std::io::ErrorKind::NotFound {
            fail(FailKind::NoSsh, "ssh is not on this computer".into())
        } else {
            fail(FailKind::Unreachable, format!("could not start ssh: {e}"))
        }
    })?;
    let mut stdin = child.stdin.take();
    let stdout = child.stdout.take().ok_or_else(|| fail(FailKind::Bridge, "no ssh stdout".into()))?;
    let stderr = child.stderr.take().ok_or_else(|| fail(FailKind::Bridge, "no ssh stderr".into()))?;
    let tail: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
    let t_err = Arc::clone(&tail);
    thread::spawn(move || {
        for line in output_lines(stderr) {
            eprintln!("omher-peer: {line}");
            push_tail(&t_err, line);
        }
    });
    enum Line {
        Boot,
        Have,
        Need,
        Token,
        Python(String),
        PyVer(String),
        Ready(u16),
        Other(String),
    }
    let (tx, rx) = mpsc::sync_channel::<Line>(32);
    thread::spawn(move || {
        for line in output_lines(stdout) {
            let msg = if line.trim() == "OMHER_PEER_BOOT" {
                Line::Boot
            } else if line.trim() == "OMHER_PEER_HAVE" {
                Line::Have
            } else if line.trim() == "OMHER_PEER_NEED" {
                Line::Need
            } else if line.trim() == "OMHER_PEER_TOKEN" {
                Line::Token
            } else if let Some(p) = line.strip_prefix("OMHER_PEER_PYTHON ") {
                Line::Python(p.trim().to_string())
            } else if let Some(v) = line.strip_prefix("OMHER_PEER_PYVER ") {
                Line::PyVer(v.trim().to_string())
            } else if let Some(p) = parse_ready_line(&line) {
                Line::Ready(p)
            } else {
                Line::Other(line)
            };
            // keep draining after the link is up: a full pipe would stall the remote bridge's prints
            let _ = tx.send(msg);
        }
    });
    let script_preview = match bootstrap {
        Bootstrap::Posix => remote.clone(),
        Bootstrap::Windows => format!("{remote}\n# Python loader sent over stdin:\n{}", String::from_utf8_lossy(WINDOWS_LOADER)),
    };
    let mut found = Found { python: String::new(), pyver: String::new(), command: shown_command(&args), script: script_preview };
    let mut booted = bootstrap.is_posix();
    let mut copied = false;
    let mut handed = !bootstrap.is_posix(); // the Windows loader gets the token in its own frame
    let deadline = Instant::now() + READY_TIMEOUT;
    let stop = |child: &mut Child, stdin: &mut Option<ChildStdin>| {
        stdin.take();
        let _ = child.kill();
        let _ = child.wait();
    };
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            stop(&mut child, &mut stdin);
            return Err(fail(FailKind::Timeout, format!("no answer from {host} within {} s", READY_TIMEOUT.as_secs())));
        }
        match rx.recv_timeout(left.min(Duration::from_millis(200))) {
            Ok(Line::Boot) if !booted => {
                booted = true;
                let frame = [WINDOWS_LOADER, token.as_bytes()].concat();
                if let Err(kind) = send_frame(&mut stdin, frame, deadline) {
                    stop(&mut child, &mut stdin);
                    return Err(fail(kind, "could not start the Windows bridge".into()));
                }
            }
            Ok(Line::Need | Line::Have) if !booted || copied => {
                stop(&mut child, &mut stdin);
                return Err(fail(FailKind::BadCopy, "unexpected bridge copy request".into()));
            }
            Ok(Line::Have) => copied = true,
            Ok(Line::Need) => {
                copied = true;
                if let Err(kind) = send_frame(&mut stdin, script.to_vec(), deadline) {
                    stop(&mut child, &mut stdin);
                    return Err(fail(kind, "could not send omher's bridge script".into()));
                }
            }
            Ok(Line::Token) if copied && !handed => {
                handed = true;
                if let Err(kind) = send_frame(&mut stdin, format!("{token}\n").into_bytes(), deadline) {
                    stop(&mut child, &mut stdin);
                    return Err(fail(kind, "could not hand the bridge its token".into()));
                }
            }
            Ok(Line::Token) => {
                stop(&mut child, &mut stdin);
                return Err(fail(FailKind::Bridge, "unexpected token request".into()));
            }
            Ok(Line::Ready(_)) if !copied || !handed => {
                stop(&mut child, &mut stdin);
                return Err(fail(FailKind::Bridge, "unexpected bridge handshake".into()));
            }
            Ok(Line::Boot) => {
                stop(&mut child, &mut stdin);
                return Err(fail(FailKind::Bridge, "duplicate Windows handshake".into()));
            }
            Ok(Line::Python(p)) => found.python = p,
            Ok(Line::PyVer(v)) => found.pyver = v,
            Ok(Line::Ready(p)) if p == remote_port => {
                return Ok(Up { url: bridge_ws_url(local, &token), found, host: host.to_string(), port, bootstrap, child, stdin, tail });
            }
            Ok(Line::Ready(_)) => {}
            Ok(Line::Other(l)) => push_tail(&tail, l),
            Err(mpsc::RecvTimeoutError::Timeout) => {
                if let Ok(Some(_)) = child.try_wait() {
                    // give the readers the last lines, then say what they show
                    thread::sleep(Duration::from_millis(150));
                    while let Ok(m) = rx.try_recv() {
                        if let Line::Other(l) = m {
                            push_tail(&tail, l);
                        }
                    }
                    let lines = tail.lock().unwrap().clone();
                    return Err(fail(classify(&lines, false), last_line(&lines)));
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                stop(&mut child, &mut stdin);
                thread::sleep(Duration::from_millis(150));
                let lines = tail.lock().unwrap().clone();
                return Err(fail(classify(&lines, false), last_line(&lines)));
            }
        }
    }
}

impl Up {
    /// The link's last output lines once its `ssh` has exited, `None` while it runs.
    pub fn ended(&mut self) -> Option<Vec<String>> {
        match self.child.try_wait() {
            Ok(Some(_)) => Some(self.tail.lock().unwrap().clone()),
            _ => None,
        }
    }

    /// Stop the link: EOF first (the remote bridge exits on it), then the `ssh` child.
    pub fn stop(mut self) {
        self.stdin.take();
        thread::sleep(Duration::from_millis(150));
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

// ---------------------------------------------------------------------------------------------
// Every peer's link, its status, and Check tunnels
// ---------------------------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct PeerStatus {
    pub id: String,
    pub label: String,
    pub host: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub port: Option<u16>,
    #[serde(skip_serializing_if = "PeerMode::is_hermes")]
    pub mode: PeerMode,
    #[serde(skip_serializing_if = "Bootstrap::is_posix")]
    pub bootstrap: Bootstrap,
    /// `connecting` | `connected` | `ready` (ssh-only) | `reconnecting` | `failed` | `removed`
    pub state: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub kind: Option<FailKind>,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub reason: String,
    pub attempt: u32,
    /// When the link last came up (ms since the Unix epoch), kept across drops and Retry.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub connected_at: Option<u64>,
    /// While `reconnecting`: when the next try starts (ms since the Unix epoch).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub retry_at: Option<u64>,
    /// The link's recent history, oldest first, at most [`HISTORY`]. Kept in memory only: a restart starts it empty.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub events: Vec<LinkEvent>,
}

/// How many link events a peer keeps.
pub const HISTORY: usize = 8;

/// One thing that happened to a link, for Settings › Remote machines.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct LinkEvent {
    /// ms since the Unix epoch
    pub at: u64,
    /// `connected` | `dropped` | `retrying` | `failed`
    pub what: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub kind: Option<FailKind>,
    /// The last line ssh or the remote printed (a drop's, or a failed try's).
    #[serde(skip_serializing_if = "String::is_empty")]
    pub reason: String,
    /// `retrying`: the wait before the next try, in seconds.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub wait: Option<u64>,
}

impl LinkEvent {
    fn new(at: u64, what: &'static str) -> LinkEvent {
        LinkEvent { at, what, kind: None, reason: String::new(), wait: None }
    }
}

/// Add `e` to a history, dropping the oldest past [`HISTORY`].
pub fn push_event(events: &mut Vec<LinkEvent>, e: LinkEvent) {
    events.push(e);
    if events.len() > HISTORY {
        let extra = events.len() - HISTORY;
        events.drain(..extra);
    }
}

/// Now, in ms since the Unix epoch (0 on a clock set before 1970).
fn now_ms() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64)
}

impl PeerStatus {
    fn of(p: &Peer, state: &'static str) -> PeerStatus {
        PeerStatus {
            id: p.id.clone(),
            label: p.label.clone(),
            host: p.host.clone(),
            port: p.port,
            mode: p.mode,
            bootstrap: p.bootstrap,
            state,
            url: None,
            kind: None,
            reason: String::new(),
            attempt: 0,
            connected_at: None,
            retry_at: None,
            events: Vec::new(),
        }
    }

    /// `state` for the same peer, keeping its history and its last connected time.
    fn next(&self, state: &'static str) -> PeerStatus {
        PeerStatus {
            id: self.id.clone(),
            label: self.label.clone(),
            host: self.host.clone(),
            port: self.port,
            mode: self.mode,
            bootstrap: self.bootstrap,
            state,
            url: None,
            kind: None,
            reason: String::new(),
            attempt: 0,
            connected_at: self.connected_at,
            retry_at: None,
            events: self.events.clone(),
        }
    }

    /// The link came up at `now` on `url`.
    pub fn came_up(&self, url: String, now: u64) -> PeerStatus {
        let mut st = PeerStatus { url: Some(url), connected_at: Some(now), ..self.next("connected") };
        push_event(&mut st.events, LinkEvent::new(now, "connected"));
        st
    }

    /// A link ended, or a try failed, with `kind` and `line`, and `plan` follows. A link that was up records its drop
    /// and the reason first, so the history says why before it says what comes next; then the retry (with its wait)
    /// or the stop, and the state flips in the same step. A try that never came up records only the retry or the
    /// stop, with the reason on it.
    pub fn ended(&self, was_up: bool, kind: FailKind, line: &str, plan: &Plan, now: u64) -> PeerStatus {
        let mut events = self.events.clone();
        if was_up {
            push_event(&mut events, LinkEvent { kind: Some(kind), reason: line.to_string(), ..LinkEvent::new(now, "dropped") });
        }
        let why = |e: LinkEvent| if was_up { e } else { LinkEvent { kind: Some(kind), reason: line.to_string(), ..e } };
        let mut st = match plan {
            Plan::Stop => {
                push_event(&mut events, why(LinkEvent::new(now, "failed")));
                PeerStatus { kind: Some(kind), reason: line.to_string(), ..self.next("failed") }
            }
            Plan::Retry { attempt, wait } => {
                push_event(&mut events, why(LinkEvent { wait: Some(wait.as_secs()), ..LinkEvent::new(now, "retrying") }));
                PeerStatus {
                    kind: Some(kind),
                    reason: line.to_string(),
                    attempt: *attempt,
                    retry_at: Some(now.saturating_add(wait.as_millis() as u64)),
                    ..self.next("reconnecting")
                }
            }
        };
        st.events = events;
        st
    }
}

type Sink = Arc<dyn Fn(PeerStatus) + Send + Sync>;

struct Link {
    status: PeerStatus,
    generation: u64,
    up: Option<Up>,
}

/// The links Checks made that nobody has taken or closed yet, by check id. Each stops by itself after `ttl`; whoever
/// takes its entry out of the map (the timer, Connect, the card's close, app exit) is the only one to stop it. [`Up`]
/// is the real link; tests use a stand-in.
struct Checks<L> {
    ttl: Duration,
    held: Arc<Mutex<HashMap<String, Held<L>>>>,
}

struct Held<L> {
    link: L,
    until: Instant,
    /// Dropped with the entry: its timer thread wakes and ends at once.
    _timer: mpsc::Sender<()>,
}

impl<L: crate::remote::Link + 'static> Checks<L> {
    fn new(ttl: Duration) -> Checks<L> {
        Checks { ttl, held: Arc::new(Mutex::new(HashMap::new())) }
    }

    fn hold(&self, id: String, link: L) {
        let (timer, gone) = mpsc::channel();
        self.held.lock().unwrap().insert(id.clone(), Held { link, until: Instant::now() + self.ttl, _timer: timer });
        let (held, ttl) = (Arc::downgrade(&self.held), self.ttl);
        thread::spawn(move || {
            if gone.recv_timeout(ttl) == Err(mpsc::RecvTimeoutError::Timeout) {
                if let Some(held) = held.upgrade() {
                    Self::stop(&held, &id);
                }
            }
        });
    }

    /// The link of a check still within its limit at `now`; one past it is stopped, even when its timer has not run.
    fn take(&self, id: &str, now: Instant) -> Option<L> {
        let h = self.held.lock().unwrap().remove(id)?;
        if now < h.until {
            return Some(h.link);
        }
        Box::new(h.link).stop();
        None
    }

    fn stop(held: &Mutex<HashMap<String, Held<L>>>, id: &str) {
        let h = held.lock().unwrap().remove(id);
        if let Some(h) = h {
            Box::new(h.link).stop();
        }
    }

    fn close(&self, id: &str) {
        Self::stop(&self.held, id);
    }

    fn drain(&self) -> Vec<L> {
        self.held.lock().unwrap().drain().map(|(_, h)| h.link).collect()
    }
}

pub struct Peers {
    home: PathBuf,
    script: Mutex<Option<PathBuf>>,
    links: Mutex<HashMap<String, Link>>,
    sinks: Mutex<Vec<Sink>>,
    checks: Checks<Up>,
    generation: Mutex<u64>,
    /// Held over the whole read, edit and write of peers.json, and over nothing else (no link, sink or forward).
    edits: Mutex<()>,
    /// A peer bot's localhost links opened through a forward of one port (rule 63, forward.rs).
    pub forwards: Arc<crate::forward::Forwards>,
}

impl Peers {
    pub fn new(home: PathBuf) -> Arc<Peers> {
        Arc::new(Peers {
            home,
            script: Mutex::new(None),
            links: Mutex::new(HashMap::new()),
            sinks: Mutex::new(Vec::new()),
            checks: Checks::new(CHECK_TTL),
            generation: Mutex::new(0),
            edits: Mutex::new(()),
            forwards: crate::forward::Forwards::new(),
        })
    }

    pub fn set_script(&self, path: PathBuf) {
        *self.script.lock().unwrap() = Some(path);
    }

    pub(crate) fn script_bytes(&self) -> Result<Vec<u8>, Failure> {
        let path = self.script.lock().unwrap().clone();
        let path = path.ok_or_else(|| Failure { kind: FailKind::Bridge, line: "omher's bridge script was not found".into() })?;
        std::fs::read(&path).map_err(|e| Failure { kind: FailKind::Bridge, line: format!("could not read {}: {e}", path.display()) })
    }

    pub fn watch(&self, sink: Sink) {
        self.sinks.lock().unwrap().push(sink);
    }

    fn publish(&self, st: PeerStatus) {
        for s in self.sinks.lock().unwrap().iter() {
            s(st.clone());
        }
    }

    pub fn statuses(&self) -> Vec<PeerStatus> {
        let links = self.links.lock().unwrap();
        let mut out: Vec<PeerStatus> = read_peers(&self.home)
            .iter()
            .map(|p| {
                if p.mode == PeerMode::Ssh {
                    PeerStatus::of(p, "ready")
                } else {
                    links.get(&p.id).map(|l| l.status.clone()).unwrap_or_else(|| PeerStatus::of(p, "connecting"))
                }
            })
            .collect();
        out.sort_by(|a, b| a.label.cmp(&b.label));
        out
    }

    /// Start a link for every Hermes peer in peers.json (app start). Terminal-only (`ssh`) peers run no bridge link.
    pub fn start_all(self: &Arc<Self>) {
        for p in read_peers(&self.home) {
            if p.mode == PeerMode::Ssh {
                self.publish(PeerStatus::of(&p, "ready"));
            } else {
                self.start(p, None);
            }
        }
    }

    fn next_generation(&self) -> u64 {
        let mut g = self.generation.lock().unwrap();
        *g += 1;
        *g
    }

    fn start(self: &Arc<Self>, peer: Peer, adopt: Option<Up>) {
        let generation = self.next_generation();
        let mut status = PeerStatus::of(&peer, "connecting");
        {
            let mut links = self.links.lock().unwrap();
            if let Some(old) = links.remove(&peer.id) {
                // Retry keeps what happened so far: the history says why the person pressed it
                status.connected_at = old.status.connected_at;
                status.events = old.status.events;
                if let Some(up) = old.up {
                    thread::spawn(move || up.stop());
                }
            }
            links.insert(peer.id.clone(), Link { status: status.clone(), generation, up: None });
        }
        self.publish(status);
        let me = Arc::clone(self);
        thread::spawn(move || me.run(peer, generation, adopt));
    }

    fn current(&self, id: &str, generation: u64) -> bool {
        self.links.lock().unwrap().get(id).is_some_and(|l| l.generation == generation)
    }

    fn set(&self, id: &str, generation: u64, f: impl FnOnce(&mut Link)) -> Option<PeerStatus> {
        let mut links = self.links.lock().unwrap();
        let link = links.get_mut(id).filter(|l| l.generation == generation)?;
        f(link);
        Some(link.status.clone())
    }

    /// One peer's life: connect, watch the child, and on a drop reconnect with backoff until removed or stopped by
    /// a failure a retry cannot fix. The streak is reset only by a link that stayed up ([`after_exit`]), never by a
    /// connect alone, so a bridge that dies right after its ready line backs off instead of re-running every 2 s.
    fn run(self: Arc<Self>, peer: Peer, generation: u64, mut adopt: Option<Up>) {
        let mut attempt = 0u32;
        loop {
            if !self.current(&peer.id, generation) {
                if let Some(up) = adopt.take() {
                    up.stop();
                }
                return;
            }
            let result = match adopt.take() {
                Some(up) => Ok(up),
                None => self.script_bytes().and_then(|s| connect(&peer.host, peer.port, &s, peer.bootstrap)),
            };
            let mut lived = None;
            let kind = match result {
                Ok(up) => {
                    let url = up.url.clone();
                    let mut up = Some(up);
                    let since = Instant::now();
                    let st = self.set(&peer.id, generation, |l| {
                        l.status = l.status.came_up(url, now_ms());
                        l.up = up.take();
                    });
                    match st {
                        Some(st) => self.publish(st),
                        None => {
                            if let Some(up) = up {
                                up.stop();
                            }
                            return;
                        }
                    }
                    // follow the process, not its pipes
                    let (code, lines) = loop {
                        thread::sleep(Duration::from_millis(250));
                        let mut links = self.links.lock().unwrap();
                        let Some(link) = links.get_mut(&peer.id).filter(|l| l.generation == generation) else { return };
                        let Some(up) = link.up.as_mut() else { return };
                        if let Ok(Some(code)) = up.child.try_wait() {
                            let lines = up.tail.lock().unwrap().clone();
                            link.up = None;
                            break (code, lines);
                        }
                    };
                    lived = Some(since.elapsed());
                    eprintln!("omher: peer {} link ended ({code}) after {} s", peer.id, since.elapsed().as_secs());
                    let k = classify(&lines, true);
                    (if k == FailKind::Bridge { FailKind::Dropped } else { k }, last_line(&lines))
                }
                Err(f) => (f.kind, f.line),
            };
            let (kind, line) = kind;
            let plan = after_exit(kind, attempt, lived);
            // the drop and its reason go into the history in the same step that flips the state
            let st = self.set(&peer.id, generation, |l| l.status = l.status.ended(lived.is_some(), kind, &line, &plan, now_ms()));
            match plan {
                Plan::Stop => {
                    if let Some(st) = st {
                        self.publish(st);
                    }
                    return;
                }
                Plan::Retry { attempt: next, wait } => {
                    attempt = next;
                    if let Some(st) = st {
                        self.publish(st);
                    }
                    let until = Instant::now() + wait;
                    while Instant::now() < until {
                        if !self.current(&peer.id, generation) {
                            return;
                        }
                        thread::sleep(Duration::from_millis(250));
                    }
                }
            }
        }
    }

    /// Try a failed or waiting peer again now. Terminal-only (`ssh`) peers run no bridge link and stay ready.
    pub fn retry(self: &Arc<Self>, id: &str) -> Result<(), String> {
        let peer = read_peers(&self.home).into_iter().find(|p| p.id == id).ok_or("no such remote machine")?;
        if peer.mode == PeerMode::Ssh {
            self.publish(PeerStatus::of(&peer, "ready"));
            return Ok(());
        }
        self.start(peer, None);
        Ok(())
    }

    /// Check a host before it is saved: bring a link up, keep it for the card (the UI reads the remote's bots
    /// through it), and say what was found. Writes nothing on this computer.
    pub fn check(&self, host: &str, port: Option<u16>, bootstrap: Bootstrap) -> Result<(String, String, Found), Failure> {
        let script = self.script_bytes()?;
        let up = connect(host, port, &script, bootstrap)?;
        let id = format!("c{}", self.next_generation());
        let (url, found) = (up.url.clone(), up.found.clone());
        self.checks.hold(id.clone(), up);
        Ok((id, url, found))
    }

    /// Consume a Check exactly once. Only legacy POSIX callers can omit it;
    /// an explicit expired or mismatched Check never authorizes a fresh login.
    pub fn take_check(&self, id: Option<&str>, host: &str, port: Option<u16>, bootstrap: Bootstrap) -> Result<Option<Up>, String> {
        const AGAIN: &str = "Check this computer again before connecting";
        let Some(id) = id else {
            return if bootstrap.is_posix() { Ok(None) } else { Err(AGAIN.into()) };
        };
        let mut up = self.checks.take(id, Instant::now()).ok_or(AGAIN)?;
        if up.host == host && up.port == port && up.bootstrap == bootstrap
            && matches!(up.child.try_wait(), Ok(None))
        {
            Ok(Some(up))
        } else {
            up.stop();
            Err(AGAIN.into())
        }
    }

    pub fn check_close(&self, id: &str) {
        self.checks.close(id);
    }

    /// Connect saves one row. Windows reuses the checked SSH child; POSIX
    /// peers keep their own login and terminal-only peers start no bridge.
    pub fn add(self: &Arc<Self>, label: &str, host: &str, port: Option<u16>, check: Option<&str>, mode: PeerMode, bootstrap: Bootstrap) -> Result<PeerStatus, String> {
        if mode == PeerMode::Ssh && !bootstrap.is_posix() {
            return Err("Windows bootstrap requires a Hermes bridge".into());
        }
        let label = label.trim();
        if !valid_label(label) {
            return Err("the name must be 1 to 40 characters".into());
        }
        if !valid_host(host) || !valid_port(port) {
            return Err("not a host omher can use".into());
        }
        // the same computer under another name is refused too: read from the ssh config the host field's
        // suggestions come from (read only), and the account running omher as ssh's default user
        let config = read_ssh_config(&self.home);
        let me = local_user();
        let (peer, adopt) = {
            let _edit = self.edits.lock().unwrap();
            let mut peers = peers_for_edit(&self.home)?;
            if let Some(p) = peers.iter().find(|p| same_target(&config, &me, (&p.host, p.port), (host, port))) {
                return Err(format!("that computer is already connected as {}", p.label));
            }
            if peers.len() >= MAX_PEERS {
                return Err(format!("at most {MAX_PEERS} remote machines"));
            }
            let taken: Vec<String> = peers.iter().map(|p| p.id.clone()).collect();
            let peer = Peer { id: id_for(label, &taken), label: label.to_string(), host: host.to_string(), port, mode, bootstrap };
            peers.push(peer.clone());
            let mut adopt = self.take_check(check, host, port, bootstrap)?;
            if bootstrap.is_posix() {
                if let Some(up) = adopt.take() {
                    up.stop();
                }
            }
            if let Err(e) = write_peers(&self.home, &peers) {
                if let Some(up) = adopt {
                    up.stop();
                }
                return Err(e);
            }
            (peer, adopt)
        };
        if mode == PeerMode::Ssh {
            let st = PeerStatus::of(&peer, "ready");
            self.publish(st.clone());
            return Ok(st);
        }
        self.start(peer.clone(), adopt);
        Ok(PeerStatus::of(&peer, "connecting"))
    }

    /// Remove a peer: its row leaves peers.json and its link stops (the remote bridge ends on stdin EOF).
    pub fn remove(&self, id: &str) -> Result<(), String> {
        let peer = {
            let _edit = self.edits.lock().unwrap();
            let mut peers = peers_for_edit(&self.home)?;
            let Some(peer) = peers.iter().find(|p| p.id == id).cloned() else { return Err("no such remote machine".into()) };
            peers.retain(|p| p.id != id);
            write_peers(&self.home, &peers)?;
            peer
        };
        let link = self.links.lock().unwrap().remove(id);
        if let Some(up) = link.and_then(|l| l.up) {
            up.stop();
        }
        self.forwards.peer_gone(id);
        self.publish(PeerStatus::of(&peer, "removed"));
        Ok(())
    }

    /// A link of a peer's bot opened through a forward (rule 63): the computer by its id in peers.json, checked on read.
    pub fn forward_open(&self, id: &str, url: &str) -> Result<String, String> {
        let peer = read_peers(&self.home).into_iter().find(|p| p.id == id).ok_or("no such remote machine")?;
        self.forwards.open(&peer, url)
    }

    /// App exit (and a switch to a server): every link, check tunnel and forward stops.
    pub fn stop_all(&self) {
        self.forwards.stop_all();
        let ups: Vec<Up> = self.links.lock().unwrap().drain().filter_map(|(_, l)| l.up).collect();
        for up in ups.into_iter().chain(self.checks.drain()) {
            up.stop();
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_follow_the_pattern_and_skip_the_chat_prefixes() {
        for ok in ["mini", "mac-mini", "a", "0x", "a-b-c", &"a".repeat(32)] {
            assert!(valid_id(ok), "{ok}");
        }
        for bad in ["", "-a", "A", "a_b", "a b", "a:b", &"a".repeat(33), "fold", "agent", "mini/x", "ü"] {
            assert!(!valid_id(bad), "{bad}");
        }
    }

    #[test]
    fn labels_are_short_plain_text() {
        assert!(valid_label("Mac mini"));
        assert!(valid_label("맥미니"));
        assert!(valid_label(&"x".repeat(40)));
        assert!(!valid_label(&"x".repeat(41)));
        assert!(!valid_label(""));
        assert!(!valid_label("   "));
        assert!(!valid_label("a\nb"));
    }

    #[test]
    fn hosts_are_aliases_or_user_at_host_and_never_options_or_shell() {
        for ok in ["mini", "demo@host.example", "build-box.local", "u_1@host-2", "10.0.0.7", "_svc@h"] {
            assert!(valid_host(ok), "{ok}");
        }
        for bad in [
            "", "-oProxyCommand=x", "a b", "a;b", "a|b", "$(id)", "`id`", "a'b", "a\"b", "host:22", "@host", "user@",
            "u@-h", "-u@h", "a\\b", "h/x", "u@h@x", "a\nb", "*", "?x", "[::1]", "~", "a&b", ">x",
        ] {
            assert!(!valid_host(bad), "{bad:?}");
        }
        assert!(valid_port(None) && valid_port(Some(22)) && !valid_port(Some(0)));
    }

    #[test]
    fn peers_json_rows_are_checked_on_every_read() {
        let text = r#"{"peers": [
            {"id": "mini", "label": "Mac mini", "host": "demo@host.example"},
            {"id": "mini", "label": "dup", "host": "x"},
            {"id": "Bad", "label": "x", "host": "x"},
            {"id": "evil", "label": "x", "host": "-oProxyCommand=sh"},
            {"id": "fold", "label": "x", "host": "x"},
            {"id": "box", "label": "Box", "host": "box", "port": 2222},
            {"id": "zero", "label": "x", "host": "x", "port": 0},
            {"id": "mismatch", "label": "x", "host": "x", "mode": "ssh", "bootstrap": "windows"},
            {"id": "null", "label": "x", "host": "x", "bootstrap": null},
            {"id": "extra", "label": "x", "host": "x", "command": "rm -rf /"},
            "nope"
        ]}"#;
        let got = parse_peers(text);
        let ids: Vec<&str> = got.iter().map(|p| p.id.as_str()).collect();
        assert_eq!(ids, ["mini", "box", "extra"]);
        assert_eq!(got[1].port, Some(2222));
        // an unknown key is dropped, never kept or used
        assert_eq!(serde_json::to_value(&got[2]).unwrap(), serde_json::json!({"id": "extra", "label": "x", "host": "x"}));
        assert!(parse_peers("not json").is_empty());
        assert!(parse_peers("{}").is_empty());
    }

    #[test]
    fn write_then_read_round_trips_and_refuses_a_bad_row() {
        let dir = std::env::temp_dir().join(format!("omher-peers-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let p = Peer { id: "mini".into(), label: "Mac mini".into(), host: "demo@host.example".into(), port: None, mode: PeerMode::Hermes, bootstrap: Bootstrap::Posix };
        write_peers(&dir, &[p.clone()]).unwrap();
        assert_eq!(read_peers(&dir), vec![p.clone()]);
        let text = std::fs::read_to_string(peers_path(&dir)).unwrap();
        assert!(!text.contains("password") && !text.contains("key"), "{text}");
        let bad = Peer { host: "a b".into(), ..p };
        assert!(write_peers(&dir, &[bad]).is_err());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn new_ids_come_from_the_label() {
        assert_eq!(id_for("Mac mini", &[]), "mac-mini");
        assert_eq!(id_for("Mac mini", &["mac-mini".into()]), "mac-mini-2");
        assert_eq!(id_for("맥미니", &[]), "peer");
        assert_eq!(id_for("fold", &[]), "peer");
        assert_eq!(id_for("  GPU box #2 ", &[]), "gpu-box-2");
        assert!(valid_id(&id_for(&"long name ".repeat(9), &[])));
    }

    /// `server` and `local` name the server of remote-only mode and this computer in the terminal launcher.
    #[test]
    fn a_new_peer_never_gets_an_id_the_terminal_launcher_reserves() {
        assert_eq!(id_for("Server", &[]), "server-2");
        assert_eq!(id_for("Server", &["server".into(), "server-2".into()]), "server-3");
        assert_eq!(id_for("local", &[]), "local-2");
        assert_eq!(id_for("Local server", &[]), "local-server");
        let home = std::env::temp_dir().join(format!("omher-peers-reserved-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        let peers = Peers::new(home.clone());
        for (label, host) in [("Server", "one.example"), ("Local", "two.example")] {
            let id = peers.add(label, host, None, None, PeerMode::Ssh, Bootstrap::Posix).unwrap().id;
            assert_eq!(crate::rterm::target(&home, false, &id), Ok((host.to_string(), None)), "{label}");
        }
        // a row saved with one of them before still reads, can be removed, and `server` still means the server
        write_peers(&home, &["server", "local"].map(|id| Peer { id: id.into(), label: id.into(), host: id.into(), port: None, mode: PeerMode::Ssh, bootstrap: Bootstrap::Posix })).unwrap();
        assert_eq!(read_peers(&home).iter().map(|p| p.id.as_str()).collect::<Vec<_>>(), ["server", "local"]);
        assert_eq!(crate::rterm::parse_on("server"), Some(crate::rterm::On::Server));
        peers.remove("server").unwrap();
        assert_eq!(peers.add("Server", "server", None, None, PeerMode::Ssh, Bootstrap::Posix).unwrap().id, "server-2");
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn host_suggestions_add_tailscale_peers_not_reached_by_an_ssh_alias() {
        let cfg = "Host gpu\n  HostName gpu-box.tail1234.ts.net\nHost old\n  HostName 192.168.1.5\n";
        let peers = ["gpu-box.tail1234.ts.net".to_string(), "mac-mini.tail1234.ts.net".to_string(),
                     "GPU-BOX.tail1234.ts.net".to_string()];
        assert_eq!(host_suggestions_for(cfg, &peers, "me"), ["gpu", "old", "mac-mini.tail1234.ts.net"]);
        assert_eq!(host_suggestions_for("", &["a.ts.net".into(), "a.ts.net".into()], "me"), ["a.ts.net"]);
        assert_eq!(host_suggestions_for("", &["-bad".into(), "bad host".into(), "".into()], "me"), Vec::<String>::new());
        // an alias with a route-changing key cannot prove it reaches the same name: the name is still suggested
        let proxied = "Host gpu\n  HostName gpu-box.tail1234.ts.net\n  ProxyJump gw\n";
        assert_eq!(host_suggestions_for(proxied, &["gpu-box.tail1234.ts.net".into()], "me"),
                   ["gpu", "gpu-box.tail1234.ts.net"]);
    }

    #[test]
    fn ssh_config_aliases_skip_patterns_and_bad_names() {
        let cfg = "# mine\nHost mini macmini\n  HostName host.example\n  User demo\nHost *\n  ServerAliveInterval 30\n\
                   host build-* !nope gpu?\nHOST=box # trailing comment\nMatch host x\nHost \"quoted\" -bad mini\n\tHost tabbed\n";
        assert_eq!(ssh_config_hosts(cfg), ["mini", "macmini", "box", "quoted", "tabbed"]);
        assert!(ssh_config_hosts("").is_empty());
    }

    #[test]
    fn windows_bootstrap_keeps_the_forward_and_stays_under_the_cmd_budget() {
        let body = windows_script(b"bridge", 59999);
        let args = ssh_args("box", Some(2222), 1, 59999, &body, Bootstrap::Windows);
        let posix = ssh_args("box", Some(2222), 1, 59999, "x", Bootstrap::Posix);
        assert_eq!(args[..args.len()-1], posix[..posix.len()-1]);
        let command = args.last().unwrap();
        assert!(command.starts_with(WINDOWS_COMMAND));
        assert!(command.len() < 7500);
        let crlf = body.replace("\r\n", "\n").replace('\n', "\r\n");
        let windows = ssh_args("box", Some(2222), 1, 59999, &crlf, Bootstrap::Windows);
        assert!(windows.last().unwrap().len() < 7500);
        assert!(shown_command(&args).ends_with("-EncodedCommand <remote script>"));
        assert!(!body.contains("BOOT_HASH") && !body.contains("BRIDGE_HASH"));
        assert!(body.contains(" 6 59999"));
    }

    #[test]
    fn oversized_output_is_drained_not_parsed_and_the_next_marker_survives() {
        let mut bytes = vec![b' '; 1_000_000];
        bytes.extend_from_slice(b"OMHER_PEER_NEED\n\xff\r\nOMHER_PEER_HAVE\r\n");
        let mut lines = output_lines(&bytes[..]);
        let omitted = lines.next().unwrap();
        assert!(omitted.len() <= 8192 && omitted.trim() != "OMHER_PEER_NEED");
        assert_eq!(lines.next().unwrap(), "\u{fffd}");
        assert_eq!(lines.next().unwrap(), "OMHER_PEER_HAVE");
        assert!(lines.next().is_none());
    }

    #[test]
    fn failure_policy_survives_tail_rotation() {
        for (cause, kind) in [
            ("me@host: Permission denied (publickey).", FailKind::Auth),
            ("Host key verification failed.", FailKind::HostKey),
            ("bind on address ('127.0.0.1', 5000): [WinError 10013] 소켓 오류", FailKind::Port),
            ("PermissionError: [Errno 13] Permission denied: 'config.yaml'", FailKind::Bridge),
        ] {
            for count in [0, TAIL_LINES - 1, TAIL_LINES, 1000] {
                let tail = Mutex::new(Vec::new());
                push_tail(&tail, cause.into());
                for i in 0..count {
                    push_tail(&tail, format!("noise {i}"));
                }
                let lines = tail.into_inner().unwrap();
                assert!(lines.len() <= TAIL_LINES);
                let actual = classify(&lines, false);
                assert_eq!(actual, kind, "{cause}, noise={count}");
                assert_eq!(after_exit(actual, 0, None) == Plan::Stop, matches!(kind, FailKind::Auth | FailKind::HostKey));
                assert_eq!(last_line(&lines), cause);
            }
        }
    }

    #[test]
    fn file_denial_is_not_ssh_authentication() {
        let lines = ["PermissionError: [Errno 13] Permission denied: 'config.yaml'".into()];
        assert_eq!(classify(&lines, false), FailKind::Bridge);
        assert_eq!(classify(&lines, true), FailKind::Dropped);
    }

    #[test]
    fn cmd_missing_sh_hides_the_lossy_tail_but_not_login_errors() {
        let raw = b"'sh'\xc0\xba(\xb4\xc2) \xb3\xbb\xba\xce \xb6\xc7\xb4\xc2 \xbf\xdc\xba\xce \xb8\xed\xb7\xc9\r\n\xb9\xe8\xc4\xa1\r\n";
        let mut lines: Vec<_> = output_lines(&raw[..]).collect();
        assert_eq!(serde_json::to_string(&classify(&lines, false)).unwrap(), r#""no_sh""#);
        assert_eq!(last_line(&lines), "");
        lines.push("Permission denied (publickey).".into());
        assert_eq!(classify(&lines, false), FailKind::Auth);
        assert_eq!(classify(&["'sh' is a shell".into()], false), FailKind::Bridge);
    }

    #[test]
    fn inaccessible_install_is_not_absent_or_a_bad_copy() {
        let lines = vec!["OMHER_PEER_PATH".to_string(), "noise".to_string()];
        let kind = classify(&lines, false);
        assert_eq!(serde_json::to_string(&kind).unwrap(), r#""hermes_path""#);
        assert!(kind.permanent());
        assert_eq!(classify(&["OMHER_PEER_PATH_extra".into()], false), FailKind::Bridge);
    }

    #[test]
    fn failure_markers_survive_noisy_diagnostics() {
        for (marker, kind) in [("OMHER_PEER_NO_HERMES home", FailKind::NoHermes), ("OMHER_PEER_BAD_COPY", FailKind::BadCopy)] {
            let tail = Mutex::new(Vec::new());
            push_tail(&tail, marker.into());
            for i in 0..=TAIL_LINES {
                push_tail(&tail, format!("diagnostic {i}"));
            }
            let lines = tail.into_inner().unwrap();
            assert_eq!(lines.len(), TAIL_LINES);
            assert_eq!(classify(&lines, false), kind);
            assert_eq!(last_line(&lines), format!("diagnostic {TAIL_LINES}"));
        }
    }

    #[test]
    fn saved_bootstrap_is_optional_and_closed_to_other_values() {
        let old = r#"{"id":"box","label":"Box","host":"box"}"#;
        let mut peer: Peer = serde_json::from_str(old).unwrap();
        assert_eq!(peer.bootstrap, Bootstrap::Posix);
        assert_eq!(serde_json::to_string(&peer).unwrap(), old);
        peer.bootstrap = Bootstrap::Windows;
        let saved = serde_json::to_string(&peer).unwrap();
        assert_eq!(serde_json::from_str::<Peer>(&saved).unwrap(), peer);
        assert!(serde_json::from_str::<Peer>(&saved.replace("windows", "shell")).is_err());
    }

    #[test]
    fn the_argv_is_fixed_and_the_host_comes_after_double_dash() {
        let a = ssh_args("demo@host.example", None, 50001, 40002, "echo hi", Bootstrap::Posix);
        assert_eq!(
            a,
            [
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ExitOnForwardFailure=yes", "-o",
                "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                "-T", "-L", "127.0.0.1:50001:127.0.0.1:40002", "--", "demo@host.example", "sh -c 'echo hi'",
            ]
        );
        let p = ssh_args("box", Some(2222), 1, 2, "x", Bootstrap::Posix);
        assert_eq!(&p[17..21], ["-p", "2222", "--", "box"]);
        assert_eq!(shown_command(&a).split(' ').next(), Some("ssh"));
        assert!(shown_command(&a).ends_with("-- demo@host.example sh -c '<remote script>'"));
    }

    #[test]
    fn the_remote_script_writes_only_under_omher_peer_and_has_no_backslash() {
        let s = remote_script("0123456789ab", 1234, 40002);
        assert!(!s.contains('\\'), "a backslash would read differently inside fish's single quotes");
        assert!(s.contains("d=\"$HOME/.omher/peer\""));
        assert!(s.contains("f=\"$d/omher_bridge-0123456789ab.py\""));
        assert!(s.contains("head -c 1234 > \"$t\""));
        // the token comes over stdin after the marker: this text shows in the process list on both computers
        // `--app`: the person pressed Connect, so this bridge may change that computer's Hermes (BOUNDARY rule 97)
        assert!(s.ends_with("echo OMHER_PEER_TOKEN\nexec \"$py\" \"$f\" --port 40002 --app --token-stdin --exit-on-stdin-eof"));
        assert!(!s.contains("--token ") && !s.contains("OMHER_BRIDGE_TOKEN") && !s.contains('!'));
        assert!(!s.contains(".hermes/peer") && !s.contains("> \"$h"), "never writes under the Hermes home");
        // every redirect or move targets $t or $f, both under ~/.omher/peer
        for w in s.split_whitespace().filter(|w| w.starts_with('>')) {
            assert_eq!(w, ">", "{s}");
        }
        assert_eq!(s.matches(" > \"$t\"").count(), 1);
        assert_eq!(s.matches("mv -f \"$t\" \"$f\"").count(), 1);
    }

    #[test]
    fn sh_quote_survives_single_quotes() {
        assert_eq!(sh_quote("a'b"), r#"'a'"'"'b'"#);
    }

    /// The discovery part runs in a real `/bin/sh` against fixture homes: the launcher's interpreter (plain and
    /// quoted), venv before .venv, a profile HERMES_HOME raised to its root, and the override first.
    #[cfg(unix)]
    #[test]
    fn remote_python_discovery_follows_the_local_order() {
        let root = std::env::temp_dir().join(format!("omher-peer-sh-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let exe = |p: &Path| {
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            crate::test_program::write(p, "#!/bin/sh\necho 3.14.9\n");
        };
        let run = |home: &Path, env: &[(&str, &str)]| -> String {
            let mut c = Command::new("/bin/sh");
            c.arg("-c").arg(DISCOVER_PYTHON).env_clear().env("HOME", home).env("PATH", "/usr/bin:/bin");
            for (k, v) in env {
                c.env(k, v);
            }
            let out = c.output().unwrap();
            String::from_utf8_lossy(&out.stdout).lines().next().unwrap_or("").to_string()
        };
        // PM install: no venv, the launcher names a store Python
        let pm = root.join("pm");
        let store = pm.join(".hermes/tools/python-3.14.9/bin/python3");
        exe(&store);
        let launcher = pm.join(".hermes/hermes-agent/.hermes/bin/hermes");
        std::fs::create_dir_all(launcher.parent().unwrap()).unwrap();
        std::fs::write(&launcher, format!("#!/bin/sh\nexec {} -I -c 'import os' \"$@\"\n", store.display())).unwrap();
        assert_eq!(run(&pm, &[]), format!("OMHER_PEER_PYTHON {}", store.display()));
        // an upgraded install keeps its venv: the launcher still wins
        exe(&pm.join(".hermes/hermes-agent/venv/bin/python"));
        assert_eq!(run(&pm, &[]), format!("OMHER_PEER_PYTHON {}", store.display()));
        // a quoted interpreter with a space
        let spaced = root.join("sp ace");
        let sp_store = spaced.join("py/bin/python3");
        exe(&sp_store);
        let sp_l = spaced.join(".hermes/hermes-agent/.hermes/bin/hermes");
        std::fs::create_dir_all(sp_l.parent().unwrap()).unwrap();
        std::fs::write(&sp_l, format!("#!/bin/sh\nexec '{}' -I -c 'x'\n", sp_store.display())).unwrap();
        assert_eq!(run(&spaced, &[]), format!("OMHER_PEER_PYTHON {}", sp_store.display()));
        // the launcher's interpreter is gone: venv, then .venv
        let old = root.join("old");
        let gone_l = old.join(".hermes/hermes-agent/.hermes/bin/hermes");
        std::fs::create_dir_all(gone_l.parent().unwrap()).unwrap();
        std::fs::write(&gone_l, "#!/bin/sh\nexec /nowhere/python3 -I\n").unwrap();
        exe(&old.join(".hermes/hermes-agent/.venv/bin/python"));
        assert_eq!(run(&old, &[]), format!("OMHER_PEER_PYTHON {}", old.join(".hermes/hermes-agent/.venv/bin/python").display()));
        exe(&old.join(".hermes/hermes-agent/venv/bin/python"));
        assert_eq!(run(&old, &[]), format!("OMHER_PEER_PYTHON {}", old.join(".hermes/hermes-agent/venv/bin/python").display()));
        // HERMES_HOME naming a profile is raised to its root
        std::fs::write(old.join(".hermes/config.yaml"), "x: 1\n").unwrap();
        let prof = old.join(".hermes/profiles/kami");
        std::fs::create_dir_all(&prof).unwrap();
        assert_eq!(
            run(&root.join("elsewhere"), &[("HERMES_HOME", prof.to_str().unwrap())]),
            format!("OMHER_PEER_PYTHON {}", old.join(".hermes/hermes-agent/venv/bin/python").display())
        );
        // a profile whose own name ends in `profiles` is raised to the same root, not cut inside its name
        let myp = old.join(".hermes/profiles/myprofiles");
        std::fs::create_dir_all(&myp).unwrap();
        assert_eq!(
            run(&root.join("elsewhere"), &[("HERMES_HOME", myp.to_str().unwrap())]),
            format!("OMHER_PEER_PYTHON {}", old.join(".hermes/hermes-agent/venv/bin/python").display())
        );
        // the override wins
        let pinned = root.join("pinned/python");
        exe(&pinned);
        assert_eq!(run(&pm, &[("OMHER_HERMES_PYTHON", pinned.to_str().unwrap())]), format!("OMHER_PEER_PYTHON {}", pinned.display()));
        // nothing there
        let none = root.join("none");
        std::fs::create_dir_all(&none).unwrap();
        assert!(run(&none, &[]).starts_with("OMHER_PEER_NO_HERMES "));
        let _ = std::fs::remove_dir_all(&root);
    }

    /// The same discovery on a Windows OpenSSH host, whose login shell is Git Bash / MSYS2 / Cygwin: a fake `uname`
    /// says MINGW64. The home is `$LOCALAPPDATA/hermes` (never the `~/.hermes` a Windows home may also hold), the
    /// interpreter is the one the distlib `hermes.exe` launcher's `#!<python.exe> -I` line names, plain or quoted, or
    /// the first command word of the `hermes.cmd` shim, in `hermes-agent/.hermes/bin` then `bin` (each bin's `.exe`
    /// before its `.cmd`), and the venv fallback is `Scripts/python.exe`.
    #[cfg(unix)]
    #[test]
    fn remote_python_discovery_reads_a_windows_hermes_home() {
        let root = std::env::temp_dir().join(format!("omher-peer-win-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let exe = |p: &Path, body: &str| {
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            crate::test_program::write(p, body);
        };
        let fake_bin = root.join("fakebin");
        exe(&fake_bin.join("uname"), "#!/bin/sh\necho MINGW64_NT-10.0-26200\n");
        let run = |home: &Path, env: &[(&str, &str)]| -> String {
            let mut c = Command::new("/bin/sh");
            c.arg("-c").arg(DISCOVER_PYTHON).env_clear().env("HOME", home).env("PATH", format!("{}:/usr/bin:/bin", fake_bin.display()));
            for (k, v) in env {
                c.env(k, v);
            }
            let out = c.output().unwrap();
            String::from_utf8_lossy(&out.stdout).lines().next().unwrap_or("").to_string()
        };
        // a distlib launcher: a PE stub, then `#!<python> -I`, then the zip local-file header
        let launcher = |p: &Path, python: &str| {
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            let mut b = b"MZ\x90\x00\x03\x00PE\x00\x00stub\x00".to_vec();
            b.extend_from_slice(format!("#!{python} -I\r\n").as_bytes());
            b.extend_from_slice(b"PK\x03\x04\x00\x00\x00");
            std::fs::write(p, b).unwrap();
        };
        let user = root.join("kkjop");
        let local = user.join("AppData/Local");
        let home = local.join("hermes");
        let store = home.join("tools/python-3.14.9/python.exe");
        exe(&store, "#!/bin/sh\necho 3.14.9\n");
        // the Windows app's HERMES_HOME also leaves a `~/.hermes` with only a config: it must not be chosen
        std::fs::create_dir_all(user.join(".hermes")).unwrap();
        std::fs::write(user.join(".hermes/config.yaml"), "x: 1\n").unwrap();
        let la = [("LOCALAPPDATA", local.to_str().unwrap())];
        launcher(&home.join("hermes-agent/.hermes/bin/hermes.exe"), store.to_str().unwrap());
        assert_eq!(run(&user, &la), format!("OMHER_PEER_PYTHON {}", store.display()));
        // the launcher in `bin`, its interpreter quoted
        std::fs::remove_file(home.join("hermes-agent/.hermes/bin/hermes.exe")).unwrap();
        launcher(&home.join("bin/hermes.exe"), &format!("\"{}\"", store.display()));
        assert_eq!(run(&user, &la), format!("OMHER_PEER_PYTHON {}", store.display()));
        // no .exe launcher any more: only the batch shim, then the venv
        std::fs::remove_file(home.join("bin/hermes.exe")).unwrap();
        // a PM or source install that ships only the batch shim: its first command word names the interpreter,
        // and a Windows shim ends every line with CR
        std::fs::write(
            home.join("bin/hermes.cmd"),
            format!("@echo off\r\n\"{}\" -I -c \"import os\" %*\r\n", store.display()),
        )
        .unwrap();
        assert_eq!(run(&user, &la), format!("OMHER_PEER_PYTHON {}", store.display()));
        // ... saved with a UTF-8 BOM, as a Windows editor may write it
        std::fs::write(
            home.join("bin/hermes.cmd"),
            format!("\u{feff}@echo off\r\n\"{}\" -I -c \"import os\" %*\r\n", store.display()),
        )
        .unwrap();
        assert_eq!(run(&user, &la), format!("OMHER_PEER_PYTHON {}", store.display()));
        // each bin is read whole before the next, as the local bridge does: the agent's shim wins over a stale
        // user-bin `hermes.exe` left by an older install
        std::fs::write(
            home.join("hermes-agent/.hermes/bin/hermes.cmd"),
            format!("@echo off\r\n{} -I -c \"import os\" %*\r\n", store.display()),
        )
        .unwrap();
        let stale = home.join("old/python.exe");
        exe(&stale, "#!/bin/sh\necho 3.11.0\n");
        launcher(&home.join("bin/hermes.exe"), stale.to_str().unwrap());
        assert_eq!(run(&user, &la), format!("OMHER_PEER_PYTHON {}", store.display()));
        for f in ["hermes-agent/.hermes/bin/hermes.cmd", "bin/hermes.cmd", "bin/hermes.exe"] {
            std::fs::remove_file(home.join(f)).unwrap();
        }
        // no launcher at all: venv/Scripts/python.exe
        let venv = home.join("hermes-agent/venv/Scripts/python.exe");
        exe(&venv, "#!/bin/sh\necho 3.14.9\n");
        assert_eq!(run(&user, &la), format!("OMHER_PEER_PYTHON {}", venv.display()));
        // a profile HERMES_HOME is raised to its root
        std::fs::write(home.join("config.yaml"), "x: 1\n").unwrap();
        std::fs::create_dir_all(home.join("profiles/kami")).unwrap();
        let prof = home.join("profiles/kami");
        assert_eq!(run(&root.join("elsewhere"), &[("HERMES_HOME", prof.to_str().unwrap())]), format!("OMHER_PEER_PYTHON {}", venv.display()));
        // ... written the Windows way, `<home>\profiles\kami`, as Hermes on Windows sets it
        let win_prof = format!("{}\\profiles\\kami", home.display());
        assert_eq!(run(&root.join("elsewhere"), &[("HERMES_HOME", &win_prof)]), format!("OMHER_PEER_PYTHON {}", venv.display()));
        // a Windows account name outside ASCII (`C:\Users\김`): the launcher's line names its interpreter all the same
        let kim = root.join("김/AppData/Local");
        let kim_store = kim.join("hermes/tools/python-3.14.9/python.exe");
        exe(&kim_store, "#!/bin/sh\necho 3.14.9\n");
        launcher(&kim.join("hermes/hermes-agent/.hermes/bin/hermes.exe"), kim_store.to_str().unwrap());
        assert_eq!(run(&user, &[("LOCALAPPDATA", kim.to_str().unwrap())]), format!("OMHER_PEER_PYTHON {}", kim_store.display()));
        // without LOCALAPPDATA the home stays ~/.hermes, as before
        assert!(run(&user, &[]).starts_with("OMHER_PEER_NO_HERMES "));
        let _ = std::fs::remove_dir_all(&root);
    }

    /// The whole remote script in a real `/bin/sh` with a fake Python: the first run asks for the file, takes
    /// exactly `size` bytes from stdin, stores it under ~/.omher/peer and execs it; the second run reuses it.
    #[cfg(unix)]
    #[test]
    fn the_remote_script_copies_once_and_reuses_a_matching_file() {
        let Ok(py3) = which("python3") else { return };
        let home = std::env::temp_dir().join(format!("omher-peer-run-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        let venv = home.join(".hermes/hermes-agent/venv/bin/python");
        std::fs::create_dir_all(venv.parent().unwrap()).unwrap();
        // a "python" that runs real python3 for -c and prints its args for the bridge
        crate::test_program::write(&venv, format!("#!/bin/sh\nif [ \"$1\" = -c ]; then exec {} \"$@\"; fi\nIFS= read -r token\necho \"BRIDGE $* token=$token\"\n", py3.display()));
        let body = b"print('omher bridge')\n".to_vec();
        let sha = script_sha12(&body);
        let script = remote_script(&sha, body.len(), 40123);
        let go = |input: &[u8]| -> String {
            // exactly what ssh hands the remote login shell: `sh -c '<script>'`, parsed once more by a shell
            let mut c = Command::new("/bin/sh");
            c.arg("-c").arg(format!("sh -c {}", sh_quote(&script))).env_clear().env("HOME", &home).env("PATH", "/usr/bin:/bin");
            c.stdin(Stdio::piped()).stdout(Stdio::piped());
            let mut ch = c.spawn().unwrap();
            // as omher does: the token only after the marker, for `head` may read past the script
            let mut pipe = ch.stdin.take().unwrap();
            pipe.write_all(input).unwrap();
            let mut pipe = Some(pipe).filter(|_| !input.starts_with(b"print('evil')"));
            let mut out = String::new();
            for line in BufReader::new(ch.stdout.take().unwrap()).lines().map_while(Result::ok) {
                if line == "OMHER_PEER_TOKEN" {
                    pipe.take().unwrap().write_all(b"abcdef01\n").unwrap();
                }
                out += &format!("{line}\n");
            }
            ch.wait().unwrap();
            out
        };
        let first = go(&body);
        assert!(first.contains("OMHER_PEER_NEED"), "{first}");
        let stored = home.join(format!(".omher/peer/omher_bridge-{sha}.py"));
        assert_eq!(std::fs::read(&stored).unwrap(), body);
        assert!(first.contains(&format!("BRIDGE {} --port 40123 --app --token-stdin --exit-on-stdin-eof token=abcdef01", stored.display())), "{first}");
        let second = go(b"");
        assert!(second.contains("OMHER_PEER_HAVE") && !second.contains("NEED") && second.contains("token=abcdef01"), "{second}");
        // a corrupt copy is never kept
        std::fs::remove_file(&stored).unwrap();
        let bad = go(b"print('evil')\n");
        assert!(bad.contains("OMHER_PEER_BAD_COPY"), "{bad}");
        assert!(!stored.exists());
        // the script wrote only ~/.omher/peer (macOS's python3 stub may add its own ~/Library cache) and left the
        // Hermes home as it was
        let omher: Vec<String> = std::fs::read_dir(home.join(".omher")).unwrap().map(|e| e.unwrap().file_name().to_string_lossy().into_owned()).collect();
        assert_eq!(omher, ["peer"]);
        let hermes: Vec<String> = std::fs::read_dir(home.join(".hermes")).unwrap().map(|e| e.unwrap().file_name().to_string_lossy().into_owned()).collect();
        assert_eq!(hermes, ["hermes-agent"]);
        assert!(!home.join(".hermes/hermes-agent/venv/bin").read_dir().unwrap().any(|e| e.unwrap().file_name() != "python"));
        let _ = std::fs::remove_dir_all(&home);
    }

    #[cfg(unix)]
    fn which(name: &str) -> Result<PathBuf, ()> {
        for d in ["/usr/bin", "/usr/local/bin", "/opt/homebrew/bin"] {
            let p = Path::new(d).join(name);
            if p.is_file() {
                return Ok(p);
            }
        }
        Err(())
    }

    #[test]
    fn failures_read_as_plain_kinds() {
        let l = |s: &str| s.lines().map(String::from).collect::<Vec<_>>();
        assert_eq!(classify(&l("demo@host.example: Permission denied (publickey,password)."), false), FailKind::Auth);
        assert_eq!(classify(&l("Host key verification failed."), false), FailKind::HostKey);
        assert_eq!(classify(&l("ssh: connect to host 10.9.9.9 port 22: Operation timed out"), false), FailKind::Timeout);
        assert_eq!(classify(&l("ssh: Could not resolve hostname nowhere: nodename nor servname provided"), false), FailKind::Unreachable);
        assert_eq!(classify(&l("ssh: connect to host h port 22: Connection refused"), false), FailKind::Unreachable);
        assert_eq!(classify(&l("bind [127.0.0.1]:5000: Address already in use\nCould not request local forwarding."), false), FailKind::Port);
        assert_eq!(classify(&l("OSError: [Errno 48] address already in use"), false), FailKind::Port);
        for code in [10048, 10013] {
            let line = format!("error while attempting to bind on address ('127.0.0.1', 45437): [winerror {code}] 소켓 오류");
            assert_eq!(classify(&l(&line), false), FailKind::Port);
        }
        assert_eq!(classify(&l("[WinError 10013] opening config"), false), FailKind::Bridge);
        assert_eq!(classify(&l("OMHER_PEER_NO_HERMES /home/u/.hermes"), false), FailKind::NoHermes);
        assert_eq!(classify(&l("OMHER_PEER_BAD_COPY"), false), FailKind::BadCopy);
        assert_eq!(classify(&l("ModuleNotFoundError: No module named 'websockets'"), false), FailKind::Bridge);
        assert_eq!(classify(&l("Connection to h closed by remote host."), true), FailKind::Dropped);
        assert_eq!(last_line(&l("OMHER_PEER_PYTHON /x\nModuleNotFoundError: No module named 'websockets'\nOMHER_PEER_NEED\n")), "ModuleNotFoundError: No module named 'websockets'");
    }

    #[test]
    fn reconnect_backs_off_and_stops_on_what_a_retry_cannot_fix() {
        assert_eq!((1..=8).map(|n| backoff(n).as_secs()).collect::<Vec<_>>(), [2, 4, 8, 16, 32, 60, 60, 60]);
        assert_eq!(after_exit(FailKind::Unreachable, 3, None), Plan::Retry { attempt: 4, wait: Duration::from_secs(16) });
        assert_eq!(after_exit(FailKind::Timeout, 9, None), Plan::Retry { attempt: 10, wait: Duration::from_secs(60) });
        assert_eq!(after_exit(FailKind::Bridge, 0, None), Plan::Retry { attempt: 1, wait: Duration::from_secs(2) });
        for k in [FailKind::Auth, FailKind::HostKey, FailKind::NoHermes, FailKind::BadCopy, FailKind::NoSsh] {
            assert_eq!(after_exit(k, 0, None), Plan::Stop, "{k:?}");
            // a permanent failure stops however long the link had been up
            assert_eq!(after_exit(k, 4, Some(Duration::from_secs(3600))), Plan::Stop, "{k:?}");
            assert_eq!(after_exit(k, 4, Some(Duration::from_secs(1))), Plan::Stop, "{k:?}");
        }
    }

    /// Walk the plan the way `Peers::run` does: the streak carries from one end to the next.
    fn waits(ends: &[Option<u64>]) -> Vec<u64> {
        let mut attempt = 0;
        ends.iter()
            .map(|lived| match after_exit(FailKind::Dropped, attempt, lived.map(Duration::from_secs)) {
                Plan::Retry { attempt: next, wait } => {
                    attempt = next;
                    wait.as_secs()
                }
                Plan::Stop => panic!("a drop is never permanent"),
            })
            .collect()
    }

    #[test]
    fn a_link_that_dies_right_after_it_came_up_backs_off_further_each_time() {
        // the remote bridge prints its ready line and dies within a second, again and again
        assert_eq!(waits(&[Some(1), Some(1), Some(1), Some(1), Some(1), Some(1)]), [8, 16, 32, 60, 60, 60]);
        // just under the healthy life still counts as short
        assert_eq!(waits(&[Some(29), Some(29)]), [8, 16]);
        // tries that never come up mixed in keep the streak climbing
        assert_eq!(waits(&[Some(1), None, Some(2), None]), [8, 16, 32, 60]);
    }

    #[test]
    fn a_healthy_link_drops_and_comes_back_fast_and_a_long_life_resets_the_streak() {
        // up for minutes, then a wifi blip: tried again after 2 s, as the first failure
        assert_eq!(waits(&[Some(600)]), [2]);
        assert_eq!(after_exit(FailKind::Dropped, 0, Some(HEALTHY_LIFE)), Plan::Retry { attempt: 1, wait: Duration::from_secs(2) });
        // the blip lasts: the retries that fail climb from there as before
        assert_eq!(waits(&[Some(600), None, None, None]), [2, 4, 8, 16]);
        // a streak of short lives, then a link that held 30 s: the next drop is fast again
        assert_eq!(waits(&[Some(1), Some(1), Some(1), Some(30), Some(1)]), [8, 16, 32, 2, 8]);
        // a healthy link whose reconnect dies at once goes to 8 s, not 4
        assert_eq!(waits(&[Some(600), Some(1)]), [2, 8]);
    }

    fn mini() -> PeerStatus {
        PeerStatus::of(&Peer { id: "mini".into(), label: "Mac mini".into(), host: "mini".into(), port: None, mode: PeerMode::Hermes, bootstrap: Bootstrap::Posix }, "connecting")
    }

    #[test]
    fn the_history_keeps_the_last_eight_in_order() {
        let mut ev = Vec::new();
        for n in 0..11u64 {
            push_event(&mut ev, LinkEvent::new(n, "connected"));
        }
        assert_eq!(ev.len(), HISTORY);
        assert_eq!(ev.iter().map(|e| e.at).collect::<Vec<_>>(), (3..11).collect::<Vec<_>>());
        // the same cap through the status transitions, a long loop of short lives
        let mut st = mini();
        for n in 0..20u64 {
            st = st.came_up(format!("ws://127.0.0.1:{n}/"), n * 10);
            st = st.ended(true, FailKind::Dropped, "closed", &Plan::Retry { attempt: 3, wait: Duration::from_secs(8) }, n * 10 + 1);
        }
        assert_eq!(st.events.len(), HISTORY);
        assert!(st.events.windows(2).all(|w| w[0].at <= w[1].at));
        assert_eq!(st.events.last().unwrap().what, "retrying");
    }

    #[test]
    fn a_drop_records_its_reason_before_the_state_flips() {
        let up = mini().came_up("ws://127.0.0.1:5/?token=t".into(), 1_000);
        assert_eq!((up.state, up.connected_at, up.url.as_deref()), ("connected", Some(1_000), Some("ws://127.0.0.1:5/?token=t")));
        assert_eq!(up.events.iter().map(|e| e.what).collect::<Vec<_>>(), ["connected"]);
        let plan = after_exit(FailKind::Dropped, 0, Some(Duration::from_secs(1)));
        let st = up.ended(true, FailKind::Dropped, "Connection to mini closed by remote host.", &plan, 5_000);
        assert_eq!(st.state, "reconnecting");
        assert_eq!((st.attempt, st.retry_at, st.url.clone()), (3, Some(13_000), None));
        assert_eq!(st.connected_at, Some(1_000), "the last connected time stays");
        let shown: Vec<_> = st.events.iter().map(|e| (e.what, e.reason.as_str(), e.wait)).collect();
        assert_eq!(shown, [("connected", "", None), ("dropped", "Connection to mini closed by remote host.", None), ("retrying", "", Some(8))]);
        assert_eq!(st.events[1].kind, Some(FailKind::Dropped));
        // a try that never came up says why on the retry itself; a permanent one ends the history with `failed`
        let st = st.ended(false, FailKind::Unreachable, "no route to host", &Plan::Retry { attempt: 4, wait: Duration::from_secs(16) }, 13_000);
        assert_eq!((st.events[3].what, st.events[3].reason.as_str(), st.events[3].wait), ("retrying", "no route to host", Some(16)));
        let st = st.ended(false, FailKind::Auth, "Permission denied", &Plan::Stop, 29_000);
        assert_eq!((st.state, st.retry_at, st.kind), ("failed", None, Some(FailKind::Auth)));
        assert_eq!((st.events[4].what, st.events[4].kind), ("failed", Some(FailKind::Auth)));
        let j = serde_json::to_value(&st).unwrap();
        assert_eq!(j["connected_at"], 1_000);
        assert_eq!(j["events"][1], serde_json::json!({"at": 5000, "what": "dropped", "kind": "dropped", "reason": "Connection to mini closed by remote host."}));
        assert_eq!(j["events"][2], serde_json::json!({"at": 5000, "what": "retrying", "wait": 8}));
    }

    #[test]
    fn the_same_computer_under_another_name_is_one_target() {
        let cfg = "User fallback-never-first\n";
        // no config: case, a trailing dot, port 22 and the default user all fold
        let none = "";
        assert!(same_target(none, "me", ("mini", None), ("MINI", None)));
        assert!(same_target(none, "me", ("mini", None), ("mini.", None)));
        assert!(same_target(none, "me", ("mini", None), ("mini", Some(22))));
        assert!(same_target(none, "me", ("mini", None), ("me@mini", None)));
        assert!(same_target(none, "me", ("Me@Mini", Some(22)), ("Me@mini", None)));
        assert!(!same_target(none, "me", ("mini", None), ("other@mini", None)), "another account is another row");
        assert!(!same_target(none, "me", ("mini", None), ("mini", Some(2222))));
        assert!(!same_target(none, "me", ("mini", None), ("mini.local", None)), "a name ssh would not rewrite stays apart");
        assert!(!same_target(none, "", ("mini", None), ("me@mini", None)), "no local user: only the text decides");
        // a global User before any Host block is ssh's first value for every host
        assert!(same_target(cfg, "me", ("mini", None), ("fallback-never-first@mini", None)));
        assert!(!same_target(cfg, "me", ("mini", None), ("me@mini", None)));
        // an alias with its HostName, User and Port
        let cfg = "Host mini macmini\n  HostName Mini.Local\n  User me\n  Port 2200\nHost *\n  User other\n  Port 22\n";
        assert!(same_target(cfg, "local", ("mini", None), ("me@mini.local", Some(2200))));
        assert!(same_target(cfg, "local", ("mini", None), ("macmini", None)));
        assert!(!same_target(cfg, "local", ("mini", None), ("me@mini.local", None)), "Host * gives mini.local port 22");
        assert!(same_target(cfg, "local", ("other@box", None), ("box", Some(22))), "Host * sets the user for any host");
        // patterns, negation and %h
        for (p, s, want) in [
            ("*", "", true), ("*", "mini", true), ("*.lan", "pi.lan", true), ("*.lan", "pi.lan.x", false), ("m?ni", "MINI", true),
            ("m?ni", "mni", false), ("a*b*c", "axxbyyc", true), ("a*b*c", "axxbyy", false), ("**", "x", true), ("mini", "mini2", false),
        ] {
            assert_eq!(glob(p.as_bytes(), s.as_bytes()), want, "{p} {s}");
        }
        assert!(!glob(&[b'*', b'a'].repeat(40), &b"a".repeat(200).iter().chain(b"b").copied().collect::<Vec<_>>()));
        let cfg = "Host *.lan !nas.lan\n  HostName %h.example\n  User u\n";
        assert!(same_target(cfg, "me", ("pi.lan", None), ("u@pi.lan.example", None)));
        assert!(!same_target(cfg, "me", ("nas.lan", None), ("u@nas.lan.example", None)));
        assert_eq!(ssh_target(cfg, "nas.lan", None, "me"), Some(Target { user: "me".into(), name: "nas.lan".into(), port: 22 }));
        // what read here cannot see: Match or Include before a value, another % token, a bad port
        assert_eq!(ssh_target("Match host mini\n  User x\n", "mini", None, "me"), None);
        assert_eq!(ssh_target("Include ~/.ssh/more\n", "mini", None, "me"), None);
        assert_eq!(ssh_target("Host mini\n  HostName %h.%d\n", "mini", None, "me"), None);
        assert_eq!(ssh_target("Host mini\n  Port twenty\n", "mini", None, "me"), None);
        // ... even after every value was found: a Match block could still set a route-changing key
        let cfg = "Host mini\n  HostName mini.local\n  User me\n  Port 22\nMatch all\n  ProxyJump gw\n";
        assert_eq!(ssh_target(cfg, "mini", None, "local"), None);
        assert_eq!(ssh_target("Host mini\n  HostName mini.local\nInclude more\n", "mini", None, "local"), None);
        assert!(same_target("Match all\n", "me", ("mini", None), ("MINI", None)), "the same text is the same computer whatever the config says");
        assert!(!same_target("Match all\n", "me", ("mini", None), ("me@mini", None)));
    }

    #[test]
    fn the_ssh_config_is_read_only_as_a_bounded_regular_file_and_never_blocks() {
        let home = std::env::temp_dir().join(format!("omher-ssh-config-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        let dir = home.join(".ssh");
        std::fs::create_dir_all(&dir).unwrap();
        let cfg = dir.join("config");
        assert_eq!(read_ssh_config(&home), "", "no file");
        std::fs::write(&cfg, "Host mini\n").unwrap();
        assert_eq!(read_ssh_config(&home), "Host mini\n");
        // at the bound it is read; one byte over, nothing
        let mut big = "#".repeat(SSH_CONFIG_MAX as usize - 1);
        big.push('\n');
        std::fs::write(&cfg, &big).unwrap();
        assert_eq!(read_ssh_config(&home).len(), SSH_CONFIG_MAX as usize);
        big.push('\n');
        std::fs::write(&cfg, &big).unwrap();
        assert_eq!(read_ssh_config(&home), "");
        // a folder there
        std::fs::remove_file(&cfg).unwrap();
        std::fs::create_dir(&cfg).unwrap();
        assert_eq!(read_ssh_config(&home), "");
        std::fs::remove_dir(&cfg).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::symlink;
            // a link to a regular file is read; a pipe, or a link to one, is never opened, so nothing blocks
            std::fs::write(home.join("real"), "Host linked\n").unwrap();
            symlink(home.join("real"), &cfg).unwrap();
            assert_eq!(read_ssh_config(&home), "Host linked\n");
            std::fs::remove_file(&cfg).unwrap();
            let fifo = home.join("fifo");
            let c = std::ffi::CString::new(fifo.to_str().unwrap()).unwrap();
            assert_eq!(unsafe { libc::mkfifo(c.as_ptr(), 0o600) }, 0);
            for (name, make) in [("a pipe", false), ("a link to a pipe", true)] {
                let _ = std::fs::remove_file(&cfg);
                if make {
                    symlink(&fifo, &cfg).unwrap();
                } else {
                    assert_eq!(unsafe { libc::mkfifo(std::ffi::CString::new(cfg.to_str().unwrap()).unwrap().as_ptr(), 0o600) }, 0);
                }
                let (tx, rx) = mpsc::channel();
                let h = home.clone();
                thread::spawn(move || tx.send(read_ssh_config(&h)).unwrap());
                assert_eq!(rx.recv_timeout(Duration::from_secs(3)).as_deref(), Ok(""), "{name}: blocked or read");
            }
        }
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn a_jump_or_proxy_makes_the_same_address_another_computer() {
        // two private networks with the same address: one reached through a gateway, one directly
        let cfg = "Host office-pi\n  HostName 192.168.1.10\n  ProxyJump office-gw\nHost home-pi\n  HostName 192.168.1.10\n";
        assert_eq!(ssh_target(cfg, "office-pi", None, "me"), None);
        assert_eq!(ssh_target(cfg, "home-pi", None, "me"), Some(Target { user: "me".into(), name: "192.168.1.10".into(), port: 22 }));
        assert!(!same_target(cfg, "me", ("office-pi", None), ("home-pi", None)));
        assert!(!same_target(cfg, "me", ("home-pi", None), ("office-pi", None)));
        // the same alias typed again is still the same row
        assert!(same_target(cfg, "me", ("office-pi", None), ("OFFICE-PI", None)));
        // the reverse: two plain aliases of one HostName are one computer
        let plain = "Host pi-a\n  HostName 192.168.1.10\nHost pi-b\n  HostName 192.168.1.10\n";
        assert!(same_target(plain, "me", ("pi-a", None), ("pi-b", None)));
        assert!(same_target(plain, "me", ("pi-a", None), ("192.168.1.10", None)));
        // each key that changes the route, from any block that applies (Host * included), by its first value
        for set in [
            "ProxyJump gw", "ProxyCommand ssh -W %h:%p gw", "ProxyUseFdpass yes", "BindAddress 10.0.0.2", "BindInterface utun3",
            "CanonicalizeHostname yes", "HostKeyAlias pi-office", "proxyjump=gw",
        ] {
            let cfg = format!("Host pi-a\n  HostName 192.168.1.10\nHost *\n  {set}\nHost pi-b\n  HostName 192.168.1.10\n");
            assert_eq!(ssh_target(&cfg, "pi-a", None, "me"), None, "{set}");
            assert!(!same_target(&cfg, "me", ("pi-a", None), ("pi-b", None)), "{set}");
        }
        // a first `none` / `no` holds over a later value, as ssh reads it
        for (first, later) in [
            ("ProxyJump none", "ProxyJump gw"), ("ProxyCommand none", "ProxyCommand nc %h %p"), ("ProxyUseFdpass no", "ProxyUseFdpass yes"),
            ("CanonicalizeHostname no", "CanonicalizeHostname always"),
        ] {
            let cfg = format!("Host pi-a pi-b\n  HostName 192.168.1.10\n  {first}\nHost *\n  {later}\n");
            assert!(same_target(&cfg, "me", ("pi-a", None), ("pi-b", None)), "{first}");
            let cfg = format!("Host pi-a pi-b\n  HostName 192.168.1.10\n  {later}\nHost *\n  {first}\n");
            assert!(!same_target(&cfg, "me", ("pi-a", None), ("pi-b", None)), "{later}");
        }
        // a block that does not apply changes nothing
        let cfg = "Host other\n  ProxyJump gw\nHost pi-a pi-b\n  HostName 192.168.1.10\n";
        assert!(same_target(cfg, "me", ("pi-a", None), ("pi-b", None)));
    }

    #[test]
    fn add_refuses_a_computer_already_in_the_list_under_another_name() {
        let home = std::env::temp_dir().join(format!("omher-peers-dup-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        std::fs::create_dir_all(home.join(".ssh")).unwrap();
        std::fs::write(home.join(".ssh/config"), "Host mini\n  HostName mini.local\n  User me\n").unwrap();
        write_peers(&home, &[Peer { id: "mac-mini".into(), label: "Mac mini".into(), host: "mini".into(), port: None, mode: PeerMode::Hermes, bootstrap: Bootstrap::Posix }]).unwrap();
        let peers = Peers::new(home.clone());
        for dup in ["mini", "MINI", "me@mini.local", "me@MINI.local."] {
            assert_eq!(peers.add("Again", dup, None, None, PeerMode::Hermes, Bootstrap::Posix).unwrap_err(), "that computer is already connected as Mac mini", "{dup}");
        }
        assert_eq!(peers.add("Again", "me@mini.local", Some(22), None, PeerMode::Hermes, Bootstrap::Posix).unwrap_err(), "that computer is already connected as Mac mini");
        assert_eq!(read_peers(&home).len(), 1, "nothing was written");
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn peer_edits_preserve_unreadable_or_invalid_files() {
        let home = std::env::temp_dir().join(format!("omher-peers-invalid-{}", std::process::id()));
        let peers = Peers::new(home.clone());
        let path = peers_path(&home);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        for bytes in [b"not json".as_slice(), &[0xff], br#"{"peers":[{"id":"bad"}]}"#, b"{}"] {
            std::fs::write(&path, bytes).unwrap();
            assert!(peers.add("Other", "other", None, None, PeerMode::Ssh, Bootstrap::Posix).is_err());
            assert!(peers.remove("other").unwrap_err().contains("peers.json"));
            assert_eq!(std::fs::read(&path).unwrap(), bytes);
        }
        std::fs::remove_file(&path).unwrap();
        peers.add("Other", "other", None, None, PeerMode::Ssh, Bootstrap::Posix).unwrap();
        assert_eq!(read_peers(&home)[0].id, "other");
        peers.remove("other").unwrap();
        assert!(read_peers(&home).is_empty());
        let _ = std::fs::remove_dir_all(&home);
    }

    // Run the test executable with piped stdin, not ssh or a user's login shell.
    #[test]
    fn check_pipe_child() {
        if std::env::var_os("OMHER_TEST_CHECK_PIPE").is_some() {
            std::io::copy(&mut std::io::stdin(), &mut std::io::sink()).unwrap();
        }
    }

    fn checked_child(peers: &Peers, at: Instant, dead: bool) -> u32 {
        let mut child = Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "peers::tests::check_pipe_child"])
            .env("OMHER_TEST_CHECK_PIPE", "1")
            .stdin(Stdio::piped()).stdout(Stdio::null()).spawn().unwrap();
        let pid = child.id();
        let stdin = child.stdin.take();
        if dead {
            child.kill().unwrap();
            child.wait().unwrap();
        }
        let up = Up {
            url: "ws://127.0.0.1:12345/".into(), host: "box".into(), port: None, bootstrap: Bootstrap::Windows,
            found: Found { python: String::new(), pyver: String::new(), command: String::new(), script: String::new() },
            child, stdin, tail: Arc::new(Mutex::new(Vec::new())),
        };
        peers.checks.hold("c1".into(), up);
        peers.checks.held.lock().unwrap().get_mut("c1").unwrap().until = at + CHECK_TTL;
        pid
    }

    #[test]
    fn windows_peer_rejects_stale_or_mismatched_checks_before_saving() {
        let home = std::env::temp_dir().join(format!("omher-stale-{}", std::process::id()));
        let peers = Peers::new(home.clone());
        let add = |check, host, port, bootstrap| peers.add("Box", host, port, check, PeerMode::Hermes, bootstrap);
        for (at, dead, host, port, bootstrap) in [
            (Instant::now() - CHECK_TTL, false, "box", None, Bootstrap::Windows),
            (Instant::now(), true, "box", None, Bootstrap::Windows),
            (Instant::now(), false, "other", None, Bootstrap::Windows),
            (Instant::now(), false, "box", Some(22), Bootstrap::Windows),
            (Instant::now(), false, "box", None, Bootstrap::Posix),
        ] {
            checked_child(&peers, at, dead);
            let result = add(Some("c1"), host, port, bootstrap);
            peers.stop_all();
            assert!(result.is_err());
            assert!(read_peers(&home).is_empty());
        }
        assert!(add(None, "box", None, Bootstrap::Windows).is_err());
        assert!(add(Some("gone"), "box", None, Bootstrap::Windows).is_err());
        assert!(!home.join(".omher/peers.json").exists());
    }

    #[test]
    fn windows_peer_keeps_the_checked_child_on_connect() {
        let home = std::env::temp_dir().join(format!("omher-adopt-{}", std::process::id()));
        let peers = Peers::new(home.clone());
        let pid = checked_child(&peers, Instant::now(), false);
        let (tx, rx) = mpsc::channel();
        peers.watch(Arc::new(move |st| { let _ = tx.send(st.state); }));
        let st = peers.add("Box", "box", None, Some("c1"), PeerMode::Hermes, Bootstrap::Windows).unwrap();
        peers.check_close("c1");
        assert_eq!(rx.recv_timeout(Duration::from_secs(2)).unwrap(), "connecting");
        let state = rx.recv_timeout(Duration::from_secs(2));
        let active = peers.links.lock().unwrap()[&st.id].up.as_ref().map(|u| u.child.id());
        let saved = read_peers(&home);
        peers.stop_all();
        std::fs::remove_dir_all(&home).unwrap();
        assert_eq!(state.unwrap(), "connected");
        assert_eq!(active, Some(pid));
        assert_eq!(saved[0].bootstrap, Bootstrap::Windows);
    }

    #[test]
    fn overlapping_adds_and_removes_each_keep_their_edit() {
        let home = std::env::temp_dir().join(format!("omher-peers-overlap-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        let row = |id: String| Peer { label: id.clone(), host: id.clone(), id, port: None, mode: PeerMode::Ssh, bootstrap: Bootstrap::Posix };
        for round in 0..10 {
            write_peers(&home, &(0..8).map(|n| row(format!("old-{n}"))).collect::<Vec<_>>()).unwrap();
            let peers = Peers::new(home.clone());
            let gate = std::sync::Barrier::new(16);
            let edits: Vec<Result<(), String>> = thread::scope(|s| {
                let (peers, gate) = (&peers, &gate);
                let started: Vec<_> = (0..16)
                    .map(|n| {
                        s.spawn(move || {
                            gate.wait();
                            if n < 8 {
                                peers.remove(&format!("old-{n}"))
                            } else {
                                let new = format!("new-{n}");
                                peers.add(&new, &new, None, None, PeerMode::Ssh, Bootstrap::Posix).map(|_| ())
                            }
                        })
                    })
                    .collect();
                started.into_iter().map(|t| t.join().unwrap()).collect()
            });
            let left: std::collections::BTreeSet<String> = read_peers(&home).into_iter().map(|p| p.id).collect();
            assert_eq!(left, (8..16).map(|n| format!("new-{n}")).collect(), "round {round}: {edits:?}");
            assert!(edits.iter().all(Result::is_ok), "{edits:?}");
        }
        // what the page hears comes after the edit, with the list free for the next one
        let peers = Peers::new(home.clone());
        let (tx, rx) = mpsc::channel();
        let me = Arc::downgrade(&peers);
        peers.watch(Arc::new(move |st| tx.send((st.state, me.upgrade().unwrap().edits.try_lock().is_ok())).unwrap()));
        peers.add("last", "last", None, None, PeerMode::Ssh, Bootstrap::Posix).unwrap();
        peers.remove("last").unwrap();
        assert_eq!(rx.try_iter().collect::<Vec<_>>(), [("ready", true), ("removed", true)]);
        let _ = std::fs::remove_dir_all(&home);
    }

    /// A Check's link with no process: it counts its stops.
    struct Inert(Arc<std::sync::atomic::AtomicUsize>);

    impl crate::remote::Link for Inert {
        fn url(&self) -> String {
            String::new()
        }
        fn ended(&mut self) -> Option<Vec<String>> {
            None
        }
        fn stop(self: Box<Self>) {
            self.0.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        }
    }

    /// One held check `c1` and its count of stops.
    fn one_check(ttl: Duration) -> (Checks<Inert>, impl Fn() -> usize) {
        let stops = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let checks = Checks::new(ttl);
        checks.hold("c1".into(), Inert(Arc::clone(&stops)));
        (checks, move || stops.load(std::sync::atomic::Ordering::SeqCst))
    }

    fn soon(done: impl Fn() -> bool) -> bool {
        let until = Instant::now() + Duration::from_secs(10);
        while !done() && Instant::now() < until {
            thread::sleep(Duration::from_millis(5));
        }
        done()
    }

    #[test]
    fn an_unused_check_stops_once_at_its_limit_with_no_other_action() {
        let (checks, stops) = one_check(Duration::from_millis(20));
        assert!(soon(|| stops() == 1), "still open past its limit");
        assert!(checks.take("c1", Instant::now()).is_none());
        checks.close("c1");
        assert!(checks.drain().is_empty());
        assert_eq!(stops(), 1);
    }

    #[test]
    fn a_late_connect_never_takes_an_expired_check() {
        let (checks, stops) = one_check(CHECK_TTL);
        assert!(checks.take("c1", Instant::now() + CHECK_TTL).is_none(), "an expired link was handed over");
        assert_eq!(stops(), 1);
        checks.close("c1");
        assert_eq!(stops(), 1);
    }

    #[test]
    fn a_check_taken_in_time_stays_open() {
        let before = Instant::now();
        let (checks, stops) = one_check(CHECK_TTL);
        let link = checks.take("c1", before + CHECK_TTL - Duration::from_millis(1));
        assert!(link.is_some());
        checks.close("c1"); // what the limit does, arriving late
        assert_eq!((checks.drain().len(), stops()), (0, 0));
    }

    #[test]
    fn no_check_timer_outlives_its_check() {
        for end in [
            |c: &Checks<Inert>| drop(c.take("c1", Instant::now())),
            |c: &Checks<Inert>| c.close("c1"),
            |c: &Checks<Inert>| drop(c.drain()), // app exit
        ] {
            let (checks, _) = one_check(CHECK_TTL);
            assert_eq!(Arc::weak_count(&checks.held), 1, "the timer waits");
            end(&checks);
            assert!(soon(|| Arc::weak_count(&checks.held) == 0), "the timer still waits");
        }
    }

    #[test]
    fn ssh_only_peer_round_trips_and_skips_bridge_link() {
        let home = std::env::temp_dir().join(format!("omher-peers-ssh-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        std::fs::create_dir_all(&home).unwrap();
        let peers = Peers::new(home.clone());
        let st = peers.add("MacBook Air", "khope@air.local", None, None, PeerMode::Ssh, Bootstrap::Posix).unwrap();
        assert_eq!(st.mode, PeerMode::Ssh);
        assert_eq!(st.state, "ready");
        let saved = read_peers(&home);
        assert_eq!(saved.len(), 1);
        assert_eq!(saved[0].mode, PeerMode::Ssh);
        // statuses reports ready without spawning a bridge link
        let listed = peers.statuses();
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].state, "ready");
        assert_eq!(listed[0].mode, PeerMode::Ssh);
        assert_eq!(serde_json::to_value(&listed[0]).unwrap()["mode"], "ssh");
        // legacy entries without mode default to hermes
        let legacy = parse_peers(r#"{"peers":[{"id":"mini","label":"Mac mini","host":"mini"}]}"#);
        assert_eq!(legacy[0].mode, PeerMode::Hermes);
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn windows_status_preserves_bootstrap_after_a_drop() {
        let peer = Peer { id: "pc".into(), label: "PC".into(), host: "pc".into(), port: Some(2222), mode: PeerMode::Hermes, bootstrap: Bootstrap::Windows };
        let st = PeerStatus::of(&peer, "connecting").came_up("ws://localhost".into(), 100);
        let failed = st.ended(true, FailKind::Auth, "denied", &Plan::Stop, 200);
        let json = serde_json::to_value(failed).unwrap();
        assert_eq!(json["bootstrap"], "windows");
        assert_eq!(json["port"], 2222);
    }

    #[test]
    fn statuses_serialise_for_the_ui() {
        let p = Peer { id: "mini".into(), label: "Mac mini".into(), host: "mini".into(), port: None, mode: PeerMode::Hermes, bootstrap: Bootstrap::Posix };
        let s = PeerStatus { kind: Some(FailKind::Auth), reason: "Permission denied".into(), ..PeerStatus::of(&p, "failed") };
        assert_eq!(
            serde_json::to_value(&s).unwrap(),
            serde_json::json!({"id": "mini", "label": "Mac mini", "host": "mini", "state": "failed", "kind": "auth", "reason": "Permission denied", "attempt": 0})
        );
    }

    #[test]
    fn a_host_the_shell_refuses_never_reaches_ssh() {
        let f = connect("-oProxyCommand=touch /tmp/x", None, b"x", Bootstrap::Posix).unwrap_err();
        assert_eq!(f.line, "not a host omher can use");
    }

    /// The real link against one remote machine, through this module's own code path (connect, the copy, the ready
    /// line), then `hello` and `bots.list` over the tunnel and nothing else. Runs only with
    /// `OMHER_PEER_LIVE_HOST=<user@host>`; omher's bridge script is read from the repo.
    #[test]
    fn live_peer_hello_and_bots_list() {
        let Ok(host) = std::env::var("OMHER_PEER_LIVE_HOST") else {
            eprintln!("skipped: set OMHER_PEER_LIVE_HOST to run");
            return;
        };
        let script = std::fs::read(Path::new(env!("CARGO_MANIFEST_DIR")).join("../bridge/omher_bridge.py")).unwrap();
        let t0 = Instant::now();
        let bootstrap = if std::env::var("OMHER_PEER_LIVE_BOOTSTRAP").as_deref() == Ok("windows") { Bootstrap::Windows } else { Bootstrap::Posix };
        let up = connect(&host, None, &script, bootstrap).unwrap_or_else(|f| panic!("{f:?}"));
        println!("LIVE ready in {:.1}s url={}", t0.elapsed().as_secs_f32(), up.url.split("?token=").next().unwrap());
        println!("LIVE python={} pyver={}", up.found.python, up.found.pyver);
        println!("LIVE command={}", up.found.command);
        let port: u16 = up.url.trim_start_matches("ws://127.0.0.1:").split('/').next().unwrap().parse().unwrap();
        let token = up.url.split("token=").nth(1).unwrap().to_string();
        let mut ws = live_ws::Ws::open(port, &token);
        let hello = ws.call(r#"{"id":"h","op":"hello"}"#);
        println!("LIVE hello={hello}");
        let bots = ws.call(r#"{"id":"b","op":"bots.list"}"#);
        println!("LIVE bots.list={bots}");
        assert!(hello.contains("\"ok\": true") || hello.contains("\"ok\":true"), "{hello}");
        assert!(bots.contains("\"bots\""), "{bots}");
        if let Ok(local) = std::env::var("OMHER_PEER_LIVE_LOCAL_BRIDGE") {
            // the local bridge's multiplexer against the same tunnel: probe, attach, merged list, detach
            let (lport, ltoken) = local.split_once(':').unwrap();
            let mut l = live_ws::Ws::open(lport.parse().unwrap(), ltoken);
            let url = up.url.clone();
            println!("LIVE local peers.probe={}", l.call(&format!(r#"{{"id":"p","op":"peers.probe","url":"{url}"}}"#)));
            println!("LIVE local peers.attach={}", l.call(&format!(r#"{{"id":"a","op":"peers.attach","peer":"mini","label":"Mac mini","host":"{host}","url":"{url}"}}"#)));
            println!("LIVE local bots.list={}", l.call(r#"{"id":"l","op":"bots.list"}"#));
            println!("LIVE local peers.detach={}", l.call(r#"{"id":"d","op":"peers.detach","peer":"mini"}"#));
        }
        drop(ws);
        up.stop();
        println!("LIVE stopped after {:.1}s", t0.elapsed().as_secs_f32());
    }

    /// A tiny WebSocket client for the live test only (text frames, masked as a client must).
    mod live_ws {
        use std::io::{Read, Write};
        use std::net::TcpStream;
        use std::time::Duration;

        pub struct Ws(TcpStream);

        impl Ws {
            pub fn open(port: u16, token: &str) -> Ws {
                let mut s = TcpStream::connect(("127.0.0.1", port)).unwrap();
                s.set_read_timeout(Some(Duration::from_secs(20))).unwrap();
                write!(s, "GET /?token={token} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n").unwrap();
                let mut head = Vec::new();
                let mut b = [0u8; 1];
                while !head.ends_with(b"\r\n\r\n") {
                    s.read_exact(&mut b).unwrap();
                    head.push(b[0]);
                }
                assert!(String::from_utf8_lossy(&head).starts_with("HTTP/1.1 101"), "{}", String::from_utf8_lossy(&head));
                Ws(s)
            }

            pub fn call(&mut self, frame: &str) -> String {
                let id = frame.split("\"id\":\"").nth(1).unwrap().split('"').next().unwrap().to_string();
                self.send(frame);
                loop {
                    let msg = self.recv();
                    if msg.contains(&format!("\"id\": \"{id}\"")) || msg.contains(&format!("\"id\":\"{id}\"")) {
                        return msg;
                    }
                }
            }

            fn send(&mut self, text: &str) {
                let data = text.as_bytes();
                let mut f = vec![0x81u8];
                if data.len() < 126 {
                    f.push(0x80 | data.len() as u8);
                } else {
                    f.push(0x80 | 126);
                    f.extend_from_slice(&(data.len() as u16).to_be_bytes());
                }
                let mask = [0x12u8, 0x34, 0x56, 0x78];
                f.extend_from_slice(&mask);
                f.extend(data.iter().enumerate().map(|(i, c)| c ^ mask[i % 4]));
                self.0.write_all(&f).unwrap();
            }

            fn recv(&mut self) -> String {
                let mut h = [0u8; 2];
                self.0.read_exact(&mut h).unwrap();
                let mut len = (h[1] & 0x7f) as u64;
                if len == 126 {
                    let mut l = [0u8; 2];
                    self.0.read_exact(&mut l).unwrap();
                    len = u16::from_be_bytes(l) as u64;
                } else if len == 127 {
                    let mut l = [0u8; 8];
                    self.0.read_exact(&mut l).unwrap();
                    len = u64::from_be_bytes(l);
                }
                let mut data = vec![0u8; len as usize];
                self.0.read_exact(&mut data).unwrap();
                String::from_utf8_lossy(&data).into_owned()
            }
        }
    }
}
