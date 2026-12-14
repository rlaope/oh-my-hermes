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
    # App Store Connect (ITMS-90717) rejects iOS AppIcon PNGs that include an alpha channel.
    # tauri icon emits colortype=6 (RGBA) even with --ios-color, so flatten to opaque RGB (colortype=2).
    python3 - "$project/Assets.xcassets/AppIcon.appiconset" <<'PY'
import glob, os, struct, sys, zlib

BG_R, BG_G, BG_B = 9, 9, 11  # #09090b

def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c

def make_chunk(ctype, data):
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

def flatten_png(path):
    with open(path, "rb") as f:
        if f.read(8) != b"\x89PNG\r\n\x1a\n":
            raise SystemExit(f"Invalid PNG signature: {path}")
        ihdr = None
        idat = bytearray()
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            length, ctype = struct.unpack(">I4s", hdr)
            data = f.read(length)
            f.read(4)
            if ctype == b"IHDR":
                ihdr = struct.unpack(">IIBBBBB", data)
            elif ctype == b"IDAT":
                idat.extend(data)
            elif ctype == b"IEND":
                break
    w, h, bit_depth, color_type, comp, filt, interlace = ihdr
    if color_type == 2 and bit_depth == 8 and interlace == 0:
        return
    if color_type != 6 or bit_depth != 8 or comp != 0 or filt != 0 or interlace != 0:
        raise SystemExit(f"Unsupported iOS icon PNG format {ihdr} in {path}")
    raw = zlib.decompress(bytes(idat))
    bpp = 4
    stride = w * bpp
    expected = h * (1 + stride)
    if len(raw) != expected:
        raise SystemExit(f"Corrupt PNG scanlines in {path}: {len(raw)} != {expected}")
    prev = bytearray(stride)
    out = bytearray()
    pos = 0
    for _ in range(h):
        ftype = raw[pos]
        pos += 1
        row = bytearray(raw[pos:pos + stride])
        pos += stride
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + paeth(a, b, c)) & 0xFF
        elif ftype != 0:
            raise SystemExit(f"Unsupported PNG filter {ftype} in {path}")
        prev = row
        out.append(0)
        for i in range(0, stride, 4):
            a = row[i + 3]
            if a == 255:
                out.extend((row[i], row[i + 1], row[i + 2]))
            elif a == 0:
                out.extend((BG_R, BG_G, BG_B))
            else:
                inv = 255 - a
                out.append((row[i] * a + BG_R * inv + 127) // 255)
                out.append((row[i + 1] * a + BG_G * inv + 127) // 255)
                out.append((row[i + 2] * a + BG_B * inv + 127) // 255)
    ihdr_rgb = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png_bytes = b"\x89PNG\r\n\x1a\n" + make_chunk(b"IHDR", ihdr_rgb) + make_chunk(b"IDAT", zlib.compress(bytes(out), 9)) + make_chunk(b"IEND", b"")
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "wb") as f:
        f.write(png_bytes)
    os.replace(tmp_path, path)

for png in sorted(glob.glob(os.path.join(sys.argv[1], "*.png"))):
    flatten_png(png)
PY
fi
