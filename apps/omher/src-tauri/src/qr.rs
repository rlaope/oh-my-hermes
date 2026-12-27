//! Settings › General › Phone app: the phone's connection link (`omh mobile code`) drawn as a QR code.

use qrcodegen::{QrCode, QrCodeEcc};
use serde::Serialize;

#[derive(Serialize)]
pub struct Drawn {
    /// Modules along one side, without the quiet zone.
    size: i32,
    /// The dark modules as SVG path data, one unit each.
    path: String,
}

/// Only that link: the page has no other use for it.
#[tauri::command]
pub fn phone_code_qr(link: String) -> Result<Drawn, String> {
    if !link.starts_with("omhmobile://add?") || link.len() > 1024 {
        return Err("not a connection link".into());
    }
    let qr = QrCode::encode_text(&link, QrCodeEcc::Medium).map_err(|e| e.to_string())?;
    let mut path = String::new();
    for y in 0..qr.size() {
        for x in (0..qr.size()).filter(|&x| qr.get_module(x, y)) {
            path += &format!("M{x} {y}h1v1h-1z");
        }
    }
    Ok(Drawn { size: qr.size(), path })
}

#[cfg(test)]
mod tests {
    use super::phone_code_qr;

    #[test]
    fn draws_the_link_and_nothing_else() {
        let drawn = phone_code_qr("omhmobile://add?v=1&n=Studio&h=studio.local&p=22&u=me&k=x".into()).unwrap();
        assert!(drawn.size >= 21 && drawn.path.starts_with("M0 0h1v1h-1zM1 0"), "the corner square");
        assert!(phone_code_qr("https://example.com/".into()).is_err());
        assert!(phone_code_qr(format!("omhmobile://add?{}", "x".repeat(1024))).is_err());
    }
}
