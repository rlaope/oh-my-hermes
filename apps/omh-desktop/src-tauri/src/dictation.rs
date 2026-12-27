//! The only data returned by the native recorder is status and final text.
//! Each press has a private Tauri channel so a late result cannot reach another draft.
use serde_json::Value;
use tauri::ipc::Channel;

#[cfg(target_os = "macos")]
mod mac {
    use super::*;
    use std::ffi::{c_char, CStr};
    use std::sync::Mutex;

    type Reply = extern "C" fn(u32, i32, *const c_char);
    static ACTIVE: Mutex<Option<(u32, Channel<Value>)>> = Mutex::new(None);

    extern "C" {
        fn omh_dictation_start(id: u32, callback: Reply);
        fn omh_dictation_end(id: u32, cancel: bool);
    }

    extern "C" fn report(id: u32, event: i32, text: *const c_char) {
        let state = match event {
            0 => "listening",
            1 => "finishing",
            2 => "final",
            3 => "cancelled",
            _ => "error",
        };
        let Ok(mut slot) = ACTIVE.lock() else { return };
        let Some((current, events)) = slot.as_ref() else {
            return;
        };
        if *current != id {
            return;
        }
        let events = events.clone();
        if event >= 2 {
            slot.take();
        }
        drop(slot);
        // SAFETY: dictation.m passes a live NSString UTF8String for this call only.
        let text = if text.is_null() {
            ""
        } else {
            unsafe { CStr::from_ptr(text) }.to_str().unwrap_or_default()
        };
        if events
            .send(serde_json::json!({"state": state, "text": text}))
            .is_err()
            && event < 2
        {
            end(id, true);
        }
    }

    pub(super) fn start(id: u32, events: Channel<Value>) -> Result<(), String> {
        let mut slot = ACTIVE.lock().map_err(|_| "Microphone unavailable.")?;
        if slot.is_some() {
            return Err("A dictation is already in progress.".into());
        }
        *slot = Some((id, events));
        drop(slot);
        // SAFETY: no borrowed data crosses the asynchronous boundary. The function
        // pointer is static and callbacks are matched to the active channel by id.
        unsafe { omh_dictation_start(id, report) };
        Ok(())
    }

    pub(super) fn end(id: u32, cancel: bool) {
        // SAFETY: the native function receives only values, validated again on the main queue.
        unsafe { omh_dictation_end(id, cancel) };
    }
}

#[tauri::command]
pub fn start_dictation(id: u32, events: Channel<Value>) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    return mac::start(id, events);
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (id, events);
        Err("On-device dictation is available on macOS only.".into())
    }
}

#[tauri::command]
pub fn end_dictation(id: u32, cancel: bool) {
    #[cfg(target_os = "macos")]
    mac::end(id, cancel);
    #[cfg(not(target_os = "macos"))]
    let _ = (id, cancel);
}
