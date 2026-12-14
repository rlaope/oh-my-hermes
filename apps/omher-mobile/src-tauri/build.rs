fn main() {
    let manifest = tauri_build::AppManifest::new().commands(&[
        "mobile_public_key",
        "mobile_fingerprint",
        "mobile_connect",
        "mobile_disconnect",
        "mobile_take_shortcut",
        "mobile_update",
    ]);
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("ios") {
        // Cargo builds both staticlib (linked into the Xcode target alongside PhoneNative.mm)
        // and an unused cdylib on iOS; allow only the 4 native overlay symbols to remain
        // unresolved in that standalone cdylib while Xcode links the staticlib strictly.
        for sym in [
            "_omher_install_media_permissions",
            "_omher_read_ssh_identity",
            "_omher_store_ssh_identity",
            "_omher_take_shortcut",
        ] {
            println!("cargo:rustc-cdylib-link-arg=-Wl,-U,{sym}");
        }
    }
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest))
        .expect("failed to build the omher phone shell configuration");
}
