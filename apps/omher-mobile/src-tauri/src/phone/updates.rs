use serde::{Deserialize, Serialize};
use tauri::AppHandle;

const ALLOWED_ACTIONS: [&str; 5] = ["state", "auto", "check", "install", "settings"];

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateState {
    pub kind: String,
    pub current: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub checked_at: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub version: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bytes: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub percent: Option<u8>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
}

pub fn valid_action(action: &str) -> bool {
    ALLOWED_ACTIONS.contains(&action)
}

#[cfg(target_os = "android")]
mod android {
    use serde::Serialize;
    use tauri::{plugin::PluginHandle, Manager, Wry};

    use super::*;

    // Dedicated wrapper so managed state never collides with identity::android's PluginHandle<Wry>.
    struct UpdaterHandle(PluginHandle<Wry>);

    #[derive(Serialize)]
    #[serde(rename_all = "camelCase")]
    struct UpdateAction<'a> {
        action: &'a str,
    }

    pub fn plugin() -> tauri::plugin::TauriPlugin<Wry> {
        tauri::plugin::Builder::new("phone-updates")
            .setup(|app, api| {
                let handle =
                    api.register_android_plugin("dev.ohmyhermes.omher.mobile", "AppUpdater")?;
                app.manage(UpdaterHandle(handle));
                Ok(())
            })
            .build()
    }

    pub async fn run(app: &AppHandle, action: &str) -> Result<UpdateState, String> {
        if !valid_action(action) {
            return Err("Unsupported update action".to_owned());
        }
        let handle = app.state::<UpdaterHandle>();
        handle
            .0
            .run_mobile_plugin_async("runUpdate", UpdateAction { action })
            .await
            .map_err(|_| "Could not check for app updates".to_owned())
    }
}

#[cfg(not(target_os = "android"))]
mod other {
    use super::*;

    pub async fn run(_app: &AppHandle, action: &str) -> Result<UpdateState, String> {
        if !valid_action(action) {
            return Err("Unsupported update action".to_owned());
        }
        Err("Updates are not supported on this platform".to_owned())
    }
}

#[cfg(target_os = "android")]
pub(super) use android::{plugin, run};
#[cfg(not(target_os = "android"))]
pub(super) use other::run;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn allows_only_closed_update_actions() {
        for action in ["state", "auto", "check", "install", "settings"] {
            assert!(valid_action(action), "{action}");
        }
        for bad in ["", "download", "http://evil", "install_now", "STATE"] {
            assert!(!valid_action(bad), "{bad}");
        }
    }
}
