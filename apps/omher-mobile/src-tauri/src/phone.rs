use omher_mobile_ssh::{Endpoint, Tunnels};
use tauri::{async_runtime::Mutex, AppHandle, Builder, Manager, State, Wry};
use zeroize::Zeroizing;

mod identity;
mod updates;

#[derive(Default)]
struct Phone {
    identity_lock: Mutex<()>,
    #[cfg(target_os = "android")]
    network_lock: Mutex<()>,
    tunnels: Tunnels,
}

async fn private_key(app: &AppHandle, phone: &Phone) -> Result<Zeroizing<String>, String> {
    let _guard = phone.identity_lock.lock().await;
    if let Some(private_key) = identity::read(app).await? {
        return Ok(private_key);
    }
    let private_key = Zeroizing::new(omher_mobile_ssh::generate_key()?);
    identity::store(app, &private_key).await?;
    match identity::read(app).await? {
        Some(saved_key) if *saved_key == *private_key => Ok(saved_key),
        _ => Err(
            "The SSH identity was not saved. Try again before copying the public key.".to_owned(),
        ),
    }
}

#[tauri::command]
async fn mobile_public_key(app: AppHandle, phone: State<'_, Phone>) -> Result<String, String> {
    omher_mobile_ssh::public_key(&private_key(&app, &phone).await?)
}

#[tauri::command]
async fn mobile_fingerprint(
    app: AppHandle,
    phone: State<'_, Phone>,
    host: String,
    port: Option<u16>,
) -> Result<String, String> {
    let port = port.unwrap_or(22);
    permit_ssh(&app, &phone, &host, port).await?;
    omher_mobile_ssh::fingerprint(&host, port).await
}

#[tauri::command]
async fn mobile_connect(
    app: AppHandle,
    phone: State<'_, Phone>,
    id: String,
    host: String,
    port: Option<u16>,
    user: String,
    pinned: String,
) -> Result<Endpoint, String> {
    let port = port.unwrap_or(22);
    permit_ssh(&app, &phone, &host, port).await?;
    let mut private_key = private_key(&app, &phone).await?;
    phone
        .tunnels
        .connect(
            id,
            host,
            port,
            user,
            pinned,
            std::mem::take(&mut *private_key),
        )
        .await
}

#[cfg(target_os = "android")]
async fn permit_ssh(app: &AppHandle, phone: &Phone, host: &str, port: u16) -> Result<(), String> {
    let _guard = phone.network_lock.lock().await;
    identity::permit_ssh(app, host, port).await
}

#[cfg(target_os = "ios")]
async fn permit_ssh(
    _app: &AppHandle,
    _phone: &Phone,
    _host: &str,
    _port: u16,
) -> Result<(), String> {
    // iOS presents the local network permission prompt when the socket first connects.
    Ok(())
}

#[tauri::command]
async fn mobile_disconnect(phone: State<'_, Phone>, id: String) -> Result<(), String> {
    phone.tunnels.disconnect(&id).await;
    Ok(())
}

#[cfg(target_os = "ios")]
extern "C" {
    fn omher_take_shortcut() -> std::ffi::c_int;
}

#[tauri::command]
fn mobile_take_shortcut() -> Option<&'static str> {
    #[cfg(target_os = "ios")]
    {
        // The native overlay consumes only a fresh, one-shot value from app defaults.
        match unsafe { omher_take_shortcut() } {
            1 => Some("bots"),
            2 => Some("voice"),
            _ => None,
        }
    }
    #[cfg(not(target_os = "ios"))]
    None
}

#[tauri::command]
async fn mobile_update(
    app: AppHandle,
    action: String,
) -> Result<updates::UpdateState, String> {
    updates::run(&app, &action).await
}

pub(super) fn configure(builder: Builder<Wry>) -> Builder<Wry> {
    let builder = builder
        .manage(Phone::default())
        .invoke_handler(tauri::generate_handler![
            mobile_public_key,
            mobile_fingerprint,
            mobile_connect,
            mobile_disconnect,
            mobile_take_shortcut,
            mobile_update,
        ]);
    #[cfg(target_os = "android")]
    let builder = builder.plugin(identity::plugin()).plugin(updates::plugin());
    builder
}

pub(super) fn disconnect_all(app: &AppHandle) {
    tauri::async_runtime::block_on(app.state::<Phone>().tunnels.disconnect_all());
}
