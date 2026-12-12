//! Against a real OpenSSH server: a throwaway user-mode sshd on 127.0.0.1 with its own host key, config and
//! authorized_keys in a temporary folder, run as the current user (never ~/.ssh, never the system sshd). Both keys
//! are made by the app's own key code, so this also checks that OpenSSH reads what the app writes.
//!
//! When sshd cannot start here (no /usr/sbin/sshd, or it refuses to run), the test says so on stderr and passes
//! without checking anything else, unless OMH_MOBILE_REQUIRE_SSHD=1, which turns that skip into a failure.

use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use omh_mobile_lib::config::{fingerprint, AppConfig, Link, PinnedHostKey};
use omh_mobile_lib::hostkey::{judge, HostKeyState};
use omh_mobile_lib::ssh::{self, PtyEvent, Target};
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

/// Wait until `buf` holds `needle`, up to 10 s.
async fn wait_for(buf: &Arc<Mutex<Vec<u8>>>, needle: &str) -> bool {
    let deadline = Instant::now() + Duration::from_secs(10);
    while Instant::now() < deadline {
        if String::from_utf8_lossy(&buf.lock().unwrap()).contains(needle) {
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

    // writes that keep coming after the program has ended do not hide its exit status
    let exited_early = Arc::new(Mutex::new(None::<Option<u32>>));
    let e1 = exited_early.clone();
    let quick = ssh::open_pty(&conn, "sleep 0.3; exit 7", 80, 24, move |ev| {
        if let PtyEvent::Exit(c) = ev {
            *e1.lock().unwrap() = Some(c);
        }
    })
    .await
    .unwrap();
    let deadline = Instant::now() + Duration::from_secs(10);
    while exited_early.lock().unwrap().is_none() && Instant::now() < deadline {
        quick.write(b"x".to_vec());
        tokio::time::sleep(Duration::from_millis(2)).await;
    }
    assert_eq!(*exited_early.lock().unwrap(), Some(Some(7)));
    drop(quick);

    // the PTY: type, read back, resize
    let buf = Arc::new(Mutex::new(Vec::new()));
    let exited = Arc::new(Mutex::new(None::<Option<u32>>));
    let (b2, e2) = (buf.clone(), exited.clone());
    let pty = ssh::open_pty(&conn, "sh", 80, 24, move |ev| match ev {
        PtyEvent::Data(d) => b2.lock().unwrap().extend_from_slice(&d),
        PtyEvent::Exit(c) => *e2.lock().unwrap() = Some(c),
    })
    .await
    .unwrap();
    // `h""i` so that the typed line echoed back does not itself contain `hi`
    assert!(pty.write(b"echo h\"\"i\n".to_vec()));
    assert!(wait_for(&buf, "\nhi").await, "no `hi` line: {:?}", String::from_utf8_lossy(&buf.lock().unwrap()));
    assert!(pty.write(b"stty size\n".to_vec()));
    assert!(wait_for(&buf, "24 80").await, "{:?}", String::from_utf8_lossy(&buf.lock().unwrap()));
    assert!(pty.resize(100, 30));
    tokio::time::sleep(Duration::from_millis(150)).await;
    assert!(pty.write(b"stty size\n".to_vec()));
    assert!(wait_for(&buf, "30 100").await, "resize not seen: {:?}", String::from_utf8_lossy(&buf.lock().unwrap()));
    assert!(pty.write(b"exit 3\n".to_vec()));
    let deadline = Instant::now() + Duration::from_secs(10);
    while exited.lock().unwrap().is_none() && Instant::now() < deadline {
        tokio::time::sleep(Duration::from_millis(30)).await;
    }
    assert_eq!(*exited.lock().unwrap(), Some(Some(3)));

    // closing a PTY from the phone side ends its channel
    let buf2 = Arc::new(Mutex::new(Vec::new()));
    let exited2 = Arc::new(Mutex::new(None::<Option<u32>>));
    let (b3, e3) = (buf2.clone(), exited2.clone());
    let pty2 = ssh::open_pty(&conn, "sh", 80, 24, move |ev| match ev {
        PtyEvent::Data(d) => b3.lock().unwrap().extend_from_slice(&d),
        PtyEvent::Exit(c) => *e3.lock().unwrap() = Some(c),
    })
    .await
    .unwrap();
    drop(pty2);
    let deadline = Instant::now() + Duration::from_secs(10);
    while exited2.lock().unwrap().is_none() && Instant::now() < deadline {
        tokio::time::sleep(Duration::from_millis(30)).await;
    }
    assert!(exited2.lock().unwrap().is_some(), "closing the PTY did not end its task");
    drop(pty);
    drop(sshd);
}
