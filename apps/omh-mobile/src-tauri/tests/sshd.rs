//! Against a real OpenSSH server: a throwaway user-mode sshd on 127.0.0.1 with its own host key, config and
//! authorized_keys in a temporary folder, run as the current user (never ~/.ssh, never the system sshd). Both keys
//! are made by the app's own key code, so this also checks that OpenSSH reads what the app writes.
//!
//! When sshd cannot start here (no /usr/sbin/sshd, or it refuses to run), the test says so on stderr and passes
//! without checking anything else, unless OMH_MOBILE_REQUIRE_SSHD=1, which turns that skip into a failure.

use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use omh_mobile_lib::config::{fingerprint, AppConfig, Link, PinnedHostKey};
use omh_mobile_lib::hostkey::{judge, HostKeyState};
use omh_mobile_lib::ssh::{self, ChatEvent, Target};
use omh_mobile_lib::{keys, read_status, status};

const SSHD: &str = "/usr/sbin/sshd";

/// Open channels the server allows on one connection; a channel left open past a timeout uses one up for good.
const MAX_SESSIONS: usize = 3;

struct Sshd {
    child: Child,
    dir: PathBuf,
    port: u16,
}

impl Drop for Sshd {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port()
}

fn start_sshd(dir: &Path, client_pub: &str) -> Result<Sshd, String> {
    if !Path::new(SSHD).exists() {
        return Err(format!("{SSHD} does not exist"));
    }
    keys::ensure_key(&dir.join("host")).map_err(|e| e.to_string())?;
    std::fs::write(dir.join("authorized_keys"), format!("{client_pub}\n")).unwrap();
    let port = free_port();
    let config = format!(
        "HostKey {host}\nAuthorizedKeysFile {auth}\nListenAddress 127.0.0.1\nUsePAM no\nStrictModes no\nPidFile {pid}\n\
         PubkeyAuthentication yes\nPasswordAuthentication no\nKbdInteractiveAuthentication no\nLogLevel ERROR\n\
         MaxSessions {MAX_SESSIONS}\n",
        host = dir.join("host").join(keys::KEY_FILE).display(),
        auth = dir.join("authorized_keys").display(),
        pid = dir.join("pid").display(),
    );
    std::fs::write(dir.join("sshd_config"), config).unwrap();
    let log = std::fs::File::create(dir.join("sshd.log")).unwrap();
    let mut child = Command::new(SSHD)
        .args(["-D", "-e", "-f"])
        .arg(dir.join("sshd_config"))
        .args(["-p", &port.to_string()])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(log)
        .spawn()
        .map_err(|e| format!("spawn {SSHD}: {e}"))?;
    let deadline = Instant::now() + Duration::from_secs(8);
    while Instant::now() < deadline {
        if let Ok(Some(st)) = child.try_wait() {
            let log = std::fs::read_to_string(dir.join("sshd.log")).unwrap_or_default();
            return Err(format!("sshd exited ({st}): {log}"));
        }
        if std::net::TcpStream::connect(("127.0.0.1", port)).is_ok() {
            return Ok(Sshd { child, dir: dir.to_path_buf(), port });
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    Err("sshd did not start listening within 8 s".into())
}

fn current_user() -> String {
    std::env::var("USER").ok().filter(|u| !u.is_empty()).unwrap_or_else(|| {
        String::from_utf8(Command::new("id").arg("-un").output().unwrap().stdout).unwrap().trim().to_string()
    })
}

/// Wait until `done`, up to 10 s.
async fn until(done: impl Fn() -> bool) -> bool {
    let deadline = Instant::now() + Duration::from_secs(10);
    while Instant::now() < deadline {
        if done() {
            return true;
        }
        tokio::time::sleep(Duration::from_millis(30)).await;
    }
    false
}

#[tokio::test(flavor = "multi_thread")]
async fn against_a_throwaway_sshd() {
    let dir = std::env::temp_dir().join(format!("omh-mobile-sshd-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let client = Arc::new(keys::ensure_key(&dir.join("client")).unwrap());
    let sshd = match start_sshd(&dir, &keys::public_line(&client).unwrap()) {
        Ok(s) => s,
        Err(why) => {
            // CI sets OMH_MOBILE_REQUIRE_SSHD=1 where sshd exists, so a skip there is a failure
            if std::env::var("OMH_MOBILE_REQUIRE_SSHD").as_deref() == Ok("1") {
                panic!("OMH_MOBILE_REQUIRE_SSHD=1 but sshd could not start: {why}");
            }
            eprintln!("SKIPPED against_a_throwaway_sshd: sshd could not start here: {why}");
            let _ = std::fs::remove_dir_all(&dir);
            return;
        }
    };
    let host_key = keys::ensure_key(&dir.join("host")).unwrap().public_key().clone();
    let target = Target { host: "127.0.0.1".into(), port: sshd.port, user: current_user() };

    // first contact: the probe shows the server's host key and does not authenticate
    let seen = ssh::probe(&target).await.unwrap();
    assert_eq!(seen.key_data(), host_key.key_data());
    let link = Link { label: "test".into(), host: target.host.clone(), port: target.port, user: target.user.clone() };
    let cfg = AppConfig { link: Some(link.clone()), ..AppConfig::default() };
    assert_eq!(judge(&cfg, &seen).state, HostKeyState::New);
    let cfg = cfg.with_pin(PinnedHostKey::new(&link.host, link.port, &seen).unwrap());
    let probe = judge(&cfg, &seen);
    assert_eq!(probe.state, HostKeyState::Pinned);
    assert_eq!(probe.fingerprint, fingerprint(&host_key));

    // a pin for another key refuses the connection and names both fingerprints
    let other = keys::ensure_key(&dir.join("other")).unwrap().public_key().clone();
    match ssh::connect(&target, &other, client.clone()).await {
        Err(e) => {
            assert_eq!(e.kind(), "host_key_mismatch", "{e}");
            let msg = e.to_string();
            assert!(msg.contains(&fingerprint(&other)) && msg.contains(&fingerprint(&host_key)), "{msg}");
        }
        Ok(_) => panic!("connected although the host key differs from the pin"),
    }

    // a key the server does not know is refused
    let stranger = Arc::new(keys::ensure_key(&dir.join("stranger")).unwrap());
    match ssh::connect(&target, &seen, stranger).await {
        Err(e) => assert_eq!(e.kind(), "auth_rejected", "{e}"),
        Ok(_) => panic!("signed in with a key that is not in authorized_keys"),
    }

    let conn = ssh::connect(&target, &seen, client.clone()).await.unwrap();

    let out = ssh::exec(&conn, "echo ok").await.unwrap();
    assert_eq!((out.exit, String::from_utf8_lossy(&out.stdout).as_ref()), (Some(0), "ok\n"));

    // a status payload through the same path the app uses, nulls included
    let payload = r#"{"schema_version":"omh_mobile_status/v1","generated_at":"2026-12-09T03:00:00Z","host":{"name":"studio","os":"darwin","os_version":null,"arch":"arm64","uptime_seconds":86400},"system":{"cpu":{"cores":12,"load_1m":2.1,"load_5m":1.8,"load_15m":1.5},"memory":{"total_bytes":34359738368,"used_bytes":20000000000},"disk":{"path":"/","total_bytes":994662584320,"used_bytes":500000000000},"battery":null},"omh":{"version":"5.0.4","plugin":"ready","active":false,"live":false,"open_call_count":0,"todo":null,"hud_line":"[omh] v5.0.4"},"runs":null,"session":{"name":"omh-mobile","tmux_available":true,"exists":false,"attached_clients":null,"created_at":null}}"#;
    let out = ssh::exec(&conn, &format!("printf '%s\\n' '{payload}'")).await.unwrap();
    let st = read_status(&out).unwrap();
    assert_eq!(st.status.schema_version, status::SCHEMA);
    assert_eq!(st.raw, serde_json::from_str::<serde_json::Value>(payload).unwrap(), "the payload as printed");
    let v = serde_json::to_value(&st.status).unwrap();
    assert!(v["system"]["battery"].is_null());
    assert!(v["session"]["attached_clients"].is_null());
    assert_eq!(v["system"]["cpu"]["cores"], 12);

    // a missing command is exit 127, which the app names
    let out = ssh::exec(&conn, &ssh::login_shell("omh-mobile-no-such-command --json")).await.unwrap();
    assert_eq!(read_status(&out).unwrap_err().kind(), "omh_missing");

    // a command still running at the time limit has its channel closed: more timeouts than the server allows open
    // channels, and the connection still runs the next command (`cat` ends once its channel closes)
    for i in 0..MAX_SESSIONS + 2 {
        let started = Instant::now();
        let err = ssh::exec_within(&conn, "cat", Duration::from_millis(300)).await.unwrap_err();
        assert_eq!(err.kind(), "timeout", "round {i}: {err}");
        assert!(started.elapsed() < Duration::from_secs(5), "round {i} took {:?}", started.elapsed());
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    let out = ssh::exec(&conn, "echo ok").await.unwrap();
    assert_eq!(out.exit, Some(0), "after the timeouts: {out:?}");

    // the chat, with `sh` in the place of omh: what the login shell prints is skipped, every line after omher's answer
    // is a frame (one in the same packet too), and what the phone sends arrives as one line
    let got = Arc::new(Mutex::new(Vec::<String>::new()));
    let closed = Arc::new(AtomicUsize::new(0));
    let sink = |got: &Arc<Mutex<Vec<String>>>, closed: &Arc<AtomicUsize>| {
        let (got, closed) = (got.clone(), closed.clone());
        move |ev| match ev {
            ChatEvent::Frame(line) => got.lock().unwrap().push(line),
            ChatEvent::Closed => {
                closed.fetch_add(1, Ordering::SeqCst);
            }
        }
    };
    let omher = r#"printf 'Last login\n{"omher_chat":1,"version":"x"}\n{"event":"first"}\n'; cat; echo unreachable"#;
    let chat = ssh::open_chat(&conn, omher, sink(&got, &closed)).await.unwrap();
    let big = format!(r#"{{"id":"1","text":"{}é"}}"#, "x".repeat(3_000_000)); // over the SSH window
    assert!(chat.send(big.clone()) && chat.send(r#"{"id":"2"}"#.into()));
    assert!(until(|| got.lock().unwrap().len() == 3).await, "{} frames", got.lock().unwrap().len());
    assert_eq!(*got.lock().unwrap(), [r#"{"event":"first"}"#.to_string(), big, r#"{"id":"2"}"#.to_string()]);
    assert_eq!(closed.load(Ordering::SeqCst), 0);
    // more chats than the server allows open channels: closing one from the phone gives its channel back
    drop(chat);
    assert!(until(|| closed.load(Ordering::SeqCst) == 1).await, "closing the chat did not end its task");
    for _ in 0..MAX_SESSIONS + 2 {
        drop(ssh::open_chat(&conn, omher, sink(&got, &closed)).await.unwrap());
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    // the computer ends it: one Closed
    let before = closed.load(Ordering::SeqCst);
    let ended = ssh::open_chat(&conn, r#"echo '{"omher_chat":1}'"#, sink(&got, &closed)).await.unwrap();
    assert!(until(|| closed.load(Ordering::SeqCst) == before + 1).await);
    drop(ended);
    // no chat: each reason has its own kind, and none leaves a channel open
    for (command, kind) in [
        (r#"echo '{"omher_chat":0,"error":"omher_closed"}'; exit 3"#, "omher_closed"),
        (r#"echo '{"omher_chat":0,"error":"not_paired"}'; exit 2"#, "not_paired"),
        (r#"echo '{"omher_chat":9}'; cat"#, "app_old"),
        ("echo 'omh mobile: SSH accepts only status' >&2; exit 2", "omh_old"),
        ("exit 127", "omh_missing"),
        ("echo broken >&2; exit 1", "command_failed"),
        ("yes", "command_failed"),
    ] {
        match ssh::open_chat(&conn, command, sink(&got, &closed)).await {
            Err(e) => assert_eq!(e.kind(), kind, "{command}: {e}"),
            Ok(_) => panic!("{command} opened a chat"),
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    let out = ssh::exec(&conn, "echo ok").await.unwrap();
    assert_eq!(out.exit, Some(0), "after the refusals: {out:?}");
    drop(sshd);
}
