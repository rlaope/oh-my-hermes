mod accounts;
mod agent_state;
mod acp_agents;
mod acp_chat;
mod agent_chat;
mod app_menu;
mod appimage;
mod autostart;
mod bridge;
mod claude_hooks;
mod claude_usage;
mod cli;
mod cpu;
mod custom_agents;
mod daemon;
mod disk;
mod dsh_chat;
mod fg;
mod file_download;
mod file_links;
mod term_media;
mod folder_open;
mod forward;
mod gh_dash;
mod gh_me;
mod git_branch;
mod hermes_auth;
mod keep;
mod layout;
mod note_click;
mod osc7501;
mod past_chats;
mod peers;
mod ports;
mod power;
mod preview;
mod process_tree;
mod program_resume;
#[cfg(all(test, unix))]
mod pty_bench;
mod reading_positions;
mod remote;
mod remote_web;
mod report;
mod run_mark;
mod rterm;
mod conv_move;
mod session_end;
mod session_files;
mod sessions;
mod setup;
mod shell_init;
#[cfg(all(test, unix))]
mod ssh_bench;
mod tailscale;
mod tasks;
mod term_history;
mod term_import;
mod term_link;
mod term_share;
mod srgb_profile;
mod term_choice;
mod term_themes;
#[cfg(all(test, unix))]
mod test_program;
mod bundled_themes;
mod theme_check;
mod theme_cli;
mod theme_picture;
mod theme_preview;
mod veil;
mod this_host;
mod tray;
mod updates;
mod user_device;
mod voice;
mod web_preview;
mod window_state;
mod worktrees;

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

use agent_chat::{ChatOut, ChatSessions};
use bridge::{Bridge, BridgeStatus, Os};
use sessions::{AgentInfo, Output, Sessions};
use setup::InstallEvent;
use tauri::ipc::{Channel, InvokeResponseBody};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State};

struct Shell {
    bridge: Arc<Bridge>,
    peers: Arc<peers::Peers>,
    /// Remote-only mode's one link (remote.rs); idle in local mode.
    remote: Arc<remote::Remote>,
    resource_dir: Option<PathBuf>,
    installing: Arc<AtomicBool>,
    logins: Arc<accounts::Logins>,
    sessions: Arc<Sessions>,
    chats: Arc<ChatSessions>,
}

/// `ws://127.0.0.1:<port>/?token=<token>` once the bridge is ready: the local bridge's, or in remote-only mode the
/// `ssh` link's loopback forward to the server's bridge. The wait for a starting bridge blocks, so it runs on the
/// blocking pool: every client re-dials while a bridge comes back, and none may park an async worker.
#[tauri::command]
async fn bridge_url(shell: State<'_, Shell>) -> Result<String, String> {
    let (bridge, remote) = (Arc::clone(&shell.bridge), Arc::clone(&shell.remote));
    tauri::async_runtime::spawn_blocking(move || remote::bridge_url(&remote, &bridge, Duration::from_secs(2))).await.map_err(|e| e.to_string())?
}

/// `{state: "ready" | "starting" | "failed", error?, missing?, mode: "local" | "remote", host?}`.
#[tauri::command]
async fn bridge_status(shell: State<'_, Shell>) -> Result<BridgeStatus, String> {
    Ok(remote::bridge_status(&shell.remote, &shell.bridge))
}

/// Open a link the person clicked: a thread in its own app (Slack / Discord / Telegram), a plan node's GitHub
/// pull request, or a message's http(s) link (a link chip) in the default browser. The system opener (`open`
/// on macOS, the shell's URL handler on Windows, `xdg-open` on Linux) hands it to the person's own Slack /
/// Discord / browser. Nothing else: no file, `javascript:` or other scheme, no address with a user name or
/// password in it.
#[tauri::command]
async fn open_external(url: String) -> Result<(), String> {
    if !allowed_external(&url) {
        return Err("not a thread or web link".into());
    }
    // A Discord web link opens the Discord app when it is installed, the browser otherwise.
    if let Some(app_url) = discord_app_url(&url) {
        if discord_app_installed() && system_open_url(&app_url).is_ok() {
            return Ok(());
        }
    }
    system_open_url(&url)
}

/// The system opener for an address. On Linux it goes through `appimage::open`, which hands a link to
/// `xdg-open` without the AppImage's bundled-library environment (a plain install is unaffected).
fn system_open_url(url: &str) -> Result<(), String> {
    // `open` on macOS and the handler ShellExecute starts on Windows are programs too (session_end.rs)
    session_end::may_start()?;
    #[cfg(target_os = "linux")]
    {
        appimage::open(url)
    }
    #[cfg(not(target_os = "linux"))]
    {
        tauri_plugin_opener::open_url(url, None::<&str>).map_err(|e| e.to_string())
    }
}

/// `https://discord.com/channels/G/C` -> `discord://discord.com/channels/G/C` (the form the Discord app
/// routes to that exact channel or thread).
pub(crate) fn discord_app_url(url: &str) -> Option<String> {
    url.strip_prefix("https://discord.com/channels/")
        .map(|rest| format!("discord://discord.com/channels/{rest}"))
}

/// Whether the Discord desktop app is there to take `discord://`. macOS and Linux report a missing handler as
/// an open error (`xdg-open` exits non-zero, so the browser fallback runs); Windows would show an "find an app" dialog instead, so there
/// we look for the app first.
fn discord_app_installed() -> bool {
    #[cfg(windows)]
    {
        std::env::var_os("LOCALAPPDATA")
            .map(|d| {
                let d = PathBuf::from(d);
                ["Discord", "DiscordPTB", "DiscordCanary"].iter().any(|n| d.join(n).join("Update.exe").is_file())
            })
            .unwrap_or(false)
    }
    #[cfg(not(windows))]
    {
        true
    }
}

pub(crate) fn allowed_external(url: &str) -> bool {
    const PREFIXES: [&str; 5] = [
        "slack://channel?",
        "https://app.slack.com/",
        "https://discord.com/channels/",
        "discord://discord.com/channels/",
        "https://t.me/",
    ];
    !url.chars().any(|c| c.is_whitespace() || c.is_control())
        && (PREFIXES.iter().any(|p| url.starts_with(p)) || github_pr_url(url) || web_link(url))
}

/// `https://github.com/<owner>/<repo>/pull/<n>` and nothing after it: the pull request a plan node opened (the
/// Plans graph's `#2746`), shown in the browser when the person clicks it.
pub(crate) fn github_pr_url(url: &str) -> bool {
    let Some(rest) = url.strip_prefix("https://github.com/") else { return false };
    let parts: Vec<&str> = rest.split('/').collect();
    let name = |s: &str, first: bool| {
        !s.is_empty()
            && s.len() <= 100
            && s != "."
            && s != ".."
            && s.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || (!first && (c == '_' || c == '.')))
    };
    parts.len() == 4
        && name(parts[0], true)
        && name(parts[1], false)
        && parts[2] == "pull"
        && !parts[3].is_empty()
        && parts[3].len() <= 7
        && parts[3].bytes().all(|b| b.is_ascii_digit())
}

/// An `http(s)://host/...` address with no user name or password before the host (`https://github.com@evil.io/`
/// reads as GitHub but goes to evil.io), as a link chip carries it.
pub(crate) fn web_link(url: &str) -> bool {
    let rest = match url.strip_prefix("https://").or_else(|| url.strip_prefix("http://")) {
        Some(r) => r,
        None => return false,
    };
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    !host.is_empty() && !host.contains('@') && !host.contains('\\')
}

/// Remote-only mode's one shell refusal (BOUNDARY rule 47): while omher uses a server, nothing resolves or runs this
/// computer's Hermes, oh-my-hermes or Hermes' Python. Every command in [`LOCAL_HERMES_COMMANDS`] calls it first (a test
/// reads each one's body), and `sessions_agents` asks it before looking for Hermes here.
fn refuse_local_hermes_in_remote(remote: &remote::Remote) -> Result<(), String> {
    if remote.active() {
        return Err("omher uses a server: Hermes and oh-my-hermes on this computer are not run; use this computer first".into());
    }
    Ok(())
}

/// The commands that resolve or run this computer's `hermes`, `omh` or Hermes' Python, each refused in remote-only mode
/// by [`refuse_local_hermes_in_remote`] before anything else (`session_start` for an oh-my-hermes agent only).
const LOCAL_HERMES_COMMANDS: [&str; 5] = ["install_engine", "open_hermes_auth", "open_hermes_sign_in", "open_hermes_gateway_setup", "session_start"];

/// What a phone may do in remote web mode (rule 113): the one list the web server, the relay and this gate read.
const PHONE_ALLOW: &str = include_str!("../../remote/phone-allow.json");

#[derive(serde::Deserialize)]
struct PhoneAllow {
    server: Vec<PhoneAllowGroup>,
    commands: Vec<PhoneAllowGroup>,
}

#[derive(serde::Deserialize)]
struct PhoneAllowGroup {
    names: Vec<String>,
}

/// The app commands the remote web server's webview runs: those a phone may send and the server's own `bridge_url`.
/// It answers for nothing else, so every other command, a new one too, is refused there, whatever phone.js, relay.mjs
/// and host.js let through. A list that does not parse allows nothing.
static PHONE_COMMANDS: std::sync::LazyLock<std::collections::HashSet<String>> = std::sync::LazyLock::new(|| {
    serde_json::from_str::<PhoneAllow>(PHONE_ALLOW)
        .map(|a| a.server.into_iter().chain(a.commands).flat_map(|g| g.names).collect())
        .unwrap_or_default()
});

/// Whether command `cmd` is refused when invoked from a phone-originated webview.
fn refused_from_phone(cmd: &str, phone_webview: bool) -> bool {
    phone_webview && !PHONE_COMMANDS.contains(cmd)
}

/// The app's invoke handler behind the phone refusal gate: a refused command is rejected before reaching any handler.
fn phone_gate<R: tauri::Runtime>(
    handler: impl Fn(tauri::ipc::Invoke<R>) -> bool + Send + Sync + 'static,
) -> impl Fn(tauri::ipc::Invoke<R>) -> bool + Send + Sync + 'static {
    move |invoke| {
        let phone = remote_web::is_phone_webview(invoke.message.webview_ref().label());
        if refused_from_phone(invoke.message.command(), phone) {
            let refusal = format!("{} is not available from a phone", invoke.message.command());
            invoke.resolver.reject(refusal);
            return true;
        }
        handler(invoke)
    }
}

/// The line the first-run screen shows as what Install will run.
#[tauri::command]
async fn install_engine_command() -> Result<String, String> {
    Ok(setup::display_line(Os::current()).to_string())
}

/// Install Hermes and oh-my-hermes with OMH's fixed one-line installer (the first-run screen's Install
/// button), streaming its output to the screen, then start the bridge again. Takes nothing from the
/// page but the output channel; one run at a time. Refused in remote-only mode (rule 47), and a Connect while it
/// runs means its end starts no local bridge (`remote::after_install`).
#[tauri::command]
async fn install_engine(shell: State<'_, Shell>, on_event: Channel<InstallEvent>) -> Result<Option<i32>, String> {
    refuse_local_hermes_in_remote(&shell.remote)?;
    if shell.installing.swap(true, Ordering::SeqCst) {
        return Err("the installer is already running".into());
    }
    let installing = Arc::clone(&shell.installing);
    // the installer may replace Hermes under a running bridge: one that stops meanwhile waits for it to end
    shell.bridge.hold();
    let result = tauri::async_runtime::spawn_blocking(move || {
        setup::run_install(setup::install_command(Os::current()), |e| {
            let _ = on_event.send(e);
        })
    })
    .await
    .map_err(|e| e.to_string());
    installing.store(false, Ordering::SeqCst);
    let outcome = result.and_then(|r| r).and_then(|code| {
        // An installer can exit 0 without leaving Hermes where omher looks; say so instead of showing the
        // setup screen again as if nothing had run.
        let found = code != Some(0) || bridge::discover_python(|k| std::env::var(k).ok(), |p| p.is_file()).is_ok();
        setup::check_installed(code, found)
    });
    remote::after_install(&shell.remote, &shell.bridge, outcome == Ok(Some(0)), shell.resource_dir.clone());
    outcome
}

pub(crate) fn user_home() -> Result<PathBuf, String> {
    if cfg!(windows) {
        if let Some(p) = std::env::var_os("USERPROFILE").filter(|v| !v.is_empty()) {
            return Ok(PathBuf::from(p));
        }
        if let (Some(drive), Some(path)) = (
            std::env::var_os("HOMEDRIVE").filter(|v| !v.is_empty()),
            std::env::var_os("HOMEPATH").filter(|v| !v.is_empty()),
        ) {
            let mut full = drive;
            full.push(path);
            return Ok(PathBuf::from(full));
        }
    }
    std::env::var_os("HOME")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .ok_or_else(|| "no home folder".to_string())
}

/// The env a new session of `cli` starts with to use omher account `id` (`default` = the CLI's own home).
/// SESSIONS calls this when it starts an agent with the account picked for new sessions.
#[tauri::command]
async fn account_env(cli: String, id: String) -> Result<Vec<(String, String)>, String> {
    accounts::account_env(&user_home()?, &cli, &id)
}

/// Which coding CLIs are on this computer (PATH and the install folders a Dock-started app does not see).
#[tauri::command]
async fn account_clis() -> Result<Vec<(&'static str, bool)>, String> {
    tauri::async_runtime::spawn_blocking(accounts::clis_on_this_computer).await.map_err(|e| e.to_string())
}

/// The CLI's own login status for account `id`, through its fixed status command (Claude Code, Codex). Only
/// signed in / email / plan / method come back; `null` for CLIs that have no status command.
#[tauri::command]
async fn account_status(cli: String, id: String) -> Result<Option<accounts::LoginStatus>, String> {
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || accounts::status(&home, &cli, &id)).await.map_err(|e| e.to_string())?
}

/// The CLI's version through its fixed `--version` (Claude Code, Codex); only the version token comes back,
/// `null` for other CLIs or output with no version in it.
#[tauri::command]
async fn account_version(cli: String) -> Result<Option<String>, String> {
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || accounts::version(&home, &cli)).await.map_err(|e| e.to_string())?
}

/// Start the CLI's own sign-in (`claude auth login`, `codex login`) with omher account `id` as its home. The
/// browser part happens in the CLI; its plain output lines and then its exit arrive on `on_event`.
#[tauri::command]
async fn account_login_start(
    shell: State<'_, Shell>,
    cli: String,
    id: String,
    on_event: tauri::ipc::Channel<accounts::LoginEvent>,
) -> Result<u32, String> {
    shell.logins.start(&user_home()?, &cli, &id, move |ev| {
        let _ = on_event.send(ev);
    })
}

/// Cancel a sign-in started above. Its exit still arrives on its channel.
#[tauri::command]
async fn account_login_cancel(shell: State<'_, Shell>, login: u32) -> Result<(), String> {
    shell.logins.cancel(login);
    Ok(())
}

/// The allow-listed agent programs (claude, codex, omo, dsh, omh, pi, omp, grok), how each opens and where each
/// was found, if anywhere.
/// One row of the agent look-up: an allow-listed agent, or one the person added on Settings › Agents.
#[derive(serde::Serialize)]
#[serde(untagged)]
enum AnyAgent {
    Listed(AgentInfo),
    Custom(custom_agents::CustomInfo),
}

/// In remote-only mode Hermes is not looked for here: the oh-my-hermes row reads as not on this computer.
#[tauri::command]
async fn sessions_agents(shell: State<'_, Shell>) -> Result<Vec<AnyAgent>, String> {
    let local_hermes = refuse_local_hermes_in_remote(&shell.remote).is_ok();
    tauri::async_runtime::spawn_blocking(move || {
        let mut all: Vec<AnyAgent> = sessions::agents_on_this_machine(local_hermes).into_iter().map(AnyAgent::Listed).collect();
        // then the person's own agents, each checked as the file is read now (a broken entry is not listed here)
        all.extend(custom_agents::list_here().agents.into_iter().map(AnyAgent::Custom));
        all
    })
    .await
    .map_err(|e| e.to_string())
}

/// Settings › Agents: the person's own agents (where each program is now) and the entries of the file that are
/// broken (skipped, never run). Reads omher's own file only.
#[tauri::command]
async fn custom_agents_list() -> Result<custom_agents::CustomList, String> {
    tauri::async_runtime::spawn_blocking(custom_agents::list_here).await.map_err(|e| e.to_string())
}

/// The confirm card for the Add agent form: the entry the four fields make, checked, and the exact command omher
/// would run (the program as found now, then the arguments; none when it is not found). Writes nothing. A refusal is
/// `why:<code>`.
#[tauri::command]
async fn custom_agent_preview(label: String, program: String, args: String, install: String) -> Result<custom_agents::Preview, String> {
    tauri::async_runtime::spawn_blocking(move || custom_agents::preview_here(&label, &program, &args, &install).map_err(|w| format!("why:{}", w.code())))
        .await
        .map_err(|e| e.to_string())?
}

/// The card's Add, the only way an entry is written: `entry` is checked again and added to omher's own file.
#[tauri::command]
async fn custom_agent_confirm(entry: custom_agents::CustomAgent) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let home = custom_agents::home().ok_or("no home folder")?;
        custom_agents::confirm_add(&home, &entry, Os::current(), sessions::is_program_file).map_err(|w| format!("why:{}", w.code()))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// The confirm card for a bot's draft (an `omher-agent` block in its reply, read by the UI): the same check as the
/// form's preview and stricter (no shell, interpreter or built-in program), the arguments as the draft's own list.
/// Writes nothing; only the card's Add (`custom_agent_confirm`) does. A refusal is `why:<code>`.
#[tauri::command]
async fn custom_agent_bot_preview(label: String, program: String, args: Vec<String>, install: String) -> Result<custom_agents::Preview, String> {
    tauri::async_runtime::spawn_blocking(move || custom_agents::bot_preview_here(&label, &program, &args, &install).map_err(|w| format!("why:{}", w.code())))
        .await
        .map_err(|e| e.to_string())?
}

/// Settings › Agents' ACP registry browser (BOUNDARY rule 94): whether each bare program name is on the search path
/// now. Reads file metadata only; runs nothing, writes nothing.
#[tauri::command]
async fn custom_agents_found(programs: Vec<String>) -> Result<Vec<bool>, String> {
    tauri::async_runtime::spawn_blocking(move || custom_agents::found_here(&programs)).await.map_err(|e| e.to_string())
}

/// The remove confirm: agent `id` leaves omher's own file (a broken entry too).
#[tauri::command]
async fn custom_agent_remove(id: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let home = custom_agents::home().ok_or("no home folder")?;
        custom_agents::confirm_remove(&home, &id).map_err(|w| format!("why:{}", w.code()))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Start allow-listed agent `agent` in folder `cwd` in a new pseudo-terminal (its own terminal UI). Only an
/// agent id crosses from the UI: no program path, command line or argument; `session_id` is a new Claude Code
/// conversation id the page made, `resume` a Claude Code or Codex conversation id to continue, each checked to be a
/// UUID (`sessions::terminal_args`); `link` is an oh-my-hermes row's link id, which that terminal gets as
/// `OMHER_TERMINAL_LINK` (`sessions::terminal_env`: `omh` only, 10 lowercase base32 characters); `account` is the
/// account a session restarted after an app restart ran with (checked by `accounts::session_env_for`); `hooks` is
/// Settings › Terminal "Claude Code hooks" (rule 66: only a true adds them, `claude_hooks::with_hooks`). Terminal output
/// goes to `on_data` as raw bytes, the exit code (null after a signal) once to `on_exit`.
#[tauri::command]
async fn session_start(
    app: AppHandle,
    shell: State<'_, Shell>,
    agent: String,
    cwd: String,
    session_id: Option<String>,
    resume: Option<String>,
    link: Option<String>,
    account: Option<String>,
    hooks: Option<bool>,
    cols: u16,
    rows: u16,
    on_data: Channel<InvokeResponseBody>,
    on_exit: Channel<Option<u32>>,
) -> Result<u32, String> {
    if sessions::runs_local_hermes(&agent) {
        refuse_local_hermes_in_remote(&shell.remote)?;
    }
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || {
        // The account Settings › Accounts picked for new sessions of this agent's CLI (or, for a session started
        // again after a restart, the one it ran with): its home variable, or nothing ("This computer").
        // chat_start passes the same.
        let account_env = user_home().map(|h| accounts::session_env_for(&h, &agent, account.as_deref())).unwrap_or_default();
        sessions.start_agent(&agent, std::path::Path::new(&cwd), session_id.as_deref(), resume.as_deref(), link.as_deref(), &account_env, hooks == Some(true), cols, rows, move |ev| match ev {
            Output::Data(b) => {
                let _ = on_data.send(InvokeResponseBody::Raw(b));
            }
            Output::Exit(code) => {
                let _ = on_exit.send(code);
            }
        })
        .inspect(|id| watch_foreground(&sessions, &app, *id))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// The bottom terminal panel's shell: the person's own login shell (`sessions::shell_argv`, decided by the shell,
/// never by the page) in `cwd` when that is an existing folder, else home. The page sends a folder and a size only,
/// and for a TERMINALS Shell row its shell id and its link id (`OMHER_TERMINAL_LINK`, `sessions::terminal_env`), or
/// for a bottom-panel pane its record key (`panel` and digits: Program Resume only, no variable), and `integrate`, true
/// while Settings › Terminal › Shell integration is on (`shell_init.rs`, rule 67); the session is then written,
/// acknowledged, resized and closed with the `session_*` commands like any other.
#[tauri::command]
async fn shell_start(
    app: AppHandle,
    shell: State<'_, Shell>,
    cwd: Option<String>,
    shell_id: Option<String>,
    link: Option<String>,
    panel: Option<String>,
    resume: Option<bool>,
    integrate: Option<bool>,
    cols: u16,
    rows: u16,
    on_data: Channel<InvokeResponseBody>,
    on_exit: Channel<Option<u32>>,
) -> Result<ShellStarted, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let home = user_home()?;
        // Program Resume (OSC 7577) for a TERMINALS Shell row with its link id, or a bottom-panel pane with its key,
        // while Settings › Terminal allows it (`resume` set; `true`: bring back the record that row or pane kept, once)
        let pr = match (resume, program_resume::resume_key(link.as_deref(), panel.as_deref())) {
            (Some(take), Some(key)) if program_resume::supported() => Some(sessions::ShellResume { key: key.to_string(), store: resume_store(&home), take }),
            _ => None,
        };
        let started = sessions.start_shell_resumable(cwd.as_deref(), shell_id.as_deref(), link.as_deref(), pr, integrate == Some(true), &home, cols, rows, move |ev| match ev {
            Output::Data(b) => {
                let _ = on_data.send(InvokeResponseBody::Raw(b));
            }
            Output::Exit(code) => {
                let _ = on_exit.send(code);
            }
        })?;
        let id = started.id;
        watch_foreground(&sessions, &app, id);
        Ok(ShellStarted { id, cwd: started.cwd.to_string_lossy().into_owned(), missing: started.missing, resume_line: started.resume_line, resume_program: started.resume_label })
    })
    .await
    .map_err(|e| e.to_string())?
}

/// A TERMINALS row on another computer (rule 68): the person's own `ssh` in a pseudo-terminal, with rterm.rs's fixed
/// argv after its `ssh -G` look, attaching to or creating the tmux session `omher-<link>` there. The page sends only
/// where it runs (`on`: a Remote machines id, or `server` in remote-only mode), the row's link id and a size; the host
/// and port come from omher's own checked files. No foreground watch: nothing omher reads from a local terminal's
/// program applies to it. Written, acknowledged, resized and closed with the `session_*` commands like any other.
#[tauri::command]
async fn rterm_start(
    shell: State<'_, Shell>,
    on: String,
    link: String,
    cols: u16,
    rows: u16,
    moved: Option<MovedConv>,
    agent: Option<String>,
    cwd: Option<String>,
    on_data: Channel<InvokeResponseBody>,
    on_exit: Channel<Option<u32>>,
) -> Result<u32, String> {
    let sessions = shell.sessions.clone();
    let remote_active = shell.remote.active();
    tauri::async_runtime::spawn_blocking(move || {
        let home = user_home()?;
        // one `ssh`, by its absolute path, for the look and the start (rterm::ssh_here)
        let ssh = rterm::ssh_here()?.into_os_string();
        // a conversation moved there (rule 70): the same argv, whose tmux runs Claude Code's own resume in its folder
        let args = match moved {
            Some(m) => conv_move::prepare(&ssh, &home, remote_active, &on, &link, &m.cwd, &m.conv, rterm::LOOK_WAIT)?,
            None => rterm::prepare_with(&ssh, &home, remote_active, &on, &link, agent.as_deref(), cwd.as_deref(), rterm::LOOK_WAIT)?,
        };
        let argv: Vec<std::ffi::OsString> = std::iter::once(ssh).chain(args.into_iter().map(Into::into)).collect();
        sessions.spawn(argv, &home, None, &[], cols, rows, move |ev| match ev {
            Output::Data(b) => {
                let _ = on_data.send(InvokeResponseBody::Raw(b));
            }
            Output::Exit(code) => {
                let _ = on_exit.send(code);
            }
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

/// A row's moved conversation (rule 70): its Claude Code id and the folder it runs in there, both checked again by
/// conv_move.rs before they are put into the remote command.
#[derive(serde::Deserialize)]
struct MovedConv {
    conv: String,
    cwd: String,
}

/// Continue on <computer> (rule 70), before the dialog offers Move. The page names the row's running terminal (`pty`)
/// and the conversation; the shell refuses unless that terminal's Claude Code holds that conversation, by its own
/// record of how it started it and by Claude Code's own list run now (conv_move.rs `bound`), and reads the file in that
/// session's own Claude home (its account's, rule 30). Then one read-only `ssh` checks that computer (conv_move.rs
/// `check`). Writes nothing anywhere and stops nothing.
#[tauri::command]
async fn move_check(shell: State<'_, Shell>, on: String, conv: String, pty: u32) -> Result<conv_move::Checked, conv_move::Refusal> {
    let sessions = shell.sessions.clone();
    let remote_active = shell.remote.active();
    tauri::async_runtime::spawn_blocking(move || {
        let home = user_home()?;
        conv_move::started_with(sessions.claude_conv(pty).as_deref(), &conv)?;
        let seen = sessions.agent_seen(pty, "claude", &home).ok_or_else(|| conv_move::Refusal::new("not_running", "this row's Claude Code is not running here; start it, then move it"))?;
        let listed = agent_state::list_now(&seen.home, &seen.account_env);
        conv_move::bound(sessions.claude_conv(pty).as_deref(), &conv, listed.as_deref(), &seen.tree)?;
        // the same `ssh` file, by its absolute path, as a terminal row there (rterm::ssh_here)
        let ssh = rterm::ssh_here().map_err(|e| conv_move::Refusal::new("no_ssh", e))?;
        conv_move::check(ssh.as_os_str(), &home, remote_active, &on, &seen.home, &conv, conv_move::CHECK_WAIT)
    })
    .await
    .map_err(|e| conv_move::Refusal::from(e.to_string()))?
}

/// Move, after the person confirmed the dialog (rule 70). The shell decides, failing closed on every "cannot tell":
/// the row's running terminal (`pty`) must hold the conversation asked for, by this shell's own record of how it
/// started it and by Claude Code's own list run now (conv_move.rs `bound`); the terminal is then stopped as Close stops
/// it and waited for, so its file is complete; Claude Code's list, run again, must not show that conversation open
/// anywhere (`not_open`); then the file is copied and checked there (`send`) from that session's own Claude home.
/// Nothing here is deleted. A refusal says whether the terminal had been stopped (`stopped`): one before the stop
/// leaves the row's Claude Code running, and the page says nothing changed.
#[tauri::command]
async fn move_send(shell: State<'_, Shell>, on: String, conv: String, pty: u32) -> Result<conv_move::Sent, conv_move::Refusal> {
    let sessions = shell.sessions.clone();
    let remote_active = shell.remote.active();
    // the stop, recorded as it begins: a task that panics after it still reports the row stopped (conv_move::joined)
    let stop_begun = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let stop_seen = std::sync::Arc::clone(&stop_begun);
    let got = tauri::async_runtime::spawn_blocking(move || {
        let home = user_home()?;
        let ssh = rterm::ssh_here().map_err(|e| conv_move::Refusal::new("no_ssh", e))?;
        let seen = sessions.agent_seen(pty, "claude", &home).ok_or_else(|| conv_move::Refusal::new("not_running", "this row's Claude Code is not running here; start it, then move it"))?;
        let listed = agent_state::list_now(&seen.home, &seen.account_env);
        conv_move::bound(sessions.claude_conv(pty).as_deref(), &conv, listed.as_deref(), &seen.tree)?;
        // from here the row's terminal is stopped: every refusal says so
        let stopped = |mut r: conv_move::Refusal| {
            r.stopped = true;
            r
        };
        stop_seen.store(true, std::sync::atomic::Ordering::SeqCst);
        if !sessions.close_wait(pty, conv_move::STOP_WAIT) {
            return Err(stopped(conv_move::Refusal::new("did_not_stop", "Claude Code here did not stop, so its conversation was not moved")));
        }
        let after = agent_state::list_now(&seen.home, &seen.account_env);
        conv_move::not_open(after.as_deref(), &conv, conv_move::pid_alive).map_err(stopped)?;
        // and again right before the file is read and once its copy landed: a `claude --resume` of it started in
        // another terminal meanwhile refuses (before) or is named (after)
        let not_open_here = || conv_move::not_open(agent_state::list_now(&seen.home, &seen.account_env).as_deref(), &conv, conv_move::pid_alive);
        conv_move::send(ssh.as_os_str(), &home, remote_active, &on, &seen.home, &conv, conv_move::COPY_WAIT, &not_open_here).map_err(stopped)
    })
    .await
    .map_err(|e| e.to_string());
    conv_move::joined(got, &stop_begun)
}

/// "End the session" of a row on another computer, after the person confirmed it: `tmux kill-session` on that row's
/// session there, through rterm.rs's fixed argv (rule 68). Only `on` and the link id cross from the page. `true`: it
/// ended; `false`: there was no such session there.
#[tauri::command]
async fn rterm_end(shell: State<'_, Shell>, on: String, link: String) -> Result<bool, String> {
    let remote_active = shell.remote.active();
    tauri::async_runtime::spawn_blocking(move || rterm::end(rterm::ssh_here()?.as_os_str(), &user_home()?, remote_active, &on, &link, rterm::LOOK_WAIT, rterm::END_WAIT))
        .await
        .map_err(|e| e.to_string())?
}

/// Read-only probe of a saved remote computer (`on`): `$HOME`, OS/arch, `tmux`, and allow-listed agent binaries.
#[tauri::command]
async fn rterm_probe(shell: State<'_, Shell>, on: String) -> Result<rterm::RemoteProbe, String> {
    let remote_active = shell.remote.active();
    tauri::async_runtime::spawn_blocking(move || rterm::probe(rterm::ssh_here()?.as_os_str(), &user_home()?, remote_active, &on, rterm::LOOK_WAIT, rterm::PROBE_WAIT))
        .await
        .map_err(|e| e.to_string())?
}

/// Read-only probe of a checked SSH target during Connect over SSH when Hermes is not installed on that computer.
#[tauri::command]
async fn rterm_probe_host(shell: State<'_, Shell>, host: String, port: Option<u16>) -> Result<rterm::RemoteProbe, String> {
    no_peer_links_in_remote_mode(&shell.remote)?;
    tauri::async_runtime::spawn_blocking(move || rterm::probe_host(rterm::ssh_here()?.as_os_str(), &host, port, rterm::LOOK_WAIT, rterm::PROBE_WAIT))
        .await
        .map_err(|e| e.to_string())?
}

/// The shells a TERMINALS Shell row may run (`sessions::shells_available`: fixed candidates whose files exist, the
/// default first). The page shows them and sends back an id only (`shell_start`'s `shell_id`).
#[tauri::command]
async fn shells_available(shell: State<'_, Shell>) -> Result<Vec<sessions::ShellEntry>, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || sessions.shells()).await.map_err(|e| e.to_string())
}

/// Whether a terminal's folder is missing because its drive is not mounted (`sessions::unmounted_volume`): the page looks
/// for a moment after a start was refused for it, and starts that terminal once it is there (rule 11).
#[tauri::command]
async fn drive_missing(folder: String) -> Result<bool, String> {
    tauri::async_runtime::spawn_blocking(move || sessions::unmounted_volume(std::path::Path::new(&folder)).is_some()).await.map_err(|e| e.to_string())
}

/// How often the foreground watcher wakes: a terminal session that had output or input since its foreground program
/// was last looked at is looked at on the next wake, an idle one every `sessions::FG_IDLE_TICKS` wakes (5 s).
const FOREGROUND_EVERY: Duration = Duration::from_secs(1);

/// The page hears `session-fg` `{id, agent, other}` when the agent CLI in the foreground of terminal session `id`
/// changes: its id (`claude`, `codex`, … the ids of src/ui/AgentIcon.tsx) or null (a shell or any other program), and
/// whether any program other than the session's own is in front (`other`: a command its shell runs; no name of it is
/// sent), and `unsure`: a shell session whose front could not be read (`other` is true with it, so every reader but a
/// bot's prompt treats it as a command; that prompt waits on it). Nothing is sent while all stay the same; a session
/// starts at null, false and false, and one that ends goes back to them (`fg.rs`).
fn watch_foreground(sessions: &Arc<Sessions>, app: &AppHandle, id: u32) {
    let app = app.clone();
    sessions.watch_foreground(id, FOREGROUND_EVERY, move |agent, other, unsure| {
        let _ = app.emit("session-fg", SessionFg { id, agent, other, unsure });
    });
}

/// The `session-fg` event's payload.
#[derive(Clone, serde::Serialize)]
struct SessionFg {
    id: u32,
    agent: Option<&'static str>,
    other: bool,
    unsure: bool,
}

/// A started terminal-panel shell: its session id and the folder it started in.
#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct ShellStarted {
    id: u32,
    cwd: String,
    /// the shell asked for was not on this machine's list: its name (the default shell started instead)
    #[serde(skip_serializing_if = "Option::is_none")]
    missing: Option<String>,
    /// Program Resume: the line the page types at the shell's first prompt to bring back the program the row kept
    /// (omher's own path and a one-use launch file; never the program's command, never the token)
    #[serde(skip_serializing_if = "Option::is_none")]
    resume_line: Option<String>,
    /// that program's name, escaped, for the row
    #[serde(skip_serializing_if = "Option::is_none")]
    resume_program: Option<String>,
}

/// A TERMINALS row whose program kept running across Restart to update (rule 69): its session id, the size its
/// terminal had, and when its program started (ms since the epoch, from the system's process table; none when it could
/// not be read), so the row's run, which a Claude Code hook record must be newer than (rule 66), is that program's.
#[derive(serde::Serialize)]
struct KeptStarted {
    id: u32,
    cols: u16,
    rows: u16,
    #[serde(skip_serializing_if = "Option::is_none")]
    started: Option<u64>,
}

/// Attach the TERMINALS row with link id `link` to the program the keeper held for it across the update (rule 69,
/// keep.rs): only that id goes out, and only a row this omher took back answers, once; nothing is started. The session
/// is then written, acknowledged, resized and closed with the `session_*` commands like any other. `remote`: a row on
/// another computer (rule 68), whose `ssh` gets no foreground look, as at its start.
#[tauri::command]
async fn kept_attach(app: AppHandle, shell: State<'_, Shell>, link: String, remote: Option<bool>, on_data: Channel<InvokeResponseBody>, on_exit: Channel<Option<u32>>) -> Result<KeptStarted, String> {
    #[cfg(target_os = "macos")]
    {
        let taken = keep::claim(&link).ok_or("no terminal was kept for that row")?;
        let (cols, rows) = (taken.row.cols, taken.row.rows);
        // the row carries it (microseconds since the epoch, read from the process table at the hand-over)
        let started = u64::try_from(taken.row.start / 1000).ok().filter(|ms| *ms > 0);
        let store = taken.row.resume.as_ref().and_then(|_| user_home().ok()).map(|h| resume_store(&h));
        let sessions = shell.sessions.clone();
        tauri::async_runtime::spawn_blocking(move || {
            sessions
                .adopt(taken, store, move |ev| match ev {
                    Output::Data(b) => {
                        let _ = on_data.send(InvokeResponseBody::Raw(b));
                    }
                    Output::Exit(code) => {
                        let _ = on_exit.send(code);
                    }
                })
                .inspect(|id| {
                    if remote != Some(true) {
                        watch_foreground(&sessions, &app, *id)
                    }
                })
                .map(|id| KeptStarted { id, cols, rows, started })
        })
        .await
        .map_err(|e| e.to_string())?
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (app, shell, link, remote, on_data, on_exit);
        Err("no terminal was kept for that row".into())
    }
}

/// Program Resume's record store (`~/.omher/resume`), opened on first use: with Settings › Terminal's toggle off
/// nothing calls this, so no record is read.
fn resume_store(home: &std::path::Path) -> Arc<program_resume::Store> {
    static STORE: std::sync::OnceLock<Arc<program_resume::Store>> = std::sync::OnceLock::new();
    STORE.get_or_init(|| program_resume::Store::open(program_resume::default_dir(home))).clone()
}

/// After omher started (Settings › Terminal "Programs may ask to restart" on): the TERMINALS Shell rows that came
/// back (`keep`, link ids; a row whose own CLI comes back by its conversation id is not among them) and the
/// bottom-panel panes put back (`panel-<n>`) keep their records, every other record goes. Each kept row's program name (escaped) comes back; argv, cwd and token never do.
/// Nothing on Windows or as root.
#[tauri::command]
async fn program_resume_records(keep: Vec<String>) -> Result<Vec<(String, String)>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        if !program_resume::supported() {
            return Ok(Vec::new());
        }
        let keep: Vec<String> = keep.into_iter().filter(|k| term_link::is_link_id(k) || program_resume::is_panel_key(k)).collect();
        Ok(resume_store(&user_home()?).restore(&keep))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// This computer's name (empty when the system gives none), asked once when the page starts: the page uses it only to
/// accept a terminal's OSC 7 folder from this computer.
#[tauri::command]
fn host_name() -> String {
    this_host::name()
}

/// Keystrokes (and pastes) from the terminal view into session `id`. Not `async`: Tauri runs a plain command on the
/// main thread in the order the page called it, so two writes in flight to one terminal reach its queue in that order
/// (an async one runs on a pool, where a later write can overtake an earlier one).
#[tauri::command]
fn session_write(shell: State<'_, Shell>, id: u32, data: String) -> Result<(), String> {
    shell.sessions.write(id, data.as_bytes())
}

/// The terminal view has drawn `bytes` more of session `id`'s output. The session's reader stops reading its
/// program while the page is behind and reads again as this credit comes back (`FLOW_HIGH` / `FLOW_LOW` in
/// sessions.rs). Two numbers only; nothing is read or written.
#[tauri::command]
async fn session_ack(shell: State<'_, Shell>, id: u32, bytes: u64) -> Result<(), String> {
    shell.sessions.ack(id, bytes);
    Ok(())
}

#[tauri::command]
async fn session_resize(shell: State<'_, Shell>, id: u32, cols: u16, rows: u16) -> Result<(), String> {
    shell.sessions.resize(id, cols, rows)
}

/// Stop the session's program and forget the session.
#[tauri::command]
async fn session_close(shell: State<'_, Shell>, id: u32) -> Result<(), String> {
    shell.sessions.close(id);
    Ok(())
}

/// Stop every session. `main.tsx` calls this once per page load, before any UI renders, so a reloaded
/// window leaves nothing running unseen.
#[tauri::command]
async fn session_close_all(shell: State<'_, Shell>) -> Result<(), String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || sessions.close_all()).await.map_err(|e| e.to_string())
}

/// Start allow-listed agent `agent` in folder `cwd` as a chat: its structured mode (the fixed arguments in
/// the allow-list), with events for the chat view on `on_event` and, once, `{event:"exit", code, error}`.
/// Only an agent id, a folder, optionally a Claude Code session id or Codex thread id, optionally the account a
/// restarted session ran with, and the SESSIONS id (`s<digits>`, whose attachment folder a Claude Code chat may
/// read) cross from the UI.
#[tauri::command]
async fn chat_start(shell: State<'_, Shell>, agent: String, cwd: String, resume: Option<String>, account: Option<String>, session: Option<String>, on_event: Channel<serde_json::Value>) -> Result<u32, String> {
    let chats = shell.chats.clone();
    tauri::async_runtime::spawn_blocking(move || {
        // The same account as a terminal session of this agent: its home variable, or nothing ("This computer").
        let account_env = user_home().map(|h| accounts::session_env_for(&h, &agent, account.as_deref())).unwrap_or_default();
        // Claude Code: the session's attachment folder (`s<digits>` under ~/.omher/session-files), made now so its
        // copies are readable without a card; no folder (a bad id, a link) only means a card per read
        let files = match (agent.as_str(), session.as_deref()) {
            ("claude", Some(s)) => user_home().and_then(|h| session_files::session_dir(&h, s)).ok(),
            _ => None,
        };
        chats.start_agent(&agent, std::path::Path::new(&cwd), resume.as_deref(), &account_env, files.as_deref(), move |out| {
            let _ = on_event.send(match out {
                ChatOut::Event(e) => e,
                ChatOut::Exit(code, error) => serde_json::json!({"event": "exit", "code": code, "error": error}),
            });
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

/// What the person did in chat `id`: `{kind:"send", text, images, id}`, `{kind:"interrupt"}`,
/// `{kind:"approve", request_id, choice}`, `{kind:"clarify", request_id, answer}`, `{kind:"model", model}`,
/// `{kind:"mode", mode}` (one of `agent_chat::modes_for`), `{kind:"effort", effort}`.
#[tauri::command]
async fn chat_input(shell: State<'_, Shell>, id: u32, input: agent_chat::Input) -> Result<(), String> {
    let chats = shell.chats.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let mut input = input;
        // attached pictures: only files omher saved under its own session folder are read
        input.resolve(&user_home()?)?;
        chats.input(id, input)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Save one file the person attached in SESSIONS chat (or dropped on its terminal) `x-session` as
/// `~/.omher/session-files/<session>/<n>-<name>` and return that path. The body is the file's bytes; the name
/// comes percent-encoded in `x-name`. Nothing else is written.
#[tauri::command]
async fn session_file_save(request: tauri::ipc::Request<'_>) -> Result<String, String> {
    let header = |k: &str| request.headers().get(k).and_then(|v| v.to_str().ok()).map(str::to_string).unwrap_or_default();
    let (session, name) = (header("x-session"), session_files::percent_decode(&header("x-name")));
    let tauri::ipc::InvokeBody::Raw(data) = request.body() else { return Err("expected the file's bytes".into()) };
    let data = data.clone();
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || session_files::save(&home, &session, &name, &data).map(|p| p.to_string_lossy().into_owned()))
        .await
        .map_err(|e| e.to_string())?
}

/// The bytes of a file saved by `session_file_save` (a sent bubble's picture after omher restarted). Any other
/// path is refused.
#[tauri::command]
async fn session_file_read(path: String) -> Result<tauri::ipc::Response, String> {
    let home = user_home()?;
    let real = session_files::check(&home, &path)?;
    let bytes = tauri::async_runtime::spawn_blocking(move || std::fs::read(real)).await.map_err(|e| e.to_string())?.map_err(|e| e.to_string())?;
    Ok(tauri::ipc::Response::new(bytes))
}

/// Tasks: whether `source`'s CLI (`gh` / `glab`) is on this computer and signed in, by `auth status`'s exit code
/// only (rule 33). `fresh` asks again instead of the last minute's answer.
#[tauri::command]
async fn tasks_status(tasks: State<'_, Arc<tasks::Tasks>>, source: String, fresh: Option<bool>) -> Result<tasks::Status, String> {
    let src = tasks::Source::parse(&source)?;
    let t = Arc::clone(&tasks);
    tauri::async_runtime::spawn_blocking(move || t.status(src, fresh.unwrap_or(false))).await.map_err(|e| e.to_string())
}

/// Tasks: one page of open issues or pull / merge requests of `repo`, through the person's own CLI with a fixed,
/// read-only argv (rule 33). The page sends only these words and numbers.
/// `account` (GitHub only): a GitHub account chosen in omher (`<login>@<host>`, a github.com one: `Me::repo_list`),
/// read as through gh_me.rs; none: gh's own active account.
#[tauri::command]
async fn tasks_list(
    tasks: State<'_, Arc<tasks::Tasks>>,
    me: State<'_, Arc<gh_me::Me>>,
    source: String,
    repo: String,
    kind: String,
    filter: String,
    page: u32,
    account: Option<String>,
) -> Result<tasks::Page, String> {
    let (src, kind, filter) = (tasks::Source::parse(&source)?, tasks::Kind::parse(&kind)?, tasks::Filter::parse(&filter)?);
    let (t, m) = (Arc::clone(&tasks), Arc::clone(&me));
    tauri::async_runtime::spawn_blocking(move || match account.filter(|_| src == tasks::Source::Github) {
        Some(acc) => m.repo_list(&t, kind, &repo, filter, page, &acc),
        None => t.list(src, kind, &repo, filter, page),
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Tasks: one item's description, comments and checks, read-only (rule 33). `account`: a chosen account, on any
/// host it is on (a "나" row read as a GitHub Enterprise account is read there: `Me::view`).
#[tauri::command]
async fn tasks_view(
    tasks: State<'_, Arc<tasks::Tasks>>,
    me: State<'_, Arc<gh_me::Me>>,
    source: String,
    repo: String,
    kind: String,
    number: u64,
    account: Option<String>,
) -> Result<tasks::Detail, String> {
    let (src, kind) = (tasks::Source::parse(&source)?, tasks::Kind::parse(&kind)?);
    let (t, m) = (Arc::clone(&tasks), Arc::clone(&me));
    tauri::async_runtime::spawn_blocking(move || match account.filter(|_| src == tasks::Source::Github) {
        Some(acc) => m.view(&t, kind, &repo, number, &acc),
        None => t.view(src, kind, &repo, number),
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Settings › Accounts › GitHub and Tasks › 나: the GitHub accounts gh is signed in to, from `gh auth status --json
/// hosts` (host, login, active, state and scopes only; rules 18 and 33). `fresh` asks again.
#[tauri::command]
async fn gh_accounts(me: State<'_, Arc<gh_me::Me>>, fresh: Option<bool>) -> Result<gh_me::GhAccounts, String> {
    let m = Arc::clone(&me);
    tauri::async_runtime::spawn_blocking(move || m.accounts(fresh.unwrap_or(false))).await.map_err(|e| e.to_string())
}

/// Tasks › 나: one page of `section` (`review`, `authored`, `assigned`, `mentions`) across every repository, as GitHub
/// account `account` (rule 33). The page sends only these words and the page number; the argv is gh_me.rs's own.
#[tauri::command]
async fn tasks_me(me: State<'_, Arc<gh_me::Me>>, account: String, section: String, page: u32, fresh: Option<bool>) -> Result<gh_me::MePage, gh_me::MeError> {
    let sec = gh_me::Section::parse(&section).map_err(|e| gh_me::MeError::new("other", e))?;
    let m = Arc::clone(&me);
    tauri::async_runtime::spawn_blocking(move || m.list(&account, sec, page, fresh.unwrap_or(false))).await.map_err(|e| gh_me::MeError::new("other", e.to_string()))?
}

/// Tasks › GitHub (the dashboard): one pinned repository's open pull requests (and which ask for my review), recent
/// workflow runs, releases, default branch CI and commits since the latest release, as GitHub account `account` (rule
/// 51). The page sends only the account id and the repository; every argv is gh_dash.rs's own.
#[tauri::command]
async fn gh_dash(me: State<'_, Arc<gh_me::Me>>, account: String, repo: String, fresh: Option<bool>) -> Result<gh_dash::DashRepo, gh_me::MeError> {
    let m = Arc::clone(&me);
    tauri::async_runtime::spawn_blocking(move || gh_dash::read(&m, &account, &repo, fresh.unwrap_or(false))).await.map_err(|e| gh_me::MeError::new("other", e.to_string()))?
}

/// Settings › Accounts › GitHub: gh's own sign-in for one more account in a terminal-panel tab (`gh auth login`, or
/// `--hostname <host>` for GitHub Enterprise; rule 18). The page sends only the host (checked) and a size.
#[tauri::command]
async fn gh_login_start(
    shell: State<'_, Shell>,
    host: Option<String>,
    cols: u16,
    rows: u16,
    on_data: Channel<InvokeResponseBody>,
    on_exit: Channel<Option<u32>>,
) -> Result<ShellStarted, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let home = user_home()?;
        let args = gh_me::login_argv(host.as_deref())?;
        let gh = tasks::find("gh").ok_or("gh is not installed")?;
        let id = sessions.start_gh_login(&gh, args, &home, cols, rows, move |ev| match ev {
            Output::Data(b) => {
                let _ = on_data.send(InvokeResponseBody::Raw(b));
            }
            Output::Exit(code) => {
                let _ = on_exit.send(code);
            }
        })?;
        Ok(ShellStarted { id, cwd: home.to_string_lossy().into_owned(), missing: None, resume_line: None, resume_program: None })
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Tasks: the GitHub / GitLab repository folder `cwd` is in, from its `.git/config` (no program runs); null when none.
#[tauri::command]
async fn tasks_remote(cwd: String) -> Result<Option<tasks::Remote>, String> {
    Ok(tasks::folder_remote(std::path::Path::new(&cwd)))
}

/// The git branch of a session's folder, from its `.git/HEAD` only (no program runs); "" outside a repository.
#[tauri::command]
async fn session_branch(cwd: String) -> Result<String, String> {
    Ok(git_branch::branch(std::path::Path::new(&cwd)))
}

/// Remove session `session`'s saved files (it was closed).
#[tauri::command]
async fn session_files_remove(session: String) -> Result<(), String> {
    session_files::remove(&user_home()?, &session)
}

/// Remove the saved files of every session not in `keep` (omher started; the others are gone).
#[tauri::command]
async fn session_files_prune(keep: Vec<String>) -> Result<(), String> {
    session_files::prune(&user_home()?, &keep)
}

/// Keep what terminal `key` (a SESSIONS id or `panel-<n>`) shows, for after a restart:
/// `~/.omher/term-history/<key>.txt`, owner-only, its newest 2000 lines / 1 MB (`term_history`). `since`: when history
/// was last turned on in the page (ms); a write from before the last clear is refused.
#[tauri::command]
async fn term_history_save(key: String, text: String, since: f64) -> Result<(), String> {
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || term_history::save(&home, &key, &text, since)).await.map_err(|e| e.to_string())?
}

/// What terminal `key` showed before omher restarted, and when it was kept (seconds); null when nothing was.
#[tauri::command]
async fn term_history_read(key: String) -> Result<Option<(String, f64)>, String> {
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || term_history::read(&home, &key)).await.map_err(|e| e.to_string())?
}

/// Remove terminal `key`'s kept text (it was closed).
#[tauri::command]
async fn term_history_remove(key: String) -> Result<(), String> {
    term_history::remove(&user_home()?, &key)
}

/// Remove the kept text of every terminal not in `keep` (omher started; the others are gone).
#[tauri::command]
async fn term_history_prune(keep: Vec<String>) -> Result<(), String> {
    term_history::prune(&user_home()?, &keep)
}

/// Remove every terminal's kept text (Settings › Terminal turned history off).
#[tauri::command]
async fn term_history_clear() -> Result<(), String> {
    term_history::clear(&user_home()?)
}

/// Settings › Terminal › Import from… (macOS): which of iTerm2 / Apple Terminal have a prefs file to read.
#[tauri::command]
async fn term_import_list() -> Result<Vec<&'static str>, String> {
    Ok(term_import::list(&user_home()?))
}

/// The profiles (names, colours, font) of `app` (`iterm2` | `terminal`), read once from its fixed prefs file.
#[tauri::command]
async fn term_import_read(app: String) -> Result<Vec<term_import::Profile>, String> {
    let app = term_import::App::parse(&app).ok_or("unknown app")?;
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || term_import::read(&home, app)).await.map_err(|e| e.to_string())?
}

/// A TERMINALS session's status file for bots holding its link (`~/.omher/terminals/<link>.json`, owner-only) and its
/// inbox folder (`term_share`). `status`: what the page shows of it (title, CLI, folder, state, last line).
#[tauri::command]
async fn term_share_write(link: String, status: term_share::Status) -> Result<(), String> {
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || term_share::write(&home, &link, &status)).await.map_err(|e| e.to_string())?
}

/// Remove session `link`'s status file and inbox (it was closed).
#[tauri::command]
async fn term_share_remove(link: String) -> Result<(), String> {
    term_share::remove(&user_home()?, &link)
}

/// Remove the status files of every session not in `keep` (omher started; the others are gone).
#[tauri::command]
async fn term_share_prune(keep: Vec<String>) -> Result<(), String> {
    term_share::prune(&user_home()?, &keep)
}

/// Bots' requests to type into sessions `links`, each inbox file taken once (removed); refused files are removed
/// unread. The page shows each as a card: nothing is typed here.
#[tauri::command]
async fn term_share_take(links: Vec<String>) -> Result<Vec<term_share::Request>, String> {
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || term_share::take(&home, &links).0).await.map_err(|e| e.to_string())
}

/// Stop the chat's program and forget the session.
#[tauri::command]
async fn chat_close(shell: State<'_, Shell>, id: u32) -> Result<(), String> {
    shell.chats.close(id);
    Ok(())
}

/// Stop every chat (the UI calls this when it loads, like `session_close_all`).
#[tauri::command]
async fn chat_close_all(shell: State<'_, Shell>) -> Result<(), String> {
    let chats = shell.chats.clone();
    tauri::async_runtime::spawn_blocking(move || chats.close_all()).await.map_err(|e| e.to_string())
}

/// Open a file the bot sent, with the system's default app, or show it in Finder / Explorer
/// (`reveal: true`). Only a file the bridge just served through `media.read` (the bot named it in a
/// `MEDIA:` line) may be opened; any other path is refused.
#[tauri::command]
async fn open_media(shell: State<'_, Shell>, path: String, reveal: Option<bool>) -> Result<(), String> {
    let path = media_target(&path, |p| shell.bridge.served_media(p))?;
    // the system opener starts a program (`open`, the file's app, Explorer): not while omher quits (session_end.rs)
    session_end::may_start()?;
    if reveal.unwrap_or(false) {
        tauri_plugin_opener::reveal_item_in_dir(&path).map_err(|e| e.to_string())
    } else {
        #[cfg(target_os = "linux")]
        {
            appimage::open(&path.to_string_lossy())
        }
        #[cfg(not(target_os = "linux"))]
        {
            tauri_plugin_opener::open_path(&path, None::<&str>).map_err(|e| e.to_string())
        }
    }
}

/// The path to open, when `served` knows it and it is still a plain file.
pub(crate) fn media_target<S: Fn(&str) -> bool>(path: &str, served: S) -> Result<PathBuf, String> {
    let p = PathBuf::from(path);
    if path.is_empty() || !p.is_absolute() || !served(path) || !p.is_file() {
        return Err("not a file this bot sent".into());
    }
    Ok(p)
}

/// Settings › Providers "Add key": open the system terminal running exactly
/// `hermes [-p <bot>] auth add <provider> --type api-key` (rule 23). Hermes asks for the key there and stores it; omher
/// takes only the provider id (checked by `hermes_auth::valid_provider`) and optional bot id (`hermes_auth::valid_bot`),
/// and never sees the key.
#[tauri::command]
async fn open_hermes_auth(shell: State<'_, Shell>, provider: String, bot: Option<String>) -> Result<(), String> {
    refuse_local_hermes_in_remote(&shell.remote)?;
    tauri::async_runtime::spawn_blocking(move || hermes_auth::open(hermes_auth::Form::ApiKey, &provider, bot.as_deref())).await.map_err(|e| e.to_string())?
}

/// The chat's connect block: open the person's own system terminal running exactly `hermes [-p <bot>] auth add <id>` (rule
/// 23), Hermes' own sign-in for that provider. Only `openai-codex` and `nous` pass
/// (`hermes_auth::SIGN_IN`); omher never sees what the person types there.
#[tauri::command]
async fn open_hermes_sign_in(shell: State<'_, Shell>, provider: String, bot: Option<String>) -> Result<(), String> {
    refuse_local_hermes_in_remote(&shell.remote)?;
    tauri::async_runtime::spawn_blocking(move || hermes_auth::open(hermes_auth::Form::SignIn, &provider, bot.as_deref())).await.map_err(|e| e.to_string())?
}

/// New bot's Connect (Slack, Discord or Telegram): open the person's own system terminal running exactly
/// `hermes -p <bot> gateway setup` (rules 23 and 44), Hermes' own messaging setup for that bot. Only a bot id that
/// passes Hermes' profile id rule (`hermes_auth::valid_bot`) crosses from the page; omher never sees the token.
#[tauri::command]
async fn open_hermes_gateway_setup(shell: State<'_, Shell>, bot: String) -> Result<(), String> {
    refuse_local_hermes_in_remote(&shell.remote)?;
    tauri::async_runtime::spawn_blocking(move || hermes_auth::open(hermes_auth::Form::GatewaySetup, &bot, None)).await.map_err(|e| e.to_string())?
}

/// A SESSIONS row's "Reveal": show the session's folder in the file manager (rule 30). Only an absolute path to a
/// folder that exists crosses from the page.
#[tauri::command]
async fn session_reveal(cwd: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || folder_open::reveal(&cwd)).await.map_err(|e| e.to_string())?
}

/// A SESSIONS row's "Open in Terminal": the person's own system terminal, in the session's folder, running their
/// shell with nothing typed into it (rule 30).
#[tauri::command]
async fn session_open_terminal(cwd: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || folder_open::open_terminal(&cwd)).await.map_err(|e| e.to_string())?
}

/// The home a session of `agent` reads its conversations from: the account it ran with (`account`), else the account
/// picked for new sessions, else the CLI's own (rule 30). An `account` whose folder is gone is an error, not another
/// home: its conversation is not known to be missing, only out of reach.
fn past_home(agent: &str, account: Option<&str>) -> Result<PathBuf, String> {
    past_home_in(&user_home()?, agent, account, &|k| std::env::var(k).ok())
}

/// [`past_home`] for the user's home `home` and environment `var`.
fn past_home_in(home: &std::path::Path, agent: &str, account: Option<&str>, var: &dyn Fn(&str) -> Option<String>) -> Result<PathBuf, String> {
    if !past_chats::lists(agent) {
        return Err(format!("{agent} conversations are not listed"));
    }
    if let (Some(id), Some(cli)) = (account.filter(|a| *a != "default"), accounts::session_cli(agent)) {
        if !accounts::account_dir(home, cli, id).map(|d| d.is_dir() && !d.is_symlink()).unwrap_or(false) {
            return Err("its account folder is gone".into());
        }
    }
    let env = accounts::session_env_for(home, agent, account);
    past_chats::cli_home(home, agent, &env, var).ok_or_else(|| "no home".to_string())
}

/// The conversation the Codex in the foreground of TERMINALS session `id` holds open, for the session to continue
/// after a restart (rule 11): only the id, checked as a UUID, from a rollout path inside the session's Codex home
/// (rule 30's checks). The page sends only the session id.
#[tauri::command]
async fn codex_conversation(shell: State<'_, Shell>, id: u32) -> Result<Option<String>, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || Ok(sessions.codex_conversation(id, &user_home()?).filter(|c| sessions::is_uuid(c))))
        .await
        .map_err(|e| e.to_string())?
}

/// The conversation the Antigravity CLI in the foreground of TERMINALS session `id` holds open (a TERMINALS `agy` row
/// or a Shell row with `agy` in front), for the session to continue it after a restart (rule 11, rule 50): only the
/// id, checked as a UUID, from the presence lock or conversation file path its own Antigravity process holds open in
/// the user's home (`fg::agy_conversation`). The page sends only the session id.
#[tauri::command]
async fn agy_conversation(shell: State<'_, Shell>, id: u32) -> Result<Option<String>, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || Ok(sessions.agy_conversation(id, &user_home()?).filter(|c| sessions::is_uuid(c))))
        .await
        .map_err(|e| e.to_string())?
}

/// Whether the shell of terminal session `id` is itself in its foreground now (a fresh look, [`sessions::Sessions::shell_in_front`]):
/// a Shell row's restore line and a bot's prompt are typed only then (rule 11). The page sends only the session id;
/// only true, false or null (it cannot be told) comes back.
#[tauri::command]
async fn session_shell_in_front(shell: State<'_, Shell>, id: u32) -> Result<Option<bool>, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || sessions.shell_in_front(id)).await.map_err(|e| e.to_string())
}

/// Whether path `path`, as terminal session `id` printed it with its shell in folder `cwd`, is a file link now, and
/// what a click would do (`open`, `folder`, `reveal`), or null (rule 60: only for the path the person hovers; only
/// its metadata is read).
#[tauri::command]
async fn term_path_probe(webview: tauri::Webview, shell: State<'_, Shell>, id: u32, path: String, cwd: Option<String>) -> Result<Option<file_links::Act>, String> {
    let sessions = shell.sessions.clone();
    let phone = remote_web::is_phone_webview(webview.label());
    tauri::async_runtime::spawn_blocking(move || file_links::probe_for(&sessions, id, &path, cwd.as_deref(), phone)).await.map_err(|e| e.to_string())
}

/// The person's Cmd/Ctrl+click on a file link (rule 60): every check again, then a regular file opens with its default
/// program and a folder or a file that could run is only shown in the file manager.
#[tauri::command]
async fn term_path_open(shell: State<'_, Shell>, id: u32, path: String, cwd: Option<String>) -> Result<file_links::Act, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || file_links::open_link(&sessions, id, &path, cwd.as_deref())).await.map_err(|e| e.to_string())?
}

/// Remote web mode terminal file download: reads an allow-listed regular file printed in terminal session `id`,
/// guarded by `remote_web::is_on()`, `file_links::resolve_openable`, `O_NOFOLLOW`, and a 25 MiB cap.
#[tauri::command]
async fn term_path_read(shell: State<'_, Shell>, id: u32, path: String, cwd: Option<String>) -> Result<file_download::DownloadedFile, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || file_download::read_link(&sessions, id, &path, cwd.as_deref()))
        .await
        .map_err(|e| e.to_string())?
}

/// Save downloaded attachment bytes through the system Save dialog under a sanitized filename (BOUNDARY rule 87).
/// The body is the file's bytes; the suggested name comes percent-encoded in `x-name`. The page never names a path.
/// Returns `Ok(true)` when saved, `Ok(false)` when cancelled, and `Err(...)` when the payload or write fails.
#[tauri::command]
async fn save_download(window: tauri::Window, request: tauri::ipc::Request<'_>) -> Result<bool, String> {
    use tauri_plugin_dialog::DialogExt;
    let raw_name = request
        .headers()
        .get("x-name")
        .and_then(|v| v.to_str().ok())
        .map(session_files::percent_decode)
        .unwrap_or_default();
    let safe_name = session_files::safe_name(&raw_name);
    let tauri::ipc::InvokeBody::Raw(data) = request.body() else {
        return Err("expected the file's bytes".into());
    };
    if data.is_empty() {
        return Err("file is empty".into());
    }
    if (data.len() as u64) > file_download::MAX_BYTES {
        return Err(format!("file is larger than {} MiB", file_download::MAX_BYTES / (1024 * 1024)));
    }
    let data = data.clone();
    let mut dialog = window.dialog().file().set_parent(&window).set_file_name(&safe_name);
    if let Some(dir) = window.app_handle().path().download_dir().ok().filter(|p| p.is_dir()) {
        dialog = dialog.set_directory(dir);
    }
    tauri::async_runtime::spawn_blocking(move || match dialog.blocking_save_file() {
        None => Ok(false),
        Some(file) => {
            let dest = file.into_path().map_err(|_| "unsupported save destination".to_string())?;
            file_download::save_bytes_to_path(&dest, &data)?;
            Ok(true)
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Read an allow-listed local media file (image, animated GIF, or video) referenced in terminal session `id`, after
/// repeating the local-only foreground and trusted-folder checks, bounded size cap, and magic-header verification.
#[tauri::command]
async fn term_media_read(webview: tauri::Webview, shell: State<'_, Shell>, id: u32, path: String, cwd: Option<String>) -> Result<tauri::ipc::Response, String> {
    let sessions = shell.sessions.clone();
    let phone = remote_web::is_phone_webview(webview.label());
    let bytes = tauri::async_runtime::spawn_blocking(move || term_media::read_for_terminal_mode(&sessions, id, &path, cwd.as_deref(), phone))
        .await
        .map_err(|e| e.to_string())??;
    Ok(tauri::ipc::Response::new(bytes))
}

/// The conversation the Claude Code in the foreground of TERMINALS Shell session `id` runs, for the row to continue it
/// after a restart (rule 11): only the id, checked as a UUID, from Claude Code's own record of that running process
/// (`<claude home>/sessions/<pid>.json`, `fg::claude_session_id`). The page sends only the session id.
#[tauri::command]
async fn claude_conversation(shell: State<'_, Shell>, id: u32) -> Result<Option<String>, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || Ok(sessions.claude_conversation(id, &user_home()?).filter(|c| sessions::is_uuid(c))))
        .await
        .map_err(|e| e.to_string())?
}

/// What the Claude Code or Codex in front of each asked TERMINALS row is doing, from the CLI's own words (rule 58):
/// Claude Code's list of its sessions (`claude agents --json`, at most once per Claude home per 4 s) and the tail of
/// the row's own conversation file, both in the home of the account that row's session runs with. The page sends
/// only pty ids, the CLI's name, the conversation id it holds and whether the list may be asked; a status word, a
/// wait kind, the turn's state, an error's kind and text (120 characters), a question flag, a model name and the
/// file's mtime come back.
#[tauri::command]
async fn agent_state(shell: State<'_, Shell>, asks: Vec<agent_state::Ask>) -> Result<Vec<agent_state::Facts>, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let home = user_home()?;
        let mut out = agent_state::facts(&asks, &|a| sessions.agent_seen(a.pty, &a.agent, &home));
        for f in &mut out {
            agent_state::apply_osc7501(f, sessions.osc7501_state(f.pty));
        }
        Ok(out)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Local persistent PTY daemon status (`~/.omher/daemon.sock`, opt-in state, session count).
#[tauri::command]
async fn daemon_status() -> Result<daemon::DaemonStatus, String> {
    tauri::async_runtime::spawn_blocking(move || Ok(daemon::status(&user_home()?, None)))
        .await
        .map_err(|e| e.to_string())?
}

/// List surviving sessions held by the local persistent PTY daemon (empty if the daemon is not running).
#[tauri::command]
async fn daemon_list() -> Result<Vec<daemon::DaemonSessionInfo>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let sock = daemon::default_socket_path(&user_home()?);
        Ok(daemon::list(&sock).unwrap_or_default())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Ensure the local persistent PTY daemon is running (detached) and return its status.
/// Refuses unless opt-in is enabled in `~/.omher/agent-cli.json`.
#[tauri::command]
async fn daemon_ensure() -> Result<daemon::DaemonStatus, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let home = user_home()?;
        if !daemon::is_agent_cli_enabled_in_file(&home) {
            return Err("local PTY daemon is disabled (opt-in off)".into());
        }
        let sock = daemon::default_socket_path(&home);
        daemon::ensure_running(&sock, Some(&home))?;
        Ok(daemon::status(&home, Some(&sock)))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Read the opt-in state of the local persistent PTY daemon (`~/.omher/agent-cli.json`, default OFF).
#[tauri::command]
async fn get_agent_cli_enabled() -> Result<bool, String> {
    tauri::async_runtime::spawn_blocking(move || Ok(daemon::is_agent_cli_enabled_in_file(&user_home()?)))
        .await
        .map_err(|e| e.to_string())?
}

/// Write the opt-in toggle (`~/.omher/agent-cli.json`, mode 0600) from Settings › Terminal.
/// When disabled, also shuts down any running local daemon (best-effort).
#[tauri::command]
async fn set_agent_cli_enabled(enabled: bool) -> Result<bool, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let home = user_home()?;
        let res = daemon::set_agent_cli_enabled(&home, enabled)?;
        if !enabled {
            let sock = daemon::default_socket_path(&home);
            let _ = daemon::shutdown(&sock);
        }
        Ok(res)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// The TCP ports the processes of each asked TERMINALS row's terminal listen on (rule 61): the page sends only the pty
/// ids of the rows it draws, and gets back per row only each port, whether other computers can reach it and the
/// program's base name. The system's own `lsof` / `ss` / `netstat` runs only when those terminals' processes changed
/// (ports.rs); each socket is kept only when its process is in that row's tree.
#[tauri::command]
async fn term_ports(shell: State<'_, Shell>, ptys: Vec<u32>) -> Result<Vec<ports::RowPorts>, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || Ok(ports::rows(&ptys, &|p| sessions.program_pid(p).map(fg::session_tree))))
        .await
        .map_err(|e| e.to_string())?
}

/// Stop the program of TERMINALS row `pty` that holds `port` under the name `name`, after the person confirmed it
/// (rule 61): the shell reads the row's tree and the listening sockets again and signals only the one process that
/// is in that tree, holds that port now and has that name; `gone` when none does, and nothing is sent then.
#[tauri::command]
async fn term_port_stop(shell: State<'_, Shell>, pty: u32, port: u16, name: String) -> Result<ports::Stop, String> {
    let sessions = shell.sessions.clone();
    tauri::async_runtime::spawn_blocking(move || ports::stop(pty, port, &name, &|p| sessions.program_pid(p).map(fg::walked_tree)))
        .await
        .map_err(|e| e.to_string())?
}

/// Safely create a linked Git worktree for `repo_root` on a new `branch` inside sibling folder `folder_name`.
#[tauri::command]
async fn worktree_create(shell: State<'_, Shell>, repo_root: String, branch: String, folder_name: String) -> Result<worktrees::CreatedWorktree, String> {
    if shell.remote.active() {
        return Err("worktree is on another computer".into());
    }
    tauri::async_runtime::spawn_blocking(move || worktrees::create(std::path::Path::new(&repo_root), &branch, &folder_name))
        .await
        .map_err(|e| e.to_string())?
}

/// Safely remove a linked Git worktree after confirmation, refusing dirty trees, the main repo root, symlinks,
/// and any worktree actively occupied by a running session's root or live `/proc/<pid>/cwd`.
#[tauri::command]
async fn worktree_remove(shell: State<'_, Shell>, repo_root: String, worktree_path: String, confirm: bool, branch: String, head: String) -> Result<(), String> {
    let sessions = shell.sessions.clone();
    let remote = shell.remote.clone();
    if remote.active() {
        return Err("worktree is on another computer".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        worktrees::remove(std::path::Path::new(&repo_root), std::path::Path::new(&worktree_path), confirm, (&branch, &head), &|| {
            if remote.active() {
                return Err("worktree is on another computer".into());
            }
            sessions.active_roots_and_cwds()
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Whether the file of a TERMINALS Claude Code or Codex session's own conversation `id` exists, asked before the
/// session continues it (rule 30): `exists`, `absent`, or `unknown`, in the home of the account it runs with
/// (`account`). Only names are looked at. An account whose folder is gone, or a home that cannot be read, is
/// `unknown`: the conversation is out of reach, not known to be missing.
#[tauri::command]
async fn conversation_state(agent: String, id: String, account: Option<String>) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        if !past_chats::lists(&agent) {
            return Err(format!("{agent} conversations are not listed"));
        }
        match past_home(&agent, account.as_deref()) {
            Ok(home) => past_chats::conversation_state(&home, &agent, &id).map(str::to_string),
            Err(_) => Ok("unknown".to_string()),
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

/// How many asks wait on the person, on the Dock icon (macOS) or the launcher entry (Linux desktops that show
/// counts); Windows has no count, so its taskbar button gets a small amber dot. 0 clears it.
#[tauri::command]
async fn asks_badge(window: tauri::Window, count: u32) -> Result<(), String> {
    #[cfg(windows)]
    {
        let icon = if count > 0 {
            let (rgba, n) = folder_open::overlay_dot();
            Some(tauri::image::Image::new_owned(rgba, n, n))
        } else {
            None
        };
        window.set_overlay_icon(icon).map_err(|e| e.to_string())
    }
    #[cfg(not(windows))]
    {
        window.set_badge_count(if count > 0 { Some(i64::from(count)) } else { None }).map_err(|e| e.to_string())
    }
}

/// How many bots work and asks wait, on the tray: the tooltip (`tooltip`, in the page's language) and, on macOS, the
/// working count beside the tray icon. The Dock / taskbar count stays `asks_badge`'s. No tray: nothing happens.
#[tauri::command]
fn tray_status(app: AppHandle, working: u32, needs: u32, tooltip: Option<String>) {
    let _ = needs;
    if let Some(t) = app.try_state::<tray::TrayMenu<tauri::Wry>>() {
        t.status(working, tooltip.as_deref().unwrap_or(""));
    }
}

/// Close the window: the page's answer to Close Window (⌘W) when no split pane has the keyboard (app_menu.rs).
#[tauri::command]
fn window_close(window: tauri::Window) -> Result<(), String> {
    window.close().map_err(|e| e.to_string())
}

/// Settings › General "Keep the computer awake while agents work": the page's busy/idle edge (never one per output).
/// `now`: the setting was turned off, so an idle edge lets go at once instead of a minute later (power.rs).
#[tauri::command]
fn power_busy(power: State<'_, power::Power>, busy: bool, now: Option<bool>) {
    power.busy(busy, now.unwrap_or(false));
}

/// Settings › General "When the window closes": whether the close hides the window to the tray (the tray icon shows
/// only then), and the tray menu's labels in the page's language (tray.rs).
#[tauri::command]
fn window_prefs(app: AppHandle, hide: bool, open: Option<String>, report: Option<String>, quit: Option<String>) {
    let tray = app.try_state::<tray::TrayMenu<tauri::Wry>>();
    // no tray icon (it could not be made): the close keeps quitting, or the window could not come back
    if let Some(s) = app.try_state::<tray::TrayState>() {
        s.set_hides(hide && tray.is_some());
    }
    if let Some(t) = tray {
        // Keep the tray visible whenever the main window is hidden (e.g. `--background` login boot with close=quit)
        // so the user is never stranded with an unreachable hidden process.
        let main_hidden = app.get_window("main").is_some_and(|w| !w.is_visible().unwrap_or(true));
        t.apply(hide || main_hidden, open.as_deref().unwrap_or(""), report.as_deref().unwrap_or(""), quit.as_deref().unwrap_or(""));
    }
}

/// Settings › General "Start at login" (BOUNDARY rule 91): pure file-based autostart entry (`autostart.rs`).
#[tauri::command]
fn autostart_get() -> Result<autostart::AutostartState, String> {
    let home = user_home().map_err(|e| e.to_string())?;
    Ok(autostart::get_state(&home))
}

#[tauri::command]
fn autostart_set(enabled: bool) -> Result<autostart::AutostartState, String> {
    let home = user_home().map_err(|e| e.to_string())?;
    autostart::set_state(&home, enabled)
}

/// The remote machines (`~/.omher/peers.json`, checked on read) and each link's state.
#[tauri::command]
async fn peers_list(shell: State<'_, Shell>) -> Result<Vec<peers::PeerStatus>, String> {
    Ok(shell.peers.statuses())
}

/// Every link state change, as it happens (the UI attaches a connected peer to its bridge, detaches the rest).
#[tauri::command]
async fn peers_watch(shell: State<'_, Shell>, on_event: Channel<peers::PeerStatus>) -> Result<(), String> {
    shell.peers.watch(Arc::new(move |st| {
        let _ = on_event.send(st);
    }));
    Ok(())
}

/// Remote-only mode (rule 47) runs no peer links, so the commands that would start one (`peers_check`, `peers_add`,
/// `peers_retry`) refuse there, whatever the page shows. `remote_check` stays open: Change server uses it.
fn no_peer_links_in_remote_mode(remote: &remote::Remote) -> Result<(), String> {
    if remote.active() {
        return Err("remote machines are off while omher runs on a server; use this computer first".into());
    }
    Ok(())
}

/// The host field's suggestions: `Host` aliases from `~/.ssh/config` (read only, bounded, a regular file only:
/// `peers::read_ssh_config`; patterns skipped), then online Tailscale peers' MagicDNS names (rule 107: one read-only
/// `tailscale status --json`, none when Tailscale is absent or fails).
#[tauri::command]
async fn peers_hosts() -> Result<Vec<String>, String> {
    let home = user_home()?;
    tauri::async_runtime::spawn_blocking(move || {
        let config = peers::read_ssh_config(&home);
        let tailscale = tailscale::status_json()
            .map(|text| tailscale::online_peer_hosts(&text))
            .unwrap_or_default();
        peers::host_suggestions(&config, &tailscale)
    })
    .await
    .map_err(|e| e.to_string())
}

/// Check a host for the confirm card: the fixed `ssh` link comes up, and the card reads the remote's bots through
/// the returned loopback URL. Nothing is written on this computer; `peers_check_close` (or Connect) ends it.
#[tauri::command]
async fn peers_check(shell: State<'_, Shell>, host: String, port: Option<u16>, bootstrap: Option<peers::Bootstrap>) -> Result<serde_json::Value, peers::Failure> {
    no_peer_links_in_remote_mode(&shell.remote).map_err(|line| peers::Failure { kind: peers::FailKind::Bridge, line })?;
    let p = shell.peers.clone();
    tauri::async_runtime::spawn_blocking(move || p.check(&host, port, bootstrap.unwrap_or_default()))
        .await
        .map_err(|e| peers::Failure { kind: peers::FailKind::Bridge, line: e.to_string() })?
        .map(|(check, url, found)| serde_json::json!({"check": check, "url": url, "found": found}))
}

#[tauri::command]
async fn peers_check_close(shell: State<'_, Shell>, check: String) -> Result<(), String> {
    let p = shell.peers.clone();
    tauri::async_runtime::spawn_blocking(move || p.check_close(&check)).await.map_err(|e| e.to_string())
}

/// The confirm card's Connect: the one call that adds a row to `~/.omher/peers.json`.
#[tauri::command]
async fn peers_add(shell: State<'_, Shell>, label: String, host: String, port: Option<u16>, check: Option<String>, mode: Option<peers::PeerMode>, bootstrap: Option<peers::Bootstrap>) -> Result<peers::PeerStatus, String> {
    no_peer_links_in_remote_mode(&shell.remote)?;
    let p = shell.peers.clone();
    tauri::async_runtime::spawn_blocking(move || p.add(&label, &host, port, check.as_deref(), mode.unwrap_or_default(), bootstrap.unwrap_or_default())).await.map_err(|e| e.to_string())?
}

/// Settings › Remote machines' Remove: the row leaves peers.json and the link stops.
#[tauri::command]
async fn peers_remove(shell: State<'_, Shell>, id: String) -> Result<(), String> {
    let p = shell.peers.clone();
    tauri::async_runtime::spawn_blocking(move || p.remove(&id)).await.map_err(|e| e.to_string())?
}

/// A link in a peer bot's chat to a server on that computer's loopback, opened through a forward of one port after the
/// person's Open (rule 63). The page names only the computer's id and the link; the shell checks both, starts the
/// forward and opens the rewritten `http(s)://localhost:<local>/…` through the system opener. The address it opened.
#[tauri::command]
async fn forward_open(shell: State<'_, Shell>, peer: String, url: String) -> Result<String, String> {
    no_peer_links_in_remote_mode(&shell.remote)?;
    let p = shell.peers.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let to = p.forward_open(&peer, &url)?;
        if !web_link(&to) {
            return Err("not a web link".into());
        }
        system_open_url(&to)?;
        Ok(to)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// The open forwards, for Settings › Remote machines.
#[tauri::command]
async fn forward_list(shell: State<'_, Shell>) -> Result<Vec<forward::ForwardInfo>, String> {
    Ok(shell.peers.forwards.list())
}

/// Settings › Remote machines' Stop on one forward.
#[tauri::command]
async fn forward_stop(shell: State<'_, Shell>, peer: String, port: u16) -> Result<(), String> {
    let p = shell.peers.clone();
    tauri::async_runtime::spawn_blocking(move || {
        p.forwards.stop(&peer, port);
    })
    .await
    .map_err(|e| e.to_string())
}

/// Try a failed link again now.
#[tauri::command]
async fn peers_retry(shell: State<'_, Shell>, id: String) -> Result<(), String> {
    no_peer_links_in_remote_mode(&shell.remote)?;
    shell.peers.retry(&id)
}

/// Start the bridge again (the Retry button on the failed screen); in remote-only mode, the link to the server.
#[tauri::command]
async fn bridge_retry(shell: State<'_, Shell>) -> Result<(), String> {
    if !shell.remote.retry() {
        shell.bridge.start(shell.resource_dir.clone());
    }
    Ok(())
}

/// Remote-only mode's Check (the gate's connect form): the same link as `peers_check`, returned as `{check, url,
/// found}` so the gate can list the server's bots before anything is saved. `peers_check_close` closes it.
#[tauri::command]
async fn remote_check(shell: State<'_, Shell>, host: String, port: Option<u16>, bootstrap: Option<peers::Bootstrap>) -> Result<serde_json::Value, peers::Failure> {
    let p = shell.peers.clone();
    tauri::async_runtime::spawn_blocking(move || p.check(&host, port, bootstrap.unwrap_or_default()))
        .await
        .map_err(|e| peers::Failure { kind: peers::FailKind::Bridge, line: e.to_string() })?
        .map(|(check, url, found)| serde_json::json!({"check": check, "url": url, "found": found}))
}

/// The gate's Connect: the one write of `~/.omher/remote.json`. Stops the local bridge and any peer links and brings
/// the server link up now (no restart), keeping the Check's link when `check` names one for the same host.
#[tauri::command]
async fn remote_use(shell: State<'_, Shell>, label: String, host: String, port: Option<u16>, check: Option<String>, bootstrap: Option<peers::Bootstrap>) -> Result<remote::RemoteStatus, String> {
    let (bridge, peers, link) = (Arc::clone(&shell.bridge), Arc::clone(&shell.peers), Arc::clone(&shell.remote));
    tauri::async_runtime::spawn_blocking(move || {
        let mut mode = remote::RemoteMode::new(&label, &host, port)?;
        mode.bootstrap = bootstrap.unwrap_or_default();
        let home = user_home()?;
        remote::use_remote(&home, &link, &bridge, &peers, mode, check.as_deref())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Disconnect / Use this computer: deletes the mode file, stops the link, and starts the local bridge again (the
/// gate shows Install when Hermes is missing here).
#[tauri::command]
async fn remote_leave(shell: State<'_, Shell>) -> Result<remote::RemoteStatus, String> {
    let (bridge, peers, link, resource_dir) = (Arc::clone(&shell.bridge), Arc::clone(&shell.peers), Arc::clone(&shell.remote), shell.resource_dir.clone());
    tauri::async_runtime::spawn_blocking(move || remote::leave_remote(&user_home()?, &link, &bridge, &peers, resource_dir))
        .await
        .map_err(|e| e.to_string())?
}

/// `{mode: "local"}` or `{mode: "remote", host, port?, label, state, kind?, reason?, attempt?}`.
#[tauri::command]
async fn remote_status(shell: State<'_, Shell>) -> Result<remote::RemoteStatus, String> {
    Ok(shell.remote.status())
}

/// `omher --resume-exec <launch file>` (Program Resume, typed at a restored Shell row's first prompt): runs the
/// program a launch file names in place of this process, each element one argument. No app start-up happens.
pub fn resume_exec(args: &[std::ffi::OsString]) -> Option<i32> {
    program_resume::resume_exec(args, user_home().ok())
}

/// `omher --terminal-keeper` (rule 69, keep.rs): the keeper Restart to update starts to hold the TERMINALS programs
/// while omher restarts. No app start-up happens.
pub fn terminal_keeper(args: &[std::ffi::OsString]) -> Option<i32> {
    keep::keeper_main(args)
}

/// `omher --statusline-relay <account>` (a TERMINALS Claude Code's status line, `claude_usage.rs`): records the usage
/// Claude Code reports, runs the person's own status line and returns its exit code. No app start-up happens.
pub fn statusline_relay(args: &[std::ffi::OsString]) -> Option<i32> {
    if args.get(1)?.to_str()? != claude_usage::RELAY_FLAG {
        return None;
    }
    Some(claude_usage::relay_main(args))
}

/// `omher --claude-hook-relay` (a TERMINALS Claude Code's hooks, `claude_hooks.rs`, rule 66): keeps the event's name,
/// the conversation id, a permission request's tool name and the time, prints nothing and exits 0. No app start-up
/// happens.
pub fn claude_hook_relay(args: &[std::ffi::OsString]) -> Option<i32> {
    if args.get(1)?.to_str()? != claude_hooks::HOOK_FLAG {
        return None;
    }
    Some(claude_hooks::relay_main())
}

/// `omher ls | status | open <link> | theme … | --skill | help | --help` (cli.rs, rule 80): the read-only command line for
/// agents and scripts. Any other first argument is None and the app starts as before. No app start-up happens.
/// Cache `OMHER_REMOTE_RELAY` and `OMHER_REMOTE_COEXIST` before `main()` removes them from the process environment.
pub fn cache_remote_web_mode() {
    remote_web::cache();
}

pub fn cli_main(args: &[std::ffi::OsString]) -> Option<i32> {
    cli::cli_main(args)
}

pub fn run() {
    let builder = tauri::Builder::default();
    // macOS: Close Window (⌘W) asks the page first, so a split pane closes instead of the window (app_menu.rs). Other
    // systems keep no menu, as before.
    #[cfg(target_os = "macos")]
    let builder = builder.menu(|app| app_menu::build(app));
    // Windows and Linux: first, so a second launch carrying an omher:// link hands it over and quits
    #[cfg(any(target_os = "windows", target_os = "linux"))]
    let builder = builder.plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
        if let Some(w) = app.get_window("main") {
            let _ = w.unminimize();
            let _ = w.show();
            let _ = w.set_focus();
        }
    }));
    // Linux: the composer's microphone (rule 54). WebKitGTK refuses a capture request nobody answers, so the
    // microphone, and only it, is allowed (voice.rs); macOS and Windows keep their webview's own handling.
    #[cfg(target_os = "linux")]
    let builder = builder.on_permission_request(|_webview, kind| voice::microphone_only(kind));
    let app = builder
        .plugin(tauri_plugin_deep_link::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_dialog::init())
        // In-app updates: the UI checks the fixed GitHub endpoint in tauri.conf.json; updates.rs downloads and holds a
        // build signed with the key whose public half is pinned there and installs it on Restart or at Quit.
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .on_menu_event(|app, event| {
            if app_menu::is_close(event.id().as_ref()) {
                let _ = app.emit(app_menu::CLOSE_EVENT, ());
            } else if app_menu::is_check_updates(event.id().as_ref()) {
                let _ = app.emit(app_menu::CHECK_UPDATES_EVENT, ());
            } else if app_menu::is_report(event.id().as_ref()) {
                let _ = app.emit(app_menu::REPORT_EVENT, ());
            }
        })
        // the main window's frame is saved as it moves (window_state.rs), and its close first saves it, then hides
        // it while Settings › General says so (tray.rs)
        .on_window_event(|window, event| {
            window_state::window_event(window, event);
            tray::window_event(window, event);
        })
        // Only the application's own webview can reach an application command. The guest
        // has no plugin capabilities either (capabilities/default.json is scoped by webview).
        .invoke_handler(web_preview::main_only(phone_gate(tauri::generate_handler![
            web_preview::web_preview,
            bridge_url,
            bridge_status,
            bridge_retry,
            remote_check,
            remote_use,
            remote_leave,
            remote_status,
            autostart_get,
            autostart_set,
            open_external,
            install_engine,
            install_engine_command,
            account_env,
            account_clis,
            account_status,
            account_version,
            account_login_start,
            account_login_cancel,
            sessions_agents,
            custom_agents_list,
            custom_agent_preview,
            custom_agent_bot_preview,
            custom_agent_confirm,
            custom_agents_found,
            custom_agent_remove,
            session_start,
            shell_start,
            shells_available,
            drive_missing,
            rterm_start,
            rterm_end,
            rterm_probe,
            rterm_probe_host,
            move_check,
            move_send,
            session_write,
            session_ack,
            session_resize,
            session_close,
            session_close_all,
            program_resume_records,
            chat_start,
            chat_input,
            chat_close,
            session_file_save,
            session_file_read,
            session_files_remove,
            session_files_prune,
            reading_positions::reading_positions_load,
            reading_positions::reading_positions_save,
            term_history_save,
            term_history_read,
            term_history_remove,
            term_history_prune,
            term_history_clear,
            term_import_list,
            term_import_read,
            term_share_write,
            term_share_remove,
            term_share_prune,
            term_share_take,
            session_branch,
            chat_close_all,
            open_media,
            open_hermes_auth,
            open_hermes_sign_in,
            open_hermes_gateway_setup,
            session_reveal,
            session_open_terminal,
            conversation_state,
            agent_state,
            daemon_status,
            daemon_list,
            daemon_ensure,
            get_agent_cli_enabled,
            set_agent_cli_enabled,
            term_ports,
            term_port_stop,
            worktree_create,
            worktree_remove,
            preview::preview_proxy_start,
            preview::preview_proxy_stop,
            codex_conversation,
            claude_conversation,
            agy_conversation,
            session_shell_in_front,
            term_path_probe,
            term_path_open,
            term_path_read,
            save_download,
            term_media_read,
            host_name,
            asks_badge,
            tray_status,
            peers_list,
            peers_watch,
            peers_hosts,
            peers_check,
            peers_check_close,
            peers_add,
            peers_remove,
            peers_retry,
            forward_open,
            forward_list,
            forward_stop,
            tasks_status,
            tasks_list,
            tasks_view,
            tasks_remote,
            gh_accounts,
            tasks_me,
            gh_dash,
            gh_login_start,
            window_close,
            power_busy,
            window_prefs,
            term_link::term_link_take,
            kept_attach,
            disk::disk_watch,
            cpu::cpu_watch,
            hermes_auth::hermes_pool_add,
            hermes_auth::hermes_pool_reset,
            hermes_auth::hermes_pool_remove,
            updates::update_download,
            updates::update_cancel,
            updates::update_at_quit,
            updates::update_held,
            updates::update_install,
            updates::update_mode,
            report::report_system,
            updates::update_failed,
            session_end::session_end_state,
            session_end::session_end_saved,
            layout::layout_read,
            layout::layout_write,
            layout::layout_reset,
            layout::layout_write_guide,
            user_device::user_device_state,
            user_device::user_device_set_mode,
            user_device::user_device_mint_grant,
            user_device::user_device_exec,
            user_device::user_device_cancel,
            user_device::user_device_release,
            user_device::user_device_revoke_all,
            term_themes::term_themes_read,
            term_themes::term_theme_save,
            term_themes::term_theme_picture,
            term_themes::term_theme_pick_picture,
            term_themes::term_theme_put_picture,
            term_choice::term_theme_choice
        ])))
        .on_page_load(|view, payload| {
            // A reload can discard the old document before its unmount handler has run.
            if view.label() == "main" && matches!(payload.event(), tauri::webview::PageLoadEvent::Started) {
                web_preview::close_guests(view);
            }
            if view.label() == "main" && matches!(payload.event(), tauri::webview::PageLoadEvent::Finished) {
                if let Some(shell) = view.try_state::<Shell>() {
                    remote_web::tell_links(view.app_handle(), &shell.peers);
                }
            }
        })
        .setup(|app| {
            // a keeper's terminals wait for this omher (rule 69): the old omher lets go of the run lock only as it ends,
            // which can come after this start, so the lock is waited for (at most keep::LOCK_WAIT) before it is taken
            #[cfg(target_os = "macos")]
            if let Ok(home) = user_home() {
                if keep::token_waiting(&home) {
                    run_mark::wait_free(&home, keep::LOCK_WAIT);
                }
            }
            // whether the last run ended cleanly, before the window whose page is told (run_mark.rs)
            run_mark::launched(user_home().ok());
            // the TERMINALS programs a keeper held across Restart to update, taken back before the window whose page
            // attaches them (keep.rs, rule 69); only by the omher that holds the run lock
            #[cfg(target_os = "macos")]
            if run_mark::holds_lock() {
                if let Ok(home) = user_home() {
                    keep::take_back(&home);
                }
            }
            // the main window, made at the frame it was left at (tauri.conf.json does not make it: window_state.rs)
            window_state::make_main(app.handle(), user_home().ok())?;
            // Linux: WebKitGTK's media capture is off until the webview's `enable-media-stream` is on (rule 54)
            #[cfg(target_os = "linux")]
            if let Some(w) = app.get_webview_window("main") {
                voice::enable_media_stream(&w);
            }
            let bridge = Bridge::new();
            let resource_dir = app.path().resource_dir().ok();
            let manifest = if cfg!(debug_assertions) { Some(std::path::Path::new(env!("CARGO_MANIFEST_DIR"))) } else { None };
            let home = user_home().unwrap_or_default();
            let peers = peers::Peers::new(home.clone());
            if let Ok(script) = bridge::resolve_script(resource_dir.as_deref(), manifest, |p| p.is_file()) {
                peers.set_script(script);
            }
            let remote = remote::Remote::new(remote::ssh_connector(Arc::clone(&peers)));
            match remote::read_mode(&home) {
                // remote-only mode (rule 47): no local bridge, no Python, no peer links; one link to the server
                Some(mode) => {
                    bridge.stop();
                    remote.start(mode, None);
                }
                None => {
                    bridge.start(resource_dir.clone());
                    remote_web::feed_links(app.handle(), &peers);
                    peers.start_all();
                }
            }
            app.manage(Arc::new(tasks::Tasks::default()));
            // Reverse remote/Cloud agent -> local PC execution authority (rule 92, default off)
            app.manage(Arc::new(user_device::UserDevice::new(home.clone(), env!("CARGO_PKG_VERSION"))));
            let bridge_for_preview = Arc::clone(&bridge);
            let remote_for_preview = Arc::clone(&remote);
            app.manage(Arc::new(preview::PreviewProxies::with_forbidden_check(move |port| {
                bridge_for_preview.ready_port() == Some(port) || remote_for_preview.ready_port() == Some(port)
            })));
            app.manage(Arc::new(gh_me::Me::default()));
            // free space on the home folder's volume, read once a minute (disk.rs)
            app.manage(disk::Disk::start(app.handle().clone(), user_home().ok()));
            // another app keeping a CPU core busy, read every 5 s once the page turns it on (cpu.rs)
            app.manage(cpu::Cpu::start(app.handle().clone()));
            // Shape by Asking: watch ~/.omher/layout.json for live edits (layout.rs)
            app.manage(layout::LayoutWatcher::start(app.handle().clone(), user_home().ok()));
            app.manage(term_themes::Watcher::start(app.handle().clone(), user_home().ok()));
            // close = hide to the tray / menu bar, and the keep-awake assertion's worker (tray.rs, power.rs)
            app.manage(tray::TrayState::default());
            // a click on one of omher's notifications brings the window up and tells the page which note (note_click.rs)
            note_click::watch(app.handle());
            app.manage(updates::Updates::new(updates::this_mode()));
            app.manage(power::Power::start());
            let tray_ok = match tray::build(app.handle()) {
                Ok(()) => true,
                Err(e) => {
                    // no tray (a Linux desktop without one): the close quits, as before
                    app.state::<tray::TrayState>().set_hides(false);
                    eprintln!("omher: no tray icon: {e}");
                    false
                }
            };
            // Launch at login (`--background`, rule 91): start quietly in the tray when a tray icon exists.
            let launch_args: Vec<std::ffi::OsString> = std::env::args_os().collect();
            if tray_ok && autostart::launched_in_background(&launch_args) {
                if let Some(w) = app.get_window("main") {
                    let _ = w.hide();
                }
            }
            // omher://terminal/<id> links: the one omher was opened with, and each one after
            app.manage(term_link::TermLinks::default());
            {
                use tauri_plugin_deep_link::DeepLinkExt;
                // Windows and Linux: an installed build registers the scheme itself; a portable run (AppImage) does it here
                #[cfg(any(target_os = "windows", target_os = "linux"))]
                let _ = app.deep_link().register_all();
                if let Ok(Some(urls)) = app.deep_link().get_current() {
                    let urls: Vec<String> = urls.iter().map(|u| u.to_string()).collect();
                    term_link::arrived(app.handle(), &urls);
                }
                let handle = app.handle().clone();
                app.deep_link().on_open_url(move |event| {
                    let urls: Vec<String> = event.urls().iter().map(|u| u.to_string()).collect();
                    term_link::arrived(&handle, &urls);
                });
            }
            app.manage(Shell {
                bridge,
                peers,
                remote,
                resource_dir,
                installing: Arc::new(AtomicBool::new(false)),
                logins: accounts::Logins::new(),
                sessions: Sessions::new(),
                chats: ChatSessions::new(),
            });
            // Windows: the end-session query and its cancel, which Tauri does not report (session_end.rs)
            #[cfg(windows)]
            session_end::listen(app.handle().clone());
            // macOS: a logout, restart or shutdown the person asked for (session_end.rs)
            #[cfg(target_os = "macos")]
            session_end::listen();
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building omher");

    app.run(|handle, event| {
        // macOS: the Dock icon of a hidden omher shows the window again
        #[cfg(target_os = "macos")]
        if let RunEvent::Reopen { .. } = event {
            tray::show_main(handle);
        }
        // quitting saves the main window's frame once more (window_state.rs)
        if let RunEvent::ExitRequested { .. } | RunEvent::Exit = event {
            window_state::flush(handle);
        }
        // a quit: the page saves first (tray Quit) and nothing new starts from here on (session_end.rs)
        if let RunEvent::ExitRequested { code, api, .. } = &event {
            // the relaunch after Restart to update: kept terminals go to their keeper at the exit (keep.rs, rule 69)
            #[cfg(target_os = "macos")]
            if *code == Some(tauri::RESTART_EXIT_CODE) {
                keep::restart_requested();
            }
            if session_end::exit_requested(handle, *code) {
                api.prevent_exit();
            }
        }
        if let RunEvent::Exit = event {
            quit_cleanup(handle);
            // last, now that no pty and no bridge runs: the update the person chose Later for (updates.rs), and only at
            // the person's own quit, never as the operating system ends the session (session_end.rs)
            if let Some(updates) = handle.try_state::<updates::Updates>() {
                updates.install_at_quit(session_end::ended_by_os());
            }
        }
    });
}

/// What every quit does (rule 36): stop every pty, chat, sign-in, peer link and the bridge. The exit path runs it, and
/// so does Restart to update on Windows, where the updater's install ends the process inside its own call.
pub(crate) fn quit_cleanup<R: tauri::Runtime>(handle: &AppHandle<R>) {
    // nothing new starts during the teardown, on every path that ends here (session_end.rs)
    session_end::exiting();
    if let Some(power) = handle.try_state::<power::Power>() {
        power.quit();
    }
    if let Some(proxies) = handle.try_state::<Arc<preview::PreviewProxies>>() {
        proxies.stop_all();
    }
    if let Some(dev) = handle.try_state::<Arc<user_device::UserDevice>>() {
        dev.quit();
    }
    if let Some(watcher) = handle.try_state::<layout::LayoutWatcher>() {
        watcher.quit();
    }
    if let Some(watcher) = handle.try_state::<term_themes::Watcher>() {
        watcher.quit();
    }
    if let Some(shell) = handle.try_state::<Shell>() {
        // Restart to update with terminals kept (rule 69): the rows the keeper takes are not stopped; everything else
        // stops below as at every quit
        #[cfg(target_os = "macos")]
        if let Some((mut keeper, rows)) = keep::take_armed() {
            shell.sessions.hand_over(&mut keeper, &rows);
        }
        shell.sessions.close_all();
        shell.chats.close_all();
        shell.logins.cancel_all();
        shell.peers.stop_all();
        shell.remote.stop();
        shell.bridge.stop();
    }
    // the sessions are gone: so are the status files bots read
    if let Ok(home) = user_home() {
        let _ = term_share::prune(&home, &[]);
    }
    // an orderly end: the next launch restores as before, with no question (run_mark.rs)
    run_mark::ended_cleanly();
}

#[cfg(test)]
mod tests {
    use super::{allowed_external, media_target, past_home_in, LOCAL_HERMES_COMMANDS};

    /// Rule 47's shell audit: each command that resolves or runs this computer's Hermes, oh-my-hermes or Hermes' Python
    /// asks `refuse_local_hermes_in_remote` before it does anything else, and nothing else calls the local install,
    /// sign-in or Hermes look-up. (Its refusal itself: `remote::tests`.)
    #[test]
    fn every_local_hermes_command_refuses_first_in_remote_mode() {
        // a Windows checkout has CRLF line ends (setup.rs reads lib.rs the same way)
        let src = include_str!("lib.rs").replace("\r\n", "\n");
        let src = &src[..src.find("#[cfg(test)]").unwrap()];
        for name in LOCAL_HERMES_COMMANDS {
            let at = src.find(&format!("async fn {name}(")).unwrap_or_else(|| panic!("{name} is not a command here"));
            let body = &src[at..];
            let body = &body[body.find(") -> Result<").unwrap()..];
            let body = &body[..body.find("\n}\n").unwrap()];
            let guard = body.find("refuse_local_hermes_in_remote(&shell.remote)?;").unwrap_or_else(|| panic!("{name} has no refusal"));
            let first_work = ["spawn_blocking", "shell.installing", "shell.sessions"].iter().filter_map(|w| body.find(w)).min().unwrap();
            assert!(guard < first_work, "{name} refuses only after it started work");
        }
        // the calls that reach this computer's Hermes are only in those commands (and the guarded inventory)
        // (each call is named in pieces here, so this test does not count itself; setup.rs counts the installer's)
        for (call, owners) in [("hermes_auth::open", 3), ("setup::run_install", 1), ("sessions.start_agent", 1), ("agents_on_this_machine(local_hermes)", 1)] {
            let call = if call.ends_with(')') { call.to_string() } else { format!("{call}(") };
            assert_eq!(src.matches(call.as_str()).count(), owners, "{call}");
        }
        assert!(src.contains("let local_hermes = refuse_local_hermes_in_remote(&shell.remote).is_ok();"));
    }

    #[test]
    fn a_session_account_whose_folder_is_gone_is_not_read_elsewhere() {
        let home = std::env::temp_dir().join(format!("omher-past-home-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        let work = home.join(".omher").join("accounts").join("claude").join("work");
        std::fs::create_dir_all(&work).unwrap();
        let none = |_: &str| None;
        // the account it ran with, while its folder is there
        assert_eq!(past_home_in(&home, "claude", Some("work"), &none), Ok(work.clone()));
        // gone: an error, not the home new sessions use
        assert_eq!(past_home_in(&home, "claude", Some("gone"), &none), Err("its account folder is gone".to_string()));
        std::fs::remove_dir_all(&work).unwrap();
        assert_eq!(past_home_in(&home, "claude", Some("work"), &none), Err("its account folder is gone".to_string()));
        // "This computer", or none saved: the CLI's own home
        assert_eq!(past_home_in(&home, "claude", Some("default"), &none), Ok(home.join(".claude")));
        assert_eq!(past_home_in(&home, "codex", None, &none), Ok(home.join(".codex")));
        assert!(past_home_in(&home, "grok", None, &none).is_err());
        let _ = std::fs::remove_dir_all(home);
    }

    #[test]
    fn peer_links_are_refused_in_remote_only_mode() {
        let connect: crate::remote::Connect = std::sync::Arc::new(|_: &str, _: Option<u16>, _| {
            Err(crate::peers::Failure { kind: crate::peers::FailKind::Unreachable, line: "no route".into() })
        });
        let remote = crate::remote::Remote::new(connect);
        assert_eq!(super::no_peer_links_in_remote_mode(&remote), Ok(()));
        remote.start(crate::remote::RemoteMode::new("VPS", "demo@host.example", Some(2222)).unwrap(), None);
        let err = super::no_peer_links_in_remote_mode(&remote).unwrap_err();
        assert!(err.contains("remote machines are off"), "{err}");
        remote.stop();
        assert_eq!(super::no_peer_links_in_remote_mode(&remote), Ok(()));
    }

    #[test]
    fn only_the_relay_flag_as_the_first_argument_skips_the_app() {
        let args = |a: &[&str]| a.iter().map(std::ffi::OsString::from).collect::<Vec<_>>();
        for other in [&["omher"][..], &["omher", "omher://terminal/abcdefgh23"], &["omher", "--statusline-relayx"], &["omher", "x", "--statusline-relay"]] {
            assert_eq!(super::statusline_relay(&args(other)), None, "{other:?}");
            // nor is any of them the command line (rule 80): the app starts
            assert_eq!(super::cli_main(&args(other)), None, "{other:?}");
        }
        // and the command line's words are no relay
        for cli in [&["omher", "ls"][..], &["omher", "status", "--json"], &["omher", "--skill"], &["omher", "help"]] {
            assert_eq!(super::statusline_relay(&args(cli)), None, "{cli:?}");
            assert_eq!(super::claude_hook_relay(&args(cli)), None, "{cli:?}");
        }
    }

    #[test]
    fn opens_thread_links_and_a_lookalike_only_as_a_web_page() {
        assert!(allowed_external("slack://channel?team=T1&id=C1&thread_ts=1.2"));
        assert!(allowed_external("https://discord.com/channels/1/2"));
        // a lookalike is an ordinary web link: it opens in the browser, never in the Discord app
        assert!(allowed_external("https://evil.example/discord.com/channels/1"));
        assert_eq!(super::discord_app_url("https://evil.example/discord.com/channels/1"), None);
        assert!(!allowed_external("slack://open?team=T1"));
        assert!(!allowed_external("discord://evil.example/channels/1"));
        assert!(!allowed_external("file:///etc/passwd"));
        assert!(!allowed_external("https://discord.com/channels/1 --args"));
        assert!(!allowed_external("javascript:alert(1)"));
    }

    #[test]
    fn opens_a_github_pull_request_and_nothing_else_on_github() {
        assert!(allowed_external("https://github.com/rlaope/oh-my-hermes/pull/2746"));
        assert!(allowed_external("https://github.com/o-1/r_e.po/pull/1"));
        for bad in [
            "https://github.com/rlaope/oh-my-hermes/pull/2746/files",
            "https://github.com/rlaope/oh-my-hermes/pull/2746?x=1",
            "https://github.com/rlaope/oh-my-hermes/issues/2746",
            "https://github.com/rlaope/oh-my-hermes/pull/",
            "https://github.com/rlaope/oh-my-hermes/pull/27x",
            "https://github.com/rlaope/../pull/1",
            "https://github.com/_x/r/pull/1",
            "https://github.com.evil.example/o/r/pull/1",
            "http://github.com/o/r/pull/1",
            "https://github.com/o/r/pull/1 --args",
            "https://github.com/settings/tokens",
        ] {
            assert!(!super::github_pr_url(bad), "{bad}");
        }
        // a plan node's PR page is also a web link, so a chip opens the same address
        assert!(allowed_external("https://github.com/rlaope/oh-my-hermes/pull/2746/files"));
    }

    #[test]
    fn opens_web_links_from_link_chips_and_nothing_else() {
        assert!(allowed_external("https://github.com/rlaope/oh-my-hermes/pull/2657"));
        assert!(allowed_external("https://example.slack.com/archives/C0000000001/p1700000000000001"));
        assert!(allowed_external("http://example.com"));
        assert!(allowed_external("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=83s"));
        assert!(!allowed_external("https://github.com@evil.io/x"));
        assert!(!allowed_external("https://user:pw@example.com/"));
        assert!(!allowed_external("https:///etc/passwd"));
        assert!(!allowed_external("https://"));
        assert!(!allowed_external("ftp://example.com/x"));
        assert!(!allowed_external("vscode://file/etc/passwd"));
        assert!(!allowed_external("https://example.com/a b"));
        assert!(!allowed_external("https://example.com/\nx"));
        assert!(!allowed_external("HTTPS://example.com/"));
        assert!(!allowed_external("https:\\\\evil.io\\x"));
    }

    #[test]
    fn discord_links_go_to_the_app_first() {
        use super::discord_app_url;
        assert_eq!(
            discord_app_url("https://discord.com/channels/1544/1568").as_deref(),
            Some("discord://discord.com/channels/1544/1568")
        );
        assert!(allowed_external(&discord_app_url("https://discord.com/channels/1/2").unwrap()));
        assert_eq!(discord_app_url("slack://channel?team=T1&id=C1"), None);
        assert_eq!(discord_app_url("https://t.me/x"), None);
    }

    #[test]
    fn open_media_refuses_paths_the_bridge_did_not_serve() {
        let dir = std::env::temp_dir().join(format!("omher-open-media-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("a.png");
        std::fs::write(&file, b"x").unwrap();
        let served = file.to_string_lossy().to_string();
        let known = |p: &str| p == served;
        assert_eq!(media_target(&served, known).unwrap(), file);
        let other = dir.join("b.png");
        std::fs::write(&other, b"x").unwrap();
        assert!(media_target(&other.to_string_lossy(), known).is_err(), "unknown file");
        assert!(media_target(&dir.to_string_lossy(), |_| true).is_err(), "a folder");
        assert!(media_target("a.png", |_| true).is_err(), "relative");
        assert!(media_target("", |_| true).is_err(), "empty");
        std::fs::remove_file(&file).unwrap();
        assert!(media_target(&served, known).is_err(), "gone since it was served");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_phone_webview_runs_only_what_phone_allow_json_names() {
        let mut allowed: Vec<&str> = super::PHONE_COMMANDS.iter().map(String::as_str).collect();
        allowed.sort_unstable();
        assert_eq!(
            allowed,
            ["bridge_status", "bridge_url", "reading_positions_load", "reading_positions_save"]
        );
        for cmd in &allowed {
            assert!(!super::refused_from_phone(cmd, true), "{cmd}");
        }
        // Every other command the app registers, read from this file, so a new one is refused with no edit here.
        let source = include_str!("lib.rs");
        let from = source.find("tauri::generate_handler![").expect("the command list") + "tauri::generate_handler![".len();
        let list = &source[from..from + source[from..].find("])").expect("its end")];
        let registered: Vec<&str> = list
            .lines()
            .map(|l| l.split("//").next().unwrap_or_default())
            .flat_map(|l| l.split(','))
            .map(|c| c.trim().rsplit("::").next().unwrap_or_default())
            .filter(|c| !c.is_empty() && c.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'))
            .collect();
        assert!(registered.len() > 100, "{}", registered.len());
        for cmd in ["shell_start", "session_start", "session_write", "rterm_start", "kept_attach", "chat_start", "chat_input", "account_login_start", "worktree_create", "term_path_read", "custom_agent_confirm", "set_agent_cli_enabled", "peers_list", "peers_watch", "peers_add"] {
            assert!(registered.contains(&cmd), "{cmd} is not in the list read above");
        }
        for cmd in registered.iter().filter(|c| !allowed.contains(c)) {
            assert!(super::refused_from_phone(cmd, true), "a phone may not run {cmd}");
            assert!(!super::refused_from_phone(cmd, false), "the desktop runs {cmd}");
        }
        assert!(super::refused_from_phone("a_command_added_tomorrow", true));
    }
}
