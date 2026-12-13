use tauri::AppHandle;
use zeroize::Zeroizing;

#[cfg(target_os = "android")]
mod android {
    use serde::{Deserialize, Serialize};
    use std::{net::IpAddr, time::Duration};
    use tauri::{plugin::PluginHandle, Manager, Wry};

    use super::*;

    #[derive(Deserialize)]
    #[serde(rename_all = "camelCase")]
    struct Identity {
        private_key: Option<String>,
    }

    #[derive(Serialize)]
    #[serde(rename_all = "camelCase")]
    struct StoreIdentity<'a> {
        private_key: &'a str,
    }

    #[derive(Deserialize)]
    struct LanPermission {
        needed: bool,
    }

    #[derive(Deserialize)]
    struct LanOutcome {
        granted: bool,
    }

    pub fn plugin() -> tauri::plugin::TauriPlugin<Wry> {
        tauri::plugin::Builder::new("phone-identity")
            .setup(|app, api| {
                let handle =
                    api.register_android_plugin("dev.ohmyhermes.omher.mobile", "SshIdentity")?;
                app.manage(handle);
                Ok(())
            })
            .build()
    }

    pub async fn read(app: &AppHandle) -> Result<Option<Zeroizing<String>>, String> {
        let handle = app.state::<PluginHandle<Wry>>();
        let response: Identity = handle
            .run_mobile_plugin_async("readIdentity", ())
            .await
            .map_err(|_| "Could not read the SSH identity from Android Keystore".to_owned())?;
        Ok(response.private_key.map(Zeroizing::new))
    }

    pub async fn store(app: &AppHandle, private_key: &str) -> Result<(), String> {
        let handle = app.state::<PluginHandle<Wry>>();
        let _: serde::de::IgnoredAny = handle
            .run_mobile_plugin_async("storeIdentity", StoreIdentity { private_key })
            .await
            .map_err(|_| "Could not save the SSH identity using Android Keystore".to_owned())?;
        Ok(())
    }

    fn private_address(ip: IpAddr) -> bool {
        match ip {
            IpAddr::V4(ip) => ip.is_private() || ip.is_link_local(),
            IpAddr::V6(ip) => {
                ip.is_unique_local()
                    || ip.is_unicast_link_local()
                    || ip
                        .to_ipv4_mapped()
                        .is_some_and(|ip| private_address(ip.into()))
            }
        }
    }

    async fn local_host(host: &str, port: u16) -> bool {
        let host = host.trim().trim_end_matches('.');
        if let Ok(ip) = host.parse() {
            return private_address(ip);
        }
        if host.to_ascii_lowercase().ends_with(".local") {
            return true;
        }

        // Split-horizon DNS names can point to the user's LAN even with a public suffix.
        let lookup = tokio::net::lookup_host((host, port));
        match tokio::time::timeout(Duration::from_secs(3), lookup).await {
            Ok(Ok(mut addresses)) => addresses.any(|addr| private_address(addr.ip())),
            _ => false,
        }
    }

    pub async fn permit_ssh(app: &AppHandle, host: &str, port: u16) -> Result<(), String> {
        let handle = app.state::<PluginHandle<Wry>>();
        let error = |_| "Could not check Android local network access".to_owned();
        let permission: LanPermission = handle
            .run_mobile_plugin_async("needsLocalNetwork", ())
            .await
            .map_err(error)?;
        if !permission.needed || !local_host(host, port).await {
            return Ok(());
        }
        let outcome: LanOutcome = handle
            .run_mobile_plugin_async("permitLocalNetwork", ())
            .await
            .map_err(error)?;
        if outcome.granted {
            Ok(())
        } else {
            Err(
                "Allow local network access for omher in Android Settings to reach this server."
                    .to_owned(),
            )
        }
    }
}

#[cfg(target_os = "ios")]
mod ios {
    use super::*;

    extern "C" {
        fn omher_read_ssh_identity(buffer: *mut u8, capacity: usize) -> std::ffi::c_long;
        fn omher_store_ssh_identity(buffer: *const u8, count: usize) -> bool;
    }

    pub async fn read(_app: &AppHandle) -> Result<Option<Zeroizing<String>>, String> {
        tauri::async_runtime::spawn_blocking(|| {
            let mut buffer = Zeroizing::new(vec![0u8; 8192]);
            // The overlay writes at most the supplied capacity and uses zero for a missing key.
            let count = unsafe { omher_read_ssh_identity(buffer.as_mut_ptr(), buffer.len()) };
            if count == 0 {
                return Ok(None);
            }
            let bytes = usize::try_from(count)
                .ok()
                .and_then(|count| buffer.get(..count));
            bytes
                .and_then(|bytes| std::str::from_utf8(bytes).ok())
                .map(|key| Some(Zeroizing::new(key.to_owned())))
                .ok_or_else(|| "Could not read the SSH identity from iOS Keychain".to_owned())
        })
        .await
        .map_err(|_| "Could not read the SSH identity from iOS Keychain".to_owned())?
    }

    pub async fn store(_app: &AppHandle, private_key: &str) -> Result<(), String> {
        let private_key = Zeroizing::new(private_key.to_owned());
        tauri::async_runtime::spawn_blocking(move || {
            // The overlay copies these bytes into a device-only Keychain item.
            if unsafe { omher_store_ssh_identity(private_key.as_ptr(), private_key.len()) } {
                Ok(())
            } else {
                Err("Could not save the SSH identity in iOS Keychain".to_owned())
            }
        })
        .await
        .map_err(|_| "Could not save the SSH identity in iOS Keychain".to_owned())?
    }
}

#[cfg(target_os = "android")]
pub(super) use android::{permit_ssh, plugin, read, store};
#[cfg(target_os = "ios")]
pub(super) use ios::{read, store};
