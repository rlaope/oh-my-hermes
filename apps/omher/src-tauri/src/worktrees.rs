//! Safe phone/desktop Git worktree lifecycle (create and remove) with strict ref/path validation,
//! active-session occupancy checks (including live Linux `/proc/<pid>/cwd`), dirty-tree refusal,
//! and `session_end::may_start()` gating (BOUNDARY rule 116).

use std::ffi::OsStr;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use serde::Serialize;

const MAX_BRANCH_LEN: usize = 120;
const MAX_FOLDER_LEN: usize = 100;
const MAX_OUT: u64 = 16 << 20;

// The page can see only some programs and can disappear before they stop.
// Keep the original folder reserved from admission to process exit, including
// a terminal that changes directory and a chat between messages.
pub(crate) struct FolderUse {
    path: PathBuf,
    removing: bool,
    #[cfg(unix)]
    _locks: Vec<std::fs::File>,
}

const OCCUPIED: &str = "cannot remove worktree while a running session is using it";

pub(crate) fn occupy(cwd: &Path) -> Result<std::sync::Arc<FolderUse>, String> {
    reserve(cwd, false)
}

fn reserve(cwd: &Path, removing: bool) -> Result<std::sync::Arc<FolderUse>, String> {
    use std::sync::{Arc, Mutex, Weak};
    static ACTIVE: Mutex<Vec<Weak<FolderUse>>> = Mutex::new(Vec::new());
    let path = std::fs::canonicalize(cwd).map_err(|e| format!("cannot identify folder: {e}"))?;
    // The daemon is a separate process. On Unix both processes also lock the
    // linked tree's directory itself. Never wait for a terminal to exit.
    #[cfg(unix)]
    let mut locks = Vec::new();
    #[cfg(unix)]
    for dir in path.ancestors() {
        use std::os::unix::fs::OpenOptionsExt;
        if !(removing && dir == path) && !dir.join(".git").is_file() {
            continue;
        }
        let file = std::fs::OpenOptions::new().read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_DIRECTORY)
            .open(dir).map_err(|e| format!("cannot check worktree: {e}"))?;
        if removing && dir == path {
            file.try_lock().map_err(|_| OCCUPIED.to_string())?;
        } else {
            file.try_lock_shared().map_err(|_| OCCUPIED.to_string())?;
        }
        locks.push(file);
    }
    let mut active = ACTIVE.lock().map_err(|_| OCCUPIED.to_string())?;
    active.retain(|entry| entry.strong_count() > 0);
    for other in active.iter().filter_map(Weak::upgrade) {
        if (other.removing && path.starts_with(&other.path)) || (removing && other.path.starts_with(&path)) {
            return Err(OCCUPIED.into());
        }
    }
    let claim = Arc::new(FolderUse {
        path,
        removing,
        #[cfg(unix)]
        _locks: locks,
    });
    active.push(Arc::downgrade(&claim));
    Ok(claim)
}

/// Result returned after creating a new linked Git worktree.
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct CreatedWorktree {
    pub path: String,
    pub branch: String,
    pub head: String,
}

/// Strictly validate a new Git branch name against flag injection, traversal, and illegal ref syntax.
pub fn validate_branch(raw: &str) -> Result<String, String> {
    let branch = raw.trim();
    if branch.is_empty() || branch.len() > MAX_BRANCH_LEN {
        return Err("invalid branch name".into());
    }
    if branch.starts_with('-')
        || branch.starts_with('/')
        || branch.ends_with('/')
        || branch.ends_with('.')
        || branch.ends_with(".lock")
        || branch.contains("..")
        || branch.contains("//")
        || branch.contains("@{")
    {
        return Err("invalid branch name".into());
    }
    if !branch
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'/' | b'-'))
    {
        return Err("invalid branch name".into());
    }
    for seg in branch.split('/') {
        if seg.is_empty() || seg == "." || seg == ".." || seg.starts_with('.') || seg.ends_with(".lock") {
            return Err("invalid branch name".into());
        }
    }
    Ok(branch.to_string())
}

/// Strictly validate a single safe sibling folder basename (no path separators, traversal, or control chars).
pub fn validate_folder_name(raw: &str) -> Result<String, String> {
    let name = raw.trim();
    if name.is_empty() || name.len() > MAX_FOLDER_LEN {
        return Err("invalid folder name".into());
    }
    if name == "."
        || name == ".."
        || name.starts_with('-')
        || name.starts_with('.')
        || name.contains('/')
        || name.contains('\\')
        || name.contains("..")
    {
        return Err("invalid folder name".into());
    }
    if !name
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
    {
        return Err("invalid folder name".into());
    }
    Ok(name.to_string())
}

/// Shared lifetime and bounded pipes for fixed git worktree commands.
fn run_prepared(mut cmd: Command) -> Result<crate::tasks::Ran, String> {
    crate::session_end::may_start()?;
    let program = cmd.get_program().to_owned();
    let exe = Path::new(&program);
    crate::bridge::no_console_window(&mut cmd);
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
    let mut child = cmd.spawn().map_err(|e| format!("could not start {}: {e}", exe.display()))?;
    let tree = crate::sessions::ProcessTree::adopt(&child);
    let so = child.stdout.take();
    let se = child.stderr.take();
    let to = std::thread::spawn(move || {
        let mut b = Vec::new();
        if let Some(mut so) = so {
            (&mut so).take(MAX_OUT + 1).read_to_end(&mut b).map_err(|e| e.to_string())?;
            if b.len() as u64 > MAX_OUT {
                return Err("command output exceeded the limit".to_string());
            }
        }
        Ok(b)
    });
    let te = std::thread::spawn(move || {
        let mut b = Vec::new();
        if let Some(mut se) = se {
            let _ = (&mut se).take(64 * 1024).read_to_end(&mut b);
        }
        b
    });
    let start = Instant::now();
    #[cfg(any(target_os = "linux", target_os = "macos"))]
    let mut exited = None;
    let code = loop {
        let quitting = crate::session_end::may_start().is_err();
        if quitting || start.elapsed() >= crate::tasks::TIMEOUT {
            if let Some(tree) = &tree {
                tree.kill();
            }
            let _ = child.kill();
            let _ = child.wait();
            return if quitting {
                Err(format!("{} was stopped: omher is quitting", exe.file_name().unwrap_or_default().to_string_lossy()))
            } else {
                Err(format!(
                    "{} did not answer within {} seconds",
                    exe.file_name().unwrap_or_default().to_string_lossy(),
                    crate::tasks::TIMEOUT.as_secs()
                ))
            };
        }
        #[cfg(any(target_os = "linux", target_os = "macos"))]
        if !to.is_finished() || !te.is_finished() {
            match crate::process_tree::exit_observed(child.id(), false) {
                Some(true) if exited.get_or_insert_with(Instant::now).elapsed() >= Duration::from_millis(200) => {
                    if let Some(tree) = &tree {
                        tree.kill();
                    }
                }
                Some(_) => {
                    std::thread::sleep(Duration::from_millis(20));
                    continue;
                }
                None => {}
            }
        }
        match child.try_wait() {
            Ok(Some(st)) => break st.code(),
            Ok(None) => std::thread::sleep(Duration::from_millis(40)),
            Err(e) => return Err(e.to_string()),
        }
    };
    #[cfg(windows)]
    if let Some(tree) = &tree {
        tree.kill();
    }
    let drain = Instant::now() + Duration::from_millis(500);
    while !to.is_finished() || !te.is_finished() {
        if Instant::now() >= drain || crate::session_end::may_start().is_err() {
            return Err("could not finish reading the command output".into());
        }
        std::thread::sleep(Duration::from_millis(5));
    }
    let out = String::from_utf8_lossy(&to.join().map_err(|_| "command output unavailable")??).into_owned();
    let err = String::from_utf8_lossy(&te.join().unwrap_or_default()).into_owned();
    Ok(crate::tasks::Ran { code, out, err })
}

/// Strip the Windows verbatim `\\?\` prefix before passing a canonicalized path to `git` or returning it to callers.
fn git_path(p: &Path) -> PathBuf {
    #[cfg(windows)]
    {
        if let Some(s) = p.to_str() {
            return PathBuf::from(crate::file_links::plain_windows(s));
        }
    }
    p.to_path_buf()
}

/// Run a fixed `git` invocation under `repo` with lazy-fetch and network protocols disabled.
fn run_git(repo: &Path, args: &[&OsStr]) -> Result<crate::tasks::Ran, String> {
    crate::session_end::may_start()?;
    let mut cmd = Command::new("git");
    for (key, _) in std::env::vars_os() {
        if key.to_string_lossy().to_ascii_uppercase().starts_with("GIT_") {
            cmd.env_remove(key);
        }
    }
    #[cfg(windows)]
    const HOOKS_OFF: &str = "core.hooksPath=NUL";
    #[cfg(not(windows))]
    const HOOKS_OFF: &str = "core.hooksPath=/dev/null";
    let repo_arg = git_path(repo);
    cmd.args(["-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", HOOKS_OFF])
        .arg("-C")
        .arg(&repo_arg)
        .args(args)
        .env("GIT_NO_LAZY_FETCH", "1")
        .env("GIT_ALLOW_PROTOCOL", "")
        .env("GIT_TERMINAL_PROMPT", "0")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    crate::appimage::host_env(&mut cmd);
    run_prepared(cmd)
}

fn reject_symlink_path(p: &Path, label: &str) -> Result<(), String> {
    let meta = std::fs::symlink_metadata(p).map_err(|e| format!("{label} is not accessible: {e}"))?;
    if meta.file_type().is_symlink() {
        return Err(format!("{label} cannot be a symlink"));
    }
    if !meta.is_dir() {
        return Err(format!("{label} must be a directory"));
    }
    Ok(())
}

/// Resolve the canonical main repository root for a repo or one of its worktrees.
fn resolve_main_repo_root(repo_root: &Path) -> Result<PathBuf, String> {
    if !repo_root.is_absolute() {
        return Err("expected an absolute repository path".into());
    }
    reject_symlink_path(repo_root, "repository")?;
    let real_repo = std::fs::canonicalize(repo_root).map_err(|e| format!("invalid repository path: {e}"))?;

    let top_out = run_git(&real_repo, &[OsStr::new("rev-parse"), OsStr::new("--show-toplevel")])?;
    if top_out.code != Some(0) {
        return Err("not a git repository".into());
    }
    let top_str = top_out.out.trim_end_matches(['\n', '\r']);
    let top_real = std::fs::canonicalize(Path::new(&top_str)).map_err(|e| format!("invalid repository root: {e}"))?;

    let common_out = run_git(&real_repo, &[OsStr::new("rev-parse"), OsStr::new("--git-common-dir")])?;
    if common_out.code == Some(0) {
        let common_str = common_out.out.trim_end_matches(['\n', '\r']);
        if !common_str.is_empty() {
            let common_path = Path::new(&common_str);
            let abs_common = if common_path.is_absolute() {
                common_path.to_path_buf()
            } else {
                real_repo.join(common_path)
            };
            if let Ok(common_real) = std::fs::canonicalize(&abs_common) {
                if common_real.file_name().is_some_and(|n| n == ".git") {
                    if let Some(parent) = common_real.parent() {
                        if let Ok(main_real) = std::fs::canonicalize(parent) {
                            return Ok(main_real);
                        }
                    }
                }
            }
        }
    }
    Ok(top_real)
}

// Bind removal to the branch and commit shown in the confirmation. The bridge
// displays a nine-character commit prefix. A new tree carries the full hash.
fn checked_out(main: &Path, worktree: &Path) -> Result<(String, String), String> {
    let wt_real = std::fs::canonicalize(worktree).unwrap_or_else(|_| worktree.to_path_buf());
    let out = run_git(main, &[OsStr::new("worktree"), OsStr::new("list"), OsStr::new("--porcelain"), OsStr::new("-z")])?;
    if out.code != Some(0) || !out.out.ends_with("\0\0") {
        return Err("could not list git worktrees".into());
    }
    for entry in out.out.split("\0\0") {
        let mut fields = entry.split('\0');
        let Some(raw) = fields.next().and_then(|line| line.strip_prefix("worktree ")) else { continue };
        let path = Path::new(raw);
        if path.file_name() != wt_real.file_name() || std::fs::canonicalize(path).ok().as_deref() != Some(wt_real.as_path()) {
            continue;
        }
        reject_symlink_path(path, "worktree")?;
        let mut head = None;
        let mut branch = None;
        for field in fields {
            if let Some(id) = field.strip_prefix("HEAD ") { head = Some(id); }
            if let Some(name) = field.strip_prefix("branch refs/heads/") { branch = Some(name); }
            if field == "detached" { branch = Some(""); }
        }
        if let (Some(branch), Some(head)) = (branch, head) {
            if matches!(head.len(), 40 | 64) && head.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Ok((branch.into(), head.into()));
            }
        }
    }
    Err("path is not a registered linked worktree of this repository".into())
}

/// Create a new linked Git worktree as a sibling of `repo_root` on a new branch `branch`.
pub fn create(repo_root: &Path, branch: &str, folder_name: &str) -> Result<CreatedWorktree, String> {
    let clean_branch = validate_branch(branch)?;
    let clean_folder = validate_folder_name(folder_name)?;
    let main_root = resolve_main_repo_root(repo_root)?;
    let parent = main_root
        .parent()
        .ok_or_else(|| "repository has no parent directory".to_string())?;
    reject_symlink_path(parent, "parent folder")?;
    let parent_real = std::fs::canonicalize(parent).map_err(|e| format!("invalid parent folder: {e}"))?;
    let target = parent_real.join(&clean_folder);
    if std::fs::symlink_metadata(&target).is_ok() {
        return Err("target worktree folder already exists".into());
    }
    if target.parent() != Some(parent_real.as_path()) {
        return Err("target path escapes allowed parent directory".into());
    }

    let target_arg = git_path(&target);
    let out = run_git(
        &main_root,
        &[
            OsStr::new("worktree"),
            OsStr::new("add"),
            OsStr::new("-b"),
            OsStr::new(&clean_branch),
            OsStr::new("--"),
            target_arg.as_os_str(),
        ],
    )?;
    if out.code != Some(0) {
        let stderr = crate::tasks::error_line(&out.err);
        return Err(if stderr.is_empty() {
            "git worktree add failed".into()
        } else {
            stderr
        });
    }
    let final_path = std::fs::canonicalize(&target).unwrap_or(target);
    let (_, head) = checked_out(&main_root, &final_path)?;
    Ok(CreatedWorktree {
        head,
        path: git_path(&final_path).to_string_lossy().to_string(),
        branch: clean_branch,
    })
}

/// Canonicalize `path`, or its deepest existing ancestor plus any non-existent suffix, so Windows
/// verbatim prefixes and short-name/case differences align even for not-yet-created subdirectories.
fn resolve_deepest(path: &Path) -> PathBuf {
    if let Ok(real) = std::fs::canonicalize(path) {
        return real;
    }
    let mut tail = Vec::new();
    let mut cur = path;
    while let Some(name) = cur.file_name() {
        tail.push(name.to_os_string());
        let Some(parent) = cur.parent() else { break };
        if let Ok(mut real) = std::fs::canonicalize(parent) {
            for part in tail.into_iter().rev() {
                real.push(part);
            }
            return real;
        }
        cur = parent;
    }
    path.to_path_buf()
}

/// Whether `active` lies at or inside `worktree` (canonicalized via deepest existing ancestor).
fn path_occupies_worktree(active: &Path, wt_real: &Path) -> bool {
    let active_real = git_path(&resolve_deepest(active));
    let wt_plain = git_path(wt_real);
    active_real == wt_plain || active_real.starts_with(&wt_plain)
}

/// Safely remove a linked Git worktree after explicit confirmation.
/// Refuses: unconfirmed requests, symlinks, main repo root, paths outside the repo's allowed parent or
/// unregistered with `git worktree list`, active session occupancy (root or live `/proc/<pid>/cwd`),
/// and worktrees with uncommitted changes.
pub fn remove(
    repo_root: &Path,
    worktree_path: &Path,
    confirm: bool,
    expected: (&str, &str),
    active_paths: &dyn Fn() -> Result<Vec<PathBuf>, String>,
) -> Result<(), String> {
    if !confirm {
        return Err("worktree removal requires confirmation".into());
    }
    let main_root = resolve_main_repo_root(repo_root)?;
    let parent_real = main_root
        .parent()
        .and_then(|p| std::fs::canonicalize(p).ok())
        .ok_or_else(|| "repository has no parent directory".to_string())?;

    if !worktree_path.is_absolute() {
        return Err("expected an absolute worktree path".into());
    }
    reject_symlink_path(worktree_path, "worktree")?;
    let wt_real = std::fs::canonicalize(worktree_path).map_err(|e| format!("invalid worktree path: {e}"))?;
    let repo_real = std::fs::canonicalize(repo_root).unwrap_or_else(|_| main_root.clone());

    if wt_real == main_root || wt_real == repo_real {
        return Err("cannot remove the main repository root".into());
    }
    if !wt_real.starts_with(&parent_real) {
        return Err("worktree path is outside the allowed parent folder".into());
    }
    let _removing = reserve(&wt_real, true)?;
    let initial = checked_out(&main_root, &wt_real)?;
    if initial.0 != expected.0 || !matches!(expected.1.len(), 9 | 40 | 64) || !initial.1.starts_with(expected.1) {
        return Err("worktree changed since confirmation".into());
    }
    // A clean porcelain status omits local edits to assume-unchanged or
    // skip-worktree entries. Refuse when Git cannot attest to every file.
    let index = run_git(&wt_real, &[OsStr::new("ls-files"), OsStr::new("-v"), OsStr::new("-z")])?;
    if index.code != Some(0) || index.out.split_terminator('\0').any(|entry| !entry.starts_with("H ")) {
        return Err("cannot verify changes to all worktree files".into());
    }
    let status_out = run_git(&wt_real, &[
        OsStr::new("status"), OsStr::new("--porcelain"), OsStr::new("--ignored"),
        OsStr::new("--untracked-files=normal"), OsStr::new("--ignore-submodules=none"),
    ])?;
    if status_out.code != Some(0) {
        return Err("could not check worktree status".into());
    }
    if status_out.out.lines().any(|line| line.starts_with("!! ")) {
        return Err("cannot remove worktree containing ignored files".into());
    }
    if !status_out.out.is_empty() {
        return Err("cannot remove worktree with uncommitted changes".into());
    }

    reject_symlink_path(worktree_path, "worktree")?;
    if std::fs::canonicalize(worktree_path).ok().as_ref() != Some(&wt_real) || checked_out(&main_root, &wt_real)? != initial {
        return Err("worktree changed since confirmation".into());
    }
    if active_paths()?.iter().any(|p| path_occupies_worktree(p, &wt_real)) {
        return Err(OCCUPIED.into());
    }
    let wt_arg = git_path(&wt_real);
    let rm_out = run_git(
        &main_root,
        &[OsStr::new("worktree"), OsStr::new("remove"), OsStr::new("--"), wt_arg.as_os_str()],
    )?;
    if rm_out.code != Some(0) {
        let stderr = crate::tasks::error_line(&rm_out.err);
        return Err(if stderr.is_empty() {
            "git worktree remove failed".into()
        } else {
            stderr
        });
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn remove(repo: &Path, path: &Path, confirmed: bool, active: &[PathBuf]) -> Result<(), String> {
        let (branch, head) = checked_out(repo, path).unwrap_or_default();
        super::remove(repo, path, confirmed, (&branch, &head), &|| Ok(active.to_vec()))
    }

    fn temp_dir(tag: &str) -> PathBuf {
        let base = std::env::temp_dir().join(format!(
            "omher-wt-test-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos()
        ));
        fs::create_dir_all(&base).unwrap();
        base
    }

    fn init_repo(dir: &Path) {
        let git = |args: &[&str]| {
            let out = Command::new("git")
                .arg("-C")
                .arg(dir)
                .args(args)
                .env("GIT_AUTHOR_NAME", "Tester")
                .env("GIT_AUTHOR_EMAIL", "tester@omher.example.com")
                .env("GIT_COMMITTER_NAME", "Tester")
                .env("GIT_COMMITTER_EMAIL", "tester@omher.example.com")
                .output()
                .unwrap();
            assert!(out.status.success(), "git {:?} failed: {}", args, String::from_utf8_lossy(&out.stderr));
        };
        git(&["init"]);
        fs::write(dir.join("README.md"), "hello\n").unwrap();
        git(&["add", "README.md"]);
        git(&["commit", "-m", "init"]);
    }

    #[cfg(unix)]
    #[test]
    fn remove_refuses_a_chat_using_a_subfolder_even_if_the_child_changes_directory() {
        let base = temp_dir("chat");
        let repo = base.join("main-repo");
        fs::create_dir_all(&repo).unwrap();
        init_repo(&repo);
        let wt = PathBuf::from(create(&repo, "topic", "chat-work").unwrap().path);
        let sub = wt.join("nested");
        fs::create_dir(&sub).unwrap();
        let chats = crate::agent_chat::ChatSessions::new();
        let adapter = crate::agent_chat::adapter_for("claude", &sub.to_string_lossy(), None).unwrap();
        let _id = chats.spawn(vec!["/bin/sh".into(), "-c".into(), "cd / && exec sleep 15".into()], &sub, None, &[], adapter, |_| {}).unwrap();
        let result = remove(&repo, &wt, true, &[]);
        chats.close_all();
        assert!(result.unwrap_err().contains("running session"));
        assert!(wt.is_dir());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn remove_keeps_ignored_files_and_untracked_files_hidden_by_config() {
        for hide in [true, false] {
            let base = temp_dir("local");
            let repo = base.join("main-repo");
            fs::create_dir_all(&repo).unwrap();
            init_repo(&repo);
            let wt = PathBuf::from(create(&repo, "topic", "local-work").unwrap().path);
            if hide {
                assert!(Command::new("git").arg("-C").arg(&wt).args(["config", "status.showUntrackedFiles", "no"]).status().unwrap().success());
            } else {
                fs::write(repo.join(".git/info/exclude"), "local-only\n").unwrap();
            }
            fs::write(wt.join("local-only"), "irreplaceable").unwrap();
            assert!(remove(&repo, &wt, true, &[]).is_err());
            assert_eq!(fs::read_to_string(wt.join("local-only")).unwrap(), "irreplaceable");
            fs::remove_dir_all(base).unwrap();
        }
    }

    #[test]
    fn remove_refuses_a_tracked_change_git_was_told_to_ignore() {
        for flag in ["--assume-unchanged", "--skip-worktree"] {
            let base = temp_dir("unchecked");
            let repo = base.join("main-repo");
            fs::create_dir_all(&repo).unwrap();
            init_repo(&repo);
            let wt = PathBuf::from(create(&repo, "topic", "work").unwrap().path);
            assert!(Command::new("git").arg("-C").arg(&wt)
                .args(["update-index", flag, "README.md"]).status().unwrap().success());
            fs::write(wt.join("README.md"), "work in progress").unwrap();
            assert!(remove(&repo, &wt, true, &[]).is_err());
            assert_eq!(fs::read_to_string(wt.join("README.md")).unwrap(), "work in progress");
            fs::remove_dir_all(base).unwrap();
        }
    }

    #[test]
    fn only_a_current_confirmation_can_remove_a_clean_tree() {
        let base = temp_dir("confirmation");
        let repo = base.join("main-repo");
        fs::create_dir_all(&repo).unwrap();
        init_repo(&repo);
        let created = create(&repo, "topic", "work").unwrap();
        let wt = Path::new(&created.path);
        let displayed = (&*created.branch, &created.head[..9]);
        let lock = reserve(wt, true).unwrap();
        assert!(occupy(wt).is_err());
        assert!(occupy(&repo).is_ok());
        drop(lock);
        assert!(super::remove(&repo, wt, true, ("another", &created.head), &|| Ok(Vec::new())).is_err());
        assert!(super::remove(&repo, wt, true, ("topic", "abc"), &|| Ok(Vec::new())).is_err());
        assert!(super::remove(&repo, wt, true, displayed, &|| Ok(vec![wt.join("late")])).unwrap_err().contains("running session"));
        super::remove(&repo, wt, true, displayed, &|| Ok(Vec::new())).unwrap();
        assert!(!wt.exists());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn validates_branch_and_folder_names_strictly() {
        assert_eq!(validate_branch("feat/mobile-preview").unwrap(), "feat/mobile-preview");
        assert_eq!(validate_folder_name("wt-preview_1").unwrap(), "wt-preview_1");

        for bad_branch in [
            "",
            "-evil",
            "--upload-pack=sh",
            "../escape",
            "a..b",
            "feat//bad",
            "feat/bad.lock",
            "feat/.hidden",
            "has space",
            "bad@{0}",
            "bad\nline",
        ] {
            assert!(validate_branch(bad_branch).is_err(), "branch should fail: {bad_branch:?}");
        }

        for bad_folder in ["", ".", "..", "-flag", ".hidden", "a/b", "a\\b", "../up", "a b", "bad:name"] {
            assert!(validate_folder_name(bad_folder).is_err(), "folder should fail: {bad_folder:?}");
        }
    }

    #[test]
    fn create_and_remove_enforce_confirm_root_dirty_active_and_symlink_guards() {
        let base = temp_dir("lifecycle");
        let repo = base.join("main-repo");
        fs::create_dir_all(&repo).unwrap();
        init_repo(&repo);

        // 1. Valid create
        let created = create(&repo, "feat/wt-test", "repo-wt-1").expect("create should succeed");
        let wt_path = PathBuf::from(&created.path);
        assert!(wt_path.is_dir());
        assert_eq!(created.branch, "feat/wt-test");

        // 2. Unconfirmed remove refused
        assert!(remove(&repo, &wt_path, false, &[]).is_err());

        // 3. Repo root removal refused
        let root_err = remove(&repo, &repo, true, &[]).unwrap_err();
        assert!(root_err.contains("main repository root"), "unexpected: {root_err}");

        // 4. Active session occupancy refused (both exact path and nested subdir)
        let active_err = remove(&repo, &wt_path, true, &[wt_path.clone()]).unwrap_err();
        assert!(active_err.contains("running session"), "unexpected: {active_err}");
        let sub = wt_path.join("nested");
        fs::create_dir_all(&sub).unwrap();
        let nested_err = remove(&repo, &wt_path, true, &[sub.clone()]).unwrap_err();
        assert!(nested_err.contains("running session"), "unexpected: {nested_err}");
        fs::remove_dir(&sub).unwrap();

        // 5. Symlink worktree refused
        #[cfg(unix)]
        {
            let link = base.join("wt-link");
            std::os::unix::fs::symlink(&wt_path, &link).unwrap();
            let sym_err = remove(&repo, &link, true, &[]).unwrap_err();
            assert!(sym_err.contains("symlink"), "unexpected: {sym_err}");
            fs::remove_file(&link).unwrap();
        }

        // 6. Dirty worktree refused
        let dirty_file = wt_path.join("untracked.txt");
        fs::write(&dirty_file, "dirty").unwrap();
        let dirty_err = remove(&repo, &wt_path, true, &[]).unwrap_err();
        assert!(dirty_err.contains("uncommitted changes"), "unexpected: {dirty_err}");
        fs::remove_file(&dirty_file).unwrap();

        // 7. Clean, confirmed, unoccupied worktree removes cleanly
        remove(&repo, &wt_path, true, &[]).expect("clean remove should succeed");
        assert!(!wt_path.exists());

        let _ = fs::remove_dir_all(&base);
    }
}
