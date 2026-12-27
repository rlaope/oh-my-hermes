use std::{env, path::PathBuf, process::Command};

fn main() {
    tauri_build::build();
    if env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        let arch = match env::var("CARGO_CFG_TARGET_ARCH").as_deref() {
            Ok("aarch64") => "arm64",
            Ok("x86_64") => "x86_64",
            _ => panic!("Unsupported macOS target architecture"),
        };
        let output = PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("dictation.o");
        let compiled = Command::new("xcrun")
            .args([
                "--sdk",
                "macosx",
                "clang",
                "-arch",
                arch,
                "-mmacosx-version-min=12.0",
            ])
            .args(["-fobjc-arc", "-fblocks", "-c", "src/dictation.m", "-o"])
            .arg(&output)
            .status()
            .expect("macOS dictation requires Xcode command line tools");
        assert!(compiled.success(), "Could not build macOS dictation");
        println!("cargo:rerun-if-changed=src/dictation.m");
        println!("cargo:rerun-if-changed=Info.plist");
        println!("cargo:rustc-link-arg={}", output.display());
        for framework in ["Speech", "AVFoundation", "AVFAudio", "AppKit"] {
            println!("cargo:rustc-link-lib=framework={framework}");
        }
    }
}
