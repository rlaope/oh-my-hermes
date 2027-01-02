//! The native recorder returns status, text and loudness. Audio never leaves this process.
//! Each press has a private Tauri channel so a late result cannot reach another draft.
use serde_json::Value;
use tauri::ipc::Channel;

#[cfg(target_os = "macos")]
mod mac {
    use super::*;
    use std::ffi::{c_char, CStr};
    use std::sync::Mutex;
    #[cfg(target_arch = "aarch64")]
    use tauri::Manager;

    #[cfg(target_arch = "aarch64")]
    use crate::speech;
    /// Intel Macs are too slow for the speech model. They use the macOS recognizer.
    #[cfg(not(target_arch = "aarch64"))]
    mod speech {
        pub struct Feed;
        impl Feed {
            pub fn end(&self) {}
            pub fn drop_all(&self) {}
        }
    }

    type Reply = extern "C" fn(u32, i32, *const c_char);
    type Supply = extern "C" fn(u32, *const f32, u32);

    struct Session {
        id: u32,
        events: Channel<Value>,
        feed: Option<std::sync::Arc<speech::Feed>>,
    }
    static ACTIVE: Mutex<Option<Session>> = Mutex::new(None);

    extern "C" {
        fn omh_dictation_start(id: u32, callback: Reply, feed: Option<Supply>);
        fn omh_dictation_end(id: u32, cancel: bool);
        #[cfg(target_arch = "aarch64")]
        fn omh_dictation_languages(text: *mut c_char, room: u32);
    }

    /// Passes one event to the press it belongs to. The last one closes that press.
    fn tell(id: u32, state: &str, text: &str) -> bool {
        let last = matches!(state, "final" | "cancelled" | "error");
        let Ok(mut slot) = ACTIVE.lock() else { return false };
        let Some(session) = slot.as_ref().filter(|session| session.id == id) else {
            return false;
        };
        let events = session.events.clone();
        if let Some(feed) = &session.feed {
            match state {
                "finishing" => feed.end(),
                "cancelled" | "error" => feed.drop_all(),
                _ => {}
            }
        }
        if last {
            slot.take();
        }
        drop(slot);
        let sent = events.send(serde_json::json!({"state": state, "text": text})).is_ok();
        if !sent && !last {
            end(id, true);
        }
        true
    }

    extern "C" fn report(id: u32, event: i32, text: *const c_char) {
        let state = match event {
            0 => "listening",
            1 => "finishing",
            2 => "heard",
            3 => "level",
            4 => "final",
            5 => "cancelled",
            _ => "error",
        };
        // SAFETY: dictation.m passes a live NSString UTF8String for this call only.
        let text = if text.is_null() {
            ""
        } else {
            unsafe { CStr::from_ptr(text) }.to_str().unwrap_or_default()
        };
        // A recorder that belongs to no press must not keep the microphone open.
        if !tell(id, state, text) && event < 4 {
            end(id, true);
        }
    }

    #[cfg(target_arch = "aarch64")]
    extern "C" fn supply(id: u32, samples: *const f32, count: u32) {
        let feed = ACTIVE.lock().ok().and_then(|slot| {
            slot.as_ref().filter(|session| session.id == id).and_then(|session| session.feed.clone())
        });
        if let Some(feed) = feed {
            // SAFETY: dictation.m passes `count` samples that stay valid for this call.
            feed.push(unsafe { std::slice::from_raw_parts(samples, count as usize) });
        }
    }

    #[cfg(target_arch = "aarch64")]
    fn models(app: &tauri::AppHandle) -> Result<std::path::PathBuf, String> {
        Ok(app.path().app_local_data_dir().map_err(|e| e.to_string())?.join("speech"))
    }

    fn open(id: u32, events: Channel<Value>, feed: Option<std::sync::Arc<speech::Feed>>) -> Result<(), String> {
        let mut slot = ACTIVE.lock().map_err(|_| "Microphone unavailable.")?;
        if slot.is_some() {
            return Err("A dictation is already in progress.".into());
        }
        *slot = Some(Session { id, events, feed });
        Ok(())
    }

    /// True when the model for every language is still missing. The macOS recognizer
    /// listens meanwhile, in the first language of System Settings that it knows.
    #[cfg(target_arch = "aarch64")]
    pub(super) fn start(app: &tauri::AppHandle, id: u32, events: Channel<Value>) -> Result<bool, String> {
        let dir = models(app)?;
        let ready = speech::ready(&dir);
        let feed = ready.then(std::sync::Arc::<speech::Feed>::default);
        open(id, events, feed.clone())?;
        if let Some(feed) = feed {
            let mut codes = [0 as c_char; 256];
            // SAFETY: the native function writes a terminated string within the given room.
            let languages = unsafe {
                omh_dictation_languages(codes.as_mut_ptr(), codes.len() as u32);
                CStr::from_ptr(codes.as_ptr()).to_string_lossy().into_owned()
            };
            speech::start(dir, feed, languages, move |state, text| {
                let owner = tell(id, state, text);
                if owner && state != "heard" {
                    // The recorder waits for the words. Let it go.
                    end(id, true);
                }
            });
        }
        // SAFETY: no borrowed data crosses the asynchronous boundary. The function
        // pointers are static and callbacks are matched to the active channel by id.
        unsafe { omh_dictation_start(id, report, ready.then_some(supply as Supply)) };
        Ok(!ready)
    }

    #[cfg(not(target_arch = "aarch64"))]
    pub(super) fn start(_: &tauri::AppHandle, id: u32, events: Channel<Value>) -> Result<bool, String> {
        open(id, events, None)?;
        // SAFETY: see above. Without a feed the macOS recognizer listens.
        unsafe { omh_dictation_start(id, report, None) };
        Ok(false)
    }

    #[cfg(target_arch = "aarch64")]
    pub(super) fn fetch(app: &tauri::AppHandle, events: Channel<Value>) -> Result<(), String> {
        // Every window that asks shares one download and sees all of its progress.
        static WATCHING: Mutex<Vec<Channel<Value>>> = Mutex::new(Vec::new());
        let dir = models(app)?;
        let mut watching = WATCHING.lock().map_err(|_| "Download unavailable.")?;
        watching.push(events);
        if watching.len() > 1 {
            return Ok(());
        }
        drop(watching);
        let tell_all = |value: Value, last: bool| {
            let Ok(mut watching) = WATCHING.lock() else { return };
            for window in watching.iter() {
                let _ = window.send(value.clone());
            }
            if last {
                watching.clear();
            }
        };
        std::thread::spawn(move || {
            let mut shown = 0;
            let result = speech::fetch(&dir, |percent| {
                if percent > shown {
                    shown = percent;
                    tell_all(serde_json::json!({"state": "progress", "percent": percent}), false);
                }
            });
            match result {
                Ok(()) => {
                    tell_all(serde_json::json!({"state": "ready"}), true);
                    speech::warm(&dir);
                }
                Err(text) => tell_all(serde_json::json!({"state": "error", "text": text}), true),
            }
        });
        Ok(())
    }

    /// The main queue is gone by now, so free the listening thread from here.
    #[cfg(target_arch = "aarch64")]
    pub(super) fn shutdown() {
        let session = ACTIVE.lock().ok().and_then(|mut slot| slot.take());
        if let Some(feed) = session.and_then(|session| session.feed) {
            feed.drop_all();
        }
    }

    #[cfg(not(target_arch = "aarch64"))]
    pub(super) fn fetch(_: &tauri::AppHandle, _: Channel<Value>) -> Result<(), String> {
        Ok(())
    }

    pub(super) fn end(id: u32, cancel: bool) {
        // SAFETY: the native function receives only values, validated again on the main queue.
        unsafe { omh_dictation_end(id, cancel) };
    }
}

#[cfg(all(target_os = "macos", target_arch = "aarch64"))]
pub fn shutdown() {
    mac::shutdown();
}

#[tauri::command]
pub fn start_dictation(app: tauri::AppHandle, id: u32, events: Channel<Value>) -> Result<bool, String> {
    #[cfg(target_os = "macos")]
    return mac::start(&app, id, events);
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (app, id, events);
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

/// Downloads the model that knows every language, after dictation found it missing.
#[tauri::command]
pub fn fetch_speech_model(app: tauri::AppHandle, events: Channel<Value>) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    return mac::fetch(&app, events);
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (app, events);
        Ok(())
    }
}
