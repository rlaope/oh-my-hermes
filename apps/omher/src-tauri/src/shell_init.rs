//! Shell integration (docs/OMHER-BOUNDARY.md rule 67): omher's own small script, loaded into the one zsh, bash or
//! PowerShell it starts for a TERMINALS Shell row or a bottom-panel shell while Settings › Terminal › Shell integration is on (on
//! by default), so that shell sends the OSC 133 prompt marks (`A`, `B`, `C`, `D;<exit>`) and OSC 7 (its folder) that
//! the page already reads (rule 11, `engine-marks.ts`). Off, or for any shell or start this module does not know,
//! the shell starts exactly as before.
//!
//! - **What is changed, and only for the started shell.** zsh: `ZDOTDIR` names omher's folder, which holds only a
//!   `.zshenv` (zsh reads `$ZDOTDIR/.zshenv` after `/etc/zshenv`); the person's own `ZDOTDIR`, when they had one,
//!   rides along as `OMHER_SHELL_ZDOTDIR`. The argv stays `[zsh, -l]`. bash: the argv becomes `[bash, --posix, -l]`
//!   and `ENV` names omher's script (a bash started in POSIX mode reads only the file `ENV` names); the person's own
//!   `ENV`, when they had one, rides along as `OMHER_SHELL_ENV`. Each script puts back what was redirected and unsets
//!   its `OMHER_SHELL_*` variable as its first act, so no program started from that shell sees any of them.
//!   PowerShell: no variable; three arguments at the end, `-NoExit -Command <omher's script>` ([`PWSH`] without its
//!   comment lines, in plain text: a command, not a file, so no execution policy stops it and nothing is written).
//!   It wraps `prompt` (the person's own still draws it, with the command's `$?` and `$LASTEXITCODE`) and PSReadLine's
//!   `PSConsoleHostReadLine`. On macOS and Linux a PowerShell is never "the shell itself" for rule 11 (`fg.rs`
//!   `NO_JOB_CONTROL`); Windows tells its front by child processes, whatever the arguments.
//! - **The person's own files load as before.** zsh's `.zshenv` is read by the script from the restored `ZDOTDIR` (or
//!   home), and zsh itself then reads `.zprofile`, `.zshrc` and `.zlogin` from there. bash's script turns POSIX mode
//!   off and reads `/etc/profile` and the first of `~/.bash_profile`, `~/.bash_login`, `~/.profile`, as a login bash
//!   does; the shell stays a login shell. The marks start only after all of them (zsh: at its first prompt).
//! - **Which shells.** On macOS and Linux, omher's own `[<path>, -l]` start of a program whose file is named `zsh` or
//!   `pwsh`, or `bash` whose program file holds bash's own version string (`@(#)Bash version N.M`) of
//!   [`BASH_MIN_MAJOR`].[`BASH_MIN_MINOR`] or later (macOS's `/bin/bash` 3.2 does not read `ENV` in POSIX mode,
//!   measured, and holds no such string). Not with `POSIXLY_CORRECT`, `BASHOPTS`, `SHELLOPTS` or an exported function
//!   whose name is not a POSIX name in the environment ([`bash_env_blocks`]), nor for an `ENV` path bash would expand;
//!   not for a zsh whose system-wide `zshenv` names `ZDOTDIR` ([`global_zshenvs`]). On Windows,
//!   omher's own `[<path>, -NoLogo]` start of `powershell.exe` or `pwsh.exe`. Every other shell (fish, cmd, Git Bash,
//!   WSL, sh, …) gets nothing; fish 4.0 and later send their own marks.
//! - **The files.** omher's own fixed texts ([`ZSHENV`], [`BASH`], built into the app), written to
//!   `~/.omher/shell/zsh/.zshenv` and `~/.omher/shell/bash/bash.bash` (folders 0700, files 0600) through a temporary
//!   file and a rename, and before every start compared byte for byte with the built-in text, owner and mode checked,
//!   no link followed; a file that is not right is written again, and one that still is not means no integration. A
//!   compiled `.zshenv.zwc` beside omher's `.zshenv`, which zsh would read in its place, is removed.
//! - **What the scripts do.** Send the marks and the folder; nothing else. `C` carries no command line. When another
//!   integration already sends OSC 133 marks (any function or prompt string of the shell holds `]133;`), the script
//!   sends no marks of its own and still reports the folder. No history is read, nothing is sent anywhere, no program
//!   is run and nothing is started.
//!
//! The foreground probe (`fg.rs`) still sees the shell itself at its prompt: zsh's argv is unchanged, bash's
//! `--posix` is an option, not a command or a script; PowerShell is never the shell itself there, as without it.

use crate::bridge::Os;
use std::ffi::OsString;
use std::path::{Path, PathBuf};

/// omher's `.zshenv` for zsh (macOS and Linux only, as is [`BASH`]: on Windows only PowerShell gets an integration).
#[cfg_attr(not(unix), allow(dead_code))]
pub const ZSHENV: &str = include_str!("shell_init/zshenv.zsh");
/// omher's script for bash, read through `ENV`.
#[cfg_attr(not(unix), allow(dead_code))]
pub const BASH: &str = include_str!("shell_init/bash.bash");
/// omher's script for PowerShell, passed as `-Command` text ([`pwsh_command`]); never written to a file.
pub const PWSH: &str = include_str!("shell_init/pwsh.ps1");

/// The person's own `ZDOTDIR` while zsh's points at omher's folder (unset by omher's `.zshenv`).
pub const ZDOTDIR_SAVED: &str = "OMHER_SHELL_ZDOTDIR";
/// The person's own `ENV` while bash's names omher's script (unset by that script).
pub const ENV_SAVED: &str = "OMHER_SHELL_ENV";
/// The oldest bash this is used for: a login bash in POSIX mode reading `ENV` is measured on 5.3, and 3.2 does not.
pub const BASH_MIN_MAJOR: u32 = 5;
/// … and its minor version: 5.1 and later (5.3 measured here, 5.1 by the CI's Linux runner; 5.0 and older get nothing).
pub const BASH_MIN_MINOR: u32 = 1;
/// The version string every bash build carries (`version.c`'s `sccs_version`).
const BASH_VERSION_TAG: &[u8] = b"@(#)Bash version ";
/// A bash program file larger than this is not read (no integration).
const PROGRAM_READ_MAX: u64 = 16 * 1024 * 1024;

/// A shell this module has an integration for.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Shell {
    Zsh,
    Bash,
    Pwsh,
}

/// How the shell is started instead: its whole argv, the variables set and the variables taken out of what it
/// inherits.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Plan {
    pub argv: Vec<OsString>,
    pub set: Vec<(&'static str, OsString)>,
    pub remove: Vec<&'static str>,
}

impl Plan {
    pub fn apply(&self, cmd: &mut portable_pty::CommandBuilder) {
        for (k, v) in &self.set {
            cmd.env(k, v);
        }
        for k in &self.remove {
            cmd.env_remove(k);
        }
    }
}

/// The integration for a shell omher starts as `argv`: only its own `[<path>, -l]` (sessions.rs `shell_argv`,
/// `shells_available`) of a program named `zsh` or `bash`, on macOS and Linux. Pure.
pub fn shell_of(argv: &[OsString], os: Os) -> Option<Shell> {
    if argv.len() != 2 {
        return None;
    }
    let p = argv[0].to_str()?;
    match os {
        Os::Unix => {
            if argv[1] != "-l" || !p.starts_with('/') {
                return None;
            }
            match p.rsplit('/').next()? {
                "zsh" => Some(Shell::Zsh),
                "bash" => Some(Shell::Bash),
                "pwsh" => Some(Shell::Pwsh),
                _ => None,
            }
        }
        // Windows PowerShell and PowerShell 7 as `shells_available` starts them: an absolute path and `-NoLogo`
        Os::Windows => {
            let b = p.as_bytes();
            let absolute = b.len() > 2 && b[0].is_ascii_alphabetic() && b[1] == b':' && b[2] == b'\\';
            if argv[1] != "-NoLogo" || !absolute {
                return None;
            }
            match p.rsplit('\\').next()?.to_ascii_lowercase().as_str() {
                "powershell.exe" | "pwsh.exe" => Some(Shell::Pwsh),
                _ => None,
            }
        }
    }
}

/// omher's PowerShell script as one `-Command` value: its lines without the comment lines and the leading spaces,
/// joined by line feeds, in plain text a process listing shows as it is (not `-EncodedCommand`, which endpoint
/// security products flag). It holds no double quote, NUL or line that ends in a backslash, so the Windows
/// command-line quoting (portable-pty's, as `CommandLineToArgvW` reads it back) passes it unchanged; PowerShell
/// reads it as one script ("If the value of Command is a string, Command must be the last parameter for pwsh, because
/// all arguments following it are interpreted as part of the command to execute.", about_Pwsh).
pub fn pwsh_command() -> String {
    PWSH.lines().map(str::trim).filter(|l| !l.starts_with('#') && !l.is_empty()).collect::<Vec<_>>().join("\n")
}

/// The argv and variables that load the integration at `file` (zsh: the folder holding omher's `.zshenv`; bash: the
/// script) into a shell started as `argv`, with `env` the environment it would inherit. None (start it as before)
/// when bash would stay in POSIX mode anyway (`POSIXLY_CORRECT`). Pure.
pub fn plan(argv: &[OsString], shell: Shell, file: &Path, env: &dyn Fn(&str) -> Option<OsString>) -> Option<Plan> {
    let (redirected, saved) = match shell {
        Shell::Zsh => ("ZDOTDIR", ZDOTDIR_SAVED),
        Shell::Bash => ("ENV", ENV_SAVED),
        // no variable and no file: three fixed arguments after omher's own ("-NoExit: Doesn't exit after running
        // startup commands."; a command "must be the last parameter", about_Pwsh)
        Shell::Pwsh => {
            let mut argv = argv.to_vec();
            argv.extend([OsString::from("-NoExit"), OsString::from("-Command"), OsString::from(pwsh_command())]);
            return Some(Plan { argv, set: vec![], remove: vec![] });
        }
    };
    let mut set = vec![(redirected, file.as_os_str().to_os_string())];
    let mut remove = vec![];
    match env(redirected) {
        Some(theirs) => set.push((saved, theirs)),
        None => remove.push(saved),
    }
    let argv = match shell {
        Shell::Zsh | Shell::Pwsh => argv.to_vec(),
        Shell::Bash => {
            // bash expands `ENV` (parameters, command substitution, arithmetic) before it reads the file: a path
            // with anything that expands is not used
            let expands = file.to_str().is_none_or(|p| p.contains(['$', '`', '(', ')', '\\']));
            if env("POSIXLY_CORRECT").is_some() || expands {
                return None;
            }
            // long options go before the one-letter ones ("These options must appear on the command line before the
            // single-character options to be recognized.", bash(1), OPTIONS)
            vec![argv[0].clone(), OsString::from("--posix"), argv[1].clone()]
        }
    };
    Some(Plan { argv, set, remove })
}

/// The major and minor version in a bash program file's bytes (`@(#)Bash version 5.3.15(1) release`), or None.
pub fn bash_version_in(bytes: &[u8]) -> Option<(u32, u32)> {
    let at = bytes.windows(BASH_VERSION_TAG.len()).position(|w| w == BASH_VERSION_TAG)? + BASH_VERSION_TAG.len();
    let number = |from: usize| -> Option<(u32, usize)> {
        let digits: Vec<u8> = bytes.get(from..)?.iter().take_while(|b| b.is_ascii_digit()).take(3).copied().collect();
        if digits.is_empty() || bytes.get(from + digits.len()).is_some_and(u8::is_ascii_digit) {
            return None;
        }
        Some((std::str::from_utf8(&digits).ok()?.parse().ok()?, from + digits.len()))
    };
    let (major, dot) = number(at)?;
    if bytes.get(dot) != Some(&b'.') {
        return None;
    }
    Some((major, number(dot + 1)?.0))
}

/// The version of the bash at `program`, read from its file (no program is run). None when it cannot be read, is
/// larger than [`PROGRAM_READ_MAX`] or holds no version string.
fn bash_version(program: &Path) -> Option<(u32, u32)> {
    let meta = std::fs::metadata(program).ok()?;
    if !meta.is_file() || meta.len() > PROGRAM_READ_MAX {
        return None;
    }
    bash_version_in(&std::fs::read(program).ok()?)
}

/// The system-wide `zshenv` files a zsh at `program` may read before omher's (zsh(1): "Files listed above as being in
/// /etc may be in another directory, depending on the installation."): `/etc/zshenv`, Debian's `/etc/zsh/zshenv`, and
/// `<prefix>/etc/zshenv` for a zsh at `<prefix>/bin/zsh` (Homebrew's). macOS and Linux only: omher starts no zsh on
/// Windows ([`shell_of`]).
#[cfg(unix)]
pub fn global_zshenvs(program: &Path) -> Vec<PathBuf> {
    let mut v = vec![PathBuf::from("/etc/zshenv"), PathBuf::from("/etc/zsh/zshenv")];
    if let Some(prefix) = program.parent().filter(|b| b.file_name().is_some_and(|n| n == "bin")).and_then(Path::parent) {
        let own = prefix.join("etc").join("zshenv");
        if !v.contains(&own) {
            v.push(own);
        }
    }
    v
}

/// Whether a system-wide `zshenv` (its text) names `ZDOTDIR`: zsh would then read the person's files from wherever it
/// sets, not omher's `.zshenv`, so omher's would never run to unset `OMHER_SHELL_ZDOTDIR`; that zsh gets nothing.
#[cfg(unix)]
pub fn zshenv_names_zdotdir(text: &str) -> bool {
    text.contains("ZDOTDIR")
}

/// Whether a bash with this version gets the integration.
fn bash_new_enough(v: Option<(u32, u32)>) -> bool {
    v.is_some_and(|v| v >= (BASH_MIN_MAJOR, BASH_MIN_MINOR))
}

/// Whether the environment a bash would inherit (`names`: its variable names, `env`: their values) holds something
/// bash reads differently when it starts in POSIX mode, so it gets no integration: shell options of the person's own
/// (`BASHOPTS`, `SHELLOPTS`; POSIX mode turns some on that omher's script turns off), or an exported function whose
/// name is not a POSIX name (`BASH_FUNC_my-fn%%`, which bash in POSIX mode does not take in).
pub fn bash_env_blocks(names: &[String], env: &dyn Fn(&str) -> Option<OsString>) -> bool {
    let posix_name = |n: &str| n.bytes().next().is_some_and(|b| b.is_ascii_alphabetic() || b == b'_') && n.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
    env("BASHOPTS").is_some()
        || env("SHELLOPTS").is_some()
        || names.iter().any(|k| k.strip_prefix("BASH_FUNC_").and_then(|f| f.strip_suffix("%%")).is_some_and(|f| !posix_name(f)))
}

/// What the shell started as `argv` is started with instead, for the integration: None while it does not apply
/// (see the module text) or its file is not right. `home`: the person's home, which holds `~/.omher`.
pub fn for_shell(argv: &[OsString], home: &Path) -> Option<Plan> {
    let shell = shell_of(argv, Os::current())?;
    if shell == Shell::Pwsh {
        return plan(argv, shell, Path::new(""), &|_| None);
    }
    #[cfg(unix)]
    if shell == Shell::Zsh && global_zshenvs(Path::new(&argv[0])).iter().any(|f| std::fs::read_to_string(f).is_ok_and(|t| zshenv_names_zdotdir(&t))) {
        return None;
    }
    if shell == Shell::Bash {
        let names: Vec<String> = std::env::vars_os().map(|(k, _)| k.to_string_lossy().into_owned()).collect();
        if !bash_new_enough(bash_version(Path::new(&argv[0]))) || bash_env_blocks(&names, &|k| std::env::var_os(k)) {
            return None;
        }
    }
    let file = ready(home, shell)?;
    let at = if shell == Shell::Zsh { file.parent()?.to_path_buf() } else { file };
    plan(argv, shell, &at, &|k| std::env::var_os(k))
}

/// `~/.omher/shell/<shell>/<file>` and its text; none for PowerShell, whose script is an argument.
#[cfg_attr(not(unix), allow(dead_code))]
fn file_for(home: &Path, shell: Shell) -> Option<(PathBuf, &'static str)> {
    let root = home.join(".omher").join("shell");
    match shell {
        Shell::Zsh => Some((root.join("zsh").join(".zshenv"), ZSHENV)),
        Shell::Bash => Some((root.join("bash").join("bash.bash"), BASH)),
        Shell::Pwsh => None,
    }
}

/// The integration file for `shell`, checked (and written again when it is not right): Some(its path) only when it
/// is this user's own regular file, owner-only, in owner-only folders, and holds exactly the built-in text.
#[cfg(unix)]
pub fn ready(home: &Path, shell: Shell) -> Option<PathBuf> {
    let (file, text) = file_for(home, shell)?;
    let dir = file.parent()?;
    for d in [dir.parent()?, dir] {
        private_dir(d)?;
    }
    // zsh would read a newer compiled `.zshenv.zwc` beside it in its place (zsh(1): "If a compiled file exists ...
    // the compiled file will be used instead."): none is kept there
    if shell == Shell::Zsh {
        let _ = std::fs::remove_file(dir.join(".zshenv.zwc"));
    }
    if !file_is(&file, text) {
        write_private(&file, text.as_bytes())?;
        if !file_is(&file, text) {
            return None;
        }
    }
    Some(file)
}

#[cfg(not(unix))]
pub fn ready(_home: &Path, _shell: Shell) -> Option<PathBuf> {
    None
}

/// Make `dir` (and what is missing above it) 0700, and check it is this user's own folder, no link, owner-only.
#[cfg(unix)]
fn private_dir(dir: &Path) -> Option<()> {
    use std::os::unix::fs::{DirBuilderExt, MetadataExt, PermissionsExt};
    if std::fs::symlink_metadata(dir).is_err() {
        std::fs::DirBuilder::new().recursive(true).mode(0o700).create(dir).ok()?;
    }
    let m = std::fs::symlink_metadata(dir).ok()?;
    // SAFETY: geteuid has no preconditions and cannot fail.
    if !m.is_dir() || m.uid() != unsafe { libc::geteuid() } {
        return None;
    }
    if m.mode() & 0o077 != 0 {
        std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).ok()?;
    }
    Some(())
}

/// Whether `path` is this user's own regular file (no link), owner-only, holding exactly `text`.
#[cfg(unix)]
fn file_is(path: &Path, text: &str) -> bool {
    use std::io::Read;
    use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
    let Ok(m) = std::fs::symlink_metadata(path) else { return false };
    // SAFETY: geteuid has no preconditions and cannot fail.
    if !m.is_file() || m.uid() != unsafe { libc::geteuid() } || m.mode() & 0o077 != 0 || m.len() != text.len() as u64 {
        return false;
    }
    let Ok(mut f) = std::fs::OpenOptions::new().read(true).custom_flags(libc::O_NOFOLLOW).open(path) else { return false };
    let mut got = Vec::with_capacity(text.len());
    f.read_to_end(&mut got).is_ok() && got == text.as_bytes()
}

/// Write `bytes` to `path` as a new 0600 file, through a temporary file beside it and a rename.
#[cfg(unix)]
fn write_private(path: &Path, bytes: &[u8]) -> Option<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    use std::sync::atomic::{AtomicU64, Ordering};
    static N: AtomicU64 = AtomicU64::new(0);
    let name = path.file_name()?.to_string_lossy();
    let tmp = path.with_file_name(format!(".{name}.tmp-{}-{}", std::process::id(), N.fetch_add(1, Ordering::Relaxed)));
    let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).custom_flags(libc::O_NOFOLLOW).open(&tmp).ok()?;
    let ok = f.write_all(bytes).and_then(|_| f.sync_all()).is_ok();
    drop(f);
    if !ok || std::fs::rename(&tmp, path).is_err() {
        let _ = std::fs::remove_file(&tmp);
        return None;
    }
    Some(())
}

/// The exception line of PSReadLine's own failure report ("Oops, something went wrong" ... "### Exception") in a
/// terminal's output, for a test's failure message: when PSReadLine cannot start, PowerShell has no `C` and `D`.
/// A real-pty test's "the line editor reads" wait, before anything is typed (a line typed earlier lands before the
/// line editor; CI showed PowerShell drop its Enter): the `n`th `prompt` is on the screen (`133;B`, which zsh's zle and
/// bash's readline draw as part of the prompt, or the prompt's own text when omher sends no marks) and, for
/// PowerShell (`dsr`), PSReadLine has asked where the cursor is after it (`ESC[6n`, sent as its ReadLine starts and
/// answered by the test's terminal before it shows the text).
#[cfg(test)]
pub(crate) fn line_editor_reads(out: &str, prompt: &str, n: usize, dsr: bool) -> bool {
    out.matches(prompt).count() >= n && (!dsr || out.rfind("\x1b[6n") > out.rfind(prompt))
}

/// The end-of-prompt mark omher's scripts send.
#[cfg(test)]
pub(crate) const MARK_B: &str = "\x1b]133;B\x07";

#[cfg(test)]
pub(crate) fn psreadline_failure(out: &str) -> Option<String> {
    let at = out.find("### Exception")?;
    let line = out[at..].lines().map(str::trim).find(|l| !l.is_empty() && !l.starts_with("###"))?;
    Some(line.chars().take(400).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn argv(a: &[&str]) -> Vec<OsString> {
        a.iter().map(OsString::from).collect()
    }

    fn no_env(_: &str) -> Option<OsString> {
        None
    }

    /// A new empty folder under the system's temporary folder (taken away by the test that made it).
    #[cfg(unix)]
    fn scratch(name: &str) -> PathBuf {
        use std::sync::atomic::{AtomicU32, Ordering};
        static N: AtomicU32 = AtomicU32::new(0);
        let d = std::env::temp_dir().join(format!("omher-si-{name}-{}-{}", std::process::id(), N.fetch_add(1, Ordering::Relaxed)));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        std::fs::canonicalize(&d).unwrap()
    }

    /// Only omher's own `[<path>, -l]` start of zsh, bash or pwsh on macOS and Linux and its `-NoLogo` start of
    /// PowerShell on Windows gets an integration; everything else, on every platform, starts as before.
    #[test]
    fn only_omhers_own_starts_of_zsh_bash_and_powershell_get_one() {
        assert_eq!(shell_of(&argv(&["/bin/zsh", "-l"]), Os::Unix), Some(Shell::Zsh));
        assert_eq!(shell_of(&argv(&["/opt/homebrew/bin/zsh", "-l"]), Os::Unix), Some(Shell::Zsh));
        assert_eq!(shell_of(&argv(&["/usr/bin/bash", "-l"]), Os::Unix), Some(Shell::Bash));
        for a in [
            vec!["/usr/bin/fish", "-l"],
            vec!["/bin/sh", "-l"],
            vec!["/bin/dash", "-l"],
            vec!["/bin/ksh", "-l"],
            vec!["/bin/tcsh", "-l"],
            vec!["/usr/bin/nu", "-l"],
            vec!["/bin/zsh"],
            vec!["/bin/zsh", "-l", "-i"],
            vec!["/bin/bash", "--login", "-i"],
            vec!["/bin/zsh", "-c", "x"],
            vec!["zsh", "-l"],
            vec!["/bin/zsh-5.9", "-l"],
            vec!["/bin/Zsh", "-l"],
        ] {
            assert_eq!(shell_of(&argv(&a), Os::Unix), None, "{a:?}");
        }
        // Windows: cmd, Git Bash and WSL get nothing (rule 67; PowerShell below)
        for a in [
            vec![r"C:\Windows\System32\cmd.exe"],
            vec![r"C:\Program Files\Git\bin\bash.exe", "--login", "-i"],
            vec![r"C:\Windows\System32\wsl.exe"],
            vec!["/bin/zsh", "-l"],
        ] {
            assert_eq!(shell_of(&argv(&a), Os::Windows), None, "{a:?}");
        }
    }

    /// zsh keeps its argv and gets `ZDOTDIR` (omher's folder) and the person's own `ZDOTDIR` as `OMHER_SHELL_ZDOTDIR`;
    /// without one of their own, an inherited `OMHER_SHELL_ZDOTDIR` is taken out.
    #[test]
    fn zsh_keeps_its_argv_and_carries_the_persons_zdotdir() {
        let a = argv(&["/bin/zsh", "-l"]);
        let dir = Path::new("/h/.omher/shell/zsh");
        let p = plan(&a, Shell::Zsh, dir, &no_env).unwrap();
        assert_eq!(p.argv, a);
        assert_eq!(p.set, vec![("ZDOTDIR", OsString::from("/h/.omher/shell/zsh"))]);
        assert_eq!(p.remove, vec!["OMHER_SHELL_ZDOTDIR"]);
        let theirs = |k: &str| (k == "ZDOTDIR").then(|| OsString::from("/h/.config/zsh"));
        let p = plan(&a, Shell::Zsh, dir, &theirs).unwrap();
        assert_eq!(p.argv, a);
        assert_eq!(p.set, vec![("ZDOTDIR", OsString::from("/h/.omher/shell/zsh")), ("OMHER_SHELL_ZDOTDIR", OsString::from("/h/.config/zsh"))]);
        assert!(p.remove.is_empty());
        // an empty one is theirs too (zsh reads home then, as before)
        let empty = |k: &str| (k == "ZDOTDIR").then(OsString::new);
        assert_eq!(plan(&a, Shell::Zsh, dir, &empty).unwrap().set[1], ("OMHER_SHELL_ZDOTDIR", OsString::new()));
        // zsh does not care about POSIXLY_CORRECT
        let posix = |k: &str| (k == "POSIXLY_CORRECT").then(|| OsString::from("1"));
        assert!(plan(&a, Shell::Zsh, dir, &posix).is_some());
    }

    /// bash gets `--posix` before `-l`, `ENV` (omher's script) and the person's own `ENV` as `OMHER_SHELL_ENV`; with
    /// `POSIXLY_CORRECT` set it gets nothing.
    #[test]
    fn bash_gets_posix_and_env_and_nothing_with_posixly_correct() {
        let a = argv(&["/usr/bin/bash", "-l"]);
        let file = Path::new("/h/.omher/shell/bash/bash.bash");
        let p = plan(&a, Shell::Bash, file, &no_env).unwrap();
        assert_eq!(p.argv, argv(&["/usr/bin/bash", "--posix", "-l"]));
        assert_eq!(p.set, vec![("ENV", OsString::from("/h/.omher/shell/bash/bash.bash"))]);
        assert_eq!(p.remove, vec!["OMHER_SHELL_ENV"]);
        let theirs = |k: &str| (k == "ENV").then(|| OsString::from("/h/.shrc"));
        let p = plan(&a, Shell::Bash, file, &theirs).unwrap();
        assert_eq!(p.set, vec![("ENV", OsString::from("/h/.omher/shell/bash/bash.bash")), ("OMHER_SHELL_ENV", OsString::from("/h/.shrc"))]);
        assert!(p.remove.is_empty());
        let posix = |k: &str| (k == "POSIXLY_CORRECT").then(OsString::new);
        assert_eq!(plan(&a, Shell::Bash, file, &posix), None);
    }

    /// The started shell still reads as the shell itself at its prompt (rule 11's foreground check), and the same
    /// shell told to run a command or replaced by another program still does not.
    #[test]
    fn the_integrated_argv_is_still_the_shell_at_its_prompt() {
        use crate::fg::{is_shell_process, ShellProgram};
        let none = |_: &str| None::<String>;
        for (path, name) in [("/bin/zsh", "zsh"), ("/usr/bin/bash", "bash"), ("/opt/homebrew/bin/bash", "bash")] {
            let shell = ShellProgram { path: path.into(), name: name.into() };
            let a = argv(&[path, "-l"]);
            let kind = shell_of(&a, Os::Unix).unwrap();
            let p = plan(&a, kind, Path::new("/h/.omher/shell/x"), &no_env).unwrap();
            let started: Vec<&str> = p.argv.iter().map(|s| s.to_str().unwrap()).collect();
            assert!(is_shell_process(path, &started, &shell, none), "{started:?}");
            // what `exec` or a `-c` can put in its place reads as before
            assert!(!is_shell_process(path, &[name, "-c", "ssh host; echo"], &shell, none));
            assert!(!is_shell_process(path, &[name, "--posix", "-c", "ssh host"], &shell, none));
            assert!(!is_shell_process(path, &[name, "--posix", "job.sh"], &shell, none));
            assert!(!is_shell_process("/usr/bin/ssh", &["ssh", "host"], &shell, none));
        }
    }

    #[test]
    fn bash_version_is_read_from_the_programs_own_string() {
        assert_eq!(bash_version_in(b"\0junk@(#)Bash version 5.3.15(1) release GNU\0"), Some((5, 3)));
        assert_eq!(bash_version_in(b"@(#)Bash version 4.4.20(1) release GNU"), Some((4, 4)));
        assert_eq!(bash_version_in(b"@(#)Bash version 10.12.0(1) release GNU"), Some((10, 12)));
        for b in [&b"GNU bash, version 3.2.57(1)-release"[..], b"@(#)Bash version ", b"@(#)Bash version x.1", b"@(#)Bash version 5", b"@(#)Bash version 5.", b"@(#)Bash version 12345.1", b""] {
            assert_eq!(bash_version_in(b), None, "{}", String::from_utf8_lossy(b));
        }
        // 5.1 and later only
        for (v, ok) in [(Some((5, 3)), true), (Some((5, 1)), true), (Some((6, 0)), true), (Some((5, 0)), false), (Some((4, 4)), false), (None, false)] {
            assert_eq!(bash_new_enough(v), ok, "{v:?}");
        }
        // a file that is no bash program, or none at all
        assert_eq!(bash_version(Path::new("/nonexistent/bash")), None);
    }

    /// PSReadLine's own failure report is named in a test's failure message.
    #[test]
    fn a_psreadline_failure_is_named() {
        let out = "P> \r\r\nOops, something went wrong.\r\r\n### Exception\r\r\n\r\r\nSystem.IO.IOException: The system cannot open the device or file specified. : 'PSReadLineHistoryFile_1'.\r\n   at System.Threading.Mutex.CreateMutexCore()\r\n";
        assert_eq!(psreadline_failure(out).as_deref(), Some("System.IO.IOException: The system cannot open the device or file specified. : 'PSReadLineHistoryFile_1'."));
        assert_eq!(psreadline_failure("P> \x1b]133;B\x07"), None);
    }

    /// A system-wide zshenv that names ZDOTDIR keeps zsh out (review N3); which files are looked at (macOS and Linux:
    /// omher starts no zsh on Windows, where these unix paths mean nothing).
    #[cfg(unix)]
    #[test]
    fn zsh_gets_nothing_when_a_system_zshenv_names_zdotdir() {
        assert!(zshenv_names_zdotdir("export ZDOTDIR=$HOME/.config/zsh\n"));
        assert!(zshenv_names_zdotdir("# ZDOTDIR is set in ~/.zshenv\n"));
        assert!(!zshenv_names_zdotdir("path=(/usr/local/bin $path)\n"));
        let set = |p: &str| global_zshenvs(Path::new(p)).into_iter().map(|f| f.to_string_lossy().into_owned()).collect::<Vec<_>>();
        assert_eq!(set("/opt/homebrew/bin/zsh"), ["/etc/zshenv", "/etc/zsh/zshenv", "/opt/homebrew/etc/zshenv"]);
        assert_eq!(set("/bin/zsh"), ["/etc/zshenv", "/etc/zsh/zshenv"]);
        assert_eq!(set("/usr/bin/zsh"), ["/etc/zshenv", "/etc/zsh/zshenv", "/usr/etc/zshenv"]);
        assert_eq!(set("/opt/zsh"), ["/etc/zshenv", "/etc/zsh/zshenv"]);
    }

    /// M1 of the wave 4 review: what bash reads differently in POSIX mode keeps it out; an `ENV` path that bash
    /// would expand is not used.
    #[test]
    fn bash_gets_nothing_when_posix_mode_would_read_its_environment_differently() {
        let names = |n: &[&str]| n.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert!(!bash_env_blocks(&names(&["HOME", "PATH", "BASH_FUNC_myfn%%", "BASH_FUNC__x9%%"]), &no_env));
        for bad in ["BASH_FUNC_my-fn%%", "BASH_FUNC_a.b%%", "BASH_FUNC_9x%%", "BASH_FUNC_%%"] {
            assert!(bash_env_blocks(&names(&["HOME", bad]), &no_env), "{bad}");
        }
        for k in ["BASHOPTS", "SHELLOPTS"] {
            assert!(bash_env_blocks(&names(&[k]), &|n: &str| (n == k).then(|| OsString::from("x"))), "{k}");
        }
        let a = argv(&["/usr/bin/bash", "-l"]);
        for home in ["/home/a$b", "/home/a`b", "/home/a(b)", "/home/a\\b"] {
            let file = PathBuf::from(format!("{home}/.omher/shell/bash/bash.bash"));
            assert_eq!(plan(&a, Shell::Bash, &file, &no_env), None, "{home}");
        }
        assert!(plan(&a, Shell::Bash, Path::new("/home/a b/.omher/shell/bash/bash.bash"), &no_env).is_some());
    }

    /// PowerShell, on every platform: Windows PowerShell and PowerShell 7 as omher starts them on Windows (`-NoLogo`),
    /// `pwsh -l` on macOS and Linux; it gets three fixed arguments after omher's own and no variable.
    #[test]
    fn powershell_gets_noexit_and_omhers_encoded_script_and_no_variable() {
        for (os, a) in [
            (Os::Windows, vec![r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoLogo"]),
            (Os::Windows, vec![r"C:\Program Files\PowerShell\7\pwsh.exe", "-NoLogo"]),
            (Os::Windows, vec![r"C:\Program Files\PowerShell\7\PWSH.EXE", "-NoLogo"]),
            (Os::Unix, vec!["/usr/bin/pwsh", "-l"]),
            (Os::Unix, vec!["/usr/local/microsoft/powershell/7/pwsh", "-l"]),
        ] {
            let a = argv(&a);
            assert_eq!(shell_of(&a, os), Some(Shell::Pwsh), "{a:?}");
            let p = plan(&a, Shell::Pwsh, Path::new(""), &|k| Some(OsString::from(k))).unwrap();
            let mut want = a.clone();
            want.extend(argv(&["-NoExit", "-Command"]));
            want.push(OsString::from(pwsh_command()));
            assert_eq!(p.argv, want);
            assert!(p.set.is_empty() && p.remove.is_empty());
        }
        for (os, a) in [
            (Os::Windows, vec![r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"]),
            (Os::Windows, vec![r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile"]),
            (Os::Windows, vec![r"powershell.exe", "-NoLogo"]),
            (Os::Windows, vec![r"C:\tools\pwsh-preview.exe", "-NoLogo"]),
            (Os::Unix, vec!["/usr/bin/pwsh", "-NoLogo"]),
            (Os::Unix, vec!["/usr/bin/pwsh-preview", "-l"]),
            (Os::Unix, vec!["/usr/bin/pwsh"]),
        ] {
            assert_eq!(shell_of(&argv(&a), os), None, "{a:?}");
        }
        // the command is the script without its comments, readable as it is
        let code = pwsh_command();
        assert!(code.starts_with("try {") && code.contains("]133;A") && code.contains("function global:prompt"));
        assert!(!code.lines().any(|l| l.starts_with('#') || l.is_empty() || l.ends_with('\\')));
        assert!(!code.contains(['"', '\0']));
        // it reaches PowerShell unchanged through the Windows command line (quoted as portable-pty quotes it, split as
        // CommandLineToArgvW splits it), with the whole line under the 32767 characters CreateProcessW takes
        let started = [r"C:\Program Files\PowerShell\7\pwsh.exe", "-NoLogo", "-NoExit", "-Command", code.as_str()];
        let line = started.iter().map(|a| windows_quote(a)).collect::<Vec<_>>().join(" ");
        assert_eq!(windows_split(&line), started.map(str::to_string));
        assert!(line.encode_utf16().count() < 32_767 / 2, "{}", line.len());
    }

    /// An argument as portable-pty 0.9's `append_quoted` puts it on a Windows command line.
    fn windows_quote(arg: &str) -> String {
        if !arg.is_empty() && !arg.contains([' ', '\t', '\n', '\x0b', '"']) {
            return arg.to_string();
        }
        let mut out = String::from('"');
        let mut slashes = 0;
        for c in arg.chars() {
            if c == '\\' {
                slashes += 1;
                continue;
            }
            let n = if c == '"' { slashes * 2 + 1 } else { slashes };
            out.extend(std::iter::repeat_n('\\', n));
            out.push(c);
            slashes = 0;
        }
        out.extend(std::iter::repeat_n('\\', slashes * 2));
        out.push('"');
        out
    }

    /// A Windows command line split into arguments as `CommandLineToArgvW` (the C runtime's rules) does.
    fn windows_split(line: &str) -> Vec<String> {
        let (mut args, mut cur, mut quoted, mut any) = (vec![], String::new(), false, false);
        let chars: Vec<char> = line.chars().collect();
        let mut i = 0;
        while i < chars.len() {
            let c = chars[i];
            if c == '\\' {
                let start = i;
                while i < chars.len() && chars[i] == '\\' {
                    i += 1;
                }
                let n = i - start;
                if i < chars.len() && chars[i] == '"' {
                    cur.extend(std::iter::repeat_n('\\', n / 2));
                    if n % 2 == 1 {
                        cur.push('"');
                        i += 1;
                    }
                } else {
                    cur.extend(std::iter::repeat_n('\\', n));
                }
                any = true;
                continue;
            }
            if c == '"' {
                quoted = !quoted;
                any = true;
            } else if (c == ' ' || c == '\t') && !quoted {
                if any {
                    args.push(std::mem::take(&mut cur));
                    any = false;
                }
            } else {
                cur.push(c);
                any = true;
            }
            i += 1;
        }
        if any {
            args.push(cur);
        }
        args
    }

    /// Review M2 of wave 4: on macOS and Linux a PowerShell is never the shell itself at its prompt for rule 11 (it
    /// has no job control: a native program it runs keeps its foreground group), started by omher with or without the
    /// integration, by any name, or put in a shell's place; the other shells read as before.
    #[test]
    fn powershell_is_never_the_shell_itself_on_unix() {
        use crate::fg::{is_shell_process, ShellProgram};
        let none = |_: &str| None::<String>;
        let pwsh = ShellProgram { path: "/opt/microsoft/powershell/7/pwsh".into(), name: "pwsh".into() };
        let ours = plan(&argv(&["/opt/microsoft/powershell/7/pwsh", "-l"]), Shell::Pwsh, Path::new(""), &no_env).unwrap();
        let ours: Vec<&str> = ours.argv.iter().map(|a| a.to_str().unwrap()).collect();
        for v in [ours.clone(), vec!["/opt/microsoft/powershell/7/pwsh", "-l"], vec!["pwsh"], vec!["-pwsh"], vec!["pwsh", "-NoExit", "-Command", "x"]] {
            assert!(!is_shell_process("/opt/microsoft/powershell/7/pwsh", &v, &pwsh, none), "{v:?}");
        }
        // an older PowerShell's name, and PowerShell put in a zsh's place
        let zsh = ShellProgram { path: "/bin/zsh".into(), name: "zsh".into() };
        assert!(!is_shell_process("/opt/microsoft/powershell/6/powershell", &["powershell"], &zsh, none));
        assert!(!is_shell_process("/usr/local/bin/pwsh", &["pwsh", "-l"], &zsh, none));
        // the shells with job control still read as the shell at their prompt
        assert!(is_shell_process("/bin/zsh", &["/bin/zsh", "-l"], &zsh, none));
        assert!(is_shell_process("/usr/bin/bash", &["/usr/bin/bash", "--posix", "-l"], &ShellProgram { path: "/usr/bin/bash".into(), name: "bash".into() }, none));
    }

    /// The scripts send only the marks and the folder: no network, no history, no command text, no program run.
    #[test]
    fn the_scripts_hold_only_marks_and_the_folder() {
        // the one place a script names the history: bash puts back the history file a plain bash picks (review M1)
        const PUT_BACK: [&str; 2] = ["if [[ ${HISTFILE@a} != *x* ]]; then", "  HISTFILE=~/.bash_history"];
        assert!(PUT_BACK.iter().all(|l| BASH.lines().any(|b| b == *l)));
        for text in [ZSHENV, BASH] {
            let code: String = text.lines().filter(|l| !l.trim_start().starts_with('#') && !PUT_BACK.contains(l)).collect::<Vec<_>>().join("\n");
            for bad in ["curl", "wget", "/dev/tcp", "nc ", "history", "fc ", "HISTFILE", "$1", "BASH_COMMAND", "exec ", "eval", "nohup", " & ", "&!", "disown", "osascript", "open "] {
                assert!(!code.contains(bad), "{bad}");
            }
            assert!(code.contains("133;A") && code.contains("133;B") && code.contains("133;C") && code.contains("133;D;"));
            assert!(code.contains("\\e]7;file://"));
            // the redirected variable goes back and the carried one is unset first thing
            assert!(code.contains("builtin unset OMHER_SHELL_"));
            // another integration's marks turn omher's off
            assert!(code.contains("']133;'"));
        }
        // PowerShell: the same, in its own words; the line read is handed back and only tested for being empty
        let ps: String = PWSH.lines().filter(|l| !l.trim_start().starts_with('#')).collect::<Vec<_>>().join("\n");
        for bad in ["Get-History", "Invoke-WebRequest", "Invoke-RestMethod", "Net.WebClient", "Start-Process", "Invoke-Expression", "iex ", "Set-Content", "Out-File", "$env:"] {
            assert!(!ps.contains(bad), "{bad}");
        }
        for mark in ["]133;A", "]133;B", "]133;C", "]133;D;", "]7;file://", "Contains(']133;')"] {
            assert!(ps.contains(mark), "{mark}");
        }
        assert!(ps.contains("[Console]::Write($global:__omher_si_e + ']133;C' + $global:__omher_si_a)"));
        // C carries no command line: the preexec hook ignores its arguments, PS0 has nothing but the mark
        assert!(ZSHENV.contains("builtin print -rn -- $'\\e]133;C\\a'"));
        assert!(BASH.contains("'${__omher_si_none[__omher_si_ran=1]-}'$'\\e]133;C\\a'"));
    }

    #[cfg(unix)]
    #[test]
    fn the_files_are_owner_only_checked_and_written_again_when_changed() {
        use std::os::unix::fs::PermissionsExt;
        let home = scratch("files");
        for shell in [Shell::Zsh, Shell::Bash] {
            let (file, text) = file_for(&home, shell).unwrap();
            assert_eq!(ready(&home, shell), Some(file.clone()));
            assert_eq!(std::fs::read_to_string(&file).unwrap(), text);
            assert_eq!(std::fs::metadata(&file).unwrap().permissions().mode() & 0o777, 0o600);
            for d in [file.parent().unwrap(), file.parent().unwrap().parent().unwrap()] {
                assert_eq!(std::fs::metadata(d).unwrap().permissions().mode() & 0o777, 0o700);
            }
            // changed text, a looser mode, a link: written again from the built-in text
            std::fs::write(&file, "echo changed\n").unwrap();
            assert_eq!(ready(&home, shell), Some(file.clone()));
            assert_eq!(std::fs::read_to_string(&file).unwrap(), text);
            std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o644)).unwrap();
            assert_eq!(ready(&home, shell), Some(file.clone()));
            assert_eq!(std::fs::metadata(&file).unwrap().permissions().mode() & 0o777, 0o600);
            let elsewhere = home.join("elsewhere");
            std::fs::write(&elsewhere, text).unwrap();
            std::fs::remove_file(&file).unwrap();
            std::os::unix::fs::symlink(&elsewhere, &file).unwrap();
            assert_eq!(ready(&home, shell), Some(file.clone()));
            assert!(std::fs::symlink_metadata(&file).unwrap().is_file());
            // zsh would read a compiled copy in its place: none stays
            if shell == Shell::Zsh {
                std::fs::write(file.with_file_name(".zshenv.zwc"), "compiled").unwrap();
                assert_eq!(ready(&home, shell), Some(file.clone()));
                assert!(!file.with_file_name(".zshenv.zwc").exists());
            }
            // no temporary file is left behind
            let left: Vec<_> = std::fs::read_dir(file.parent().unwrap()).unwrap().flatten().map(|e| e.file_name()).collect();
            assert_eq!(left.len(), 1, "{left:?}");
        }
        // a folder that is a link is refused: no integration
        let other = scratch("other");
        let home2 = scratch("linked");
        std::fs::create_dir_all(home2.join(".omher")).unwrap();
        std::os::unix::fs::symlink(&other, home2.join(".omher").join("shell")).unwrap();
        assert_eq!(ready(&home2, Shell::Zsh), None);
        assert!(std::fs::read_dir(&other).unwrap().next().is_none(), "nothing written through the link");
        for d in [home, other, home2] {
            let _ = std::fs::remove_dir_all(d);
        }
    }

    // ---- real shells in a real pseudo-terminal (macOS and Linux; each shell where it is installed) ----------------

    /// A shell running in a pseudo-terminal this test opened itself, with exactly the environment given.
    #[cfg(unix)]
    struct Term {
        master: std::fs::File,
        child: std::process::Child,
        out: std::sync::Arc<std::sync::Mutex<Vec<u8>>>,
        /// the terminal's device, for naming what runs on it when a test fails
        tty: String,
    }

    #[cfg(unix)]
    static PTSNAME: std::sync::Mutex<()> = std::sync::Mutex::new(());

    /// The descriptor `step` returned, now owned here; an error naming the step when it failed.
    #[cfg(unix)]
    fn owned(step: &str, fd: std::os::fd::RawFd) -> Result<std::os::fd::OwnedFd, String> {
        use std::os::fd::FromRawFd;
        if fd < 0 {
            return Err(format!("{step}: {}", std::io::Error::last_os_error()));
        }
        // SAFETY: the call that made it succeeded, and nothing else owns it.
        Ok(unsafe { std::os::fd::OwnedFd::from_raw_fd(fd) })
    }

    /// A copy of the name `ptsname` returned.
    ///
    /// # Safety
    /// `name` is null or a terminated string that stays unchanged during the call (`PTSNAME` is held).
    #[cfg(unix)]
    unsafe fn pts_name(name: *const libc::c_char) -> Result<std::ffi::CString, String> {
        if name.is_null() {
            return Err(format!("ptsname: {}", std::io::Error::last_os_error()));
        }
        Ok(std::ffi::CStr::from_ptr(name).to_owned())
    }

    /// The program's stdin, stdout and stderr, each its own `dup` of the terminal side.
    #[cfg(unix)]
    fn stdio_of(mut dup: impl FnMut() -> std::os::fd::RawFd) -> Result<[std::os::fd::OwnedFd; 3], String> {
        Ok([owned("dup for stdin", dup())?, owned("dup for stdout", dup())?, owned("dup for stderr", dup())?])
    }

    #[cfg(unix)]
    #[test]
    fn a_terminal_that_cannot_be_set_up_says_which_step_failed() {
        use std::os::fd::IntoRawFd;
        // SAFETY: null is what a failed `ptsname` returns.
        assert!(unsafe { pts_name(std::ptr::null()) }.unwrap_err().starts_with("ptsname: "));
        for (i, step) in ["dup for stdin", "dup for stdout", "dup for stderr"].iter().enumerate() {
            let mut calls = 0;
            let got = stdio_of(|| {
                calls += 1;
                if calls > i {
                    return -1;
                }
                std::fs::File::open("/dev/null").unwrap().into_raw_fd()
            });
            assert!(got.unwrap_err().starts_with(&format!("{step}: ")), "{step}");
            assert_eq!(calls, i + 1, "nothing is asked for after {step} failed");
        }
    }

    #[cfg(unix)]
    impl Term {
        fn start(argv: &[OsString], env: &[(String, OsString)], cwd: &Path) -> Term {
            use std::os::fd::AsRawFd;
            use std::os::unix::process::CommandExt;
            use std::process::Command;
            // SAFETY: plain libc calls on descriptors this test owns; `pre_exec` runs only async-signal-safe calls.
            unsafe {
                let master = owned("posix_openpt", libc::posix_openpt(libc::O_RDWR | libc::O_NOCTTY)).unwrap();
                let m = master.as_raw_fd();
                assert_eq!(libc::grantpt(m), 0);
                assert_eq!(libc::unlockpt(m), 0);
                let name = {
                    let _one = PTSNAME.lock().unwrap();
                    pts_name(libc::ptsname(m))
                }
                .unwrap();
                let slave = owned("open the terminal side", libc::open(name.as_ptr(), libc::O_RDWR | libc::O_NOCTTY)).unwrap();
                let s = slave.as_raw_fd();
                let ws = libc::winsize { ws_row: 24, ws_col: 200, ws_xpixel: 0, ws_ypixel: 0 };
                libc::ioctl(s, libc::TIOCSWINSZ, &ws);
                let mut cmd = Command::new(&argv[0]);
                cmd.args(&argv[1..]).env_clear().current_dir(cwd);
                for (k, v) in env {
                    cmd.env(k, v);
                }
                let [stdin, stdout, stderr] = stdio_of(|| libc::dup(s)).unwrap();
                cmd.stdin(stdin).stdout(stdout).stderr(stderr);
                cmd.pre_exec(|| {
                    if libc::setsid() < 0 || libc::ioctl(0, libc::TIOCSCTTY as _, 0) < 0 {
                        return Err(std::io::Error::last_os_error());
                    }
                    Ok(())
                });
                let child = cmd.spawn().unwrap();
                drop(slave);
                let master = std::fs::File::from(master);
                let out = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
                let (mut r, mut w, o) = (master.try_clone().unwrap(), master.try_clone().unwrap(), out.clone());
                std::thread::spawn(move || {
                    use std::io::{Read, Write};
                    let mut buf = [0u8; 8192];
                    while let Ok(n) = r.read(&mut buf) {
                        if n == 0 {
                            break;
                        }
                        // a cursor position query (PowerShell's line editor asks) gets an answer, as a terminal gives
                        if buf[..n].windows(4).any(|x| x == b"\x1b[6n") {
                            let _ = w.write_all(b"\x1b[1;1R");
                        }
                        o.lock().unwrap().extend_from_slice(&buf[..n]);
                    }
                });
                Term { master, child, out, tty: name.to_string_lossy().into_owned() }
            }
        }

        fn text(&self) -> String {
            String::from_utf8_lossy(&self.out.lock().unwrap()).into_owned()
        }

        fn wait(&self, what: &str, ok: impl Fn(&str) -> bool) {
            let until = std::time::Instant::now() + std::time::Duration::from_secs(30);
            while std::time::Instant::now() < until {
                if ok(&self.text()) {
                    return;
                }
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
            let text = self.text();
            panic!("no {what}{} in {text:?}\nprocesses on the terminal:\n{}", psreadline_failure(&text).map(|e| format!(" (PSReadLine failed: {e})")).unwrap_or_default(), self.processes());
        }

        /// What runs on this terminal, with each process's command line as the system shows it (`ps`), so a failure
        /// says which argv the shell really had (review S10: pwsh's login start runs itself again).
        fn processes(&self) -> String {
            let tty = self.tty.trim_start_matches("/dev/");
            std::process::Command::new("ps").args(["-o", "pid=,pgid=,args=", "-t", tty]).output().map(|o| String::from_utf8_lossy(&o.stdout).into_owned()).unwrap_or_else(|e| e.to_string())
        }

        /// Whether the shell (`program`) is itself at its prompt in front of this terminal, as rule 11's check reads
        /// it (`Sessions::shell_in_front`: the foreground group's leader is the shell's process and still runs a shell).
        fn shell_in_front(&self, argv: &[OsString]) -> Option<bool> {
            use std::os::fd::AsRawFd;
            // SAFETY: tcgetpgrp only reads the terminal's foreground group.
            let fg = unsafe { libc::tcgetpgrp(self.master.as_raw_fd()) };
            let (fg, pid) = (u32::try_from(fg).ok()?, self.child.id());
            let program = Path::new(&argv[0]);
            let shell = crate::fg::ShellProgram { path: std::fs::canonicalize(program).ok()?, name: program.file_name()?.to_string_lossy().into_owned() };
            let mut probe = crate::fg::Probe::default();
            probe.argv_always = true;
            if fg == pid {
                let _ = probe.agent(fg);
            }
            probe.other(Some(fg), Some(pid), Some(&shell)).map(|other| !other)
        }

        /// The shell started as `argv` reads as itself at its prompt, and not once `replace` (a command that puts
        /// another program in its place) ran.
        fn front_then_replaced(&mut self, argv: &[OsString], replace: &str) {
            self.wait("the shell in front", |_| self.shell_in_front(argv) == Some(true));
            self.line(replace);
            self.wait("another program in front", |_| self.shell_in_front(argv) == Some(false));
        }

        fn line(&mut self, s: &str) {
            use std::io::Write;
            self.master.write_all(s.as_bytes()).unwrap();
            self.master.write_all(b"\r").unwrap();
        }
    }

    #[cfg(unix)]
    impl Drop for Term {
        fn drop(&mut self) {
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
    }

    /// The OSC 133 marks in `out`, in order: `A`, `B`, `C`, `D0`, `D1`, … (`D` with its exit code).
    #[cfg(unix)]
    fn marks(out: &str) -> Vec<String> {
        out.split("\x1b]133;").skip(1).map(|m| m.split('\x07').next().unwrap_or("").replace(';', "")).collect()
    }

    /// The folders OSC 7 reported in `out`, as they were sent.
    #[cfg(unix)]
    fn folders(out: &str) -> Vec<String> {
        out.split("\x1b]7;").skip(1).map(|m| m.split('\x07').next().unwrap_or("").to_string()).collect()
    }

    /// `path` as omher's scripts send it: `file://<this computer>` and the path percent-encoded byte by byte.
    #[cfg(unix)]
    fn osc7_of(path: &Path) -> String {
        let mut s = format!("file://{}", crate::this_host::name());
        for b in path.to_str().unwrap().bytes() {
            if b.is_ascii_alphanumeric() || b"/._~-".contains(&b) {
                s.push(b as char);
            } else {
                s.push_str(&format!("%{b:02X}"));
            }
        }
        s
    }

    /// The programs a test runs: the first of `paths` that is an executable file (and, for bash, new enough).
    #[cfg(unix)]
    fn installed(paths: &[&str], bash: bool) -> Option<PathBuf> {
        paths.iter().map(PathBuf::from).find(|p| crate::sessions::is_program_file(p) && (!bash || bash_new_enough(bash_version(p))))
    }

    #[cfg(unix)]
    const ZSHES: [&str; 4] = ["/bin/zsh", "/usr/bin/zsh", "/opt/homebrew/bin/zsh", "/usr/local/bin/zsh"];
    #[cfg(unix)]
    const BASHES: [&str; 5] = ["/opt/homebrew/bin/bash", "/usr/local/bin/bash", "/bin/bash", "/usr/bin/bash", "/home/linuxbrew/.linuxbrew/bin/bash"];

    /// The environment a test shell starts with: a home of its own, the integration's plan for it, and `extra`.
    #[cfg(unix)]
    fn env_for(home: &Path, plan: &Plan, extra: &[(&str, &str)]) -> Vec<(String, OsString)> {
        let mut env: Vec<(String, OsString)> = [("HOME", home.as_os_str()), ("PATH", "/usr/bin:/bin".as_ref()), ("TERM", "xterm-256color".as_ref())].iter().map(|(k, v)| (k.to_string(), v.to_os_string())).collect();
        // the temporary folder the session gives every program, as omher's own start passes it on (macOS's launchd sets
        // it for an app): without it .NET's named mutexes on macOS have no folder, and PSReadLine fails to start
        // (CI macOS, PowerShell 7.6.10: `lstat("")` creating `PSReadLineHistoryFile_<n>`)
        if let Some(tmp) = std::env::var_os("TMPDIR").filter(|t| !t.is_empty()) {
            env.push(("TMPDIR".to_string(), tmp));
        }
        env.extend(extra.iter().map(|(k, v)| (k.to_string(), OsString::from(v))));
        for (k, v) in &plan.set {
            env.retain(|(e, _)| e != k);
            env.push((k.to_string(), v.clone()));
        }
        env.retain(|(e, _)| !plan.remove.contains(&e.as_str()));
        env
    }

    /// The variables the shell's own children see, by `/usr/bin/env` written to `file`.
    #[cfg(unix)]
    fn child_env(t: &mut Term, file: &Path, done: &str) -> String {
        t.line(&format!("/usr/bin/env > '{}'; echo \"{}\"\"{}\"", file.display(), &done[..1], &done[1..]));
        t.wait(done, |o| o.contains(done));
        std::fs::read_to_string(file).unwrap()
    }

    /// The same session for zsh and bash: the person's files ran in order, each command's marks came in order with its
    /// exit code (an empty line sends no `C` or `D`), OSC 7 named each folder (a space and a non-ASCII letter encoded),
    /// and a program the shell starts sees none of omher's variables.
    #[cfg(unix)]
    fn a_session(t: &mut Term, home: &Path, order: &str) {
        let reads = |n: usize| move |o: &str| line_editor_reads(o, MARK_B, n, false);
        t.wait("the line editor at the first prompt", reads(1));
        t.line("echo \"OR\"\"DER=$ORDER\"");
        t.wait("the person's files", |o| o.contains(order));
        t.wait("the line editor at the second prompt", reads(2));
        t.line("false");
        t.wait("the line editor at the third prompt", reads(3));
        t.line("");
        t.wait("the line editor at the fourth prompt", reads(4));
        let env = child_env(t, &home.join("env.txt"), "S3");
        let odd = home.join("dir é x");
        std::fs::create_dir_all(&odd).unwrap();
        t.wait("the line editor at the fifth prompt", reads(5));
        t.line("cd 'dir é x'");
        let want = osc7_of(&odd);
        t.wait("the new folder", |o| folders(o).last() == Some(&want));
        t.wait("a prompt", |o| marks(o).iter().filter(|m| *m == "B").count() >= 6);
        let out = t.text();
        let want_marks = ["A", "B", "C", "D0", "A", "B", "C", "D1", "A", "B", "A", "B", "C", "D0", "A", "B", "C", "D0", "A", "B"];
        assert_eq!(marks(&out), want_marks, "{out:?}");
        assert_eq!(folders(&out).first(), Some(&osc7_of(home)));
        for gone in ["ZDOTDIR=", "OMHER_SHELL_", "ENV=", "POSIXLY_CORRECT="] {
            assert!(!env.lines().any(|l| l.starts_with(gone)), "{gone} in {env}");
        }
    }

    #[cfg(unix)]
    #[test]
    fn zsh_in_a_real_terminal_sends_the_marks_after_the_persons_own_files() {
        let Some(zsh) = installed(&ZSHES, false) else {
            eprintln!("no zsh on this computer: nothing to run");
            return;
        };
        let home = scratch("zsh");
        for f in ["zshenv", "zprofile", "zshrc", "zlogin"] {
            std::fs::write(home.join(format!(".{f}")), format!("ORDER+=\" {f}\"\n")).unwrap();
        }
        // the person's own `nounset`: omher's hooks read no unset variable
        std::fs::write(home.join(".zshrc"), "ORDER+=\" zshrc\"\nPS1='P> '\nsetopt nounset\n").unwrap();
        let a = vec![zsh.into_os_string(), OsString::from("-l")];
        let p = plan(&a, Shell::Zsh, ready(&home, Shell::Zsh).unwrap().parent().unwrap(), &no_env).unwrap();
        let mut t = Term::start(&p.argv, &env_for(&home, &p, &[]), &home);
        a_session(&mut t, &home, "ORDER= zshenv zprofile zshrc zlogin");
        drop(t);

        // the person's own ZDOTDIR: their files from there, and it is theirs again in what the shell starts
        let theirs = home.join("zdot");
        std::fs::create_dir_all(&theirs).unwrap();
        std::fs::write(theirs.join(".zshrc"), "ORDER+=\" their-zshrc\"\nPS1='Q> '\n").unwrap();
        std::fs::write(theirs.join(".zshenv"), "ORDER+=\" their-zshenv\"\n").unwrap();
        let tz = theirs.to_str().unwrap();
        let env_of = |k: &str| (k == "ZDOTDIR").then(|| OsString::from(tz));
        let p = plan(&a, Shell::Zsh, ready(&home, Shell::Zsh).unwrap().parent().unwrap(), &env_of).unwrap();
        let mut t = Term::start(&p.argv, &env_for(&home, &p, &[("ZDOTDIR", tz)]), &home);
        t.wait("the line editor at the first prompt", |o| line_editor_reads(o, MARK_B, 1, false));
        t.line("echo \"OR\"\"DER=$ORDER\"");
        t.wait("their files", |o| o.contains("ORDER= their-zshenv their-zshrc"));
        t.wait("the line editor at the second prompt", |o| line_editor_reads(o, MARK_B, 2, false));
        let env = child_env(&mut t, &home.join("env2.txt"), "S9");
        assert!(env.lines().any(|l| l == format!("ZDOTDIR={tz}")), "{env}");
        assert!(!env.contains("OMHER_SHELL_"), "{env}");
        t.wait("the line editor at the third prompt", |o| line_editor_reads(o, MARK_B, 3, false));
        t.front_then_replaced(&p.argv, "exec sleep 30");
        drop(t);

        // another integration already sends the marks: omher sends none of its own, and still the folder
        std::fs::write(home.join(".zshrc"), "PS1='P> '\nmine_precmd() { print -n '\\e]133;A\\a' }\nprecmd_functions+=(mine_precmd)\n").unwrap();
        let mut t = Term::start(&p.argv, &env_for(&home, &plan(&a, Shell::Zsh, ready(&home, Shell::Zsh).unwrap().parent().unwrap(), &no_env).unwrap(), &[]), &home);
        // no marks of omher's: the prompt's own text, which zle or readline draws, says the line editor reads
        t.wait("the line editor at the first prompt", |o| !folders(o).is_empty() && line_editor_reads(o, "P> ", 1, false));
        t.line("true");
        t.wait("the line editor at the second prompt", |o| marks(o).len() >= 2 && line_editor_reads(o, "P> ", 2, false));
        t.line("echo \"S\"\"5\"");
        t.wait("S5", |o| o.contains("S5"));
        t.wait("a third prompt", |o| marks(o).len() >= 3 && line_editor_reads(o, "P> ", 3, false));
        let out = t.text();
        assert!(marks(&out).iter().all(|m| m == "A"), "{out:?}");
        assert!(folders(&out).len() >= 3, "{out:?}");
        drop(t);
        let _ = std::fs::remove_dir_all(&home);
    }

    /// What a person can observe of a bash, as one text: its `set -o` and `shopt` options, its variables, its function
    /// names, what it exports, how much history it loaded and its history file. Variables that change by themselves
    /// (time, process ids, the last command) and omher's own prompt hooks are left out.
    #[cfg(unix)]
    fn bash_state(t: &mut Term, file: &Path, done: &str) -> Vec<String> {
        // in a subshell without the prompt variables omher's hooks extend: bash before 5.2 prints a value holding a
        // line feed (omher's PROMPT_COMMAND) across several lines in `declare -p`, which this line-wise comparison
        // would read as extra lines (CI's bash 5.1 showed one empty line)
        let command = format!("( unset PROMPT_COMMAND PS0 PS1; set -o; shopt; declare -p; declare -F; export -p; history | wc -l; echo \"HF=$HISTFILE\" ) > '{}' 2>&1; echo \"{}\"\"{}\"", file.display(), &done[..1], &done[1..]);
        // Readline echoes the command before the file is complete. Only the final echo may contain the marker.
        assert!(!command.contains(done), "completion marker already present in the echoed command");
        t.line(&command);
        t.wait(done, |o| o.contains(done));
        const MOVING: [&str; 20] = [
            "BASH_ARGC", "BASH_ARGV", "BASH_LINENO", "BASH_SOURCE", "FUNCNAME", "RANDOM", "SRANDOM", "SECONDS", "EPOCHREALTIME", "EPOCHSECONDS", "BASHPID", "PPID", "_", "BASH_COMMAND", "COLUMNS", "LINES", "PIPESTATUS", "HISTCMD", "PS1", "BASH_REMATCH",
        ];
        let name = |l: &str| -> Option<String> {
            let rest = l.strip_prefix("declare ")?;
            let rest = rest.split_once(' ').map(|(flags, r)| if flags.starts_with('-') { r } else { rest }).unwrap_or(rest);
            Some(rest.split('=').next().unwrap_or(rest).to_string())
        };
        std::fs::read_to_string(file).unwrap().lines().filter(|l| !l.contains("__omher_si") && !name(l).is_some_and(|n| MOVING.contains(&n.as_str()) || n == "BASH_SUBSHELL")).map(str::to_string).collect()
    }

    /// M1 of the wave 4 review: a bash started `--posix -l` with omher's `ENV` is, once its first prompt is up, the same
    /// as a plain `bash -l` in the same home in all a person can observe (options, variables, functions, exports, the
    /// history file and the history it loaded), apart from omher's prompt hooks; and after it ends, the home holds
    /// the same files (no `~/.sh_history`).
    #[cfg(unix)]
    #[test]
    fn bash_with_omhers_integration_is_a_plain_login_bash() {
        let Some(bash) = installed(&BASHES, true) else {
            eprintln!("no bash {BASH_MIN_MAJOR}.{BASH_MIN_MINOR} or later on this computer: nothing to run");
            return;
        };
        let home = scratch("bash-same");
        std::fs::write(home.join(".bash_profile"), "PS1='P> '\n").unwrap();
        let a = vec![bash.into_os_string(), OsString::from("-l")];
        let p = plan(&a, Shell::Bash, &ready(&home, Shell::Bash).unwrap(), &no_env).unwrap();
        let plain = Plan { argv: a.clone(), set: vec![], remove: vec![] };
        // an exported function, as a person's own environment may hold one
        let fun = [("BASH_FUNC_myfn%%", "() {  echo mine\n}")];
        let mut seen = vec![];
        for (which, plan) in [("plain", &plain), ("omher", &p)] {
            std::fs::write(home.join(".bash_history"), "echo one\necho two\necho three\n").unwrap();
            let mut t = Term::start(&plan.argv, &env_for(&home, plan, &fun), &home);
            t.wait("the line editor at the first prompt", |o| line_editor_reads(o, "P> ", 1, false));
            let state = bash_state(&mut t, &home.parent().unwrap().join(format!("omher-si-state-{which}-{}.txt", std::process::id())), "OMHER_BASH_STATE_SAVED");
            t.wait("the line editor at the second prompt", |o| line_editor_reads(o, "P> ", 2, false));
            t.line("exit");
            let until = std::time::Instant::now() + std::time::Duration::from_secs(30);
            while t.child.try_wait().unwrap().is_none() && std::time::Instant::now() < until {
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
            let mut files: Vec<String> = std::fs::read_dir(&home).unwrap().flatten().map(|e| e.file_name().to_string_lossy().into_owned()).filter(|n| n != ".omher").collect();
            files.sort();
            seen.push((state, files));
            drop(t);
        }
        let (omher, plain) = (seen.pop().unwrap(), seen.pop().unwrap());
        assert_eq!(omher.1, plain.1, "the files in the home");
        let missing: Vec<_> = plain.0.iter().filter(|l| !omher.0.contains(l)).collect();
        let extra: Vec<_> = omher.0.iter().filter(|l| !plain.0.contains(l)).collect();
        let shown = |v: &Vec<String>| {
            let all = v.join("\n");
            let cut: String = all.chars().take(6000).collect();
            format!("{} lines, first 6000 characters: {cut:?}", v.len())
        };
        assert!(missing.is_empty() && extra.is_empty(), "plain only: {missing:#?}\nomher only: {extra:#?}\nplain: {}\nomher: {}", shown(&plain.0), shown(&omher.0));
        assert!(plain.0.iter().any(|l| l.trim() == "4"), "the history was loaded: {:?}", plain.0);
        for f in std::fs::read_dir(home.parent().unwrap()).unwrap().flatten() {
            if f.file_name().to_string_lossy().starts_with("omher-si-state-") && f.file_name().to_string_lossy().ends_with(&format!("-{}.txt", std::process::id())) {
                let _ = std::fs::remove_file(f.path());
            }
        }
        let _ = std::fs::remove_dir_all(&home);
    }

    #[cfg(unix)]
    #[test]
    fn bash_in_a_real_terminal_sends_the_marks_after_the_persons_own_files() {
        // macOS's /bin/bash 3.2 gets no integration at all
        if crate::sessions::is_program_file(Path::new("/bin/bash")) && !bash_new_enough(bash_version(Path::new("/bin/bash"))) {
            assert_eq!(for_shell(&[OsString::from("/bin/bash"), OsString::from("-l")], &scratch("old-bash")), None);
        }
        let Some(bash) = installed(&BASHES, true) else {
            eprintln!("no bash {BASH_MIN_MAJOR}.{BASH_MIN_MINOR} or later on this computer: nothing to run");
            return;
        };
        let home = scratch("bash");
        // `set -u` of the person's own: omher's hooks read no unset variable
        std::fs::write(home.join(".bash_profile"), "ORDER+=\" bash_profile\"\nPS1='P> '\nset -u\n").unwrap();
        // only the first of the three is read, as bash does
        std::fs::write(home.join(".profile"), "ORDER+=\" profile\"\n").unwrap();
        std::fs::write(home.join(".bash_logout"), "echo \"LOG\"\"OUT-RAN\"\n").unwrap();
        let a = vec![bash.into_os_string(), OsString::from("-l")];
        let p = plan(&a, Shell::Bash, &ready(&home, Shell::Bash).unwrap(), &no_env).unwrap();
        let mut t = Term::start(&p.argv, &env_for(&home, &p, &[]), &home);
        a_session(&mut t, &home, "ORDER= bash_profile\r");
        // still a login shell, POSIX mode off, and its logout file runs
        t.line("shopt -q login_shell && echo \"LOG\"\"IN\"; shopt -oq posix || echo \"NOPO\"\"SIX\"");
        t.wait("login, no posix", |o| o.contains("LOGIN") && o.contains("NOPOSIX"));
        t.wait("the line editor at the seventh prompt", |o| line_editor_reads(o, MARK_B, 7, false));
        t.line("exit");
        t.wait("the logout file", |o| o.contains("LOGOUT-RAN"));
        drop(t);

        // the person's own ENV is theirs again in what the shell starts (and, as for any login bash, not read)
        std::fs::write(home.join("their.env"), "echo \"EN\"\"V-READ\"\n").unwrap();
        let theirs = home.join("their.env");
        let te = theirs.to_str().unwrap();
        let env_of = |k: &str| (k == "ENV").then(|| OsString::from(te));
        let p2 = plan(&a, Shell::Bash, &ready(&home, Shell::Bash).unwrap(), &env_of).unwrap();
        let mut t = Term::start(&p2.argv, &env_for(&home, &p2, &[("ENV", te)]), &home);
        t.wait("the line editor at the first prompt", |o| line_editor_reads(o, MARK_B, 1, false));
        let env = child_env(&mut t, &home.join("env2.txt"), "S9");
        assert!(env.lines().any(|l| l == format!("ENV={te}")), "{env}");
        assert!(!env.contains("OMHER_SHELL_") && !t.text().contains("ENV-READ"), "{env}");
        t.wait("the line editor at the second prompt", |o| line_editor_reads(o, MARK_B, 2, false));
        // `bash --posix -l` is the shell itself at its prompt (rule 11's foreground check)
        t.front_then_replaced(&p.argv, "exec sleep 30");
        drop(t);

        // another integration already sends the marks: omher sends none of its own, and still the folder
        std::fs::write(home.join(".bash_profile"), "PS1='P> '\nmine() { printf '\\e]133;A\\a'; }\nPROMPT_COMMAND=mine\n").unwrap();
        let mut t = Term::start(&p.argv, &env_for(&home, &p, &[]), &home);
        // no marks of omher's: the prompt's own text, which zle or readline draws, says the line editor reads
        t.wait("the line editor at the first prompt", |o| !folders(o).is_empty() && line_editor_reads(o, "P> ", 1, false));
        t.line("true");
        t.wait("the line editor at the second prompt", |o| marks(o).len() >= 2 && line_editor_reads(o, "P> ", 2, false));
        t.line("echo \"S\"\"5\"");
        t.wait("S5", |o| o.contains("S5"));
        t.wait("a third prompt", |o| marks(o).len() >= 3 && line_editor_reads(o, "P> ", 3, false));
        let out = t.text();
        assert!(marks(&out).iter().all(|m| m == "A"), "{out:?}");
        assert!(folders(&out).len() >= 3, "{out:?}");
        drop(t);
        let _ = std::fs::remove_dir_all(&home);
    }

    /// PowerShell in a real terminal where `pwsh` is on PATH (GitHub's Linux and macOS runners have it; this test
    /// prints that it did nothing where it is not): started as omher starts it (`pwsh -l` plus the three arguments),
    /// the person's profile ran first and its prompt still draws, with the command's own `$?`; the marks come in order
    /// with exit codes, OSC 7 names each folder, rule 11's check never reads it as the shell itself (it has no job
    /// control), and a prompt that already sends marks gets none from omher. A failure names the command lines that
    /// ran on the terminal. Windows PowerShell 5.1 and Windows' pseudo-console are
    /// not run by any test (the pure tests cover their argv).
    #[cfg(unix)]
    #[test]
    fn powershell_in_a_real_terminal_sends_the_marks_after_the_persons_profile() {
        let path = std::env::var_os("PATH").unwrap_or_default();
        let Some(pwsh) = std::env::split_paths(&path).map(|d| d.join("pwsh")).find(|p| crate::sessions::is_program_file(p)) else {
            eprintln!("no pwsh on PATH: the PowerShell terminal test did nothing here");
            return;
        };
        let home = scratch("pwsh");
        let profile_dir = home.join(".config").join("powershell");
        std::fs::create_dir_all(&profile_dir).unwrap();
        let profile = profile_dir.join("Microsoft.PowerShell_profile.ps1");
        // the person's own prompt tells a failed command by `$?`. Predictions off: PSReadLine's inline prediction from
        // history draws an earlier command after the cursor while one is typed (CI macOS showed `('S'+'3')` while S5
        // was typed), which only muddles this transcript; it is the person's-profile part of the test.
        let no_predictions = "Set-PSReadLineOption -PredictionSource None\n";
        std::fs::write(&profile, format!("{no_predictions}$global:ORDER = 'profile'\nfunction prompt {{ if ($?) {{ 'P> ' }} else {{ 'E> ' }} }}\n")).unwrap();
        let a = vec![pwsh.clone().into_os_string(), OsString::from("-l")];
        let p = plan(&a, Shell::Pwsh, Path::new(""), &no_env).unwrap();
        let path_env = format!("{}:/usr/bin:/bin", pwsh.parent().unwrap().display());
        let quiet = [("PATH", path_env.as_str()), ("POWERSHELL_TELEMETRY_OPTOUT", "1"), ("POWERSHELL_UPDATECHECK", "Off")];
        let count = |o: &str, m: &str| marks(o).iter().filter(|x| *x == m).count();
        // the line editor reads: the `n`th prompt is drawn (its mark `mark` came) and PSReadLine has asked where the
        // cursor is after it (`ESC[6n`, which `Term` answers before it shows the text), as it does when ReadLine
        // starts. A person types only then; a line typed earlier lands before the line editor and can be lost
        // (CI macOS: typed after `133;A` alone, its Enter never ran).
        let reading = |o: &str, mark: &str, n: usize| line_editor_reads(o, &format!("\x1b]133;{mark}\x07"), n, true);
        // a command's end: the `n`th `D` mark
        let ended = |o: &str, n: usize| marks(o).iter().filter(|x| x.starts_with('D')).count() >= n;
        let mut t = Term::start(&p.argv, &env_for(&home, &p, &quiet), &home);
        t.wait("the line editor at the first prompt", |o| reading(o, "B", 1));
        t.line("Write-Output ('OR'+'DER='+$global:ORDER)");
        t.wait("the first command's end", |o| ended(o, 1));
        t.wait("the person's profile", |o| o.contains("ORDER=profile"));
        t.wait("the line editor at the second prompt", |o| reading(o, "B", 2));
        t.line("false");
        t.wait("the second command's end", |o| ended(o, 2));
        t.wait("the line editor at the third prompt", |o| reading(o, "B", 3));
        t.line("");
        t.wait("the line editor at the fourth prompt", |o| reading(o, "B", 4));
        t.line("Write-Output ('S'+'3')");
        t.wait("the third command's end", |o| ended(o, 3));
        t.wait("S3", |o| o.contains("S3"));
        t.wait("the line editor at the fifth prompt", |o| reading(o, "B", 5));
        let odd = home.join("dir é x");
        std::fs::create_dir_all(&odd).unwrap();
        t.line("Set-Location 'dir é x'");
        t.wait("the fourth command's end", |o| ended(o, 4));
        let want = osc7_of(&odd);
        t.wait("the new folder", |o| folders(o).last() == Some(&want));
        t.wait("the sixth prompt", |o| count(o, "B") >= 6);
        let out = t.text();
        let want_marks = ["A", "B", "C", "D0", "A", "B", "C", "D1", "A", "B", "A", "B", "C", "D0", "A", "B", "C", "D0", "A", "B"];
        let ps = t.processes();
        let failed = psreadline_failure(&out).map(|e| format!("PSReadLine failed: {e}\n")).unwrap_or_default();
        assert_eq!(marks(&out), want_marks, "{failed}{out:?}\nprocesses on the terminal:\n{ps}");
        assert_eq!(folders(&out).first(), Some(&osc7_of(&home)), "{ps}");
        // the person's prompt drew each prompt, and saw `false` fail
        assert!(out.contains("\x1b]133;A\x07E> \x1b]133;B\x07"), "{out:?}\n{ps}");
        assert!(out.contains("\x1b]133;A\x07P> \x1b]133;B\x07"), "{out:?}\n{ps}");
        // never the shell itself for rule 11, at its prompt too (review M2: no job control)
        assert_eq!(t.shell_in_front(&p.argv), Some(false), "{ps}");
        drop(t);

        // a prompt that already sends the marks (`A` only): omher sends none of its own, and still the folder
        std::fs::write(&profile, format!("{no_predictions}function prompt {{ \"$([char]27)]133;A$([char]7)P> \" }}\n")).unwrap();
        let mut t = Term::start(&p.argv, &env_for(&home, &p, &quiet), &home);
        t.wait("the line editor at the first prompt", |o| !folders(o).is_empty() && reading(o, "A", 1));
        t.line("Write-Output ('S'+'5')");
        t.wait("the line editor at the second prompt", |o| folders(o).len() >= 2 && reading(o, "A", 2));
        t.wait("S5", |o| o.contains("S5"));
        let out = t.text();
        assert!(marks(&out).iter().all(|m| m == "A"), "{out:?}");
        drop(t);
        let _ = std::fs::remove_dir_all(&home);
    }
}
