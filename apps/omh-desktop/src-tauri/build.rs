use std::{env, path::PathBuf, process::Command};

fn main() {
    tauri_build::build();
    if env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        let arch = match env::var("CARGO_CFG_TARGET_ARCH").as_deref() {
            Ok("aarch64") => "arm64",
            Ok("x86_64") => "x86_64",
            _ => panic!("Unsupported macOS target architecture"),
        };
        let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
        for name in ["dictation", "appearance", "wallpaper"] {
            let source = format!("src/{name}.m");
            let output = out.join(format!("{name}.o"));
            let compiled = Command::new("xcrun")
                .args([
                    "--sdk",
                    "macosx",
                    "clang",
                    "-arch",
                    arch,
                    "-mmacosx-version-min=12.0",
                ])
                .args(["-fobjc-arc", "-fblocks", "-c", &source, "-o"])
                .arg(&output)
                .status()
                .expect("The macOS app requires Xcode command line tools");
            assert!(compiled.success(), "Could not build macOS {name}");
            println!("cargo:rerun-if-changed={source}");
            println!("cargo:rustc-link-arg={}", output.display());
        }
        println!("cargo:rerun-if-changed=Info.plist");
        for framework in [
            "Speech",
            "AVFoundation",
            "AVFAudio",
            "AppKit",
            "Foundation",
            "CoreGraphics",
            "ImageIO",
        ] {
            println!("cargo:rustc-link-lib=framework={framework}");
        }
    }
}
