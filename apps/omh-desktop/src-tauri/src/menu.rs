//! App-local macOS accelerators. Route tab actions through the renderer so
//! closing a tab never implicitly terminates its Hermes session.
use tauri::menu::{
    AboutMetadata, Menu, MenuBuilder, MenuItemBuilder, SubmenuBuilder, HELP_SUBMENU_ID,
    WINDOW_SUBMENU_ID,
};
use tauri::{AppHandle, Emitter, Wry};

pub fn build(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let action = |id: &str, label: &str, key: &str| {
        MenuItemBuilder::with_id(format!("desktop.{id}"), label)
            .accelerator(key)
            .build(app)
    };
    let application = SubmenuBuilder::new(app, "Oh-My-Hermes")
        .about(Some(AboutMetadata {
            name: Some("Oh-My-Hermes".into()),
            version: Some(app.package_info().version.to_string()),
            ..Default::default()
        }))
        .separator()
        .item(&action("settings", "Settings…", "Cmd+Comma")?)
        .separator()
        .services()
        .separator()
        .hide()
        .hide_others()
        .show_all()
        .separator()
        .quit()
        .build()?;
    let file = SubmenuBuilder::new(app, "File")
        .item(&action("new", "New Conversation", "Cmd+N")?)
        .item(&action("newTab", "New Tab", "Cmd+T")?)
        .item(&action("reopenTab", "Reopen Closed Tab", "Cmd+Shift+T")?)
        .separator()
        .item(&action("project", "Choose Project…", "Cmd+O")?)
        .separator()
        .item(&action("closeTab", "Close Tab or Window", "Cmd+W")?)
        .build()?;
    // Keep native responder-chain actions for text inputs and IMEs.
    let edit = SubmenuBuilder::new(app, "Edit")
        .undo()
        .redo()
        .separator()
        .cut()
        .copy()
        .paste()
        .select_all()
        .build()?;
    let view = SubmenuBuilder::new(app, "View")
        .item(&action("search", "Search Conversations…", "Cmd+K")?)
        .item(&action("commands", "Command Menu…", "Cmd+Shift+P")?)
        .item(&action("files", "Open File…", "Cmd+P")?)
        .item(&action("attention", "Inbox", "Cmd+Shift+I")?)
        .separator()
        .item(&action("collapse", "Toggle Sidebar", "Cmd+B")?)
        .item(&action("overview", "Toggle Overview", "Cmd+Alt+O")?)
        .separator()
        .fullscreen()
        .build()?;
    let window = SubmenuBuilder::with_id(app, WINDOW_SUBMENU_ID, "Window")
        .minimize()
        .maximize()
        .separator()
        .item(&action(
            "previousTab",
            "Show Previous Tab",
            "Ctrl+Shift+Tab",
        )?)
        .item(&action("nextTab", "Show Next Tab", "Ctrl+Tab")?)
        .build()?;
    let help = SubmenuBuilder::with_id(app, HELP_SUBMENU_ID, "Help")
        .item(&action("shortcuts", "Keyboard Shortcuts", "Cmd+Slash")?)
        .build()?;
    MenuBuilder::new(app)
        .items(&[&application, &file, &edit, &view, &window, &help])
        .build()
}

pub fn dispatch(app: &AppHandle, event: tauri::menu::MenuEvent) {
    if let Some(action) = event.id.as_ref().strip_prefix("desktop.") {
        let _ = app.emit_to("main", "desktop-shortcut", action);
    }
}
