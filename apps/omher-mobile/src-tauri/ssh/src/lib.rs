mod bootstrap;
mod ssh;

use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::Duration,
};

use serde::Serialize;
use tokio::{
    net::TcpListener,
    sync::{oneshot, watch},
    task::JoinSet,
    time::timeout,
};
use zeroize::Zeroizing;

pub use ssh::{fingerprint, generate_key, public_key};
use ssh::{Config, Session, LOOPBACK};

const STARTUP_TIMEOUT: Duration = Duration::from_secs(45);
const FORWARD_TIMEOUT: Duration = Duration::from_secs(10);
const CANCELLED: &str = "The SSH connection was cancelled.";

#[derive(Serialize)]
pub struct Endpoint {
    pub port: u16,
    pub token: String,
}

#[derive(Default)]
pub struct Tunnels {
    entries: Arc<Mutex<HashMap<String, Entry>>>,
}

struct Entry {
    cancel: watch::Sender<bool>,
    done: watch::Receiver<()>,
}

impl Entry {
    fn stop(&self) -> watch::Receiver<()> {
        self.cancel.send_replace(true);
        self.done.clone()
    }
}

impl Tunnels {
    /// Open or replace a connection after the user has confirmed the host key.
    pub async fn connect(
        &self,
        id: String,
        host: String,
        port: u16,
        user: String,
        pinned: String,
        private_key: String,
    ) -> Result<Endpoint, String> {
        let config = Config::new(host, port, user, pinned, Zeroizing::new(private_key))?;
        let (cancel, cancelled) = watch::channel(false);
        let (complete, done) = watch::channel(());
        let (ready, endpoint) = oneshot::channel();
        let (activate, activated) = oneshot::channel();

        let previous = {
            let mut entries = self.entries.lock().unwrap();
            entries
                .insert(
                    id.clone(),
                    Entry {
                        cancel,
                        done: done.clone(),
                    },
                )
                .map(|entry| entry.stop())
        };
        let worker_id = id.clone();
        let worker_done = done.clone();
        let entries = Arc::downgrade(&self.entries);
        tokio::spawn(async move {
            // A replacement stays queued until the previous listener and transport close.
            if let Some(mut previous) = previous {
                let _ = previous.changed().await;
            }
            run(config, cancelled, ready, activated).await;
            if let Some(entries) = entries.upgrade() {
                let mut entries = entries.lock().unwrap();
                if entries
                    .get(&worker_id)
                    .is_some_and(|entry| entry.done.same_channel(&worker_done))
                {
                    entries.remove(&worker_id);
                }
            }
            drop(complete);
        });

        let endpoint = endpoint.await.map_err(|_| CANCELLED.to_owned())??;
        let entries = self.entries.lock().unwrap();
        let current = entries
            .get(&id)
            .is_some_and(|entry| entry.done.same_channel(&done) && !*entry.cancel.borrow());
        if !current {
            return Err(CANCELLED.into());
        }
        activate.send(()).map_err(|_| CANCELLED.to_owned())?;
        Ok(endpoint)
    }

    pub async fn disconnect(&self, id: &str) {
        let done = self.entries.lock().unwrap().get(id).map(Entry::stop);
        if let Some(mut done) = done {
            let _ = done.changed().await;
        }
    }

    pub async fn disconnect_all(&self) {
        let done: Vec<_> = self
            .entries
            .lock()
            .unwrap()
            .values()
            .map(Entry::stop)
            .collect();
        for mut entry in done {
            let _ = entry.changed().await;
        }
    }
}

async fn run(
    config: Config,
    mut cancelled: watch::Receiver<bool>,
    mut ready: oneshot::Sender<Result<Endpoint, String>>,
    activated: oneshot::Receiver<()>,
) {
    let started = tokio::select! {
        biased;
        _ = cancelled.changed() => return,
        _ = ready.closed() => return,
        result = timeout(STARTUP_TIMEOUT, start(config)) => result
            .unwrap_or_else(|_| Err("The SSH bridge did not start in time.".into())),
    };
    let (session, mut bridge, listener, endpoint) = match started {
        Ok(started) => started,
        Err(err) => {
            let _ = ready.send(Err(err));
            return;
        }
    };

    if ready.send(Ok(endpoint)).is_ok() {
        let active = tokio::select! {
            biased;
            _ = cancelled.changed() => false,
            result = activated => result.is_ok(),
        };
        if active {
            forward(&session, &mut bridge, &listener, &mut cancelled).await;
        }
    }
    drop(listener);
    bridge.stop().await;
}

async fn start(
    config: Config,
) -> Result<(Session, bootstrap::Bridge, TcpListener, Endpoint), String> {
    let session = config.connect().await?;
    let (bridge, token) = bootstrap::Bridge::start(&session).await?;
    // Verify the server allows direct-tcpip to this bridge before advertising a listener.
    let probe = session.forward(bridge.port(), 0).await?;
    probe
        .close()
        .await
        .map_err(|_| "Could not close the SSH bridge probe.")?;
    let listener = TcpListener::bind((LOOPBACK, 0))
        .await
        .map_err(|_| "Could not open the local SSH tunnel.")?;
    let port = listener
        .local_addr()
        .map_err(|_| "Could not address the local SSH tunnel.")?
        .port();
    Ok((session, bridge, listener, Endpoint { port, token }))
}

async fn forward(
    session: &Session,
    bridge: &mut bootstrap::Bridge,
    listener: &TcpListener,
    cancelled: &mut watch::Receiver<bool>,
) {
    const MAX_CONNECTIONS: usize = 32;
    let port = bridge.port();
    let client = session.handle();
    let mut connections = JoinSet::new();
    loop {
        tokio::select! {
            _ = cancelled.changed() => break,
            _ = bridge.ended() => break,
            _ = connections.join_next(), if !connections.is_empty() => {}
            accepted = listener.accept(), if connections.len() < MAX_CONNECTIONS => {
                let Ok((mut local, peer)) = accepted else { break };
                let client = Arc::clone(&client);
                connections.spawn(async move {
                    if let Ok(Ok(channel)) = timeout(FORWARD_TIMEOUT, ssh::forward(&client, port, peer.port())).await {
                        let _ = tokio::io::copy_bidirectional(&mut local, &mut channel.into_stream()).await;
                    }
                });
            }
        }
    }
    connections.shutdown().await;
}
