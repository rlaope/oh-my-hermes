#!/usr/bin/env bash
set -euo pipefail

native_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd -- "$native_root/.."
if [[ -n "${TAURI_CLI:-}" ]]; then
    tauri_cli=("$TAURI_CLI")
else
    tauri_cli=(corepack pnpm tauri)
fi
platform="${1:-}"

case "$platform" in
    android)
        project="$native_root/gen/android"
        if [[ ! -f "$project/app/build.gradle.kts" ]]; then
            "${tauri_cli[@]}" android init --ci --skip-targets-install
        fi
        android="$native_root/native/android"
        main="$project/app/src/main"
        kotlin="$main/java/dev/ohmyhermes/omher/mobile"
        mkdir -p -- "$kotlin" "$main/res/xml"
        cp -- "$android/AndroidManifest.xml" "$main/AndroidManifest.xml"
        cp -- "$android/MainActivity.kt" "$android/SshIdentity.kt" "$android/AppUpdater.kt" "$kotlin/"
        cp -- "$android/network_security_config.xml" "$android/update_file_paths.xml" "$main/res/xml/"
        cp -- "$android/omher-identity.pro" "$project/app/"
        ;;
    ios)
        if [[ "$(uname -s)" != Darwin ]]; then
            echo "The iOS target requires macOS with Xcode and XcodeGen." >&2
            exit 1
        fi
        project="$native_root/gen/apple"
        if [[ "${OMHER_IOS_REINIT:-0}" == "1" ]]; then
            rm -rf -- "$project"
        fi
        if [[ ! -f "$project/project.yml" ]]; then
            "${tauri_cli[@]}" ios init --ci --skip-targets-install
        fi
        ios="$native_root/native/ios"
        overlay="$project/Sources/OmherPhone"
        rm -rf -- "$overlay"
        mkdir -p -- "$overlay"
        cp -- "$ios/PhoneNative.mm" "$overlay/"
        cp -- "$ios/PrivacyInfo.xcprivacy" "$overlay/"
        shopt -s nullglob
        for swift in "$ios"/Siri/*.swift; do
            cp -- "$swift" "$overlay/"
        done
        for localization in "$ios"/Siri/*.lproj; do
            cp -R -- "$localization" "$overlay/"
        done
        (cd -- "$project" && xcodegen generate)
        ;;
    *)
        echo "Usage: $0 android|ios" >&2
        exit 2
        ;;
esac

icon_output="$(mktemp -d "${TMPDIR:-/tmp}/omher-mobile-icons.XXXXXX")"
trap 'rm -rf -- "$icon_output"' EXIT
"${tauri_cli[@]}" icon "$native_root/icons/omher.png" --output "$icon_output" --ios-color '#09090b'
if [[ "$platform" == android ]]; then
    cp -R -- "$icon_output/android/." "$main/res/"
else
    cp -R -- "$icon_output/ios/." "$project/Assets.xcassets/AppIcon.appiconset/"
fi
