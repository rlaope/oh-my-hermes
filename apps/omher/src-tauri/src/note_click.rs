//! A click on one of omher's system notifications brings omher up and opens what the note was about.
//!
//! The page shows its notes through the notification plugin (`src/lib/notify.ts`), each with a number of its own as
//! the notification's `id`. The plugin reports a click only while some handler listens: with none it shows the note
//! fire-and-forget and the click is lost (tauri-plugin-notification 2.8.0 `desktop.rs`, `show`), which on Windows
//! means the toast just goes away and omher stays behind. [`watch`] is that handler. On a click on the note itself
//! (`tap`) it shows and focuses the main window and tells the page [`CLICK_EVENT`] with the note's number; the page
//! runs only what it registered under that number itself. Nothing in the notification is opened, run or followed.
//!
//! Platform reach is the plugin's: Windows reports a click while the toast is on screen (not from the Action Center),
//! Linux when the server sends the `default` action.
//!
//! macOS is deliberately excluded from `app.notification().on_action`: in tauri-plugin-notification 2.8.0 (`desktop.rs`,
//! `show_tracked`) any registered listener switches every macOS notification onto `notify-rust`'s blocking
//! `wait_for_response`, which in `mac-notification-sys` 0.6.15 (`objc/notify.m:215-237`) spawns a permanent `"notification"`
//! OS thread AND schedules a repeating 0.5 s `NSTimer` on `mainRunLoop` calling `notificationCenter.deliveredNotifications`
//! (a synchronous XPC call to `usernoted` on the main UI thread) until the note is manually cleared from Notification
//! Center. Over hours of use that leaks O(N) threads and O(N²) main-thread XPC polling, saturating `omher` and `usernoted`
//! and stalling the UI. Without a listener, `tauri-plugin-notification` uses `show()` (`shouldWait = NO`), which delivers
//! once and exits with zero timers or leaked threads; macOS still activates `omher` on click and `notify.ts`'s `focusOpen`
//! fallback stays active.

use tauri::{AppHandle, Runtime};
use tauri_plugin_notification::ActionPerformed;

/// The page's event: the note with this number (the `id` the page gave it) was clicked.
#[cfg_attr(target_os = "macos", allow(dead_code))]
pub const CLICK_EVENT: &str = "note-click";

/// Whether `performed` is a click on the notification itself rather than one of its buttons (omher adds none).
#[cfg_attr(target_os = "macos", allow(dead_code))]
pub fn is_click(performed: &ActionPerformed) -> bool {
    performed.action_id() == "tap"
}

/// The number of the note a click was on, as the page gave it; `None` for a button or an unreadable notification.
#[cfg_attr(target_os = "macos", allow(dead_code))]
pub fn clicked_note(performed: &ActionPerformed) -> Option<i32> {
    if !is_click(performed) {
        return None;
    }
    performed.notification().map(|n| n.id())
}

/// Listen for clicks on omher's notifications for the rest of the run. Called once, in setup.
///
/// No-op on macOS so `tauri-plugin-notification` stays on its fire-and-forget `show()` path instead of triggering
/// `mac-notification-sys`'s per-notification 0.5 s main-thread `deliveredNotifications` polling timer and thread leak.
pub fn watch<R: Runtime>(app: &AppHandle<R>) {
    #[cfg(not(target_os = "macos"))]
    {
        use tauri::Emitter;
        use tauri_plugin_notification::NotificationExt;
        let handle = app.clone();
        let _ = app.notification().on_action(move |performed| {
            if !is_click(performed) {
                return;
            }
            bring_up(&handle);
            if let Some(id) = clicked_note(performed) {
                let _ = handle.emit(CLICK_EVENT, id);
            }
        });
    }
    #[cfg(target_os = "macos")]
    let _ = app;
}

/// Show and focus the main window, as the tray's "Open omher" does.
#[cfg(not(target_os = "macos"))]
fn bring_up<R: Runtime>(app: &AppHandle<R>) {
    crate::tray::show_main(app);
    // Windows may refuse to hand the foreground to a background process (the foreground lock), and then only flashes
    // the taskbar button: raising the window above the others for a moment puts it in front either way, and the
    // focus is asked once more with the window already on top.
    #[cfg(windows)]
    {
        use tauri::Manager;
        if let Some(w) = app.get_webview_window("main") {
            let _ = w.set_always_on_top(true);
            let _ = w.set_always_on_top(false);
            let _ = w.set_focus();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};
    use tauri_plugin_notification::NotificationData;

    /// An action as the plugin reports it: the `actionPerformed` payload of desktop.rs `imp::performed`, carrying the
    /// notification's data as the page sent it (`plugin:notification|notify` options) and the plugin serialized it.
    fn performed(action: &str, options: Value) -> ActionPerformed {
        let data: NotificationData = serde_json::from_value(options).unwrap();
        let notification = serde_json::to_value(&data).unwrap();
        serde_json::from_value(
            json!({ "actionId": action, "inputValue": null, "notification": notification }),
        )
        .unwrap()
    }

    #[test]
    fn a_click_names_the_note_the_page_numbered() {
        let p = performed(
            "tap",
            json!({ "id": 7, "title": "kami", "body": "Fixed the 502s." }),
        );
        assert!(is_click(&p));
        assert_eq!(clicked_note(&p), Some(7));
        let p = performed("tap", json!({ "id": -2_000_000_000, "title": "kami" }));
        assert_eq!(clicked_note(&p), Some(-2_000_000_000));
    }

    #[test]
    fn a_button_is_not_a_click() {
        let p = performed("snooze", json!({ "id": 7, "title": "kami" }));
        assert!(!is_click(&p));
        assert_eq!(clicked_note(&p), None);
    }

    #[test]
    fn a_click_on_an_unreadable_notification_still_counts_but_names_no_note() {
        let p: ActionPerformed = serde_json::from_value(
            json!({ "actionId": "tap", "inputValue": null, "notification": { "id": "x" } }),
        )
        .unwrap();
        assert!(is_click(&p));
        assert_eq!(clicked_note(&p), None);
        let p: ActionPerformed =
            serde_json::from_value(json!({ "actionId": "tap", "inputValue": null })).unwrap();
        assert_eq!(clicked_note(&p), None);
    }

    #[test]
    fn the_event_name_is_the_one_the_page_listens_to() {
        let page = include_str!("../../src/lib/notify.ts");
        assert!(page.contains(&format!("listen(\"{CLICK_EVENT}\"")));
    }

    /// macOS stays off `tauri-plugin-notification`'s `on_action` / `onAction` path while `mac-notification-sys`
    /// polls `deliveredNotifications` every 0.5 s on the main thread per undismissed notification.
    #[test]
    fn macos_does_not_register_a_notification_plugin_action_listener() {
        let src = include_str!("note_click.rs").replace("\r\n", "\n");
        let prod = &src[..src.find("#[cfg(test)]").unwrap()];
        let watch = &prod[prod.find("pub fn watch<R: Runtime>").unwrap()..];
        let watch = &watch[..watch.find("\n}\n").unwrap()];
        let cfg = watch.find("#[cfg(not(target_os = \"macos\"))]").expect("watch must exclude macOS");
        let reg = watch.find("on_action(").expect("non-macOS platforms still register on_action");
        assert!(cfg < reg, "on_action must sit inside the non-macOS cfg block");
        let page = include_str!("../../src/lib/notify.ts");
        assert!(!page.contains("onAction"), "JS onAction also activates show_tracked() on macOS");
    }
}
