#!/usr/bin/env bash
set -euo pipefail

# Build, verify, archive, and upload omher-mobile iOS builds to TestFlight.
# Works identically on GitHub Actions (macos-latest) and on a local Mac.

umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
mobile_dir="$(cd -- "$script_dir/.." && pwd)"
src_tauri="$mobile_dir/src-tauri"
cd -- "$mobile_dir"

MODE="auto"
IOS_VERSION=""
IOS_BUILD_NUMBER=""
OUT_DIR=""

usage() {
  cat <<'EOF'
Usage: ios-testflight.sh [options]

Options:
  --mode <auto|verify-only|archive-only|upload>
      Execution mode (default: auto).
      auto        Uploads to TestFlight when all 5 required Apple env vars/secrets
                  are set, or runs verify-only unsigned compilation when none are set.
                  Fails if credentials are partially configured.
      verify-only Unsigned Release iOS build and bundle metadata verification.
      archive-only Signed archive & IPA export + verification without uploading.
      upload      Signed archive & IPA export + verification + TestFlight upload.
  --version <X.Y.Z>
      Numeric CFBundleShortVersionString (default: core version in tauri.conf.json).
  --build-number <int>
      Strictly increasing numeric CFBundleVersion (default: 10000000 + GITHUB_RUN_NUMBER,
      or current Unix epoch seconds locally).
  --out-dir <path>
      Directory for verification-report.txt, Info.plist, PrivacyInfo.xcprivacy
      (and local .ipa + SHA256SUMS when not running in GitHub Actions).
  -h, --help
      Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      [[ $# -ge 2 ]] || { echo "error: --mode requires a value" >&2; exit 2; }
      MODE="$2"
      shift 2
      ;;
    --version)
      [[ $# -ge 2 ]] || { echo "error: --version requires a value" >&2; exit 2; }
      IOS_VERSION="$2"
      shift 2
      ;;
    --build-number)
      [[ $# -ge 2 ]] || { echo "error: --build-number requires a value" >&2; exit 2; }
      IOS_BUILD_NUMBER="$2"
      shift 2
      ;;
    --out-dir)
      [[ $# -ge 2 ]] || { echo "error: --out-dir requires a value" >&2; exit 2; }
      OUT_DIR="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "$MODE" in
  auto|verify-only|archive-only|upload) ;;
  *)
    echo "error: invalid --mode '$MODE' (expected auto, verify-only, archive-only, or upload)" >&2
    exit 2
    ;;
esac

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "error: iOS TestFlight builds require macOS (Darwin)." >&2
  exit 1
fi

for tool in xcodebuild xcodegen security plutil codesign lipo xcrun python3 unzip shasum corepack; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "error: required tool not found in PATH: $tool" >&2
    exit 1
  fi
done
if [[ ! -x /usr/libexec/PlistBuddy ]]; then
  echo "error: /usr/libexec/PlistBuddy not found" >&2
  exit 1
fi

# Resolve default version / build number cleanly.
read -r default_version default_bundle_id < <(
  python3 - "$src_tauri/tauri.conf.json" <<'PY'
import json, re, sys
with open(sys.argv[1], "r", encoding="utf-8") as f:
    cfg = json.load(f)
ver = str(cfg.get("version", "")).split("+", 1)[0].split("-", 1)[0].strip()
ident = str(cfg.get("identifier", "")).strip()
print(ver, ident)
PY
)

if [[ -z "$IOS_VERSION" ]]; then
  IOS_VERSION="$default_version"
fi
if [[ -z "$IOS_BUILD_NUMBER" ]]; then
  if [[ -n "${GITHUB_RUN_NUMBER:-}" && "${GITHUB_RUN_NUMBER}" =~ ^[0-9]+$ ]]; then
    IOS_BUILD_NUMBER="$((10000000 + GITHUB_RUN_NUMBER))"
  else
    IOS_BUILD_NUMBER="$(date +%s)"
  fi
fi

if [[ ! "$IOS_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "error: invalid iOS --version '$IOS_VERSION' (expected numeric X.Y.Z)" >&2
  exit 1
fi
if [[ ! "$IOS_BUILD_NUMBER" =~ ^[1-9][0-9]{0,17}$ ]]; then
  echo "error: invalid iOS --build-number '$IOS_BUILD_NUMBER' (expected 1-18 digit positive integer)" >&2
  exit 1
fi

if [[ -n "${OMHER_IOS_TEAM_ID:-}" && ! "${OMHER_IOS_TEAM_ID}" =~ ^[A-Z0-9]{10}$ ]]; then
  echo "error: OMHER_IOS_TEAM_ID must be a 10-character uppercase alphanumeric Apple Team ID" >&2
  exit 1
fi
if [[ -n "${OMHER_IOS_BUNDLE_ID:-}" && ! "${OMHER_IOS_BUNDLE_ID}" =~ ^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$ ]]; then
  echo "error: OMHER_IOS_BUNDLE_ID must be a reverse-DNS bundle identifier" >&2
  exit 1
fi
if [[ -n "${OMHER_IOS_ASC_KEY_ID:-}" && ! "${OMHER_IOS_ASC_KEY_ID}" =~ ^[A-Z0-9]{6,20}$ ]]; then
  echo "error: OMHER_IOS_ASC_KEY_ID has an invalid format" >&2
  exit 1
fi
if [[ -n "${OMHER_IOS_ASC_ISSUER_ID:-}" && ! "${OMHER_IOS_ASC_ISSUER_ID}" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; then
  echo "error: OMHER_IOS_ASC_ISSUER_ID must be a UUID" >&2
  exit 1
fi

REQ_UPLOAD_NAMES=(
  OMHER_IOS_TEAM_ID
  OMHER_IOS_BUNDLE_ID
  OMHER_IOS_ASC_KEY_ID
  OMHER_IOS_ASC_ISSUER_ID
  OMHER_IOS_ASC_KEY_P8
)
OPT_MANUAL_NAMES=(
  OMHER_IOS_CERT_P12
  OMHER_IOS_CERT_PASSWORD
  OMHER_IOS_PROVISION_PROFILE
)
ASC_KEY_NAMES=(
  OMHER_IOS_ASC_KEY_ID
  OMHER_IOS_ASC_ISSUER_ID
  OMHER_IOS_ASC_KEY_P8
)

collect_missing() {
  local missing=""
  local present=0
  local name val
  for name in "$@"; do
    val="${!name:-}"
    if [[ -n "$val" ]]; then
      present=$((present + 1))
    else
      missing="${missing:+$missing }$name"
    fi
  done
  printf '%s|%s\n' "$present" "$missing"
}

req_missing=""
man_missing=""
asc_missing=""
IFS='|' read -r req_present req_missing < <(collect_missing "${REQ_UPLOAD_NAMES[@]}")
IFS='|' read -r man_present man_missing < <(collect_missing "${OPT_MANUAL_NAMES[@]}")
IFS='|' read -r asc_present asc_missing < <(collect_missing "${ASC_KEY_NAMES[@]}")

EFFECTIVE_MODE=""
SIGNING_STYLE=""

print_missing_checklist() {
  cat >&2 <<'EOF'
Required GitHub Repository Variables (2):
  - OMHER_IOS_TEAM_ID          (10-char Apple Developer Team ID)
  - OMHER_IOS_BUNDLE_ID        (App ID registered in App Store Connect, e.g. com.example.omher.mobile)
Required GitHub Repository Secrets (3 — App Store Connect API Key, Admin or App Manager role):
  - OMHER_IOS_ASC_KEY_ID       (API Key ID)
  - OMHER_IOS_ASC_ISSUER_ID    (Issuer UUID)
  - OMHER_IOS_ASC_KEY_P8       (AuthKey_*.p8 contents or base64-encoded .p8)
Optional GitHub Repository Secrets for manual signing instead of Apple Cloud Signing (3):
  - OMHER_IOS_CERT_P12         (base64-encoded Apple Distribution .p12)
  - OMHER_IOS_CERT_PASSWORD    (.p12 export password)
  - OMHER_IOS_PROVISION_PROFILE (base64-encoded App Store .mobileprovision)
EOF
}

case "$MODE" in
  auto)
    if [[ "$req_present" -eq 0 && "$man_present" -eq 0 ]]; then
      EFFECTIVE_MODE="verify-only"
      SIGNING_STYLE="unsigned"
      echo "No Apple Developer / App Store Connect credentials configured; running in verify-only mode."
      echo "To enable automatic TestFlight uploads, configure:"
      print_missing_checklist
    elif [[ "$req_present" -eq 0 && "$man_present" -gt 0 ]]; then
      echo "error: partial iOS configuration: manual signing secret(s) set without required upload variables/secrets." >&2
      echo "Missing required variables/secrets: ${req_missing}" >&2
      if [[ "$man_present" -lt 3 ]]; then
        echo "Missing manual signing secrets: ${man_missing}" >&2
      fi
      print_missing_checklist
      exit 1
    elif [[ "$req_present" -lt 5 ]]; then
      echo "error: partial iOS TestFlight configuration detected ($req_present/5 required set)." >&2
      echo "Missing required variables/secrets: ${req_missing}" >&2
      print_missing_checklist
      exit 1
    else
      if [[ "$man_present" -eq 0 ]]; then
        EFFECTIVE_MODE="upload"
        SIGNING_STYLE="automatic"
      elif [[ "$man_present" -lt 3 ]]; then
        echo "error: partial manual signing secrets detected ($man_present/3 set)." >&2
        echo "Missing manual signing secrets: ${man_missing}" >&2
        exit 1
      else
        EFFECTIVE_MODE="upload"
        SIGNING_STYLE="manual"
      fi
    fi
    ;;
  verify-only)
    EFFECTIVE_MODE="verify-only"
    SIGNING_STYLE="unsigned"
    ;;
  upload)
    if [[ "$req_present" -lt 5 ]]; then
      echo "error: --mode upload requires all 5 Apple upload variables/secrets." >&2
      echo "Missing: ${req_missing}" >&2
      exit 1
    fi
    if [[ "$man_present" -eq 0 ]]; then
      EFFECTIVE_MODE="upload"
      SIGNING_STYLE="automatic"
    elif [[ "$man_present" -lt 3 ]]; then
      echo "error: partial manual signing secrets detected ($man_present/3 set)." >&2
      echo "Missing: ${man_missing}" >&2
      exit 1
    else
      EFFECTIVE_MODE="upload"
      SIGNING_STYLE="manual"
    fi
    ;;
  archive-only)
    if [[ -z "${OMHER_IOS_TEAM_ID:-}" ]]; then
      echo "error: --mode archive-only requires OMHER_IOS_TEAM_ID" >&2
      exit 1
    fi
    EFFECTIVE_MODE="archive-only"
    if [[ "$man_present" -eq 3 ]]; then
      SIGNING_STYLE="manual"
    elif [[ "$man_present" -gt 0 ]]; then
      echo "error: partial manual signing secrets detected ($man_present/3 set)." >&2
      echo "Missing: ${man_missing}" >&2
      exit 1
    elif [[ "$asc_present" -eq 3 ]]; then
      SIGNING_STYLE="automatic"
    elif [[ "$asc_present" -gt 0 ]]; then
      echo "error: partial App Store Connect API secrets detected ($asc_present/3 set)." >&2
      echo "Missing: ${asc_missing}" >&2
      exit 1
    else
      SIGNING_STYLE="local"
    fi
    ;;
esac

TEAM_ID="${OMHER_IOS_TEAM_ID:-0000000000}"
BUNDLE_ID="${OMHER_IOS_BUNDLE_ID:-$default_bundle_id}"

if [[ ! "$BUNDLE_ID" =~ ^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$ ]]; then
  echo "error: resolved bundle ID '$BUNDLE_ID' is invalid" >&2
  exit 1
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/omher-ios-tf.XXXXXX")"
IOS_CONF_PATH="$src_tauri/tauri.ios.conf.json"
IOS_CONF_BACKUP=""
CREATED_IOS_CONF=0
AUTH_KEY_BACKUP=""
INSTALLED_AUTH_KEY_PATH=""
INSTALLED_PROFILE_PATH=""
EPHEMERAL_KEYCHAIN=""
PRIOR_KEYCHAINS=()
PRIOR_KEYCHAINS_COUNT=0

cleanup() {
  local status=$?
  set +e
  if [[ -n "$EPHEMERAL_KEYCHAIN" ]]; then
    if [[ "$PRIOR_KEYCHAINS_COUNT" -gt 0 ]]; then
      security list-keychains -d user -s "${PRIOR_KEYCHAINS[@]}" >/dev/null 2>&1 || true
    fi
    security delete-keychain "$EPHEMERAL_KEYCHAIN" >/dev/null 2>&1 || true
  fi
  if [[ -n "$INSTALLED_PROFILE_PATH" && -f "$INSTALLED_PROFILE_PATH" ]]; then
    rm -f -- "$INSTALLED_PROFILE_PATH"
  fi
  if [[ -n "$INSTALLED_AUTH_KEY_PATH" ]]; then
    if [[ -n "$AUTH_KEY_BACKUP" && -f "$AUTH_KEY_BACKUP" ]]; then
      cp -f -- "$AUTH_KEY_BACKUP" "$INSTALLED_AUTH_KEY_PATH"
      chmod 600 "$INSTALLED_AUTH_KEY_PATH"
    else
      rm -f -- "$INSTALLED_AUTH_KEY_PATH"
    fi
  fi
  if [[ -n "$IOS_CONF_BACKUP" && -f "$IOS_CONF_BACKUP" ]]; then
    cp -f -- "$IOS_CONF_BACKUP" "$IOS_CONF_PATH"
  elif [[ "$CREATED_IOS_CONF" -eq 1 ]]; then
    rm -f -- "$IOS_CONF_PATH"
  fi
  if [[ -d "$TMP_DIR" ]]; then
    rm -rf -- "$TMP_DIR"
  fi
  exit "$status"
}
trap cleanup EXIT

if [[ -f "$IOS_CONF_PATH" ]]; then
  IOS_CONF_BACKUP="$TMP_DIR/prev-tauri.ios.conf.json"
  cp -- "$IOS_CONF_PATH" "$IOS_CONF_BACKUP"
fi
CREATED_IOS_CONF=1

python3 - "$IOS_CONF_PATH" "$IOS_VERSION" "$BUNDLE_ID" "$TEAM_ID" "$IOS_BUILD_NUMBER" <<'PY'
import json, sys
out_path, version, ident, team, build_num = sys.argv[1:6]
cfg = {
    "version": version,
    "identifier": ident,
    "bundle": {
        "iOS": {
            "developmentTeam": team,
            "bundleVersion": build_num,
        }
    },
}
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
PY

write_p8_file() {
  local dest="$1"
  mkdir -p -- "$(dirname -- "$dest")"
  printf '%s' "$OMHER_IOS_ASC_KEY_P8" | python3 - "$dest" <<'PY'
import base64, os, sys
dest = sys.argv[1]
raw = sys.stdin.read().replace("\r\n", "\n").replace("\r", "\n").strip()
pem_begin = "-----BEGIN " + "PRIVATE KEY-----"
pem_end = "-----END " + "PRIVATE KEY-----"
if pem_begin in raw and pem_end in raw:
    text = raw
else:
    compact = "".join(raw.split())
    try:
        decoded = base64.b64decode(compact, validate=True).decode("utf-8")
    except Exception as exc:
        raise SystemExit(f"error: failed to decode OMHER_IOS_ASC_KEY_P8: {exc}")
    text = decoded.replace("\r\n", "\n").replace("\r", "\n").strip()
    if pem_begin not in text or pem_end not in text:
        raise SystemExit("error: OMHER_IOS_ASC_KEY_P8 does not contain a valid PKCS#8 private key")
fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write(text + "\n")
PY
}

decode_b64_env_to_file() {
  local var_name="$1"
  local dest="$2"
  printf '%s' "${!var_name}" | python3 - "$dest" <<'PY'
import base64, os, sys
dest = sys.argv[1]
raw = "".join(sys.stdin.read().split())
try:
    data = base64.b64decode(raw, validate=True)
except Exception as exc:
    raise SystemExit(f"error: failed to base64-decode secret into {dest}: {exc}")
if not data:
    raise SystemExit(f"error: decoded secret is empty for {dest}")
fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "wb") as f:
    f.write(data)
PY
}

verify_app_icon_opaque() {
  local iconset="$src_tauri/gen/apple/Assets.xcassets/AppIcon.appiconset"
  python3 - "$iconset" <<'PY'
import glob, os, struct, sys
iconset = sys.argv[1]
if not os.path.isdir(iconset):
    raise SystemExit(f"error: missing AppIcon.appiconset at {iconset}")
pngs = sorted(glob.glob(os.path.join(iconset, "*.png")))
if not pngs:
    raise SystemExit(f"error: no PNG files in {iconset}")
large = []
for p in pngs:
    with open(p, "rb") as f:
        sig = f.read(8)
        if sig != b"\x89PNG\r\n\x1a\n":
            raise SystemExit(f"error: invalid PNG header in {p}")
        length, ctype = struct.unpack(">I4s", f.read(8))
        if ctype != b"IHDR":
            raise SystemExit(f"error: missing IHDR in {p}")
        w, h, bd, ct = struct.unpack(">IIBB", f.read(10))
        if ct in (4, 6):
            raise SystemExit(f"error: iOS AppIcon PNG has alpha channel (colortype={ct}): {p}")
        if (w, h) == (1024, 1024):
            large.append((os.path.basename(p), w, h, ct))
if not large:
    raise SystemExit(f"error: no 1024x1024 icon found in {iconset} (found {[os.path.basename(x) for x in pngs]})")
print(f"Verified opaque iOS AppIcon: {large}")
PY
}

verify_app_bundle() {
  local app="$1"
  local expected_bundle_id="$2"
  local expected_version="$3"
  local expected_build="$4"
  local sign_expectation="$5"
  local expected_team="$6"

  test -d "$app" || { echo "error: missing .app bundle at $app" >&2; exit 1; }
  local info_plist="$app/Info.plist"
  local privacy_plist="$app/PrivacyInfo.xcprivacy"
  test -f "$info_plist" || { echo "error: missing Info.plist in $app" >&2; exit 1; }
  test -f "$privacy_plist" || { echo "error: missing PrivacyInfo.xcprivacy in $app" >&2; exit 1; }
  test -f "$app/Assets.car" || { echo "error: missing Assets.car in $app" >&2; exit 1; }

  plutil -lint "$info_plist"
  plutil -lint "$privacy_plist"

  local exe
  exe="$(/usr/libexec/PlistBuddy -c "Print :CFBundleExecutable" "$info_plist")"
  test -x "$app/$exe" || { echo "error: missing executable $app/$exe" >&2; exit 1; }
  lipo "$app/$exe" -verify_arch arm64

  python3 - "$info_plist" "$privacy_plist" "$app" "$expected_bundle_id" "$expected_version" "$expected_build" <<'PY'
import os, plistlib, sys

info_path, priv_path, app_dir, exp_id, exp_ver, exp_build = sys.argv[1:7]
with open(info_path, "rb") as f:
    info = plistlib.load(f)

assert info.get("CFBundleIdentifier") == exp_id, (
    f"CFBundleIdentifier mismatch: {info.get('CFBundleIdentifier')!r} != {exp_id!r}"
)
assert info.get("CFBundleShortVersionString") == exp_ver, (
    f"CFBundleShortVersionString mismatch: {info.get('CFBundleShortVersionString')!r} != {exp_ver!r}"
)
assert str(info.get("CFBundleVersion")) == exp_build, (
    f"CFBundleVersion mismatch: {info.get('CFBundleVersion')!r} != {exp_build!r}"
)
assert info.get("ITSAppUsesNonExemptEncryption") is False, (
    f"ITSAppUsesNonExemptEncryption must be False, got {info.get('ITSAppUsesNonExemptEncryption')!r}"
)
for key in ("NSMicrophoneUsageDescription", "NSLocalNetworkUsageDescription"):
    val = info.get(key)
    assert isinstance(val, str) and val.strip(), f"Missing/empty {key}"

ats = info.get("NSAppTransportSecurity")
assert isinstance(ats, dict) and ats.get("NSAllowsLocalNetworking") is True, (
    f"NSAllowsLocalNetworking must be True, got {ats!r}"
)
assert not ats.get("NSAllowsArbitraryLoads"), (
    f"NSAllowsArbitraryLoads must not be enabled, got {ats!r}"
)

with open(priv_path, "rb") as f:
    priv = plistlib.load(f)

assert priv.get("NSPrivacyTracking") is False, (
    f"NSPrivacyTracking must be False, got {priv.get('NSPrivacyTracking')!r}"
)
accessed = {}
for item in priv.get("NSPrivacyAccessedAPITypes") or []:
    t = item.get("NSPrivacyAccessedAPIType")
    reasons = list(item.get("NSPrivacyAccessedAPITypeReasons") or [])
    if t:
        accessed[t] = reasons

expected_apis = {
    "NSPrivacyAccessedAPICategoryUserDefaults": ["CA92.1"],
    "NSPrivacyAccessedAPICategoryFileTimestamp": ["C617.1"],
    "NSPrivacyAccessedAPICategorySystemBootTime": ["35F9.1"],
}
for api, req_reasons in expected_apis.items():
    got = accessed.get(api, [])
    for r in req_reasons:
        assert r in got, f"PrivacyInfo.xcprivacy missing {api} reason {r}: got {got!r}"

for lang in ("en", "ko", "ja", "zh-Hans"):
    strings_path = os.path.join(app_dir, f"{lang}.lproj", "AppShortcuts.strings")
    assert os.path.isfile(strings_path) and os.path.getsize(strings_path) > 0, (
        f"Missing Siri strings localization: {strings_path}"
    )

print("Verified Info.plist, PrivacyInfo.xcprivacy, Assets.car, arm64 binary, and Siri localizations.")
PY

  if [[ "$sign_expectation" == "signed" ]]; then
    codesign --verify --deep --strict --verbose=2 "$app"
    local emb="$app/embedded.mobileprovision"
    test -f "$emb" || { echo "error: missing embedded.mobileprovision in signed .app" >&2; exit 1; }
    security cms -D -i "$emb" -o "$TMP_DIR/embedded-profile.plist"
    python3 - "$TMP_DIR/embedded-profile.plist" "$expected_team" "$expected_bundle_id" <<'PY'
import plistlib, sys
plist_path, team, bundle_id = sys.argv[1:4]
with open(plist_path, "rb") as f:
    prof = plistlib.load(f)
ent = prof.get("Entitlements") or {}
app_id = ent.get("application-identifier") or ent.get("com.apple.application-identifier")
expected = f"{team}.{bundle_id}"
assert app_id == expected, f"embedded.mobileprovision application-identifier {app_id!r} != {expected!r}"
print(f"Verified embedded.mobileprovision for {expected}")
PY
  fi
}

export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
if [[ -d "$HOME/.cargo/bin" && ":$PATH:" != *":$HOME/.cargo/bin:"* ]]; then
  export PATH="$HOME/.cargo/bin:$PATH"
fi

echo "Building mobile frontend bundle..."
corepack pnpm build

echo "Preparing iOS Xcode project (version=$IOS_VERSION, build=$IOS_BUILD_NUMBER, bundle=$BUNDLE_ID, mode=$EFFECTIVE_MODE/$SIGNING_STYLE)..."
OMHER_IOS_REINIT=1 APPLE_DEVELOPMENT_TEAM="$TEAM_ID" "$src_tauri/init-mobile.sh" ios

if [[ -f "$src_tauri/gen/apple/project.yml" ]]; then
  echo "--- Generated project.yml ---"
  cat "$src_tauri/gen/apple/project.yml"
  echo "--- End project.yml ---"
fi

xcodeproj="$(find "$src_tauri/gen/apple" -maxdepth 1 -name '*.xcodeproj' -print -quit)"
test -d "$xcodeproj" || { echo "error: missing generated .xcodeproj under $src_tauri/gen/apple" >&2; exit 1; }

scheme="$(
  xcodebuild -project "$xcodeproj" -list -json | python3 -c '
import json, sys
data = json.load(sys.stdin)
schemes = (data.get("project") or {}).get("schemes") or []
ios = [s for s in schemes if s.endswith("_iOS")]
if ios:
    print(ios[0])
elif len(schemes) == 1:
    print(schemes[0])
else:
    raise SystemExit(f"error: could not identify iOS scheme from {schemes!r}")
'
)"
echo "Using Xcode project '$xcodeproj' and scheme '$scheme'."

verify_app_icon_opaque

BUILT_APP=""
IPA_PATH=""
UPLOAD_STATUS="not-requested ($EFFECTIVE_MODE)"

if [[ "$EFFECTIVE_MODE" == "verify-only" ]]; then
  xcodebuild \
    -project "$xcodeproj" \
    -scheme "$scheme" \
    -configuration Release \
    -destination 'generic/platform=iOS' \
    -derivedDataPath "$TMP_DIR/derived" \
    CODE_SIGNING_ALLOWED=NO \
    CODE_SIGNING_REQUIRED=NO \
    CODE_SIGN_IDENTITY="" \
    DEVELOPMENT_TEAM="" \
    build
  BUILT_APP="$(find "$TMP_DIR/derived/Build/Products/Release-iphoneos" -maxdepth 1 -name '*.app' -print -quit)"
  verify_app_bundle "$BUILT_APP" "$BUNDLE_ID" "$IOS_VERSION" "$IOS_BUILD_NUMBER" "unsigned" ""
elif [[ "$SIGNING_STYLE" == "manual" ]]; then
  while IFS= read -r line; do
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    line="${line#\"}"
    line="${line%\"}"
    [[ -n "$line" ]] && {
      PRIOR_KEYCHAINS+=("$line")
      PRIOR_KEYCHAINS_COUNT=$((PRIOR_KEYCHAINS_COUNT + 1))
    }
  done < <(security list-keychains -d user)

  EPHEMERAL_KEYCHAIN="$TMP_DIR/build.keychain-db"
  kc_pass="$(openssl rand -hex 24)"
  security create-keychain -p "$kc_pass" "$EPHEMERAL_KEYCHAIN"
  security set-keychain-settings -lut 3600 "$EPHEMERAL_KEYCHAIN"
  security unlock-keychain -p "$kc_pass" "$EPHEMERAL_KEYCHAIN"
  if [[ "$PRIOR_KEYCHAINS_COUNT" -gt 0 ]]; then
    security list-keychains -d user -s "$EPHEMERAL_KEYCHAIN" "${PRIOR_KEYCHAINS[@]}"
  else
    security list-keychains -d user -s "$EPHEMERAL_KEYCHAIN"
  fi

  decode_b64_env_to_file "OMHER_IOS_CERT_P12" "$TMP_DIR/dist.p12"
  security import "$TMP_DIR/dist.p12" \
    -k "$EPHEMERAL_KEYCHAIN" \
    -P "$OMHER_IOS_CERT_PASSWORD" \
    -T /usr/bin/codesign \
    -T /usr/bin/security
  security set-key-partition-list -S apple-tool:,apple: -s -k "$kc_pass" "$EPHEMERAL_KEYCHAIN"

  decode_b64_env_to_file "OMHER_IOS_PROVISION_PROFILE" "$TMP_DIR/profile.mobileprovision"
  security cms -D -i "$TMP_DIR/profile.mobileprovision" -o "$TMP_DIR/profile.plist"
  profile_uuid="$(
    python3 - "$TMP_DIR/profile.plist" "$TEAM_ID" "$BUNDLE_ID" <<'PY'
import plistlib, sys
plist_path, team, bundle_id = sys.argv[1:4]
with open(plist_path, "rb") as f:
    prof = plistlib.load(f)
uuid = prof.get("UUID")
ent = prof.get("Entitlements") or {}
app_id = ent.get("application-identifier") or ent.get("com.apple.application-identifier")
expected = f"{team}.{bundle_id}"
if app_id != expected:
    raise SystemExit(f"error: provisioning profile application-identifier {app_id!r} != expected {expected!r}")
if not uuid:
    raise SystemExit("error: provisioning profile has no UUID")
print(uuid)
PY
  )"
  mkdir -p "$HOME/Library/MobileDevice/Provisioning Profiles"
  INSTALLED_PROFILE_PATH="$HOME/Library/MobileDevice/Provisioning Profiles/${profile_uuid}.mobileprovision"
  cp -- "$TMP_DIR/profile.mobileprovision" "$INSTALLED_PROFILE_PATH"

  xcodebuild archive \
    -project "$xcodeproj" \
    -scheme "$scheme" \
    -configuration Release \
    -destination 'generic/platform=iOS' \
    -archivePath "$TMP_DIR/omher.xcarchive" \
    CODE_SIGN_STYLE=Manual \
    DEVELOPMENT_TEAM="$TEAM_ID" \
    CODE_SIGN_IDENTITY="Apple Distribution" \
    PROVISIONING_PROFILE_SPECIFIER="$profile_uuid"

  python3 - "$TMP_DIR/ExportOptions.plist" "$TEAM_ID" "$BUNDLE_ID" "$profile_uuid" <<'PY'
import plistlib, sys
out_path, team, bundle_id, uuid = sys.argv[1:5]
opts = {
    "method": "app-store-connect",
    "signingStyle": "manual",
    "teamID": team,
    "manageAppVersionAndBuildNumber": False,
    "provisioningProfiles": {
        bundle_id: uuid,
    },
}
with open(out_path, "wb") as f:
    plistlib.dump(opts, f)
PY

  mkdir -p "$TMP_DIR/export"
  xcodebuild -exportArchive \
    -archivePath "$TMP_DIR/omher.xcarchive" \
    -exportPath "$TMP_DIR/export" \
    -exportOptionsPlist "$TMP_DIR/ExportOptions.plist"

  IPA_PATH="$(find "$TMP_DIR/export" -maxdepth 1 -name '*.ipa' -print -quit)"
  test -f "$IPA_PATH" || { echo "error: missing exported IPA under $TMP_DIR/export" >&2; exit 1; }
else
  # Automatic cloud signing (with App Store Connect API key) or local Xcode signing.
  export APPLE_DEVELOPMENT_TEAM="$TEAM_ID"
  if [[ "$SIGNING_STYLE" == "automatic" ]]; then
    write_p8_file "$TMP_DIR/AuthKey_${OMHER_IOS_ASC_KEY_ID}.p8"
    export APPLE_API_KEY="$OMHER_IOS_ASC_KEY_ID"
    export APPLE_API_ISSUER="$OMHER_IOS_ASC_ISSUER_ID"
    export APPLE_API_KEY_PATH="$TMP_DIR/AuthKey_${OMHER_IOS_ASC_KEY_ID}.p8"
  fi
  corepack pnpm tauri ios build --ci --export-method app-store-connect
  IPA_PATH="$(find "$src_tauri/gen/apple/build" -name '*.ipa' -print -quit)"
  test -f "$IPA_PATH" || { echo "error: missing exported IPA under $src_tauri/gen/apple/build" >&2; exit 1; }
fi

if [[ -n "$IPA_PATH" ]]; then
  mkdir -p "$TMP_DIR/ipa-check"
  unzip -q "$IPA_PATH" -d "$TMP_DIR/ipa-check"
  BUILT_APP="$(find "$TMP_DIR/ipa-check/Payload" -maxdepth 1 -name '*.app' -print -quit)"
  verify_app_bundle "$BUILT_APP" "$BUNDLE_ID" "$IOS_VERSION" "$IOS_BUILD_NUMBER" "signed" "$TEAM_ID"
fi

if [[ "$EFFECTIVE_MODE" == "upload" ]]; then
  INSTALLED_AUTH_KEY_PATH="$HOME/.appstoreconnect/private_keys/AuthKey_${OMHER_IOS_ASC_KEY_ID}.p8"
  if [[ -f "$INSTALLED_AUTH_KEY_PATH" ]]; then
    AUTH_KEY_BACKUP="$TMP_DIR/prev-AuthKey.p8"
    cp -- "$INSTALLED_AUTH_KEY_PATH" "$AUTH_KEY_BACKUP"
  fi
  write_p8_file "$INSTALLED_AUTH_KEY_PATH"
  echo "Uploading IPA to App Store Connect (TestFlight)..."
  xcrun altool --upload-app \
    --type ios \
    --file "$IPA_PATH" \
    --apiKey "$OMHER_IOS_ASC_KEY_ID" \
    --apiIssuer "$OMHER_IOS_ASC_ISSUER_ID"
  UPLOAD_STATUS="uploaded to TestFlight"
fi

ipa_sha256="none"
if [[ -n "$IPA_PATH" && -f "$IPA_PATH" ]]; then
  ipa_sha256="$(shasum -a 256 "$IPA_PATH" | awk '{print $1}')"
fi

report_text="$(cat <<EOF
omher-mobile iOS TestFlight Verification Report
Mode: $EFFECTIVE_MODE ($SIGNING_STYLE)
Bundle ID: $BUNDLE_ID
Version (CFBundleShortVersionString): $IOS_VERSION
Build (CFBundleVersion): $IOS_BUILD_NUMBER
Team ID: $TEAM_ID
IPA SHA-256: $ipa_sha256
TestFlight Upload: $UPLOAD_STATUS
EOF
)"

echo "$report_text"

if [[ -n "$OUT_DIR" ]]; then
  mkdir -p "$OUT_DIR"
  printf '%s\n' "$report_text" > "$OUT_DIR/verification-report.txt"
  plutil -convert xml1 -o "$OUT_DIR/Info.plist" "$BUILT_APP/Info.plist"
  plutil -convert xml1 -o "$OUT_DIR/PrivacyInfo.xcprivacy" "$BUILT_APP/PrivacyInfo.xcprivacy"
  if [[ "${GITHUB_ACTIONS:-false}" != "true" && -n "$IPA_PATH" && -f "$IPA_PATH" ]]; then
    ipa_out="$OUT_DIR/omher-mobile-${IOS_VERSION}-${IOS_BUILD_NUMBER}.ipa"
    cp -f -- "$IPA_PATH" "$ipa_out"
    (cd "$OUT_DIR" && shasum -a 256 -- "$(basename "$ipa_out")" > SHA256SUMS)
  fi
fi

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### iOS TestFlight ($EFFECTIVE_MODE · $SIGNING_STYLE)"
    echo ""
    echo "- **Bundle ID**: \`$BUNDLE_ID\`"
    echo "- **Version**: \`$IOS_VERSION\` (build \`$IOS_BUILD_NUMBER\`)"
    echo "- **Upload**: \`$UPLOAD_STATUS\`"
    if [[ "$EFFECTIVE_MODE" == "verify-only" ]]; then
      echo ""
      echo "Configure GitHub Variables (\`OMHER_IOS_TEAM_ID\`, \`OMHER_IOS_BUNDLE_ID\`) and Secrets (\`OMHER_IOS_ASC_KEY_ID\`, \`OMHER_IOS_ASC_ISSUER_ID\`, \`OMHER_IOS_ASC_KEY_P8\`) to enable automated TestFlight uploads."
    fi
  } >> "$GITHUB_STEP_SUMMARY"
fi
