#![cfg(target_os = "linux")]

use std::{
    env, fs,
    net::TcpListener,
    os::unix::fs::{MetadataExt, PermissionsExt},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    time::Duration,
};

use omher_mobile_ssh::{fingerprint, generate_key, public_key, Endpoint, Tunnels};
use russh::keys::{HashAlg, PrivateKey};
use tempfile::TempDir;
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    net::TcpStream,
    time::{sleep, timeout},
};

const HOST: &str = "127.0.0.1";
const BRIDGE_SOURCE: &[u8] = include_bytes!("../../../../omher/bridge/omher_bridge.py");

struct OpenSsh {
    child: Child,
    home: TempDir,
    port: u16,
    user: String,
    host_pin: String,
    client_key: String,
}

impl Drop for OpenSsh {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn shell_word(path: &Path) -> String {
    format!("'{}'", path.display().to_string().replace('\'', "'\"'\"'"))
}

/// Which `head` the remote login shell finds first on PATH.
#[derive(Clone, Copy, PartialEq)]
enum Head {
    System,
    /// Models a stdio-buffered `head -c N` (BSD, macOS): after N bytes it keeps
    /// reading whatever stdin delivers within half a second and discards it.
    /// Logs "<copied> <discarded>" per call.
    Overreading,
}

const OVERREADING_HEAD: &str = r#"import os, select, sys
n = int(sys.argv[1])
out = b""
while len(out) < n:
    chunk = os.read(0, n - len(out))
    if not chunk:
        break
    out += chunk
extra = 0
while select.select([0], [], [], 0.5)[0]:
    chunk = os.read(0, 65536)
    if not chunk:
        break
    extra += len(chunk)
with open(sys.argv[2], "a") as log:
    log.write("%d %d\n" % (len(out), extra))
sys.stdout.buffer.write(out)
sys.exit(0 if len(out) == n else 1)
"#;

impl OpenSsh {
    async fn start(head: Head) -> Self {
        let executable = env::var_os("OMHER_TEST_SSHD")
            .map(PathBuf::from)
            .unwrap_or_else(|| "/usr/sbin/sshd".into());
        let python =
            PathBuf::from(env::var_os("OMHER_TEST_PYTHON").expect("set OMHER_TEST_PYTHON"));
        assert!(python.is_absolute() && python.is_file());
        let user = String::from_utf8(Command::new("id").arg("-un").output().unwrap().stdout)
            .unwrap()
            .trim()
            .to_owned();
        let home = tempfile::tempdir().unwrap();
        let hermes = home.path().join("hermes");
        fs::create_dir(&hermes).unwrap();
        let key = generate_key().unwrap();
        let host_pin = PrivateKey::from_openssh(&key)
            .unwrap()
            .public_key()
            .fingerprint(HashAlg::Sha256)
            .to_string();
        let host_key = home.path().join("host_key");
        fs::write(&host_key, key).unwrap();
        fs::set_permissions(&host_key, fs::Permissions::from_mode(0o600)).unwrap();

        let client_key = generate_key().unwrap();
        let authorized = home.path().join("authorized_keys");
        fs::write(
            &authorized,
            format!("{}\n", public_key(&client_key).unwrap()),
        )
        .unwrap();
        let path = if head == Head::Overreading {
            let bin = home.path().join("bin");
            fs::create_dir(&bin).unwrap();
            let real = String::from_utf8(
                Command::new("/bin/sh")
                    .args(["-c", "command -v head"])
                    .output()
                    .unwrap()
                    .stdout,
            )
            .unwrap();
            let real = PathBuf::from(real.trim());
            assert!(real.is_absolute());
            let model = home.path().join("overread.py");
            fs::write(&model, OVERREADING_HEAD).unwrap();
            let shim = bin.join("head");
            fs::write(
                &shim,
                format!(
                    "#!/bin/sh\nif [ \"$1\" = -c ]; then exec {} -I {} \"$2\" {}; fi\nexec {} \"$@\"\n",
                    shell_word(&python),
                    shell_word(&model),
                    shell_word(&home.path().join("head.log")),
                    shell_word(&real),
                ),
            )
            .unwrap();
            fs::set_permissions(&shim, fs::Permissions::from_mode(0o755)).unwrap();
            format!(" PATH={}:\"$PATH\"", shell_word(&bin))
        } else {
            String::new()
        };
        let fixture = home.path().join("bootstrap");
        fs::write(
            &fixture,
            format!(
                "export HOME={} HERMES_HOME={} OMHER_HERMES_PYTHON={}{path}\nprintf '%s\\n' \"$SSH_ORIGINAL_COMMAND\" >> \"$HOME/commands\"\nexec /bin/sh -c \"$SSH_ORIGINAL_COMMAND\"\n",
                shell_word(home.path()), shell_word(&hermes), shell_word(&python),
            ),
        )
        .unwrap();

        let reserved = TcpListener::bind((HOST, 0)).unwrap();
        let port = reserved.local_addr().unwrap().port();
        let cfg = home.path().join("sshd_config");
        fs::write(
            &cfg,
            format!(
                "ListenAddress {HOST}:{port}\nHostKey {}\nAuthorizedKeysFile {}\nPidFile {}\n\
                 UsePAM no\nStrictModes no\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n\
                 AuthenticationMethods publickey\nAllowUsers {user}\nPermitRootLogin prohibit-password\n\
                 PermitUserRC no\nPermitTTY no\nAllowAgentForwarding no\nX11Forwarding no\n\
                 AllowTcpForwarding local\nPermitOpen 127.0.0.1:*\nLogLevel DEBUG1\n\
                 ForceCommand exec /bin/sh {}\n",
                host_key.display(), authorized.display(), home.path().join("sshd.pid").display(),
                shell_word(&fixture),
            ),
        )
        .unwrap();
        let log = fs::File::create(home.path().join("sshd.log")).unwrap();
        drop(reserved);
        let child = Command::new(executable)
            .args(["-D", "-e", "-f"])
            .arg(cfg)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(log)
            .spawn()
            .expect("start the disposable sshd");
        let mut server = Self {
            child,
            home,
            port,
            user,
            host_pin,
            client_key,
        };
        timeout(Duration::from_secs(3), async {
            loop {
                if TcpStream::connect((HOST, port)).await.is_ok() {
                    return;
                }
                assert!(
                    server.child.try_wait().unwrap().is_none(),
                    "test sshd exited: {}",
                    server.log(),
                );
                sleep(Duration::from_millis(25)).await;
            }
        })
        .await
        .expect("test sshd did not listen");
        server
    }

    fn log(&self) -> String {
        fs::read_to_string(self.home.path().join("sshd.log")).unwrap()
    }

    async fn connect(&self, tunnels: &Tunnels, id: &str, pin: &str) -> Result<Endpoint, String> {
        tunnels
            .connect(
                id.into(),
                HOST.into(),
                self.port,
                self.user.clone(),
                pin.into(),
                self.client_key.clone(),
            )
            .await
    }
}

async fn upgrade(port: u16, token: &str, expected_status: &str) -> BufReader<TcpStream> {
    let mut socket = TcpStream::connect((HOST, port)).await.unwrap();
    socket.write_all(format!(
        "GET /?token={token} HTTP/1.1\r\nHost: {HOST}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
         Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n",
    ).as_bytes()).await.unwrap();
    let mut reader = BufReader::new(socket);
    let mut header = String::new();
    reader.read_line(&mut header).await.unwrap();
    assert!(
        header.starts_with(expected_status),
        "unexpected WebSocket response status: {header}"
    );
    while header != "\r\n" {
        header.clear();
        assert_ne!(reader.read_line(&mut header).await.unwrap(), 0);
    }
    reader
}

async fn hello(endpoint: &Endpoint) -> BufReader<TcpStream> {
    let mut socket = upgrade(endpoint.port, &endpoint.token, "HTTP/1.1 101").await;
    let body = br#"{"id":"test","op":"hello"}"#;
    let mask = [1, 2, 3, 4];
    let mut frame = vec![0x81, 0x80 | body.len() as u8];
    frame.extend(mask);
    frame.extend(
        body.iter()
            .enumerate()
            .map(|(index, byte)| byte ^ mask[index % 4]),
    );
    socket.write_all(&frame).await.unwrap();
    assert_eq!(socket.read_u8().await.unwrap(), 0x81);
    let len = match socket.read_u8().await.unwrap() {
        126 => socket.read_u16().await.unwrap().into(),
        len @ 0..=125 => usize::from(len),
        _ => panic!("unexpected bridge hello frame size"),
    };
    let mut frame = vec![0; len];
    socket.read_exact(&mut frame).await.unwrap();
    let reply: serde_json::Value = serde_json::from_slice(&frame).unwrap();
    assert_eq!(reply.get("id").and_then(|id| id.as_str()), Some("test"));
    assert_eq!(reply.get("ok").and_then(|ok| ok.as_bool()), Some(true));
    socket
}

#[tokio::test]
#[ignore = "needs OpenSSH sshd and OMHER_TEST_PYTHON with the desktop bridge dependencies"]
async fn forwards_the_real_bridge_over_a_pinned_openssh_connection() {
    timeout(Duration::from_secs(25), async {
        let server = OpenSsh::start(Head::System).await;
        let tunnels = Tunnels::default();
        let pin = fingerprint(HOST, server.port).await.unwrap();
        assert_eq!(pin, server.host_pin);
        let other = generate_key().unwrap();
        let other = PrivateKey::from_openssh(other)
            .unwrap()
            .public_key()
            .fingerprint(HashAlg::Sha256);
        let failure = server
            .connect(&tunnels, "alpha", &other.to_string())
            .await
            .err()
            .unwrap();
        assert!(failure.contains("host key changed"));
        assert!(!server.log().contains("userauth-request"));
        assert!(!server.home.path().join("commands").exists());

        let alpha = server.connect(&tunnels, "alpha", &pin).await.unwrap();
        let mut socket = hello(&alpha).await;
        let cache = fs::read_dir(server.home.path().join(".omher/peer"))
            .unwrap()
            .next()
            .unwrap()
            .unwrap()
            .path();
        assert!(fs::read(&cache).unwrap() == BRIDGE_SOURCE);
        let cached_inode = cache.metadata().unwrap().ino();
        let beta = server.connect(&tunnels, "beta", &pin).await.unwrap();
        hello(&beta).await;
        assert_eq!(cache.metadata().unwrap().ino(), cached_inode);
        assert_ne!(alpha.port, beta.port);
        assert!(alpha.token != beta.token);
        upgrade(alpha.port, &beta.token, "HTTP/1.1 403").await;
        upgrade(beta.port, &alpha.token, "HTTP/1.1 403").await;
        let observed_commands = fs::read_to_string(server.home.path().join("commands")).unwrap();
        assert!(!observed_commands.contains(&alpha.token));
        assert!(!observed_commands.contains(&beta.token));
        assert!(observed_commands.contains("--port 0 --app --exit-on-stdin-eof"));

        tunnels.disconnect("alpha").await;
        assert!(TcpStream::connect((HOST, alpha.port)).await.is_err());
        assert_eq!(socket.read(&mut [0; 1]).await.unwrap(), 0);
        hello(&beta).await;

        let alpha = server.connect(&tunnels, "alpha", &pin).await.unwrap();
        hello(&alpha).await;
        tunnels.disconnect_all().await;
        assert!(TcpStream::connect((HOST, alpha.port)).await.is_err());
        assert!(TcpStream::connect((HOST, beta.port)).await.is_err());
    })
    .await
    .expect("loopback test timed out");
}

#[tokio::test]
#[ignore = "needs OpenSSH sshd and OMHER_TEST_PYTHON with the desktop bridge dependencies"]
async fn an_overreading_head_cannot_swallow_the_token() {
    timeout(Duration::from_secs(25), async {
        let server = OpenSsh::start(Head::Overreading).await;

        // The model discards what follows the first N bytes, as a buffered
        // BSD `head -c N` would when the token arrives in the same burst.
        let python = env::var_os("OMHER_TEST_PYTHON").unwrap();
        let probe_log = server.home.path().join("probe.log");
        let mut probe = Command::new(&python)
            .arg("-I")
            .arg(server.home.path().join("overread.py"))
            .arg("3")
            .arg(&probe_log)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        std::io::Write::write_all(probe.stdin.as_mut().unwrap(), b"abc0123456789abcdef\n").unwrap();
        drop(probe.stdin.take());
        let probe = probe.wait_with_output().unwrap();
        assert!(probe.status.success());
        assert_eq!(probe.stdout, b"abc");
        assert_eq!(fs::read_to_string(&probe_log).unwrap(), "3 17\n");

        let tunnels = Tunnels::default();
        let pin = fingerprint(HOST, server.port).await.unwrap();
        let uploaded = server.connect(&tunnels, "upload", &pin).await.unwrap();
        hello(&uploaded).await;
        let cache = fs::read_dir(server.home.path().join(".omher/peer"))
            .unwrap()
            .next()
            .unwrap()
            .unwrap()
            .path();
        assert!(fs::read(&cache).unwrap() == BRIDGE_SOURCE);
        let cached_inode = cache.metadata().unwrap().ino();
        // The client waited for OMHER_PEER_TOKEN, so nothing followed the bridge bytes.
        let copied = format!("{} 0\n", BRIDGE_SOURCE.len());
        assert_eq!(
            fs::read_to_string(server.home.path().join("head.log")).unwrap(),
            copied
        );

        // The cached copy skips the upload and still sends the token on request.
        let cached = server.connect(&tunnels, "cached", &pin).await.unwrap();
        hello(&cached).await;
        assert_eq!(cache.metadata().unwrap().ino(), cached_inode);
        assert_eq!(
            fs::read_to_string(server.home.path().join("head.log")).unwrap(),
            copied
        );
        assert_eq!(
            fs::read_dir(server.home.path().join(".omher/peer"))
                .unwrap()
                .count(),
            1
        );
        assert!(uploaded.token != cached.token);

        tunnels.disconnect_all().await;
        assert!(TcpStream::connect((HOST, uploaded.port)).await.is_err());
        assert!(TcpStream::connect((HOST, cached.port)).await.is_err());
    })
    .await
    .expect("overreading head test timed out");
}
