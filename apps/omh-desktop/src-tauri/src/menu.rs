//! App-local macOS accelerators. Route tab actions through the renderer so
//! closing a tab never implicitly terminates its Hermes session.
use tauri::menu::{
    AboutMetadata, Menu, MenuBuilder, MenuItemBuilder, SubmenuBuilder, HELP_SUBMENU_ID,
    WINDOW_SUBMENU_ID,
};
use tauri::{AppHandle, Emitter, Manager, Wry};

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
        .item(&action("newTab", "New Conversation Here", "Cmd+T")?)
        .item(&action(
            "reopenTab",
            "Reopen Closed Conversation",
            "Cmd+Shift+T",
        )?)
        .separator()
        .item(&action("project", "Choose Project…", "Cmd+O")?)
        .separator()
        .item(&action(
            "closeTab",
            "Close Conversation or Window",
            "Cmd+W",
        )?)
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
        .item(&action(
            "commandHistory",
            "Command History…",
            "Cmd+Shift+H",
        )?)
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
            "Show Previous Conversation",
            "Ctrl+Shift+Tab",
        )?)
        .item(&action("nextTab", "Show Next Conversation", "Ctrl+Tab")?)
        .build()?;
    let help = SubmenuBuilder::with_id(app, HELP_SUBMENU_ID, "Help")
        .item(&action("shortcuts", "Keyboard Shortcuts", "Cmd+Slash")?)
        .build()?;
    MenuBuilder::new(app)
        .items(&[&application, &file, &edit, &view, &window, &help])
        .build()
}

#[derive(Debug, PartialEq, Eq)]
enum Shortcut {
    Conversation,
    ClosePreview,
    Ignore,
}

fn shortcut(focused: Option<&str>, action: &str) -> Shortcut {
    match focused {
        Some("main") => Shortcut::Conversation,
        Some(label) if label.starts_with(crate::links::PREVIEW) && action == "closeTab" => {
            Shortcut::ClosePreview
        }
        _ => Shortcut::Ignore,
    }
}

pub fn dispatch(app: &AppHandle, event: tauri::menu::MenuEvent) {
    if let Some(action) = event.id.as_ref().strip_prefix("desktop.") {
        // A shortcut in a website must not mutate a conversation behind it.
        // During a focus transition there is no safe implicit fallback.
        let windows = app.webview_windows();
        let focused = windows.values().find(|w| w.is_focused().unwrap_or(false));
        match shortcut(focused.map(|w| w.label()), action) {
            Shortcut::Conversation => {
                let _ = app.emit_to("main", "desktop-shortcut", action);
            }
            Shortcut::ClosePreview => {
                if let Some(preview) = focused {
                    let _ = preview.close();
                }
            }
            Shortcut::Ignore => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn command_w_closes_only_the_focused_preview() {
        let preview = Some("link-preview-1");
        assert_eq!(shortcut(preview, "closeTab"), Shortcut::ClosePreview);
        for action in ["new", "newTab", "settings", "commands", "nextTab", "search"] {
            assert_eq!(shortcut(preview, action), Shortcut::Ignore);
            assert_eq!(shortcut(Some("main"), action), Shortcut::Conversation);
        }
        assert_eq!(shortcut(None, "closeTab"), Shortcut::Ignore);
        assert_eq!(shortcut(Some("main"), "closeTab"), Shortcut::Conversation);
    }
}
