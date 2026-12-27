//! How the app's SSH key rests on the phone. On Android its file is encrypted with a key that is made in the Android
//! Keystore and never leaves it (KeyboxPlugin.kt), so a copy of the file opens nothing. The page cannot reach that
//! plugin: Tauri refuses a page's call to a plugin that no capability names.

use crate::error::LinkError;

/// How a file starts that opens only just after the person has unlocked the app (the app lock). The file itself says
/// so: there is no setting beside it that could say something else.
pub const LOCKED: &str = "auth:";

pub trait Keybox: Send + Sync {
    /// Encrypts with a new key: with `lock`, one that Android lets the app use only just after `confirm`, and the text
    /// starts with `LOCKED`. The key of a file sealed the other way stays until `settled`.
    fn seal(&self, text: &str, lock: bool) -> Result<String, LinkError>;
    /// `KeyLost` when it can never be opened again, another error when a later try may work.
    fn open(&self, sealed: &str) -> Result<String, LinkError>;
    /// The file sealed last is in place: the other key goes, and Android hides the app's picture while the lock is on.
    fn settled(&self, lock: bool) -> Result<(), LinkError>;
    /// Asks for the phone's fingerprint or screen lock; `NoScreenLock` when the phone has none.
    fn confirm(&self, title: &str) -> Result<(), LinkError>;
    /// Whether the app was away for so long that it has to lock. Asking shows the page again.
    fn away_too_long(&self) -> Result<bool, LinkError>;
}

/// The file as it is, mode 0600: for tests, and for a computer the app is developed on.
#[cfg(not(target_os = "android"))]
pub struct Unsealed;

#[cfg(not(target_os = "android"))]
impl Keybox for Unsealed {
    fn seal(&self, text: &str, lock: bool) -> Result<String, LinkError> {
        Ok(format!("{}{text}", if lock { LOCKED } else { "" }))
    }
    fn open(&self, sealed: &str) -> Result<String, LinkError> {
        Ok(sealed.strip_prefix(LOCKED).unwrap_or(sealed).into())
    }
    fn settled(&self, _lock: bool) -> Result<(), LinkError> {
        Ok(())
    }
    fn confirm(&self, _title: &str) -> Result<(), LinkError> {
        Ok(())
    }
    fn away_too_long(&self) -> Result<bool, LinkError> {
        Ok(false)
    }
}

#[cfg(target_os = "android")]
pub mod android {
    use serde::{Deserialize, Serialize};
    use tauri::plugin::mobile::PluginInvokeError;
    use tauri::plugin::{PluginHandle, TauriPlugin};
    use tauri::{Manager, Wry};

    use super::{Keybox, LOCKED};
    use crate::error::LinkError;

    #[derive(Serialize)]
    struct Args<'a> {
        text: &'a str,
        lock: bool,
    }

    #[derive(Deserialize)]
    struct Answer {
        text: String,
    }

    pub struct Keystore(pub PluginHandle<Wry>);

    impl Keystore {
        fn ask(&self, command: &str, text: &str, lock: bool) -> Result<String, LinkError> {
            match self.0.run_mobile_plugin::<Answer>(command, Args { text, lock }) {
                Ok(answer) => Ok(answer.text),
                Err(PluginInvokeError::InvokeRejected(e)) => Err(match e.code.as_deref() {
                    Some("lost") => LinkError::KeyLost,
                    Some("locked") => LinkError::Locked,
                    Some("no_screen_lock") => LinkError::NoScreenLock,
                    _ => LinkError::storage(e),
                }),
                Err(e) => Err(LinkError::storage(e)),
            }
        }
    }

    impl Keybox for Keystore {
        fn seal(&self, text: &str, lock: bool) -> Result<String, LinkError> {
            Ok(format!("{}{}", if lock { LOCKED } else { "" }, self.ask("seal", text, lock)?))
        }
        fn open(&self, sealed: &str) -> Result<String, LinkError> {
            let inner = sealed.strip_prefix(LOCKED);
            self.ask("open", inner.unwrap_or(sealed), inner.is_some())
        }
        fn settled(&self, lock: bool) -> Result<(), LinkError> {
            self.ask("settled", "", lock).map(drop)
        }
        fn confirm(&self, title: &str) -> Result<(), LinkError> {
            self.ask("confirm", title, true).map(drop)
        }
        fn away_too_long(&self) -> Result<bool, LinkError> {
            Ok(self.ask("awayTooLong", "", true)? == "yes")
        }
    }

    pub fn plugin() -> TauriPlugin<Wry> {
        tauri::plugin::Builder::new("keybox")
            .setup(|app, api| {
                app.manage(api.register_android_plugin("dev.ohmyhermes.omhmobile", "KeyboxPlugin")?);
                Ok(())
            })
            .build()
    }
}
