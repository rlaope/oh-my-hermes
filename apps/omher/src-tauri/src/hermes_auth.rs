//! Settings › Providers "Add key": open the person's own system terminal running exactly
//! `hermes auth add <provider> --type api-key` (BOUNDARY rule 23). Hermes asks for the key in that terminal
//! and stores it itself; omher never asks for, accepts, reads or shows it, and never types into the window
//! (that is why this is not one of omher's own pseudo-terminals).
//!
//! The chat's connect block opens the same terminal with the second fixed form, `hermes auth add <id>` (no
//! `--type`: Hermes runs that provider's own sign-in), only for the ids in `SIGN_IN`; any other id is refused.
//!
//! New bot's Connect (Slack, Discord or Telegram) opens it with the third fixed form, `hermes -p <bot> gateway setup`:
//! Hermes asks there which platform and for its bot token and stores both in that profile; omher never sees them.
//! The bot id is checked with Hermes' own profile id rule, `^[a-z0-9][a-z0-9_-]{0,63}$`.
//!
//! The provider id is checked with `^[a-z0-9][a-z0-9_-]{0,40}$` and is always one argument; nothing from the
//! page becomes a shell string. On macOS the terminal is opened through LaunchServices with a one-off
//! `.command` file (no Apple Events permission needed) that is written from the shell-quoted `hermes` path
//! plus the checked id and deletes itself when it runs.
use std::ffi::OsString;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use crate::accounts::{resolve, search_dirs};
use crate::bridge::Os;

/// Which desktop the terminal is opened on. Passed in so every platform's argv is tested on any host.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Desk {
    Mac,
    Windows,
    Linux,
}

impl Desk {
    pub fn current() -> Desk {
        if cfg!(target_os = "macos") {
            Desk::Mac
        } else if cfg!(windows) {
            Desk::Windows
        } else {
            Desk::Linux
        }
    }
}

/// `^[a-z0-9][a-z0-9_-]{0,40}$`: a Hermes provider id (`openrouter`, `nous`, `claude-proxy`, `og`).
pub fn valid_provider(id: &str) -> bool {
    let b = id.as_bytes();
    !b.is_empty()
        && b.len() <= 41
        && (b[0].is_ascii_lowercase() || b[0].is_ascii_digit())
        && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'_' || *c == b'-')
}

/// The arguments after `hermes`, fixed apart from the checked provider id (and optional bot id).
pub fn auth_args(provider: &str, bot: Option<&str>) -> Result<Vec<String>, String> {
    if !valid_provider(provider) {
        return Err("not a provider id".into());
    }
    let mut args = Vec::with_capacity(if bot.is_some() { 7 } else { 5 });
    if let Some(b) = bot {
        if !valid_bot(b) {
            return Err("not a bot id".into());
        }
        args.extend(["-p".into(), b.into()]);
    }
    args.extend(["auth".into(), "add".into(), provider.into(), "--type".into(), "api-key".into()]);
    Ok(args)
}

/// The only providers whose own sign-in the chat's connect block may open: ChatGPT / Codex and Nous Portal. Not
/// `anthropic`: Hermes' Claude OAuth works only on Claude Max with purchased extra-usage credits; an Anthropic key
/// still goes through the `--type api-key` form.
pub const SIGN_IN: [&str; 2] = ["openai-codex", "nous"];

/// The arguments after `hermes` for a sign-in: `[-p <bot>] auth add <id>`, the id one of `SIGN_IN`.
pub fn sign_in_args(provider: &str, bot: Option<&str>) -> Result<Vec<String>, String> {
    if !SIGN_IN.contains(&provider) {
        return Err("not a sign-in provider".into());
    }
    let mut args = Vec::with_capacity(if bot.is_some() { 5 } else { 3 });
    if let Some(b) = bot {
        if !valid_bot(b) {
            return Err("not a bot id".into());
        }
        args.extend(["-p".into(), b.into()]);
    }
    args.extend(["auth".into(), "add".into(), provider.into()]);
    Ok(args)
}

/// `^[a-z0-9][a-z0-9_-]{0,63}$`: Hermes' profile id (`hermes_constants.PROFILE_ID_RE`), the bot a new bot's Connect
/// names. `default` passes: it is the main bot's own id.
pub fn valid_bot(id: &str) -> bool {
    let b = id.as_bytes();
    !b.is_empty()
        && b.len() <= 64
        && (b[0].is_ascii_lowercase() || b[0].is_ascii_digit())
        && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'_' || *c == b'-')
}

/// The arguments after `hermes` for a new bot's Connect: `-p <bot> gateway setup`, the bot one checked element.
pub fn gateway_setup_args(bot: &str) -> Result<[String; 4], String> {
    if !valid_bot(bot) {
        return Err("not a bot id".into());
    }
    Ok(["-p".into(), bot.into(), "gateway".into(), "setup".into()])
}

/// Which of the three fixed argv forms: Settings' "Add key", the connect block's sign-in, or a new bot's Connect.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Form {
    ApiKey,
    SignIn,
    GatewaySetup,
}

// ---------------------------------------------------------------- a bot's credential pool (rule 73)

/// The providers whose Add in Settings › Accounts opens Hermes' own OAuth sign-in (`--type oauth`), as Hermes names
/// them; any other provider's Add is `--type api-key`. `anthropic` is here (unlike `SIGN_IN`): the page says first
/// that Hermes' Claude sign-in needs a Claude Max plan with extra usage.
pub const POOL_OAUTH: [&str; 4] = ["anthropic", "openai-codex", "nous", "xai-oauth"];

/// Seconds a reset or remove may take before it is stopped.
pub const POOL_RUN_SECS: u64 = 30;

/// Hermes' profile id: `^[a-z0-9][a-z0-9_-]{0,63}$` (hermes_constants.PROFILE_ID_RE).
pub fn valid_profile(id: &str) -> bool {
    let b = id.as_bytes();
    !b.is_empty()
        && b.len() <= 64
        && (b[0].is_ascii_lowercase() || b[0].is_ascii_digit())
        && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'_' || *c == b'-')
}

/// A pool entry's id as Hermes prints it (`id=b770dd`): 6 to 31 ASCII letters or digits, so it never reads as an
/// option, an index or a label.
pub fn valid_entry(id: &str) -> bool {
    (6..=31).contains(&id.len()) && id.bytes().all(|c| c.is_ascii_alphanumeric())
}

fn pool_head(profile: &str, provider: &str) -> Result<Vec<String>, String> {
    if !valid_profile(profile) {
        return Err("not a profile id".into());
    }
    if !valid_provider(provider) {
        return Err("not a provider id".into());
    }
    Ok(vec!["-p".into(), profile.into(), "auth".into()])
}

/// `-p <profile> auth add <provider> --type oauth|api-key`; `oauth` only for a provider in `POOL_OAUTH`.
pub fn pool_add_args(profile: &str, provider: &str, oauth: bool) -> Result<Vec<String>, String> {
    let mut a = pool_head(profile, provider)?;
    if oauth && !POOL_OAUTH.contains(&provider) {
        return Err("no Hermes sign-in for this provider".into());
    }
    a.extend(["add".into(), provider.into(), "--type".into(), if oauth { "oauth" } else { "api-key" }.into()]);
    Ok(a)
}

/// `-p <profile> auth reset <provider>`: Hermes clears the provider's cooldowns.
pub fn pool_reset_args(profile: &str, provider: &str) -> Result<Vec<String>, String> {
    let mut a = pool_head(profile, provider)?;
    a.extend(["reset".into(), provider.into()]);
    Ok(a)
}

/// `-p <profile> auth remove <provider> <entry id>`.
pub fn pool_remove_args(profile: &str, provider: &str, entry: &str) -> Result<Vec<String>, String> {
    let mut a = pool_head(profile, provider)?;
    if !valid_entry(entry) {
        return Err("not a credential id".into());
    }
    a.extend(["remove".into(), provider.into(), entry.into()]);
    Ok(a)
}

/// How a reset or remove runs for the resolved `hermes`: the program itself with the checked argv and no terminal, or,
/// for a Windows `.cmd` / `.bat` shim (which only cmd.exe can run), the system terminal Add opens (rule 23), where the
/// person sees the command run. Never a hidden `cmd /c`. Takes the OS so every branch is tested on any host.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PoolRun {
    Direct { program: PathBuf, argv: Vec<OsString> },
    Terminal,
}

pub fn pool_run(os: Os, hermes: &Path, args: &[String]) -> PoolRun {
    let shim = os == Os::Windows && hermes.extension().is_some_and(|e| e.eq_ignore_ascii_case("cmd") || e.eq_ignore_ascii_case("bat"));
    if shim {
        return PoolRun::Terminal;
    }
    PoolRun::Direct { program: hermes.to_path_buf(), argv: args.iter().map(OsString::from).collect() }
}

/// Run one of the checked pool argv (`pool_reset_args`, `pool_remove_args`): with no terminal (no shell, nothing on
/// stdin, nothing read back since Hermes' words can name a credential, stopped after `POOL_RUN_SECS`), Ok(Some(true))
/// when Hermes exited 0; for a Windows shim in the system terminal instead (`pool_run`), Ok(None): the page says the
/// command runs there.
fn run_pool(args: &[String]) -> Result<Option<bool>, String> {
    crate::session_end::may_start()?;
    let os = Os::current();
    let dirs = search_dirs(&host_env, os);
    let hermes = resolve("hermes", &dirs, is_program, os).ok_or("Hermes is not on this computer")?;
    let (program, argv) = match pool_run(os, &hermes, args) {
        PoolRun::Terminal => return open_terminal(args).map(|()| None),
        PoolRun::Direct { program, argv } => (program, argv),
    };
    let mut cmd = Command::new(&program);
    cmd.args(argv).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    crate::bridge::no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    let mut child = cmd.spawn().map_err(|e| format!("could not start Hermes: {e}"))?;
    let start = std::time::Instant::now();
    loop {
        if let Some(st) = child.try_wait().map_err(|e| e.to_string())? {
            return Ok(Some(st.success()));
        }
        if start.elapsed() > std::time::Duration::from_secs(POOL_RUN_SECS) {
            let _ = child.kill();
            let _ = child.wait();
            return Err("Hermes took too long".into());
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
}

/// Settings › Accounts › a bot's subscriptions › Add (rule 73): the system terminal with `hermes -p <profile> auth add
/// <provider> --type oauth|api-key`. Refused on a server (rule 47) before anything else.
#[tauri::command]
pub(crate) async fn hermes_pool_add(shell: tauri::State<'_, crate::Shell>, profile: String, provider: String, oauth: bool) -> Result<(), String> {
    crate::refuse_local_hermes_in_remote(&shell.remote)?;
    tauri::async_runtime::spawn_blocking(move || open_pool_add(&profile, &provider, oauth)).await.map_err(|e| e.to_string())?
}

/// … › Reset (rule 73): `hermes -p <profile> auth reset <provider>`, no terminal; only whether it worked comes back
/// (null: a Windows shim, run in the system terminal instead, `pool_run`).
#[tauri::command]
pub(crate) async fn hermes_pool_reset(shell: tauri::State<'_, crate::Shell>, profile: String, provider: String) -> Result<Option<bool>, String> {
    crate::refuse_local_hermes_in_remote(&shell.remote)?;
    tauri::async_runtime::spawn_blocking(move || run_pool(&pool_reset_args(&profile, &provider)?)).await.map_err(|e| e.to_string())?
}

/// … › Remove, after the page's confirm (rule 73): `hermes -p <profile> auth remove <provider> <entry id>`, no terminal
/// (a Windows shim: the system terminal, as Reset).
#[tauri::command]
pub(crate) async fn hermes_pool_remove(shell: tauri::State<'_, crate::Shell>, profile: String, provider: String, entry: String) -> Result<Option<bool>, String> {
    crate::refuse_local_hermes_in_remote(&shell.remote)?;
    tauri::async_runtime::spawn_blocking(move || run_pool(&pool_remove_args(&profile, &provider, &entry)?)).await.map_err(|e| e.to_string())?
}

/// The arguments after `hermes` for one form; `id` is the provider id, or the bot id for `GatewaySetup`.
pub fn form_args(form: Form, provider: &str, bot: Option<&str>) -> Result<Vec<String>, String> {
    match form {
        Form::ApiKey => auth_args(provider, bot),
        Form::SignIn => sign_in_args(provider, bot),
        Form::GatewaySetup => gateway_setup_args(provider).map(Vec::from),
    }
}

/// `'…'` for a POSIX shell: the only special character inside single quotes is `'` itself.
pub fn sh_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', r"'\''"))
}

/// The body of the macOS `.command` file: remove itself, then exec `hermes [-p <bot>] auth add <id>` in the form's argv.
pub fn command_file(hermes: &Path, form: Form, provider: &str, bot: Option<&str>) -> Result<String, String> {
    let args = form_args(form, provider, bot)?;
    Ok(command_body(hermes, &args))
}

fn command_body(hermes: &Path, args: &[String]) -> String {
    let line: Vec<String> = std::iter::once(sh_quote(&hermes.to_string_lossy())).chain(args.iter().map(|a| sh_quote(a))).collect();
    format!("#!/bin/sh\nrm -f \"$0\"\nexec {}\n", line.join(" "))
}

/// Terminal programs to try, in order, as (program, argv). `file` is the macOS `.command` path.
pub fn launchers(desk: Desk, hermes: &Path, form: Form, provider: &str, bot: Option<&str>, file: Option<&Path>) -> Result<Vec<(String, Vec<OsString>)>, String> {
    let args = form_args(form, provider, bot)?;
    launchers_for(desk, hermes, &args, file)
}

/// [`launchers`] for arguments one of the checked builders made ([`form_args`] or [`pool_add_args`]).
fn launchers_for(desk: Desk, hermes: &Path, args: &[String], file: Option<&Path>) -> Result<Vec<(String, Vec<OsString>)>, String> {
    let tail = || -> Vec<OsString> { std::iter::once(hermes.as_os_str().to_owned()).chain(args.iter().map(OsString::from)).collect() };
    let with = |head: &[&str]| -> Vec<OsString> { head.iter().map(OsString::from).chain(tail()).collect() };
    Ok(match desk {
        Desk::Mac => {
            let f = file.ok_or("no command file")?;
            vec![("open".into(), vec!["-a".into(), "Terminal".into(), f.as_os_str().to_owned()])]
        }
        // `start` opens a new console window; its first quoted argument is the window title.
        Desk::Windows => vec![("cmd".into(), with(&["/c", "start", "", "cmd", "/k"]))],
        Desk::Linux => vec![
            ("x-terminal-emulator".into(), with(&["-e"])),
            ("gnome-terminal".into(), with(&["--"])),
            ("konsole".into(), with(&["-e"])),
            ("xfce4-terminal".into(), with(&["-x"])),
            ("xterm".into(), with(&["-e"])),
        ],
    })
}

fn host_env(k: &str) -> Option<String> {
    std::env::var(k).ok()
}

#[cfg(unix)]
fn is_program(p: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(p).map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0).unwrap_or(false)
}

#[cfg(not(unix))]
fn is_program(p: &Path) -> bool {
    p.is_file()
}

#[cfg(unix)]
fn write_command_file(body: &str) -> Result<PathBuf, String> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let mut rnd = [0u8; 8];
    getrandom::fill(&mut rnd).map_err(|e| e.to_string())?;
    let name: String = rnd.iter().map(|b| format!("{b:02x}")).collect();
    let path = std::env::temp_dir().join(format!("omher-hermes-auth-{name}.command"));
    let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o700).open(&path).map_err(|e| e.to_string())?;
    f.write_all(body.as_bytes()).map_err(|e| e.to_string())?;
    Ok(path)
}

#[cfg(not(unix))]
fn write_command_file(_body: &str) -> Result<PathBuf, String> {
    Err("no command file on this system".into())
}

/// Open the system terminal running the form's `hermes [-p <bot>] auth add …` or `hermes -p <bot> gateway setup`. Returns once
/// the terminal program has
/// handed the window off (or exited).
pub fn open(form: Form, provider: &str, bot: Option<&str>) -> Result<(), String> {
    let args = form_args(form, provider, bot)?;
    open_terminal(&args)
}

/// Settings › Accounts › a bot's subscriptions › Add: the system terminal running exactly
/// `hermes -p <profile> auth add <provider> --type oauth|api-key` (rule 73; `pool_add_args`).
pub fn open_pool_add(profile: &str, provider: &str, oauth: bool) -> Result<(), String> {
    let args = pool_add_args(profile, provider, oauth)?;
    open_terminal(&args)
}

/// The terminal for arguments one of the checked builders made (`form_args`, `pool_add_args`).
fn open_terminal(args: &[String]) -> Result<(), String> {
    crate::session_end::may_start()?; // nothing new starts while omher is quitting (session_end.rs)
    let os = Os::current();
    let dirs = search_dirs(&host_env, os);
    let hermes = resolve("hermes", &dirs, is_program, os).ok_or("Hermes is not on this computer")?;
    let desk = Desk::current();
    let file = if desk == Desk::Mac { Some(write_command_file(&command_body(&hermes, args))?) } else { None };
    let mut last = String::from("no terminal program found");
    for (program, argv) in launchers_for(desk, &hermes, args, file.as_deref())? {
        let exe = if desk == Desk::Linux {
            match resolve(&program, &dirs, is_program, os) {
                Some(p) => p,
                None => continue,
            }
        } else {
            PathBuf::from(&program)
        };
        let mut cmd = Command::new(&exe);
        cmd.args(&argv).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        crate::appimage::host_env(&mut cmd);
        match cmd.status() {
            Ok(s) if s.success() => return Ok(()),
            Ok(s) => last = format!("{program} exited with {s}"),
            Err(e) => last = format!("{program}: {e}"),
        }
    }
    if let Some(f) = file {
        let _ = std::fs::remove_file(f);
    }
    Err(last)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pool_forms_are_fixed_apart_from_the_checked_ids() {
        let s = |v: &[&str]| v.iter().map(|x| x.to_string()).collect::<Vec<_>>();
        assert_eq!(pool_add_args("kami", "anthropic", true).unwrap(), s(&["-p", "kami", "auth", "add", "anthropic", "--type", "oauth"]));
        assert_eq!(pool_add_args("kami", "openrouter", false).unwrap(), s(&["-p", "kami", "auth", "add", "openrouter", "--type", "api-key"]));
        assert_eq!(pool_reset_args("default", "openai-codex").unwrap(), s(&["-p", "default", "auth", "reset", "openai-codex"]));
        assert_eq!(pool_remove_args("kami", "openrouter", "c386fc").unwrap(), s(&["-p", "kami", "auth", "remove", "openrouter", "c386fc"]));
        for id in POOL_OAUTH {
            assert!(pool_add_args("kami", id, true).is_ok(), "{id}");
        }
        assert_eq!(POOL_OAUTH, ["anthropic", "openai-codex", "nous", "xai-oauth"]);
        // no OAuth form for a provider Hermes has no sign-in for; its api-key form stays
        for id in ["openrouter", "openai", "claude-proxy", "og"] {
            assert!(pool_add_args("kami", id, true).is_err(), "{id}");
            assert!(pool_add_args("kami", id, false).is_ok(), "{id}");
        }
        for bad in ["", "Kami", "-p", "--all", "a b", "x;y", "../x", "$(id)", "k\n", &"a".repeat(65)] {
            assert!(pool_add_args(bad, "anthropic", true).is_err(), "{bad:?}");
            assert!(pool_reset_args(bad, "anthropic").is_err(), "{bad:?}");
            assert!(pool_remove_args(bad, "anthropic", "abcdef").is_err(), "{bad:?}");
        }
        for bad in ["", "Anthropic", "--type", "a b", "x;y", "$(id)"] {
            assert!(pool_reset_args("kami", bad).is_err(), "{bad:?}");
            assert!(pool_remove_args("kami", bad, "abcdef").is_err(), "{bad:?}");
        }
        // an entry id is Hermes' own form only: never an index, a label, an option or text with a space
        for bad in ["", "1", "12345", "--all", "-abcdef", "abc def", "abc;def", "abcdéf", "my label", &"a".repeat(32)] {
            assert!(pool_remove_args("kami", "anthropic", bad).is_err(), "{bad:?}");
        }
        assert!(valid_profile(&"a".repeat(64)));
    }

    #[test]
    fn pool_add_uses_the_same_launchers_and_command_file() {
        let h = Path::new("/usr/local/bin/hermes");
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        let args = pool_add_args("kami", "anthropic", true).unwrap();
        let tail = ["/usr/local/bin/hermes", "-p", "kami", "auth", "add", "anthropic", "--type", "oauth"];
        let win = launchers_for(Desk::Windows, h, &args, None).unwrap();
        assert_eq!(win, vec![("cmd".to_string(), os(&[&["/c", "start", "", "cmd", "/k"][..], &tail].concat()))]);
        for (_, argv) in &launchers_for(Desk::Linux, h, &args, None).unwrap() {
            assert_eq!(&argv[argv.len() - tail.len()..], os(&tail).as_slice());
        }
        assert_eq!(
            command_body(Path::new("/Users/k k/.local/bin/hermes"), &args),
            "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/.local/bin/hermes' '-p' 'kami' 'auth' 'add' 'anthropic' '--type' 'oauth'\n"
        );
    }

    #[test]
    fn a_windows_shim_runs_reset_and_remove_in_the_system_terminal_never_a_hidden_cmd() {
        let args = pool_reset_args("kami", "anthropic").unwrap();
        let rm = pool_remove_args("kami", "openrouter", "c386fc").unwrap();
        for shim in [r"C:\Users\k\AppData\Local\hermes\bin\hermes.cmd", r"C:\h\HERMES.CMD", r"C:\h\hermes.bat", r"C:\h\hermes.Bat"] {
            assert_eq!(pool_run(Os::Windows, Path::new(shim), &args), PoolRun::Terminal, "{shim}");
            assert_eq!(pool_run(Os::Windows, Path::new(shim), &rm), PoolRun::Terminal, "{shim}");
        }
        // the terminal it opens is Add's (rule 23): the same launcher, the same fixed argv after the shim
        let shim = Path::new(r"C:\h\hermes.cmd");
        let tail: Vec<OsString> = std::iter::once(shim.as_os_str().to_owned()).chain(args.iter().map(OsString::from)).collect();
        let win = launchers_for(Desk::Windows, shim, &args, None).unwrap();
        assert_eq!(win.len(), 1);
        assert_eq!(&win[0].1[win[0].1.len() - tail.len()..], tail.as_slice());
        // any other Hermes runs itself, with only the checked argv: no cmd.exe, no /c
        for (os, h) in [(Os::Windows, r"C:\h\hermes.exe"), (Os::Unix, "/usr/local/bin/hermes"), (Os::Unix, "/opt/hermes.cmd")] {
            let PoolRun::Direct { program, argv } = pool_run(os, Path::new(h), &args) else { panic!("{h} would open a terminal") };
            assert_eq!(program, PathBuf::from(h));
            assert_eq!(argv, args.iter().map(OsString::from).collect::<Vec<_>>());
            assert!(!argv.iter().any(|a| a == "/c" || a.to_string_lossy().eq_ignore_ascii_case("cmd.exe")), "{h}");
        }
        let src = include_str!("hermes_auth.rs").replace("\r\n", "\n");
        let src = &src[..src.find("#[cfg(test)]").unwrap()];
        let run = &src[src.find("fn run_pool(").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        assert!(!run.contains("cmd.exe") && !run.contains("\"/c\""), "run_pool builds a shell");
        assert!(run.contains("PoolRun::Terminal => return open_terminal(args)"));
    }

    #[test]
    fn every_pool_command_refuses_first_in_remote_mode() {
        let src = include_str!("hermes_auth.rs").replace("\r\n", "\n");
        let src = &src[..src.find("#[cfg(test)]").unwrap()];
        for name in ["hermes_pool_add", "hermes_pool_reset", "hermes_pool_remove"] {
            let at = src.find(&format!("async fn {name}(")).unwrap_or_else(|| panic!("{name}"));
            let body = &src[at..];
            let body = &body[..body.find("\n}\n").unwrap()];
            let guard = body.find("crate::refuse_local_hermes_in_remote(&shell.remote)?;").unwrap_or_else(|| panic!("{name} has no refusal"));
            assert!(guard < body.find("spawn_blocking").unwrap(), "{name} refuses only after it started work");
        }
        // the pool argv come only from the three builders; the terminal-less runner takes only reset and remove
        assert_eq!(src.matches("run_pool(&").count(), 2);
        assert_eq!(src.matches("Command::new(").count(), 2);
    }

    #[test]
    fn provider_ids_are_checked() {
        for ok in ["openrouter", "nous", "claude-proxy", "og", "openai_codex", "0x", &"a".repeat(41)] {
            assert!(valid_provider(ok), "{ok}");
        }
        for bad in [
            "",
            "openrouter; rm -rf",
            "openrouter; rm -rf ~",
            "Openrouter",
            "-type",
            "_x",
            "a b",
            "a/b",
            "$(id)",
            "`id`",
            "a\"b",
            "a'b",
            "x\n",
            "é",
            &"a".repeat(42),
        ] {
            assert!(!valid_provider(bad), "{bad:?}");
            assert!(auth_args(bad, None).is_err());
            assert!(auth_args(bad, Some("work")).is_err());
            assert!(launchers(Desk::Linux, Path::new("/h/hermes"), Form::ApiKey, bad, None, None).is_err());
            assert!(command_file(Path::new("/h/hermes"), Form::ApiKey, bad, None).is_err());
        }
        for bad_bot in ["", "-p", "--all", "Work", "_x", "a b", "a/b", "../x", "x;id", "$(id)", "x\n", &"a".repeat(65)] {
            assert!(auth_args("openrouter", Some(bad_bot)).is_err(), "{bad_bot:?}");
            assert!(sign_in_args("nous", Some(bad_bot)).is_err(), "{bad_bot:?}");
            assert!(form_args(Form::ApiKey, "openrouter", Some(bad_bot)).is_err(), "{bad_bot:?}");
            assert!(form_args(Form::SignIn, "nous", Some(bad_bot)).is_err(), "{bad_bot:?}");
            assert!(launchers(Desk::Linux, Path::new("/h/hermes"), Form::ApiKey, "openrouter", Some(bad_bot), None).is_err(), "{bad_bot:?}");
            assert!(command_file(Path::new("/h/hermes"), Form::SignIn, "nous", Some(bad_bot)).is_err(), "{bad_bot:?}");
        }
    }

    #[test]
    fn the_argv_is_fixed_apart_from_the_id() {
        assert_eq!(auth_args("openrouter", None).unwrap(), ["auth", "add", "openrouter", "--type", "api-key"]);
        assert_eq!(auth_args("openrouter", Some("work")).unwrap(), ["-p", "work", "auth", "add", "openrouter", "--type", "api-key"]);
        assert_eq!(auth_args("openai-api", Some("default")).unwrap(), ["-p", "default", "auth", "add", "openai-api", "--type", "api-key"]);
        let h = Path::new("/usr/local/bin/hermes");
        let tail = ["/usr/local/bin/hermes", "auth", "add", "nous", "--type", "api-key"];
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        let win = launchers(Desk::Windows, h, Form::ApiKey, "nous", None, None).unwrap();
        assert_eq!(win, vec![("cmd".to_string(), os(&[&["/c", "start", "", "cmd", "/k"][..], &tail].concat()))]);
        let lin = launchers(Desk::Linux, h, Form::ApiKey, "nous", None, None).unwrap();
        assert_eq!(lin[0], ("x-terminal-emulator".to_string(), os(&[&["-e"][..], &tail].concat())));
        assert_eq!(lin[1], ("gnome-terminal".to_string(), os(&[&["--"][..], &tail].concat())));
        assert_eq!(lin.iter().map(|l| l.0.as_str()).collect::<Vec<_>>(), ["x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm"]);
        // every launcher ends with the same six arguments, the id as one element
        for (_, argv) in &lin {
            assert_eq!(&argv[argv.len() - 6..], os(&tail).as_slice());
        }
        let bot_tail = ["/usr/local/bin/hermes", "-p", "work", "auth", "add", "nous", "--type", "api-key"];
        let win_bot = launchers(Desk::Windows, h, Form::ApiKey, "nous", Some("work"), None).unwrap();
        assert_eq!(win_bot, vec![("cmd".to_string(), os(&[&["/c", "start", "", "cmd", "/k"][..], &bot_tail].concat()))]);
        let mac = launchers(Desk::Mac, h, Form::ApiKey, "nous", None, Some(Path::new("/tmp/x.command"))).unwrap();
        assert_eq!(mac, vec![("open".to_string(), os(&["-a", "Terminal", "/tmp/x.command"]))]);
        assert!(launchers(Desk::Mac, h, Form::ApiKey, "nous", None, None).is_err());
    }

    #[test]
    fn the_command_file_quotes_the_path_and_runs_only_hermes_auth_add() {
        let body = command_file(Path::new("/Users/k k/it's/.local/bin/hermes"), Form::ApiKey, "openrouter", None).unwrap();
        assert_eq!(
            body,
            "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/it'\\''s/.local/bin/hermes' 'auth' 'add' 'openrouter' '--type' 'api-key'\n"
        );
        assert_eq!(body.lines().count(), 3);
        let body_bot = command_file(Path::new("/Users/k k/it's/.local/bin/hermes"), Form::ApiKey, "openrouter", Some("work")).unwrap();
        assert_eq!(
            body_bot,
            "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/it'\\''s/.local/bin/hermes' '-p' 'work' 'auth' 'add' 'openrouter' '--type' 'api-key'\n"
        );
    }

    #[test]
    fn sign_in_takes_only_the_two_ids() {
        for id in SIGN_IN {
            assert_eq!(sign_in_args(id, None).unwrap(), ["auth", "add", id]);
            assert_eq!(form_args(Form::SignIn, id, None).unwrap(), ["auth", "add", id]);
            assert_eq!(sign_in_args(id, Some("work")).unwrap(), ["-p", "work", "auth", "add", id]);
            assert_eq!(form_args(Form::SignIn, id, Some("work")).unwrap(), ["-p", "work", "auth", "add", id]);
        }
        assert_eq!(SIGN_IN, ["openai-codex", "nous"]);
        // valid provider ids that are not on the list, look-alikes and injections are all refused; `anthropic` too
        // (no Claude sign-in), while its `--type api-key` form stays allowed
        for bad in [
            "anthropic",
            "openrouter",
            "openai",
            "claude-proxy",
            "og",
            "xai-oauth",
            "qwen-oauth",
            "Anthropic",
            "anthropic ",
            " nous",
            "nous\n",
            "openai-codex --type api-key",
            "anthropic; rm -rf ~",
            "$(id)",
            "",
        ] {
            assert!(sign_in_args(bad, None).is_err(), "{bad:?}");
            assert!(sign_in_args(bad, Some("work")).is_err(), "{bad:?}");
            assert!(form_args(Form::SignIn, bad, None).is_err(), "{bad:?}");
            assert!(launchers(Desk::Linux, Path::new("/h/hermes"), Form::SignIn, bad, None, None).is_err(), "{bad:?}");
            assert!(launchers(Desk::Windows, Path::new("/h/hermes"), Form::SignIn, bad, None, None).is_err(), "{bad:?}");
            assert!(command_file(Path::new("/h/hermes"), Form::SignIn, bad, None).is_err(), "{bad:?}");
        }
        // the api-key form still takes any well-formed id, the sign-in form never adds `--type`
        assert!(form_args(Form::ApiKey, "openrouter", None).is_ok());
        assert_eq!(form_args(Form::ApiKey, "anthropic", None).unwrap(), ["auth", "add", "anthropic", "--type", "api-key"]);
        assert_eq!(form_args(Form::ApiKey, "anthropic", Some("work")).unwrap(), ["-p", "work", "auth", "add", "anthropic", "--type", "api-key"]);
        assert!(!form_args(Form::SignIn, "nous", None).unwrap().iter().any(|a| a.starts_with("--")));
        assert!(!form_args(Form::SignIn, "nous", Some("work")).unwrap().iter().any(|a| a.starts_with("--")));
    }

    #[test]
    fn gateway_setup_takes_one_checked_bot_id_and_runs_only_hermes_gateway_setup() {
        for ok in ["pr-bot", "default", "9to5_bot", "h2h5-glm-omn", &"a".repeat(64)] {
            assert!(valid_bot(ok), "{ok}");
            assert_eq!(gateway_setup_args(ok).unwrap(), ["-p", ok, "gateway", "setup"]);
            assert_eq!(form_args(Form::GatewaySetup, ok, None).unwrap(), ["-p", ok, "gateway", "setup"]);
        }
        for bad in ["", "-p", "--clone-channels", "PR-Bot", "_x", "a b", "a/b", "../x", "x;id", "$(id)", "`id`", "a'b", "x\n", "봇", &"a".repeat(65)] {
            assert!(!valid_bot(bad), "{bad:?}");
            assert!(gateway_setup_args(bad).is_err(), "{bad:?}");
            assert!(launchers(Desk::Linux, Path::new("/h/hermes"), Form::GatewaySetup, bad, None, None).is_err(), "{bad:?}");
            assert!(launchers(Desk::Windows, Path::new("/h/hermes"), Form::GatewaySetup, bad, None, None).is_err(), "{bad:?}");
            assert!(command_file(Path::new("/h/hermes"), Form::GatewaySetup, bad, None).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn gateway_setup_uses_the_same_launchers_on_every_desktop() {
        let h = Path::new("/usr/local/bin/hermes");
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        let tail = ["/usr/local/bin/hermes", "-p", "pr-bot", "gateway", "setup"];
        let win = launchers(Desk::Windows, h, Form::GatewaySetup, "pr-bot", None, None).unwrap();
        assert_eq!(win, vec![("cmd".to_string(), os(&[&["/c", "start", "", "cmd", "/k"][..], &tail].concat()))]);
        let lin = launchers(Desk::Linux, h, Form::GatewaySetup, "pr-bot", None, None).unwrap();
        assert_eq!(lin.iter().map(|l| l.0.as_str()).collect::<Vec<_>>(), ["x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm"]);
        for (_, argv) in &lin {
            assert_eq!(&argv[argv.len() - 5..], os(&tail).as_slice());
        }
        let mac = launchers(Desk::Mac, h, Form::GatewaySetup, "pr-bot", None, Some(Path::new("/tmp/x.command"))).unwrap();
        assert_eq!(mac, vec![("open".to_string(), os(&["-a", "Terminal", "/tmp/x.command"]))]);
        let body = command_file(Path::new("/Users/k k/.local/bin/hermes"), Form::GatewaySetup, "pr-bot", None).unwrap();
        assert_eq!(body, "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/.local/bin/hermes' '-p' 'pr-bot' 'gateway' 'setup'\n");
        // never a token, a platform name or any flag: the argv is exactly these four after `hermes`
        assert!(!form_args(Form::GatewaySetup, "pr-bot", None).unwrap().iter().any(|a| a.starts_with("--")));
    }

    #[test]
    fn sign_in_uses_the_same_launchers_with_the_short_argv() {
        let h = Path::new("/usr/local/bin/hermes");
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        let tail = ["/usr/local/bin/hermes", "auth", "add", "nous"];
        let win = launchers(Desk::Windows, h, Form::SignIn, "nous", None, None).unwrap();
        assert_eq!(win, vec![("cmd".to_string(), os(&[&["/c", "start", "", "cmd", "/k"][..], &tail].concat()))]);
        let lin = launchers(Desk::Linux, h, Form::SignIn, "nous", None, None).unwrap();
        assert_eq!(lin.iter().map(|l| l.0.as_str()).collect::<Vec<_>>(), ["x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm"]);
        for (_, argv) in &lin {
            assert_eq!(&argv[argv.len() - 4..], os(&tail).as_slice());
        }
        let mac = launchers(Desk::Mac, h, Form::SignIn, "nous", None, Some(Path::new("/tmp/x.command"))).unwrap();
        assert_eq!(mac, vec![("open".to_string(), os(&["-a", "Terminal", "/tmp/x.command"]))]);
        let body = command_file(Path::new("/Users/k k/.local/bin/hermes"), Form::SignIn, "openai-codex", None).unwrap();
        assert_eq!(body, "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/.local/bin/hermes' 'auth' 'add' 'openai-codex'\n");
        let body_bot = command_file(Path::new("/Users/k k/.local/bin/hermes"), Form::SignIn, "openai-codex", Some("work")).unwrap();
        assert_eq!(body_bot, "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/.local/bin/hermes' '-p' 'work' 'auth' 'add' 'openai-codex'\n");
    }
}
