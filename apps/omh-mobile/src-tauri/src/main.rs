// Desktop entry; on iOS and Android the app starts at `run()` through `tauri::mobile_entry_point`.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
fn main() {
    omh_mobile_lib::run()
}
