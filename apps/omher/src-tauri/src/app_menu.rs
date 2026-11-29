//! The macOS menu bar, as Tauri's default one, with one change: File › Close Window and Window › Close Window (⌘W)
//! are omher's own item instead of the system's. The system item closes the window at once; omher's asks the page
//! first (`menu-close`), which closes the focused split pane when a split has the keyboard (TERMINALS or the bottom
//! panel) and otherwise asks back to close the window (`window_close`). The app menu also has "Check for Updates…"
//! under About, which only tells the page (`menu-check-updates`); the page runs the same manual check as Settings ›
//! General. Other systems keep Tauri's default menu (their Close is Alt+F4, which no split uses), and their manual
//! check is the Settings row. Help has "Report a Problem…" (BOUNDARY rule 65), which only tells the page
//! (`menu-report-problem`); the page opens Settings › General with the report's dialog, and nothing is sent.

/// The id of omher's Close Window item.
pub const CLOSE_ID: &str = "omher-close";
/// The event the page hears when it is chosen (or ⌘W reaches the menu).
pub const CLOSE_EVENT: &str = "menu-close";

/// Whether a menu event is omher's Close Window.
pub fn is_close(id: &str) -> bool {
    id == CLOSE_ID
}

/// The id of the app menu's Check for Updates… item, and the event the page hears for it.
pub const CHECK_UPDATES_ID: &str = "omher-check-updates";
pub const CHECK_UPDATES_EVENT: &str = "menu-check-updates";

/// Whether a menu event is Check for Updates….
pub fn is_check_updates(id: &str) -> bool {
    id == CHECK_UPDATES_ID
}

/// The id of Help's Report a Problem… item (and the tray's), and the event the page hears for it.
pub const REPORT_ID: &str = "omher-report-problem";
pub const REPORT_EVENT: &str = "menu-report-problem";

/// Whether a menu event is Report a Problem….
pub fn is_report(id: &str) -> bool {
    id == REPORT_ID
}

#[cfg(target_os = "macos")]
pub fn build<R: tauri::Runtime>(app: &tauri::AppHandle<R>) -> tauri::Result<tauri::menu::Menu<R>> {
    use tauri::menu::{AboutMetadata, Menu, MenuItem, PredefinedMenuItem, Submenu, HELP_SUBMENU_ID, WINDOW_SUBMENU_ID};
    let pkg = app.package_info();
    let about = AboutMetadata { name: Some(pkg.name.clone()), version: Some(pkg.version.to_string()), ..Default::default() };
    let close = || MenuItem::with_id(app, CLOSE_ID, "Close Window", true, Some("CmdOrCtrl+W"));
    let window = Submenu::with_id_and_items(
        app,
        WINDOW_SUBMENU_ID,
        "Window",
        true,
        &[&PredefinedMenuItem::minimize(app, None)?, &PredefinedMenuItem::maximize(app, None)?, &PredefinedMenuItem::separator(app)?, &close()?],
    )?;
    let help = Submenu::with_id_and_items(app, HELP_SUBMENU_ID, "Help", true, &[&MenuItem::with_id(app, REPORT_ID, "Report a Problem…", true, None::<&str>)?])?;
    Menu::with_items(
        app,
        &[
            &Submenu::with_items(
                app,
                pkg.name.clone(),
                true,
                &[
                    &PredefinedMenuItem::about(app, None, Some(about))?,
                    &MenuItem::with_id(app, CHECK_UPDATES_ID, "Check for Updates…", true, None::<&str>)?,
                    &PredefinedMenuItem::separator(app)?,
                    &PredefinedMenuItem::services(app, None)?,
                    &PredefinedMenuItem::separator(app)?,
                    &PredefinedMenuItem::hide(app, None)?,
                    &PredefinedMenuItem::hide_others(app, None)?,
                    &PredefinedMenuItem::separator(app)?,
                    &PredefinedMenuItem::quit(app, None)?,
                ],
            )?,
            &Submenu::with_items(app, "File", true, &[&close()?])?,
            &Submenu::with_items(
                app,
                "Edit",
                true,
                &[
                    &PredefinedMenuItem::undo(app, None)?,
                    &PredefinedMenuItem::redo(app, None)?,
                    &PredefinedMenuItem::separator(app)?,
                    &PredefinedMenuItem::cut(app, None)?,
                    &PredefinedMenuItem::copy(app, None)?,
                    &PredefinedMenuItem::paste(app, None)?,
                    &PredefinedMenuItem::select_all(app, None)?,
                ],
            )?,
            &Submenu::with_items(app, "View", true, &[&PredefinedMenuItem::fullscreen(app, None)?])?,
            &window,
            &help,
        ],
    )
}

#[cfg(test)]
mod tests {
    #[test]
    fn only_omhers_close_item_counts() {
        assert!(super::is_close("omher-close"));
        assert!(!super::is_close("close"));
        assert!(!super::is_close(""));
        assert_eq!(super::CLOSE_EVENT, "menu-close");
    }

    #[test]
    fn only_the_check_item_asks_for_a_check() {
        assert!(super::is_check_updates("omher-check-updates"));
        assert!(!super::is_check_updates("omher-close"));
        assert!(!super::is_close("omher-check-updates"));
        assert_eq!(super::CHECK_UPDATES_EVENT, "menu-check-updates");
    }

    #[test]
    fn only_the_report_item_asks_for_a_report() {
        assert!(super::is_report("omher-report-problem"));
        assert!(!super::is_report("omher-check-updates"));
        assert!(!super::is_check_updates("omher-report-problem"));
        assert_eq!(super::REPORT_EVENT, "menu-report-problem");
    }
}
