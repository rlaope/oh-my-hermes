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

/// The arguments after `hermes`, fixed apart from the checked provider id.
pub fn auth_args(provider: &str) -> Result<[String; 5], String> {
    if !valid_provider(provider) {
        return Err("not a provider id".into());
    }
    Ok(["auth".into(), "add".into(), provider.into(), "--type".into(), "api-key".into()])
}

/// The only providers whose own sign-in the chat's connect block may open: ChatGPT / Codex and Nous Portal. Not
/// `anthropic`: Hermes' Claude OAuth works only on Claude Max with purchased extra-usage credits; an Anthropic key
/// still goes through the `--type api-key` form.
pub const SIGN_IN: [&str; 2] = ["openai-codex", "nous"];

/// The arguments after `hermes` for a sign-in: `auth add <id>`, the id one of `SIGN_IN`.
pub fn sign_in_args(provider: &str) -> Result<[String; 3], String> {
    if !SIGN_IN.contains(&provider) {
        return Err("not a sign-in provider".into());
    }
    Ok(["auth".into(), "add".into(), provider.into()])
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

/// The arguments after `hermes` for one form; `id` is the provider id, or the bot id for `GatewaySetup`.
pub fn form_args(form: Form, provider: &str) -> Result<Vec<String>, String> {
    match form {
        Form::ApiKey => auth_args(provider).map(Vec::from),
        Form::SignIn => sign_in_args(provider).map(Vec::from),
        Form::GatewaySetup => gateway_setup_args(provider).map(Vec::from),
    }
}

/// `'…'` for a POSIX shell: the only special character inside single quotes is `'` itself.
pub fn sh_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', r"'\''"))
}

/// The body of the macOS `.command` file: remove itself, then exec `hermes auth add <id>` in the form's argv.
pub fn command_file(hermes: &Path, form: Form, provider: &str) -> Result<String, String> {
    let args = form_args(form, provider)?;
    let line: Vec<String> = std::iter::once(sh_quote(&hermes.to_string_lossy())).chain(args.iter().map(|a| sh_quote(a))).collect();
    Ok(format!("#!/bin/sh\nrm -f \"$0\"\nexec {}\n", line.join(" ")))
}

/// Terminal programs to try, in order, as (program, argv). `file` is the macOS `.command` path.
pub fn launchers(desk: Desk, hermes: &Path, form: Form, provider: &str, file: Option<&Path>) -> Result<Vec<(String, Vec<OsString>)>, String> {
    let args = form_args(form, provider)?;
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

/// Open the system terminal running the form's `hermes auth add …` or `hermes -p <bot> gateway setup`. Returns once
/// the terminal program has
/// handed the window off (or exited).
pub fn open(form: Form, provider: &str) -> Result<(), String> {
    form_args(form, provider)?;
    crate::session_end::may_start()?; // nothing new starts while omher is quitting (session_end.rs)
    let os = Os::current();
    let dirs = search_dirs(&host_env, os);
    let hermes = resolve("hermes", &dirs, is_program, os).ok_or("Hermes is not on this computer")?;
    let desk = Desk::current();
    let file = if desk == Desk::Mac { Some(write_command_file(&command_file(&hermes, form, provider)?)?) } else { None };
    let mut last = String::from("no terminal program found");
    for (program, argv) in launchers(desk, &hermes, form, provider, file.as_deref())? {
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
            assert!(auth_args(bad).is_err());
            assert!(launchers(Desk::Linux, Path::new("/h/hermes"), Form::ApiKey, bad, None).is_err());
            assert!(command_file(Path::new("/h/hermes"), Form::ApiKey, bad).is_err());
        }
    }

    #[test]
    fn the_argv_is_fixed_apart_from_the_id() {
        assert_eq!(auth_args("openrouter").unwrap(), ["auth", "add", "openrouter", "--type", "api-key"]);
        let h = Path::new("/usr/local/bin/hermes");
        let tail = ["/usr/local/bin/hermes", "auth", "add", "nous", "--type", "api-key"];
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        let win = launchers(Desk::Windows, h, Form::ApiKey, "nous", None).unwrap();
        assert_eq!(win, vec![("cmd".to_string(), os(&[&["/c", "start", "", "cmd", "/k"][..], &tail].concat()))]);
        let lin = launchers(Desk::Linux, h, Form::ApiKey, "nous", None).unwrap();
        assert_eq!(lin[0], ("x-terminal-emulator".to_string(), os(&[&["-e"][..], &tail].concat())));
        assert_eq!(lin[1], ("gnome-terminal".to_string(), os(&[&["--"][..], &tail].concat())));
        assert_eq!(lin.iter().map(|l| l.0.as_str()).collect::<Vec<_>>(), ["x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm"]);
        // every launcher ends with the same six arguments, the id as one element
        for (_, argv) in &lin {
            assert_eq!(&argv[argv.len() - 6..], os(&tail).as_slice());
        }
        let mac = launchers(Desk::Mac, h, Form::ApiKey, "nous", Some(Path::new("/tmp/x.command"))).unwrap();
        assert_eq!(mac, vec![("open".to_string(), os(&["-a", "Terminal", "/tmp/x.command"]))]);
        assert!(launchers(Desk::Mac, h, Form::ApiKey, "nous", None).is_err());
    }

    #[test]
    fn the_command_file_quotes_the_path_and_runs_only_hermes_auth_add() {
        let body = command_file(Path::new("/Users/k k/it's/.local/bin/hermes"), Form::ApiKey, "openrouter").unwrap();
        assert_eq!(
            body,
            "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/it'\\''s/.local/bin/hermes' 'auth' 'add' 'openrouter' '--type' 'api-key'\n"
        );
        assert_eq!(body.lines().count(), 3);
    }

    #[test]
    fn sign_in_takes_only_the_two_ids() {
        for id in SIGN_IN {
            assert_eq!(sign_in_args(id).unwrap(), ["auth", "add", id]);
            assert_eq!(form_args(Form::SignIn, id).unwrap(), ["auth", "add", id]);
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
            assert!(sign_in_args(bad).is_err(), "{bad:?}");
            assert!(form_args(Form::SignIn, bad).is_err(), "{bad:?}");
            assert!(launchers(Desk::Linux, Path::new("/h/hermes"), Form::SignIn, bad, None).is_err(), "{bad:?}");
            assert!(launchers(Desk::Windows, Path::new("/h/hermes"), Form::SignIn, bad, None).is_err(), "{bad:?}");
            assert!(command_file(Path::new("/h/hermes"), Form::SignIn, bad).is_err(), "{bad:?}");
        }
        // the api-key form still takes any well-formed id, the sign-in form never adds `--type`
        assert!(form_args(Form::ApiKey, "openrouter").is_ok());
        assert_eq!(form_args(Form::ApiKey, "anthropic").unwrap(), ["auth", "add", "anthropic", "--type", "api-key"]);
        assert!(!form_args(Form::SignIn, "nous").unwrap().iter().any(|a| a.starts_with("--")));
    }

    #[test]
    fn gateway_setup_takes_one_checked_bot_id_and_runs_only_hermes_gateway_setup() {
        for ok in ["pr-bot", "default", "9to5_bot", "h2h5-glm-omn", &"a".repeat(64)] {
            assert!(valid_bot(ok), "{ok}");
            assert_eq!(gateway_setup_args(ok).unwrap(), ["-p", ok, "gateway", "setup"]);
            assert_eq!(form_args(Form::GatewaySetup, ok).unwrap(), ["-p", ok, "gateway", "setup"]);
        }
        for bad in ["", "-p", "--clone-channels", "PR-Bot", "_x", "a b", "a/b", "../x", "x;id", "$(id)", "`id`", "a'b", "x\n", "봇", &"a".repeat(65)] {
            assert!(!valid_bot(bad), "{bad:?}");
            assert!(gateway_setup_args(bad).is_err(), "{bad:?}");
            assert!(launchers(Desk::Linux, Path::new("/h/hermes"), Form::GatewaySetup, bad, None).is_err(), "{bad:?}");
            assert!(launchers(Desk::Windows, Path::new("/h/hermes"), Form::GatewaySetup, bad, None).is_err(), "{bad:?}");
            assert!(command_file(Path::new("/h/hermes"), Form::GatewaySetup, bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn gateway_setup_uses_the_same_launchers_on_every_desktop() {
        let h = Path::new("/usr/local/bin/hermes");
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        let tail = ["/usr/local/bin/hermes", "-p", "pr-bot", "gateway", "setup"];
        let win = launchers(Desk::Windows, h, Form::GatewaySetup, "pr-bot", None).unwrap();
        assert_eq!(win, vec![("cmd".to_string(), os(&[&["/c", "start", "", "cmd", "/k"][..], &tail].concat()))]);
        let lin = launchers(Desk::Linux, h, Form::GatewaySetup, "pr-bot", None).unwrap();
        assert_eq!(lin.iter().map(|l| l.0.as_str()).collect::<Vec<_>>(), ["x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm"]);
        for (_, argv) in &lin {
            assert_eq!(&argv[argv.len() - 5..], os(&tail).as_slice());
        }
        let mac = launchers(Desk::Mac, h, Form::GatewaySetup, "pr-bot", Some(Path::new("/tmp/x.command"))).unwrap();
        assert_eq!(mac, vec![("open".to_string(), os(&["-a", "Terminal", "/tmp/x.command"]))]);
        let body = command_file(Path::new("/Users/k k/.local/bin/hermes"), Form::GatewaySetup, "pr-bot").unwrap();
        assert_eq!(body, "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/.local/bin/hermes' '-p' 'pr-bot' 'gateway' 'setup'\n");
        // never a token, a platform name or any flag: the argv is exactly these four after `hermes`
        assert!(!form_args(Form::GatewaySetup, "pr-bot").unwrap().iter().any(|a| a.starts_with("--")));
    }

    #[test]
    fn sign_in_uses_the_same_launchers_with_the_short_argv() {
        let h = Path::new("/usr/local/bin/hermes");
        let os = |v: &[&str]| v.iter().map(OsString::from).collect::<Vec<_>>();
        let tail = ["/usr/local/bin/hermes", "auth", "add", "nous"];
        let win = launchers(Desk::Windows, h, Form::SignIn, "nous", None).unwrap();
        assert_eq!(win, vec![("cmd".to_string(), os(&[&["/c", "start", "", "cmd", "/k"][..], &tail].concat()))]);
        let lin = launchers(Desk::Linux, h, Form::SignIn, "nous", None).unwrap();
        assert_eq!(lin.iter().map(|l| l.0.as_str()).collect::<Vec<_>>(), ["x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm"]);
        for (_, argv) in &lin {
            assert_eq!(&argv[argv.len() - 4..], os(&tail).as_slice());
        }
        let mac = launchers(Desk::Mac, h, Form::SignIn, "nous", Some(Path::new("/tmp/x.command"))).unwrap();
        assert_eq!(mac, vec![("open".to_string(), os(&["-a", "Terminal", "/tmp/x.command"]))]);
        let body = command_file(Path::new("/Users/k k/.local/bin/hermes"), Form::SignIn, "openai-codex").unwrap();
        assert_eq!(body, "#!/bin/sh\nrm -f \"$0\"\nexec '/Users/k k/.local/bin/hermes' 'auth' 'add' 'openai-codex'\n");
    }
}
