//! Tailscale peers as SSH host candidates for the host field's suggestions (BOUNDARY rule 107).
//!
//! One fixed read-only command, `tailscale status --json`, read through [`status_json`]: the CLI is looked for on
//! PATH and the folders CLI installers use (as [`crate::accounts`] finds them), and on macOS at the app bundle's
//! own path when the command is not installed. Nothing on stdin, no shell, stderr dropped, its own process group on
//! unix (a Job Object on Windows, [`crate::sessions::ProcessTree`]), stopped with all it started after
//! [`RUN_TIMEOUT`]; its output is read up to [`OUT_MAX`]. Any failure — no CLI, a non-zero exit, a timeout, other
//! text — is `None`, and the suggestions fall back to `~/.ssh/config` alone.
//!
//! From the JSON only other nodes' MagicDNS names are taken: a `Peer` with `Online` true and `OS` `macOS` or `linux`
//! (never iOS, Android or Windows nodes), its `DNSName` lowercased with the trailing dot removed, kept only when
//! [`crate::peers::valid_host`] accepts it. The node list is sorted and de-duplicated here; the caller leaves out a
//! name an ssh config alias already reaches ([`crate::peers::host_suggestions`]).
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

/// How long one run of `tailscale status --json` may take before it is stopped.
pub const RUN_TIMEOUT: Duration = Duration::from_secs(3);
/// The command's output is read up to this size; anything past it is read and dropped.
pub const OUT_MAX: u64 = 1024 * 1024;
/// Where the macOS app installs its CLI: tried when `tailscale` is not on PATH.
pub const MAC_APP_CLI: &str = "/Applications/Tailscale.app/Contents/MacOS/Tailscale";
/// The fixed argument list: nothing in it comes from the page or a peer.
pub const ARGS: [&str; 2] = ["status", "--json"];

/// `tailscale status --json` from this computer, or `None` when the CLI is missing, fails or overruns.
pub fn status_json() -> Option<String> {
    status_json_with(locate, run)
}

/// Where the CLI is on this computer: `tailscale` on PATH and the CLI install folders (as accounts.rs finds CLIs),
/// else on macOS the app bundle's own binary. `None` when it is not there.
fn locate() -> Option<PathBuf> {
    let os = crate::bridge::Os::current();
    let dirs = crate::accounts::search_dirs(&|k| std::env::var(k).ok(), os);
    let is_file = |p: &Path| {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::metadata(p).map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0).unwrap_or(false)
        }
        #[cfg(not(unix))]
        {
            p.is_file()
        }
    };
    cli_candidates(&dirs, os, cfg!(target_os = "macos"), &is_file).into_iter().next()
}

/// The same, with the CLI lookup and the run injectable for tests.
fn status_json_with<F, R>(locate: F, exec: R) -> Option<String>
where
    F: FnOnce() -> Option<PathBuf>,
    R: FnOnce(&Path) -> Option<String>,
{
    exec(&locate()?)
}

/// Run `exe` with [`ARGS`] once and return its stdout; `None` for any failure or timeout.
fn run(exe: &Path) -> Option<String> {
    crate::session_end::may_start().ok()?; // nothing new starts while omher is quitting (session_end.rs)
    let mut cmd = Command::new(exe);
    cmd.args(ARGS).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
    crate::bridge::no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0); // its own group, so a stop reaches what it started too
    }
    let mut child = cmd.spawn().ok()?;
    let tree = crate::sessions::ProcessTree::adopt(&child);
    let stop = |child: &mut std::process::Child| {
        if let Some(t) = &tree {
            t.kill();
        }
        let _ = child.kill();
        let _ = child.wait();
    };
    let so = child.stdout.take();
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut b = Vec::new();
        if let Some(mut so) = so {
            let _ = Read::by_ref(&mut so).take(OUT_MAX).read_to_end(&mut b);
            // the rest is read and dropped, so a CLI with more to say ends as it would (not on a closed pipe)
            let _ = std::io::copy(&mut so, &mut std::io::sink());
        }
        let _ = tx.send(b);
    });
    let start = Instant::now();
    let ok = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st.success(),
            Ok(None) if start.elapsed() >= RUN_TIMEOUT => {
                stop(&mut child);
                return None;
            }
            Ok(None) => thread::sleep(Duration::from_millis(20)),
            Err(_) => {
                stop(&mut child);
                return None;
            }
        }
    };
    let left = RUN_TIMEOUT.saturating_sub(start.elapsed()).max(Duration::from_millis(200));
    let Ok(out) = rx.recv_timeout(left) else {
        stop(&mut child);
        return None;
    };
    ok.then(|| String::from_utf8(out).unwrap_or_default())
}

/// The candidate CLI paths, in order: `tailscale` on PATH and the CLI install folders, then on macOS the app
/// bundle's own binary (only when `is_file` accepts each candidate).
pub fn cli_candidates(path_dirs: &[PathBuf], os: crate::bridge::Os, macos: bool, is_file: &dyn Fn(&Path) -> bool) -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Some(p) = crate::accounts::resolve("tailscale", path_dirs, is_file, os) {
        out.push(p);
    }
    if macos {
        let p = PathBuf::from(MAC_APP_CLI);
        if is_file(&p) && !out.contains(&p) {
            out.push(p);
        }
    }
    out
}

/// The MagicDNS names of online macOS and Linux peers in `tailscale status --json`: `DNSName` lowercased with the
/// trailing dot removed, valid for the host field, sorted and unique. Bad JSON, or no `Peer` object, is empty.
pub fn online_peer_hosts(json: &str) -> Vec<String> {
    let Ok(value) = serde_json::from_str::<serde_json::Value>(json) else { return Vec::new() };
    let Some(peers) = value.get("Peer").and_then(|p| p.as_object()) else { return Vec::new() };
    let mut out: Vec<String> = Vec::new();
    for peer in peers.values() {
        if peer.get("Online").and_then(|b| b.as_bool()) != Some(true) {
            continue;
        }
        let os = peer.get("OS").and_then(|s| s.as_str()).unwrap_or("");
        if !(os.eq_ignore_ascii_case("macos") || os.eq_ignore_ascii_case("linux")) {
            continue;
        }
        let Some(dns) = peer.get("DNSName").and_then(|s| s.as_str()) else { continue };
        let name = dns.trim().trim_end_matches('.').to_ascii_lowercase();
        if name.is_empty() || !crate::peers::valid_host(&name) || out.iter().any(|o| o == &name) {
            continue;
        }
        out.push(name);
    }
    out.sort();
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    const STATUS: &str = r#"{
      "Version": "1.76.0",
      "BackendState": "Running",
      "Self": {"DNSName": "me.tail1234.ts.net.", "OS": "macOS", "TailscaleIPs": ["100.83.1.2"]},
      "Peer": {
        "nodekey:aaa": {"DNSName": "GPU-Box.tail1234.ts.net.", "OS": "macOS", "Online": true, "HostName": "gpu-box"},
        "nodekey:bbb": {"DNSName": "old-nas.tail1234.ts.net.", "OS": "linux", "Online": false},
        "nodekey:ccc": {"DNSName": "build.tail1234.ts.net.", "OS": "linux", "Online": true},
        "nodekey:ddd": {"DNSName": "phone.tail1234.ts.net.", "OS": "iOS", "Online": true},
        "nodekey:eee": {"DNSName": "win.tail1234.ts.net.", "OS": "windows", "Online": true},
        "nodekey:fff": {"DNSName": "dup.tail1234.ts.net.", "OS": "macOS", "Online": true},
        "nodekey:ggg": {"DNSName": "dup.tail1234.ts.net.", "OS": "macOS", "Online": true},
        "nodekey:hhh": {"DNSName": "bad host.tail1234.ts.net.", "OS": "linux", "Online": true},
        "nodekey:iii": {"DNSName": "no-online.tail1234.ts.net.", "OS": "linux"}
      }
    }"#;

    #[test]
    fn takes_only_online_macos_and_linux_peers_by_magicdns_name() {
        assert_eq!(online_peer_hosts(STATUS), ["build.tail1234.ts.net", "dup.tail1234.ts.net", "gpu-box.tail1234.ts.net"]);
    }

    #[test]
    fn the_fake_usability_tailnet_lists_only_the_online_mac_peer() {
        let status = r#"{
          "Version": "1.76.0-fake",
          "BackendState": "Running",
          "Self": {"DNSName": "studio.tail1234.ts.net.", "TailscaleIPs": ["100.83.1.2", "fd7a:115c:a1e0::53"]},
          "Peer": {
            "nodekey:1111": {"HostName": "gpu-box", "DNSName": "gpu-box.tail1234.ts.net.", "OS": "macOS", "Online": true},
            "nodekey:2222": {"HostName": "old-nas", "DNSName": "old-nas.tail1234.ts.net.", "OS": "linux", "Online": false},
            "nodekey:3333": {"HostName": "phone", "DNSName": "phone.tail1234.ts.net.", "OS": "iOS", "Online": true}
          }
        }"#;
        assert_eq!(online_peer_hosts(status), ["gpu-box.tail1234.ts.net"]);
        // with an ssh alias already reaching that name, only the alias is suggested
        let cfg = "Host gpu\n  HostName gpu-box.tail1234.ts.net\n";
        assert_eq!(
            crate::peers::host_suggestions_for(cfg, &online_peer_hosts(status), "me"),
            ["gpu"]
        );
        assert_eq!(
            crate::peers::host_suggestions_for("", &online_peer_hosts(status), "me"),
            ["gpu-box.tail1234.ts.net"]
        );
    }

    #[test]
    fn bad_json_or_missing_peer_is_empty() {
        for text in ["", "not json", "[]", "{}", r#"{"Peer": []}"#, r#"{"Peer": "x"}"#] {
            assert!(online_peer_hosts(text).is_empty(), "{text}");
        }
    }

    #[test]
    fn cli_lookup_prefers_path_then_the_mac_app_bundle() {
        let dirs = vec![PathBuf::from("/usr/local/bin")];
        let on_path = |p: &Path| p == Path::new("/usr/local/bin/tailscale");
        assert_eq!(
            cli_candidates(&dirs, crate::bridge::Os::Unix, true, &on_path),
            [PathBuf::from("/usr/local/bin/tailscale")]
        );
        let none_on_path = |_: &Path| false;
        let mac = cli_candidates(&dirs, crate::bridge::Os::Unix, true, &none_on_path);
        assert_eq!(mac, Vec::<PathBuf>::new(), "the bundle is only used when the file exists");
        let app = |p: &Path| p == Path::new(MAC_APP_CLI);
        assert_eq!(cli_candidates(&dirs, crate::bridge::Os::Unix, true, &app), [PathBuf::from(MAC_APP_CLI)]);
        assert_eq!(cli_candidates(&dirs, crate::bridge::Os::Unix, false, &app), Vec::<PathBuf>::new());
    }

    #[test]
    fn a_missing_cli_or_failed_run_is_none() {
        assert_eq!(status_json_with(|| None, |_| Some("x".into())), None);
        assert_eq!(status_json_with(|| Some(PathBuf::from("/x/tailscale")), |_| None), None);
        assert_eq!(status_json_with(|| Some(PathBuf::from("/x/tailscale")), |_| Some("{}".into())), Some("{}".into()));
    }
}
