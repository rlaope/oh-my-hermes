use std::time::Duration;

use russh::{client::Msg, Channel, ChannelMsg};
use tokio::time::timeout;
use zeroize::Zeroizing;

use crate::ssh::Session;

include!(concat!(env!("OUT_DIR"), "/bootstrap.rs"));

const SCRIPT: &[u8] = include_bytes!("../../../../omher/bridge/omher_bridge.py");
const MAX_OUTPUT: usize = 64 * 1024;
const MAX_LINE: usize = 4 * 1024;
const START_FAILED: &str = "The SSH server could not start the omher bridge.";

pub(crate) struct Bridge {
    channel: Channel<Msg>,
    port: u16,
}

impl Bridge {
    pub(crate) async fn start(session: &Session) -> Result<(Self, String), String> {
        let mut random = Zeroizing::new([0u8; 16]);
        getrandom::fill(&mut *random).map_err(|_| "Could not generate a secure bridge token.")?;
        let token = Zeroizing::new(hex(&*random));
        let script = remote_script(&script_sha12(SCRIPT), SCRIPT.len());
        let mut channel = session.channel().await?;
        channel
            .exec(true, format!("sh -c {}", sh_quote(&script)))
            .await
            .map_err(|_| START_FAILED)?;
        let port = ready(&mut channel, &token).await?;
        Ok((Self { channel, port }, token.to_string()))
    }

    pub(crate) fn port(&self) -> u16 {
        self.port
    }

    pub(crate) async fn ended(&mut self) {
        // Drain stdout and stderr without retaining or forwarding remote output.
        while let Some(msg) = self.channel.wait().await {
            if terminal(&msg) {
                break;
            }
        }
    }

    pub(crate) async fn stop(mut self) {
        let _ = timeout(Duration::from_secs(1), async {
            let _ = self.channel.eof().await;
            self.ended().await;
        })
        .await;
    }
}

fn terminal(msg: &ChannelMsg) -> bool {
    matches!(
        msg,
        ChannelMsg::Eof
            | ChannelMsg::Close
            | ChannelMsg::ExitStatus { .. }
            | ChannelMsg::ExitSignal { .. }
    )
}

/// Startup progress on the bootstrap's stdin. Each marker advances one step;
/// a marker out of order is ignored.
#[derive(Clone, Copy, PartialEq)]
enum Stage {
    Started,
    /// The bridge bytes were sent or the verified cached copy is in use.
    Copied,
    /// The token line was sent after OMHER_PEER_TOKEN.
    Authorized,
}

async fn ready(channel: &mut Channel<Msg>, token: &str) -> Result<u16, String> {
    let mut line = Vec::new();
    let mut scanned = 0;
    let mut stage = Stage::Started;
    let mut exec_accepted = false;
    while let Some(message) = channel.wait().await {
        let (data, stdout) = match message {
            ChannelMsg::Success => {
                exec_accepted = true;
                continue;
            }
            ChannelMsg::Data { data } => (data, true),
            ChannelMsg::ExtendedData { data, .. } => (data, false),
            ChannelMsg::Failure => return Err(START_FAILED.into()),
            message if terminal(&message) => break,
            _ => continue,
        };
        scanned += data.len();
        if scanned > MAX_OUTPUT {
            return Err("The SSH bridge sent too much startup output.".into());
        }
        if !stdout {
            continue;
        }
        for chunk in data.split_inclusive(|&byte| byte == b'\n') {
            if line.len() + chunk.len() > MAX_LINE {
                return Err("The SSH bridge sent an oversized startup line.".into());
            }
            line.extend_from_slice(chunk);
            if chunk.last() != Some(&b'\n') {
                continue;
            }
            if let Ok(text) = std::str::from_utf8(&line) {
                match text.trim_end() {
                    "OMHER_PEER_NEED" if exec_accepted && stage == Stage::Started => {
                        // Exactly the bridge bytes. The token waits for the
                        // script's request so a reader that buffers past
                        // SCRIPT.len() finds nothing more to swallow.
                        channel
                            .data(SCRIPT)
                            .await
                            .map_err(|_| "Could not send the omher bridge.")?;
                        stage = Stage::Copied;
                    }
                    "OMHER_PEER_HAVE" if exec_accepted && stage == Stage::Started => {
                        stage = Stage::Copied;
                    }
                    "OMHER_PEER_TOKEN" if stage == Stage::Copied => {
                        send_token(channel, token).await?;
                        stage = Stage::Authorized;
                    }
                    "OMHER_PEER_BAD_COPY" => {
                        return Err("The server could not verify the omher bridge copy.".into())
                    }
                    marker if marker.starts_with("OMHER_PEER_NO_HERMES ") => {
                        return Err("The server could not find Hermes' Python.".into());
                    }
                    marker if stage == Stage::Authorized && marker.starts_with(READY_PREFIX) => {
                        return parse_ready_line(text)
                            .ok_or_else(|| "The SSH bridge reported an invalid port.".into());
                    }
                    _ => {}
                }
            }
            line.clear();
        }
    }
    Err(START_FAILED.into())
}

async fn send_token(channel: &Channel<Msg>, token: &str) -> Result<(), String> {
    // Sent only after OMHER_PEER_TOKEN: the copy step has finished reading,
    // and the shell's `read` takes one line. Stdin remains open so EOF stops
    // the remote bridge.
    let line = Zeroizing::new(format!("{token}\n"));
    channel
        .data(line.as_bytes())
        .await
        .map_err(|_| "Could not authorize the SSH bridge.".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_is_requested_after_the_copy_step_and_before_the_read() {
        let script = remote_script(&script_sha12(SCRIPT), SCRIPT.len());
        let copy_done = script.rfind("\nfi\n").expect("copy step");
        let marker = script
            .find("\necho OMHER_PEER_TOKEN\n")
            .expect("token marker");
        let read = script
            .find("\nIFS= read -r OMHER_BRIDGE_TOKEN")
            .expect("token read");
        assert_eq!(script.matches("OMHER_PEER_TOKEN").count(), 1);
        assert!(copy_done < marker && marker < read);
        assert_eq!(script[marker..read].trim(), "echo OMHER_PEER_TOKEN");
        assert!(script[read..].contains("--port 0 --app --exit-on-stdin-eof"));
        assert!(!script.contains("{token}") && !script.contains("{remote_port}"));
    }
}
