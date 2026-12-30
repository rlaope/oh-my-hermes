// The child handle stays available for teardown even when a pipe is full.
// A single writer preserves JSON-line order without blocking a runtime worker.
use std::{
    io::Write,
    process::Child,
    sync::{
        atomic::{AtomicU64, AtomicUsize, Ordering},
        mpsc::{self, Receiver, SyncSender, TrySendError},
        Arc,
    },
    thread,
    time::{Duration, Instant},
};

pub(super) const WRITE_TIMEOUT: Duration = Duration::from_secs(15);
const MAX_BUFFERED: usize = 16 * 1024 * 1024;
const BUSY: &str = "Adapter busy. The request was not sent.";

struct Frame {
    bytes: Vec<u8>,
    sent: mpsc::Sender<()>,
    pending: Arc<AtomicUsize>,
    queued: Instant,
}

impl Drop for Frame {
    fn drop(&mut self) {
        self.pending
            .fetch_sub(self.bytes.capacity(), Ordering::Relaxed);
    }
}

pub(super) struct Adapter {
    child: Child,
    input: SyncSender<Frame>,
    pending: Arc<AtomicUsize>,
}

impl Adapter {
    pub fn new(mut child: Child, generation: Arc<AtomicU64>) -> Result<Self, String> {
        let Some(mut pipe) = child.stdin.take() else {
            super::detach(child);
            return Err("Missing adapter input".into());
        };
        // Backpressure is explicit. Do not keep an unlimited number of large
        // attachments or silently discard a prompt when a reader stalls.
        let (input, frames) = mpsc::sync_channel::<Frame>(32);
        let epoch = generation.load(Ordering::Acquire);
        let writer = thread::Builder::new()
            .name("desktop-input".into())
            .spawn(move || {
                for frame in frames {
                    if generation.load(Ordering::Acquire) != epoch
                        || frame.queued.elapsed() >= WRITE_TIMEOUT
                    {
                        break;
                    }
                    if pipe
                        .write_all(&frame.bytes)
                        .and_then(|_| pipe.flush())
                        .is_err()
                    {
                        break;
                    }
                    let _ = frame.sent.send(());
                }
            });
        if writer.is_err() {
            super::detach(child);
            return Err("Could not start adapter input.".into());
        }
        Ok(Self {
            child,
            input,
            pending: Arc::default(),
        })
    }

    pub fn id(&self) -> u32 {
        self.child.id()
    }

    pub fn enqueue(&self, bytes: Vec<u8>) -> Result<Receiver<()>, String> {
        // Charge the actual allocation until it is written or discarded.
        let mut used = self.pending.load(Ordering::Relaxed);
        loop {
            let next = used
                .checked_add(bytes.capacity())
                .filter(|size| *size <= MAX_BUFFERED)
                .ok_or(BUSY)?;
            match self.pending.compare_exchange_weak(
                used,
                next,
                Ordering::Relaxed,
                Ordering::Relaxed,
            ) {
                Ok(_) => break,
                Err(actual) => used = actual,
            }
        }
        let (sent, receipt) = mpsc::channel();
        self.input
            .try_send(Frame {
                bytes,
                sent,
                pending: self.pending.clone(),
                queued: Instant::now(),
            })
            .map_err(|e| match e {
                TrySendError::Full(_) => BUSY,
                TrySendError::Disconnected(_) => "Connection interrupted",
            })?;
        Ok(receipt)
    }

    pub fn detach(self) {
        drop(self.input);
        super::detach(self.child);
    }
}

// This deadline covers only writing to the local adapter. Its independent
// stdin reader should accept a frame even while a gateway call is pending.
pub(super) fn written(receipt: Receiver<()>, timeout: Duration) -> Result<(), String> {
    receipt.recv_timeout(timeout).map_err(|error| match error {
        mpsc::RecvTimeoutError::Timeout => {
            "Adapter input stalled. Check the session before resending.".into()
        }
        mpsc::RecvTimeoutError::Disconnected => "Connection interrupted".into(),
    })
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use crate::Client;
    use std::{
        io::Read,
        process::{Command, Stdio},
    };

    fn echo() -> Result<Child, String> {
        Command::new("/bin/cat")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|e| e.to_string())
    }

    #[test]
    fn ordered_frames_reach_only_the_current_adapter() {
        let client = Client::default();
        assert!(client.enqueue(vec![], false, echo).is_err());
        let mut output = None;
        let (first, epoch, pid) = client
            .enqueue(b"first\n".to_vec(), true, || {
                let mut child = echo()?;
                output = child.stdout.take();
                Ok(child)
            })
            .unwrap();
        let (second, _, _) = client.enqueue(b"second\n".to_vec(), false, echo).unwrap();
        written(first, Duration::from_secs(2)).unwrap();
        written(second, Duration::from_secs(2)).unwrap();
        assert!(client.take(epoch, pid + 1).is_none());
        client.shutdown();
        let mut data = String::new();
        output.unwrap().read_to_string(&mut data).unwrap();
        assert_eq!(data, "first\nsecond\n");
        assert!(client.enqueue(vec![], true, echo).is_err());
        assert!(client.restart(echo).is_err());
    }

    #[test]
    fn a_stalled_pipe_cannot_block_reconnect_or_replay_pending_work() {
        let client = Client::default();
        let (write, epoch, pid) = client
            .enqueue(vec![b'x'; 4 * 1024 * 1024], true, || {
                Command::new("/bin/sleep")
                    .arg("8")
                    .stdin(Stdio::piped())
                    .spawn()
                    .map_err(|e| e.to_string())
            })
            .unwrap();
        // A non-reading subprocess cannot consume a frame larger than the pipe.
        assert!(written(write, Duration::from_millis(50))
            .unwrap_err()
            .contains("stalled"));
        assert!(client.process.try_lock().is_ok());
        let (queued, _, _) = client.enqueue(b"previous\n".to_vec(), false, echo).unwrap();
        for _ in 0..2 {
            client
                .enqueue(vec![b'x'; 4 * 1024 * 1024], false, echo)
                .unwrap();
        }
        assert_eq!(
            client
                .enqueue(vec![0; 4 * 1024 * 1024], false, echo)
                .unwrap_err(),
            BUSY
        );
        let mut output = None;
        let start = Instant::now();
        client
            .restart(|| {
                let mut child = echo()?;
                output = child.stdout.take();
                Ok(child)
            })
            .unwrap();
        assert!(start.elapsed() < Duration::from_secs(6));
        assert!(written(queued, Duration::from_secs(1)).is_err());
        assert!(client.take(epoch, pid).is_none());
        let (new, now, new_pid) = client.enqueue(b"current\n".to_vec(), false, echo).unwrap();
        assert_ne!(now, epoch);
        assert!(client.take(epoch, new_pid).is_none());
        written(new, Duration::from_secs(2)).unwrap();
        client.shutdown();
        let mut data = String::new();
        output.unwrap().read_to_string(&mut data).unwrap();
        assert_eq!(data, "current\n");
    }
}
