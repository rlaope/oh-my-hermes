//! The one error every command returns. The page gets `{kind, message}`: `kind` picks the state it draws (the
//! setup screen for `not_configured`, the fingerprint card for `host_key_mismatch`, a retry card for the rest) and
//! `message` is the sentence it shows.

use serde::ser::SerializeStruct;
use serde::{Serialize, Serializer};

#[derive(Debug, thiserror::Error)]
pub enum LinkError {
    #[error("No computer is set up yet.")]
    NotConfigured,
    #[error("The computer's host key is not pinned yet. Check its fingerprint on the setup screen first.")]
    NotPinned,
    #[error("The computer's host key changed. Pinned {pinned}, the computer now shows {seen}. The app will not connect until you check this on the setup screen.")]
    HostKeyMismatch { pinned: String, seen: String },
    #[error("Could not reach {target}: {detail}")]
    Unreachable { target: String, detail: String },
    #[error("The computer refused the app's key. Review the pairing command on the setup screen before running it on the computer.")]
    AuthRejected,
    #[error("Timed out while {what}.")]
    Timeout { what: &'static str },
    #[error("SSH error: {detail}")]
    Ssh { detail: String },
    #[error("`omh` was not found on the computer's login PATH. Install oh-my-hermes there, or put `omh` on the PATH of the login shell.")]
    OmhMissing,
    #[error("`{command}` exited with {code}: {stderr}")]
    CommandFailed { command: String, code: String, stderr: String },
    #[error("The status payload could not be read: {detail}")]
    BadPayload { detail: String },
    #[error("{detail}")]
    InvalidLink { detail: String },
    #[error("Could not read or write the app's files: {detail}")]
    Storage { detail: String },
    #[error("This phone can no longer open the app's key. Make a new one on the setup screen and pair again.")]
    KeyLost,
    #[error("The app is locked.")]
    Locked,
    #[error("This phone has no screen lock. Set one in the phone's settings first.")]
    NoScreenLock,
    #[error("omher is not open for phones. Open omher on the computer and turn on Settings > General > Phone app.")]
    OmherClosed,
    #[error("This phone is not paired with the computer any more. Pair it again.")]
    NotPaired,
    #[error("oh-my-hermes on the computer is too old for this app. Run `omh update` there.")]
    OmhOld,
    #[error("omher on the computer is too old for this app. Update omher there.")]
    OmherOld,
    #[error("This app is too old for the omher on the computer. Update the app.")]
    AppOld,
    #[error("This is not a connection code from omher.")]
    BadCode,
    #[error("The computer shows another key than the code. The app will not connect.")]
    CodeMismatch,
    #[error("This phone is connected to another computer. Forget it first.")]
    OtherComputer,
    #[error("The chat {id} is closed.")]
    NoChat { id: u32 },
}

impl LinkError {
    pub fn kind(&self) -> &'static str {
        match self {
            LinkError::NotConfigured => "not_configured",
            LinkError::NotPinned => "not_pinned",
            LinkError::HostKeyMismatch { .. } => "host_key_mismatch",
            LinkError::Unreachable { .. } => "unreachable",
            LinkError::AuthRejected => "auth_rejected",
            LinkError::Timeout { .. } => "timeout",
            LinkError::Ssh { .. } => "ssh",
            LinkError::OmhMissing => "omh_missing",
            LinkError::CommandFailed { .. } => "command_failed",
            LinkError::BadPayload { .. } => "bad_payload",
            LinkError::InvalidLink { .. } => "invalid_link",
            LinkError::Storage { .. } => "storage",
            LinkError::KeyLost => "key_lost",
            LinkError::Locked => "locked",
            LinkError::NoScreenLock => "no_screen_lock",
            LinkError::OmherClosed => "omher_closed",
            LinkError::NotPaired => "not_paired",
            LinkError::OmhOld => "omh_old",
            LinkError::OmherOld => "omher_old",
            LinkError::AppOld => "app_old",
            LinkError::BadCode => "bad_code",
            LinkError::CodeMismatch => "code_mismatch",
            LinkError::OtherComputer => "other_computer",
            LinkError::NoChat { .. } => "no_chat",
        }
    }

    pub(crate) fn storage(e: impl std::fmt::Display) -> Self {
        LinkError::Storage { detail: e.to_string() }
    }
}

impl From<russh::Error> for LinkError {
    fn from(e: russh::Error) -> Self {
        LinkError::Ssh { detail: e.to_string() }
    }
}

impl Serialize for LinkError {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        let mut st = s.serialize_struct("LinkError", 2)?;
        st.serialize_field("kind", self.kind())?;
        st.serialize_field("message", &self.to_string())?;
        st.end()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn serializes_kind_and_message() {
        let v = serde_json::to_value(LinkError::HostKeyMismatch { pinned: "SHA256:a".into(), seen: "SHA256:b".into() }).unwrap();
        assert_eq!(v["kind"], "host_key_mismatch");
        let msg = v["message"].as_str().unwrap();
        assert!(msg.contains("SHA256:a") && msg.contains("SHA256:b"), "{msg}");
    }
}
