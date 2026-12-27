//! How the app's SSH key rests on the phone. On Android its file is encrypted with a key that is made in the Android
//! Keystore and never leaves it (KeyboxPlugin.kt), so a copy of the file opens nothing. The page cannot reach that
//! plugin: Tauri refuses a page's call to a plugin that no capability names.

use crate::error::LinkError;

pub trait Keybox: Send + Sync {
    /// Encrypts with a new key of its own; what was sealed before can no longer be opened.
    fn seal(&self, text: &str) -> Result<String, LinkError>;
    /// `KeyLost` when it can never be opened again, another error when a later try may work.
    fn open(&self, sealed: &str) -> Result<String, LinkError>;
}

/// The file as it is, mode 0600: for tests, and for a computer the app is developed on.
#[cfg(not(target_os = "android"))]
pub struct Unsealed;

#[cfg(not(target_os = "android"))]
impl Keybox for Unsealed {
    fn seal(&self, text: &str) -> Result<String, LinkError> {
        Ok(text.into())
    }
    fn open(&self, sealed: &str) -> Result<String, LinkError> {
        Ok(sealed.into())
    }
}

#[cfg(target_os = "android")]
pub mod android {
    use serde::{Deserialize, Serialize};
    use tauri::plugin::mobile::PluginInvokeError;
    use tauri::plugin::{PluginHandle, TauriPlugin};
    use tauri::{Manager, Wry};

    use super::Keybox;
    use crate::error::LinkError;

    #[derive(Serialize)]
    struct Args<'a> {
        text: &'a str,
    }

    #[derive(Deserialize)]
    struct Answer {
        text: String,
    }

    pub struct Keystore(pub PluginHandle<Wry>);

    impl Keystore {
        fn ask(&self, command: &str, text: &str) -> Result<String, LinkError> {
            match self.0.run_mobile_plugin::<Answer>(command, Args { text }) {
                Ok(answer) => Ok(answer.text),
                Err(PluginInvokeError::InvokeRejected(e)) if e.code.as_deref() == Some("lost") => Err(LinkError::KeyLost),
                Err(e) => Err(LinkError::storage(e)),
            }
        }
    }

    impl Keybox for Keystore {
        fn seal(&self, text: &str) -> Result<String, LinkError> {
            self.ask("seal", text)
        }
        fn open(&self, sealed: &str) -> Result<String, LinkError> {
            self.ask("open", sealed)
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
