fn main() {
    let manifest = tauri_build::AppManifest::new().commands(&[
        "mobile_public_key",
        "mobile_fingerprint",
        "mobile_connect",
        "mobile_disconnect",
        "mobile_take_shortcut",
        "mobile_update",
    ]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest))
        .expect("failed to build the omher phone shell configuration");
}
