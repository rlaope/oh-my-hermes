use std::{
    net::{Ipv4Addr, Shutdown},
    sync::{Arc, OnceLock},
    time::Duration,
};

use russh::{
    client::{self, Handle, Handler, Msg},
    keys::{
        ssh_key::{
            private::{Ed25519Keypair, KeypairData},
            Fingerprint, LineEnding,
        },
        Algorithm, HashAlg, PrivateKey, PrivateKeyWithHashAlg, PublicKeyOrCertificate,
    },
    Channel,
};
use tokio::{net::TcpStream, time::timeout};
use zeroize::Zeroizing;

pub(crate) const LOOPBACK: Ipv4Addr = Ipv4Addr::LOCALHOST;
const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(10);
const INVALID_KEY: &str = "The SSH private key must be an unencrypted OpenSSH Ed25519 key.";
const UNCONFIRMED: &str = "Confirm the server's SHA256 SSH host key first.";

pub fn generate_key() -> Result<String, String> {
    let mut seed = Zeroizing::new([0u8; 32]);
    getrandom::fill(&mut *seed).map_err(|_| "Could not generate a secure SSH key.")?;
    let pair = Ed25519Keypair::from_seed(&seed);
    let key = PrivateKey::new(KeypairData::Ed25519(pair), "omher-mobile")
        .map_err(|_| "Could not create the SSH key.")?;
    key.to_openssh(LineEnding::LF)
        .map(|key| key.to_string())
        .map_err(|_| "Could not encode the SSH key.".into())
}

pub fn public_key(private_key: &str) -> Result<String, String> {
    decode_key(private_key)?
        .public_key()
        .to_openssh()
        .map_err(|_| "Could not encode the SSH public key.".into())
}

fn decode_key(key: &str) -> Result<PrivateKey, String> {
    let key = PrivateKey::from_openssh(key).map_err(|_| INVALID_KEY)?;
    if key.algorithm() != Algorithm::Ed25519 || key.is_encrypted() {
        return Err(INVALID_KEY.into());
    }
    Ok(key)
}

/// Read the negotiated host key before any user-authentication message is sent.
pub async fn fingerprint(host: &str, port: u16) -> Result<String, String> {
    validate_address(host, port)?;
    let learned = Arc::new(OnceLock::new());
    let verifier = HostKey::Probe(Arc::clone(&learned));
    let result = open(host, port, verifier).await;
    if let Some(key) = learned.get() {
        return Ok(key.to_string());
    }
    Err(result.err().unwrap_or(SshError::Protocol).message().into())
}

pub(crate) struct Config {
    host: String,
    port: u16,
    user: String,
    pinned: Fingerprint,
    key: PrivateKey,
}

impl Config {
    pub(crate) fn new(
        host: String,
        port: u16,
        user: String,
        pinned: String,
        private_key: Zeroizing<String>,
    ) -> Result<Self, String> {
        validate_address(&host, port)?;
        if user.is_empty() || user.len() > 256 || user.chars().any(char::is_control) {
            return Err("Enter a valid SSH username.".into());
        }
        let pinned = match pinned.parse() {
            Ok(value @ Fingerprint::Sha256(_)) => value,
            _ => return Err(UNCONFIRMED.into()),
        };
        let key = decode_key(&private_key)?;
        Ok(Self {
            host,
            port,
            user,
            pinned,
            key,
        })
    }

    pub(crate) async fn connect(self) -> Result<Session, String> {
        let (mut handle, transport) = open(&self.host, self.port, HostKey::Pinned(self.pinned))
            .await
            .map_err(|error| error.message())?;
        let key = PrivateKeyWithHashAlg::new(Arc::new(self.key), None);
        let result = timeout(
            HANDSHAKE_TIMEOUT,
            handle.authenticate_publickey(self.user, key),
        )
        .await
        .map_err(|_| "SSH key authentication timed out.")?
        .map_err(|_| "SSH key authentication failed.")?;
        if !result.success() {
            return Err(
                "The server refused the SSH key. Add the public key to the server account.".into(),
            );
        }
        Ok(Session {
            handle: Arc::new(handle),
            _transport: transport,
        })
    }
}

fn validate_address(host: &str, port: u16) -> Result<(), String> {
    // tokio accepts raw IPv4/IPv6 literals and DNS names in a (host, port) tuple.
    if port == 0
        || host.is_empty()
        || host.len() > 253
        || !host
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-.:_%".contains(&b))
    {
        return Err("Enter a valid SSH host and port.".into());
    }
    Ok(())
}

#[derive(Debug)]
pub(crate) enum SshError {
    ChangedKey,
    UnsupportedKey,
    Unreachable,
    Timeout,
    Protocol,
}

impl From<russh::Error> for SshError {
    fn from(_: russh::Error) -> Self {
        Self::Protocol
    }
}

impl SshError {
    fn message(self) -> &'static str {
        match self {
            Self::ChangedKey => {
                "The SSH host key changed. Verify the server's identity before reconnecting."
            }
            Self::UnsupportedKey => "The server must present a raw SSH host key.",
            Self::Unreachable => "Could not reach the SSH server.",
            Self::Timeout => "The SSH handshake timed out.",
            Self::Protocol => "Could not establish a secure SSH connection.",
        }
    }
}

pub(crate) enum HostKey {
    Probe(Arc<OnceLock<Fingerprint>>),
    Pinned(Fingerprint),
}

impl Handler for HostKey {
    type Error = SshError;

    async fn check_server_key(
        &mut self,
        presented: &PublicKeyOrCertificate,
    ) -> Result<bool, SshError> {
        let PublicKeyOrCertificate::PublicKey { key, .. } = presented else {
            return Err(SshError::UnsupportedKey);
        };
        let received = key.fingerprint(HashAlg::Sha256);
        match self {
            Self::Probe(learned) => {
                let _ = learned.set(received);
                Ok(false)
            }
            Self::Pinned(expected) if *expected == received => Ok(true),
            Self::Pinned(_) => Err(SshError::ChangedKey),
        }
    }
}

// russh owns the async socket in a task. A duplicate lets us close the transport
// promptly on cancellation even during its key exchange or channel backpressure.
struct Transport(std::net::TcpStream);

impl Drop for Transport {
    fn drop(&mut self) {
        let _ = self.0.shutdown(Shutdown::Both);
    }
}

async fn open(
    host: &str,
    port: u16,
    verifier: HostKey,
) -> Result<(Handle<HostKey>, Transport), SshError> {
    let mut config = client::Config {
        keepalive_interval: Some(Duration::from_secs(5)),
        keepalive_max: 3,
        ..client::Config::default()
    };
    config
        .preferred
        .key
        .to_mut()
        .retain(|algorithm| !matches!(algorithm, Algorithm::Rsa { hash: None }));
    let config = Arc::new(config);
    timeout(HANDSHAKE_TIMEOUT, async {
        let socket = TcpStream::connect((host, port))
            .await
            .map_err(|_| SshError::Unreachable)?
            .into_std()
            .map_err(|_| SshError::Protocol)?;
        let transport = Transport(socket.try_clone().map_err(|_| SshError::Protocol)?);
        let socket = TcpStream::from_std(socket).map_err(|_| SshError::Protocol)?;
        let _ = socket.set_nodelay(true);
        let handle = client::connect_stream(config, socket, verifier).await?;
        Ok((handle, transport))
    })
    .await
    .map_err(|_| SshError::Timeout)?
}

pub(crate) struct Session {
    handle: Arc<Handle<HostKey>>,
    _transport: Transport,
}

impl Session {
    pub(crate) fn handle(&self) -> Arc<Handle<HostKey>> {
        Arc::clone(&self.handle)
    }

    pub(crate) async fn channel(&self) -> Result<Channel<Msg>, String> {
        self.handle
            .channel_open_session()
            .await
            .map_err(|_| "The server refused the SSH session.".into())
    }

    pub(crate) async fn forward(
        &self,
        port: u16,
        origin_port: u16,
    ) -> Result<Channel<Msg>, String> {
        forward(&self.handle, port, origin_port).await
    }
}

pub(crate) async fn forward(
    handle: &Handle<HostKey>,
    port: u16,
    origin_port: u16,
) -> Result<Channel<Msg>, String> {
    handle
        .channel_open_direct_tcpip("127.0.0.1", port.into(), "127.0.0.1", origin_port.into())
        .await
        .map_err(|_| "The server refused loopback SSH forwarding.".into())
}
