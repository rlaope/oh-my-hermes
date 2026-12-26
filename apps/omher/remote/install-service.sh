#!/bin/sh
# Installs omher's remote web mode as systemd services on a Linux server: the web server
# and the app in remote web mode. The tunnel in front of it (cloudflared) and its Access
# application are set up apart.
#
# Usage:
#   sudo sh remote/install-service.sh [--allow-restart] [--user <name> | --as-root] <public origin> <Access team domain> <Access audience tag>
#   sudo sh remote/install-service.sh --uninstall
#
# Works from either a built source checkout (after `pnpm build` and
# `cargo build --release --features tauri/custom-protocol` in src-tauri) or an extracted
# release bundle (`bin/omher`, `lib/.../bridge/omher_bridge.py`, `dist/`, `remote/`,
# `package.json`).
#
# By default, the services run as the invoking sudo user (`SUDO_USER`) so Hermes sessions and
# files stay scoped to that user's home directory. Running directly as root without `--user` or
# `--as-root` stops with exit code 2. Re-run with --allow-restart to upgrade while keeping existing tokens in
# /etc/omher/remote.env.
set -eu
umask 022

usage() {
  cat >&2 <<'EOF'
Usage:
  sudo sh remote/install-service.sh [--allow-restart] [--user <name> | --as-root] <public origin> <Access team domain> <Access audience tag>
  sudo sh remote/install-service.sh --uninstall

Options:
  --allow-restart  Required for upgrades and reinstalls, not first installs. Replaces files
                   and restarts web then app, which can interrupt chats and terminals.
                   Do not combine with --uninstall.
  --user <name>  Run the services as this Linux user (defaults to $SUDO_USER)
  --as-root      Explicitly allow running the services as root (phone gets root shell access)
  --uninstall    Stop, disable, and remove the systemd units and installed files (keeps /etc/omher/remote.env)
  -h, --help     Show this help
EOF
}

die() {
  printf '%s\n' "$*" >&2
  exit 2
}

validate_abs_path() {
  case "$2" in
    /*) ;;
    *) die "$1 must be an absolute path" ;;
  esac
  case "$2/" in
    */../*|*/./*|*//*) die "$1 must be a normalized absolute path without '.', '..', or '//'" ;;
  esac
  case "$2" in
    *"
"*|*"\\"*|*"'"*|*'"'*|*"$"*|*'`'*|*"%"*|*" ")
      die "$1 contains forbidden characters" ;;
  esac
  if printf '%s' "$2" | LC_ALL=C grep -q '[[:cntrl:]]'; then
    die "$1 must not contain control characters"
  fi
}

validate_install_directory() {
  validate_abs_path "$1" "$2"
  case "$2" in
    /bin|/boot|/dev|/etc|/home|/lib|/lib64|/media|/mnt|/opt|/proc|/root|/run|/sbin|/srv|/sys|/tmp|/usr|/var)
      die "refusing unsafe $1" ;;
  esac
}

valid_name() {
  case "$1" in
    *"
"*) return 1 ;;
  esac
  printf '%s' "$1" | LC_ALL=C grep -Eq '^[a-z_][a-z0-9_-]{0,31}$'
}

RUN_HOME=
UNINSTALL=0
ALLOW_RESTART=0
AS_ROOT=0
REQUESTED_USER=""

while [ $# -gt 0 ]; do
  case "$1" in
    --allow-restart)
      ALLOW_RESTART=1
      shift
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    --as-root)
      AS_ROOT=1
      shift
      ;;
    --user)
      [ $# -ge 2 ] || { echo "--user requires a username" >&2; exit 2; }
      [ -n "$2" ] || die "--user requires a username"
      REQUESTED_USER=$2
      shift 2
      ;;
    --user=*)
      REQUESTED_USER=${1#--user=}
      [ -n "$REQUESTED_USER" ] || die "--user requires a username"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "unknown option: $1" >&2
      usage
      exit 2
      ;;
    *)
      break
      ;;
  esac
done

DEST=${OMHER_INSTALL_DEST:-/opt/omher-remote}
ETC_DIR=${OMHER_INSTALL_ETC:-/etc/omher}
SYSTEMD_DIR=${OMHER_INSTALL_SYSTEMD:-/etc/systemd/system}

validate_install_directory "install destination" "$DEST"
validate_install_directory "config directory" "$ETC_DIR"
validate_install_directory "systemd directory" "$SYSTEMD_DIR"
case "$ETC_DIR" in
  *"*"*|*"?"*|*"["*|*"]"*) die "config directory must not be a glob" ;;
esac
ENV="$ETC_DIR/remote.env"
WEB=omher-remote-web.service
SERVICE=omher-remote-app.service
APP=$(CDPATH= cd -P -- "$(dirname -- "$0")/.." && pwd -P)
PARENT=$(dirname -- "$DEST")
PORT=${OMHER_WEB_PORT:-8797}
NODE_BIN=$(command -v node) || die "missing required command: node"
validate_abs_path "node binary" "$NODE_BIN"

if [ "$UNINSTALL" -eq 1 ]; then
  [ "$ALLOW_RESTART" -eq 0 ] || die "cannot combine --uninstall with --allow-restart"
  if [ "$#" -ne 0 ] || [ "$AS_ROOT" -eq 1 ] || [ -n "$REQUESTED_USER" ]; then
    die "--uninstall does not take positional arguments or user flags"
  fi
else
  [ "$#" -eq 3 ] || { usage; exit 2; }
  ORIGIN=$1
  if [ "$AS_ROOT" -eq 1 ]; then
    [ -z "$REQUESTED_USER" ] || [ "$REQUESTED_USER" = root ] || die "cannot combine --as-root with a non-root user"
    RUN_USER=root
  elif [ -n "$REQUESTED_USER" ]; then
    [ "$REQUESTED_USER" != root ] || die "refusing to run services as root without explicit --as-root"
    RUN_USER=$REQUESTED_USER
  elif [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
    RUN_USER=$SUDO_USER
  else
    die "refusing to install as root implicitly. Pass --user <name> or --as-root explicitly."
  fi
  valid_name "$RUN_USER" || die "invalid Linux username"
  RUN_GROUP=$(id -gn "$RUN_USER") || die "user not found"
  valid_name "$RUN_GROUP" || die "invalid Linux group"
  PASSWD_LINE=$(getent passwd "$RUN_USER") || die "could not resolve Linux user"
  case "$PASSWD_LINE" in
    *"
"*) die "ambiguous Linux user" ;;
  esac
  IFS=: read -r NAME _ UID_NUMBER _ _ RUN_HOME _ <<EOF
$PASSWD_LINE
EOF
  [ "$NAME" = "$RUN_USER" ] || die "Linux user mismatch"
  [ "$AS_ROOT" -eq 1 ] || [ "$UID_NUMBER" -gt 0 ] || die "refusing uid 0 without explicit --as-root"
  resolved_uid=$(id -u "$RUN_USER") || die "could not resolve service owner"
  [ "$UID_NUMBER" = "$resolved_uid" ] || die "Linux user ID mismatch"
  validate_abs_path "user home" "$RUN_HOME"
  case "${OMHER_INSTALL_SETTLE:-15}" in
    *[!0-9]*|??????*) die "invalid service observation interval" ;;
  esac

  DBUS_BIN=$(command -v dbus-run-session) || die "missing required command: dbus-run-session"
  XVFB_BIN=$(command -v xvfb-run) || die "missing required command: xvfb-run"
  validate_abs_path "dbus-run-session binary" "$DBUS_BIN"
  validate_abs_path "xvfb-run binary" "$XVFB_BIN"
  SYSTEMCTL=$(command -v systemctl || true)
  if [ -z "$SYSTEMCTL" ]; then
    die "systemd service manager is not available (systemctl not found). No files were changed."
  fi
  validate_abs_path "systemctl binary" "$SYSTEMCTL"
  # Readiness reads the real process owner and the web listener; without them success cannot be proved.
  for tool in ps ss; do
    command -v "$tool" >/dev/null || die "missing required command: $tool (needed to verify the running services). No files were changed."
  done
fi

"$NODE_BIN" - "$APP" "$DEST" "$ETC_DIR" "$SYSTEMD_DIR" "$RUN_HOME" "$PORT" "$@" <<'NODE'
const fs = require("node:fs");
const path = require("node:path");
const [app, dest, etc, systemd, home, port, origin, team, aud] = process.argv.slice(2);
function reject(reason) { console.error(reason); process.exit(2); }

if (home) {
  const validHost = host => host.length <= 253 && host.split(".").every(
    label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label)
  );
  const url = URL.canParse(origin) && new URL(origin);
  if (!url || url.protocol !== "https:" || url.origin !== origin || url.port === "0" ||
      !(url.hostname.startsWith("[") || validHost(url.hostname))) {
    reject("origin must be canonical https://<host>[:<port>] with no path or trailing slash");
  }
  if (!team.includes(".") || !validHost(team)) reject("invalid Access team domain");
  if (!/^[a-zA-Z0-9._-]+$/.test(aud)) reject("invalid Access audience tag");
  if (!/^[1-9][0-9]{0,4}$/.test(port) || Number(port) > 65535) reject("OMHER_WEB_PORT must be between 1 and 65535");
}

const roots = [app];
const inside = (a, b) => (a + "/").startsWith(b + "/");
for (const dir of [dest, etc, systemd]) {
  if (roots.some(other => inside(dir, other) || inside(other, dir)) || inside(home, dir)) {
    reject("install, config, systemd and source paths must be separate");
  }
  roots.push(dir);
  for (let p = dir, child; p !== "/"; child = p, p = path.dirname(p)) {
    const s = fs.lstatSync(p, { throwIfNoEntry: false });
    if (!s) continue;
    const stickyParent = child && (s.mode & 0o1000) && fs.existsSync(child);
    if (!s.isDirectory() || (s.uid !== 0 && s.uid !== process.geteuid()) || ((s.mode & 0o022) && !stickyParent)) {
      reject("unsafe install path or permissions: " + p);
    }
  }
}
NODE

CREATED_PARENT=0
CREATED_SYSTEMD=0
CREATED_ETC=0
if [ "$UNINSTALL" -eq 1 ]; then
  if [ ! -e "$DEST" ] && [ ! -e "$SYSTEMD_DIR/$WEB" ] && [ ! -L "$SYSTEMD_DIR/$WEB" ] &&
      [ ! -e "$SYSTEMD_DIR/$SERVICE" ] && [ ! -L "$SYSTEMD_DIR/$SERVICE" ]; then
    echo "omher remote web: already uninstalled ($ENV kept)"
    exit 0
  fi
  [ -d "$ETC_DIR" ] && [ -d "$SYSTEMD_DIR" ] || die "Incomplete installation. Check the config and systemd paths."
else
  [ -e "$PARENT" ] || CREATED_PARENT=1
  [ -e "$SYSTEMD_DIR" ] || CREATED_SYSTEMD=1
  [ -e "$ETC_DIR" ] || CREATED_ETC=1
  mkdir -p "$PARENT" "$SYSTEMD_DIR"
  mkdir -p -m 0700 "$ETC_DIR"
fi
exec 7< "$PARENT" 8< "$ETC_DIR" 9< "$SYSTEMD_DIR"
flock -n 7 && flock -n 8 && flock -n 9 || die "Cannot lock install paths. Check flock and concurrent installers."

PAYLOAD=
CONFIG=
UNITS=
PUBLISHING=0
SYSTEMD_ACTION=none
KEEP_OLD=0
ACTIVE=
ENABLED=

replace() {
  if [ -e "$1" ]; then
    if [ "$3" = tree ] || [ "$UNINSTALL" -eq 1 ]; then
      mv -T -- "$1" "$2/old.$3"
    else
      cp -p "$1" "$2/old.$3"
    fi
  fi
  if [ "$UNINSTALL" -eq 0 ]; then mv -T -- "$2/new/$3" "$1"; fi
}

restore() {
  if [ "$UNINSTALL" -eq 0 ]; then
    if [ -e "$2/new/$3" ]; then
      # A failed backup or rename left the live file untouched.
      if [ "$3" != tree ]; then return 0; fi
    elif [ "$3" = tree ] || [ ! -e "$2/old.$3" ]; then
      mv -T -- "$1" "$2/new/$3" || return 1
    fi
  fi
  if [ -e "$2/old.$3" ]; then mv -T -- "$2/old.$3" "$1"; fi
}

check_service_manager() {
  mgr_status=0
  mgr_state=$("$SYSTEMCTL" is-system-running 2>/dev/null) || mgr_status=$?
  # A degraded system may have unrelated failed units. Both of ours must
  # still pass the full readiness check. Never proceed during boot/shutdown.
  case "$mgr_state:$mgr_status" in
    running:0|degraded:1) return 0 ;;
    *)
      die "systemd service manager is not active (state: ${mgr_state:-unavailable}). No files were changed."
      ;;
  esac
}

verify_unit_runtime() {
  unit=$1
  expected_user=$2
  if ! systemctl is-active --quiet "$unit"; then
    echo "$unit is not active" >&2
    return 1
  fi
  if ! sub_state=$(systemctl show -p SubState --value "$unit") || [ "$sub_state" != running ]; then
    echo "$unit is not running (SubState=${sub_state:-unknown}). Check: systemctl status $unit" >&2
    return 1
  fi
  main_pid=$(systemctl show -p MainPID --value "$unit") || main_pid=
  case "$main_pid" in
    ""|0*|*[!0-9]*)
      echo "$unit does not have an active main process (MainPID=${main_pid:-missing}). Check: systemctl status $unit" >&2
      return 1 ;;
  esac
  if ! unit_result=$(systemctl show -p Result --value "$unit") || [ "$unit_result" != success ]; then
    echo "$unit reported failure result (${unit_result:-unknown}). Check: systemctl status $unit" >&2
    return 1
  fi
  # Verify the kernel's process owner, not just the unit file. ps pads
  # numeric values on the left; don't join multiple values into a UID.
  actual_uid=$(ps -o uid= -p "$main_pid") || actual_uid=
  actual_uid=${actual_uid#"${actual_uid%%[! ]*}"}
  if [ -z "$actual_uid" ] || [ "$actual_uid" != "$3" ]; then
    echo "$unit is not running as $expected_user (process owner uid ${actual_uid:-unknown}). Check: systemctl status $unit" >&2
    return 1
  fi
  LAST_MAIN_PID=$main_pid
}

# The web server binds 127.0.0.1:$PORT itself; an active unit is not yet a reachable page.
check_listening() {
  # Rollback may have restored a different port. Never source the env file.
  listen_port=$(awk -F= '/^OMHER_WEB_PORT=/{print $2}' "$ENV") || return 1
  case "$listen_port" in ""|*[!0-9]*) return 1 ;; esac
  tries=15
  while :; do
    if listeners=$(ss -Hltnp "sport = :$listen_port") &&
        printf '%s\n' "$listeners" | awk -v addr="127.0.0.1:$listen_port" -v pid="pid=$1," '
          $1 == "LISTEN" && $4 == addr && index($0, pid) { found=1 }
          END { exit !found }'; then
      return 0
    fi
    tries=$((tries - 1))
    if [ "$tries" -le 0 ]; then
      echo "$WEB is running but not listening on 127.0.0.1:$listen_port. Check: journalctl -u $WEB" >&2
      return 1
    fi
    sleep 1 || return 1
  done
}

check_started() {
  expected_user=$1
  shift
  [ "$#" -gt 0 ] || return 0
  WEB_PID=""
  app_pid=""
  if [ -n "$expected_user" ]; then
    check_uid=$UID_NUMBER
  else
    # Restore exactly the previously active subset, using its restored owner.
    for unit do
      unit_user=$(awk -F= '/^User=/{print $2}' "$SYSTEMD_DIR/$unit") || return 1
      valid_name "$unit_user" || return 1
      [ -z "$expected_user" ] || [ "$expected_user" = "$unit_user" ] || return 1
      expected_user=$unit_user
    done
    check_uid=$(id -u "$expected_user") || return 1
  fi
  for unit do
    if ! verify_unit_runtime "$unit" "$expected_user" "$check_uid"; then
      echo "$unit is not active after restart" >&2
      return 1
    fi
    if [ "$unit" = "$WEB" ]; then WEB_PID=$LAST_MAIN_PID; else app_pid=$LAST_MAIN_PID; fi
  done
  if [ "$WEB_PID" = "$app_pid" ]; then
    echo "web and app services must run as distinct active processes (MainPID=$WEB_PID)" >&2
    return 1
  fi
  # Even with no settle delay, recheck both processes after waiting for the
  # web socket. The app can exit while the web service is still binding.
  settle=${OMHER_INSTALL_SETTLE:-15}
  while :; do
    if [ "$settle" -gt 0 ]; then
      sleep 1 || return 1
      settle=$((settle - 1))
    fi
    if [ "$settle" -eq 0 ] && [ -n "$WEB_PID" ]; then
      check_listening "$WEB_PID" || return 1
    fi
    for unit do
      if ! restarts=$(systemctl show -p NRestarts --value "$unit") || [ -z "$restarts" ]; then
        echo "Could not verify restart count for $unit. Check: systemctl status $unit" >&2
        return 1
      fi
      if [ "$unit" = "$WEB" ]; then expected_pid=$WEB_PID; else expected_pid=$app_pid; fi
      if ! verify_unit_runtime "$unit" "$expected_user" "$check_uid" || [ "$restarts" != 0 ] || [ "$LAST_MAIN_PID" != "$expected_pid" ]; then
        echo "$unit stopped shortly after starting. Check: journalctl -u $unit" >&2
        return 1
      fi
    done
    [ "$settle" -gt 0 ] || break
  done
}

finish() {
  status=$?
  trap - EXIT
  trap '' HUP INT TERM
  if [ "$PUBLISHING" -eq 1 ]; then
    echo "OMHER installation failed. Restoring previous files." >&2
    failed=0
    if [ "$SYSTEMD_ACTION" = activate ]; then
      systemctl disable --now "$SERVICE" "$WEB" || failed=1
    fi
    restore "$SYSTEMD_DIR/$SERVICE" "$UNITS" "$SERVICE" || failed=1
    restore "$SYSTEMD_DIR/$WEB" "$UNITS" "$WEB" || failed=1
    restore "$DEST" "$PAYLOAD" tree || failed=1
    if [ "$UNINSTALL" -eq 0 ]; then restore "$ENV" "$CONFIG" remote.env || failed=1; fi
    if [ "$failed" -eq 0 ] && [ "$SYSTEMD_ACTION" != none ]; then
      systemctl daemon-reload || failed=1
    fi
    if [ "$failed" -eq 0 ] && { [ "$SYSTEMD_ACTION" = activate ] || [ "$SYSTEMD_ACTION" = disable ]; }; then
      for unit in $ENABLED; do
        systemctl enable "$unit" && systemctl is-enabled --quiet "$unit" || failed=1
      done
      for unit in $ACTIVE; do
        if [ "$failed" -ne 0 ]; then break; fi
        systemctl restart "$unit" || failed=1
      done
      if [ "$failed" -eq 0 ]; then
        check_started "" $ACTIVE || failed=1
      fi
    fi
    if [ "$failed" -ne 0 ]; then
      echo "Rollback incomplete. Check service state and backups in $PAYLOAD $UNITS $CONFIG" >&2
      exit 1
    fi
  elif [ "$KEEP_OLD" -eq 1 ]; then
    echo "Previous untracked installation saved in $PAYLOAD. Inspect this backup before removing it." >&2
    PAYLOAD=
  fi
  for directory in "$PAYLOAD" "$CONFIG" "$UNITS"; do
    if [ -n "$directory" ]; then rm -rf --one-file-system -- "$directory"; fi
  done
  if [ "$status" -ne 0 ] && [ "$PUBLISHING" -eq 0 ]; then
    [ "$CREATED_ETC" -eq 1 ] && rmdir "$ETC_DIR" 2>/dev/null || true
    [ "$CREATED_SYSTEMD" -eq 1 ] && rmdir "$SYSTEMD_DIR" 2>/dev/null || true
    [ "$CREATED_PARENT" -eq 1 ] && rmdir "$PARENT" 2>/dev/null || true
  fi
  exit "$status"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM

PAYLOAD=$(mktemp -d "$PARENT/.omher-install.XXXXXXXX")
UNITS=$(mktemp -d "$SYSTEMD_DIR/.omher-install.XXXXXXXX")
if [ "$UNINSTALL" -eq 0 ]; then
  CONFIG=$(mktemp -d "$ETC_DIR/.omher-install.XXXXXXXX")
  mkdir "$PAYLOAD/new" "$UNITS/new" "$CONFIG/new"
  (
    SYSTEMD_DIR="$UNITS/new"
    cat > "$SYSTEMD_DIR/omher-remote-web.service" <<EOF
[Unit]
Description=omher remote web server
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
Group=$RUN_GROUP
EnvironmentFile=$ENV
Environment="HOME=$RUN_HOME"
ExecStart="$NODE_BIN" "$DEST/remote/server.mjs"
Restart=on-failure
RestartSec=3s

[Install]
WantedBy=multi-user.target
EOF

    cat > "$SYSTEMD_DIR/omher-remote-app.service" <<EOF
[Unit]
Description=omher remote app
After=omher-remote-web.service
Wants=omher-remote-web.service

[Service]
User=$RUN_USER
Group=$RUN_GROUP
EnvironmentFile=$ENV
WorkingDirectory=$RUN_HOME
Environment="HOME=$RUN_HOME"
ExecStart=/bin/sh -c 'relay="ws://127.0.0.1:\$\${OMHER_WEB_PORT}/relay?token=\$\${OMHER_HOST_TOKEN}"; unset OMHER_PHONE_TOKEN OMHER_HOST_TOKEN OMHER_ACCESS_TEAM OMHER_ACCESS_AUD; OMHER_REMOTE_RELAY="\$\$relay" exec "\$1" -- "\$2" -a -s "-screen 0 1280x900x24" "\$3"' _ "$DBUS_BIN" "$XVFB_BIN" "$DEST/bin/omher"
KillMode=control-group
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=multi-user.target
EOF
  )
fi

prepare() {
  "$NODE_BIN" - "$APP" "$DEST" "$ENV" "$SYSTEMD_DIR" "$PAYLOAD" "$CONFIG" "$UNITS" "$PORT" "$ALLOW_RESTART" "$@" <<'NODE'
const fs = require("node:fs");
const path = require("node:path");
const { createHash, randomBytes } = require("node:crypto");
const [app, dest, envFile, units, payload, config, staging, port, allowRestart, phase, origin, team, aud] = process.argv.slice(2);
const services = ["omher-remote-web.service", "omher-remote-app.service"];
const marker = ".omher-install.sha256";
const stat = p => fs.lstatSync(p, { throwIfNoEntry: false });
function reject(reason) { console.error(reason); process.exit(2); }

const etc = path.dirname(envFile);
for (const [dir, fd] of [[path.dirname(dest), 7], [etc, 8], [units, 9]]) {
  const locked = fs.fstatSync(fd);
  const actual = fs.lstatSync(dir);
  if (!actual.isDirectory() || actual.dev !== locked.dev || actual.ino !== locked.ino || fs.realpathSync(dir) !== dir) {
    reject("install path changed while locked: " + dir);
  }
  if (dir === etc && (actual.uid !== process.geteuid() || (actual.mode & 0o777) !== 0o700)) {
    reject("config directory must be private (mode 0700)");
  }
}

function metadata(bytes) {
  try { return JSON.parse(bytes); }
  catch { reject("invalid package metadata"); }
}

function trustedFile(file) {
  const s = stat(file);
  if (!s?.isFile() || s.nlink !== 1 || s.uid !== process.geteuid() || (s.mode & 0o022) ||
      fs.realpathSync(file) !== file) reject("unsafe or missing installed file: " + file);
  return fs.readFileSync(file);
}

// Bind the exact installed tree and both units to the configured locations. remote.env is editable.
function fingerprint(root, serviceDir) {
  const hash = createHash("sha256").update(JSON.stringify([dest, envFile, units]));
  function visit(file, name) {
    const s = stat(file);
    if (!s) reject("incomplete installation: " + name);
    hash.update(JSON.stringify([name, s.mode, s.isFile() ? s.size : 0]));
    if (s.isDirectory()) {
      if (s.uid !== process.geteuid() || (s.mode & 0o022)) reject("unsafe installed directory: " + file);
      for (const child of fs.readdirSync(file).sort()) visit(file + "/" + child, name + "/" + child);
    } else {
      hash.update(trustedFile(file));
    }
  }
  for (const name of fs.readdirSync(root).sort()) {
    if (name !== marker) visit(root + "/" + name, name);
  }
  for (const name of services) visit(serviceDir + "/" + name, name);
  return hash.digest("hex") + "\n";
}

function installation() {
  const hasUnits = services.some(name => stat(units + "/" + name));
  if (!stat(dest) || !fs.readdirSync(dest).length) {
    if (!origin || hasUnits) reject("destination and existing service files do not match");
    return { kind: "new" };
  }
  const receipt = dest + "/" + marker;
  if (stat(receipt)) {
    const digest = fingerprint(dest, units);
    if (trustedFile(receipt).toString() !== digest) {
      reject("Installed files or paths changed. Check the destination and units before continuing.");
    }
    return { kind: "managed", digest };
  }

  // Releases predating the checksum used bin/omher. Never discard an untracked tree.
  if (!hasUnits) reject("refusing to replace an unknown installation");
  const pkg = metadata(trustedFile(dest + "/package.json"));
  if (pkg?.private !== true || !pkg.version) reject("unrecognized installed package");
  const binary = "omher";
  for (const file of ["bin/" + binary, "remote/server.mjs", "dist/index.html", "lib/omher/bridge/omher_bridge.py"]) {
    trustedFile(dest + "/" + file);
  }
  for (const [i, name] of services.entries()) {
    const unit = trustedFile(units + "/" + name);
    const lines = unit.toString().split("\n");
    const command = i ? "/bin/" + binary : "/remote/server.mjs";
    const description = i ? "omher remote app"
                          : "omher remote web server";
    if (!lines.includes("Description=" + description) ||
        !(lines.includes("EnvironmentFile=" + envFile) || lines.includes('EnvironmentFile="' + envFile + '"')) ||
        !lines.some(line => line.startsWith("ExecStart=") && line.endsWith('"' + dest + command + '"'))) {
      reject("existing service does not belong to this installation");
    }
    if (phase === "stage") fs.writeFileSync(payload + "/" + name, unit, { flag: "wx" });
  }
  return { kind: "legacy", digest: fingerprint(dest, units) };
}

function settings(kind, previous) {
  const kept = [];
  const values = new Map();
  const updates = {
    OMHER_WEB_ORIGIN: origin, OMHER_WEB_PORT: port, OMHER_DIST: dest + "/dist",
    OMHER_ACCESS_TEAM: team, OMHER_ACCESS_AUD: aud,
  };
  if (previous) {
    for (const line of previous.toString().split("\n")) {
      if (!line) continue;
      if (/^[#;]/.test(line) && !line.endsWith("\\")) { kept.push(line); continue; }
      const match = /^(OMHER_[A-Z0-9_]+)=([^"'\\\x00-\x1f\x7f]*)$/.exec(line);
      if (!match || values.has(match[1])) reject("invalid or duplicate setting in remote.env");
      const [, key, value] = match;
      if (key === "OMHER_ACCESS" && value.trim() === "off") reject("refusing disabled Access in remote.env");
      values.set(key, value);
      if (!Object.hasOwn(updates, key)) kept.push(line);
    }
  } else {
    if (kind !== "new") reject("existing installation is missing remote.env");
    for (const key of ["OMHER_PHONE_TOKEN", "OMHER_HOST_TOKEN"]) {
      const token = randomBytes(32).toString("hex");
      values.set(key, token);
      kept.push(key + "=" + token);
    }
  }
  const phone = values.get("OMHER_PHONE_TOKEN");
  const host = values.get("OMHER_HOST_TOKEN");
  const valid = value => value && /^[A-Za-z0-9._~-]+$/.test(value);
  if (!valid(phone) || !valid(host) || phone === host) reject("remote.env must contain two distinct URL-safe tokens");
  for (const [key, value] of Object.entries(updates)) kept.push(key + "=" + value);
  fs.writeFileSync(config + "/new/remote.env", kept.join("\n") + "\n", { mode: 0o600, flag: "wx" });
}

function stage() {
  const root = payload + "/new/tree";
  function source(file) {
    const p = app + "/" + file;
    if (!stat(p)?.isFile() || fs.realpathSync(p) !== p) reject("unsafe or missing bundle file: " + file);
    return p;
  }
  function copy(file, target = file, mode = 0o644) {
    const to = root + "/" + target;
    fs.mkdirSync(path.dirname(to), { recursive: true });
    fs.copyFileSync(source(file), to, fs.constants.COPYFILE_EXCL);
    // Node's copy keeps the source owner: an archive a regular account unpacked would install as that account's files.
    fs.chownSync(to, process.geteuid(), process.getegid());
    fs.chmodSync(to, mode);
  }
  function copyDist(dir) {
    if (!stat(app + "/" + dir)?.isDirectory()) reject("unsafe or missing page directory: " + dir);
    fs.mkdirSync(root + "/" + dir);
    for (const name of fs.readdirSync(app + "/" + dir, { withFileTypes: true })) {
      const file = dir + "/" + name.name;
      if (name.isDirectory()) copyDist(file);
      else copy(file);
    }
  }
  const pkg = metadata(fs.readFileSync(source("package.json")));
  const checkout = stat(app + "/src-tauri/tauri.conf.json");
  const productInfo = checkout ? metadata(fs.readFileSync(source("src-tauri/tauri.conf.json"))) : pkg;
  const product = productInfo?.productName ?? "omher";
  if (typeof pkg?.version !== "string" || !pkg.version) reject("missing package version");
  if (typeof product !== "string" || !/^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$/.test(product) || product.includes("..")) {
    reject("invalid productName");
  }
  const bin = "bin/omher";
  const binary = stat(app + "/" + bin) ? bin : "src-tauri/target/release/omher";
  const binPath = source(binary);
  if (!(fs.statSync(binPath).mode & 0o111)) reject("release binary must be executable");
  const header = Buffer.alloc(20);
  const fd = fs.openSync(binPath, "r");
  const bytesRead = fs.readSync(fd, header, 0, 20, 0);
  fs.closeSync(fd);
  if (bytesRead >= 4 && header.readUInt32BE(0) === 0x7f454c46) {
    const hostArch = process.arch;
    const expectedMachine = hostArch === "x64" ? 62 : hostArch === "arm64" ? 183 : 0;
    if (!expectedMachine) reject("unsupported Linux architecture: " + hostArch);
    if (bytesRead < 20 || header[4] !== 2 || header[5] !== 1 || ![2, 3].includes(header.readUInt16LE(16)) || header.readUInt16LE(18) !== expectedMachine) {
      reject("release binary architecture does not match this Linux " + hostArch + " host");
    }
  }
  copy(binary, bin, 0o755);
  for (const file of ["THIRD_PARTY_NOTICES.md"]) copy(file);
  if (stat(app + "/LICENSE")?.isFile()) copy("LICENSE");
  const bridge = stat(app + "/bridge/omher_bridge.py") ? "bridge/omher_bridge.py" : "lib/omher/bridge/omher_bridge.py";
  for (const name of new Set(["omher", product])) copy(bridge, "lib/" + name + "/bridge/omher_bridge.py");
  source("dist/index.html");
  source("dist/remote-host.html");
  source("dist/phone/phone.html");
  copyDist("dist");
  for (const name of ["server.mjs", "relay.mjs", "access.mjs", "push.mjs", "wire.js", "phone.js", "phone-allow.json"]) copy("remote/" + name);
  for (const name of ["manifest.webmanifest", "sw.js", "icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"]) {
    copy("remote/pwa/" + name);
  }
  fs.writeFileSync(root + "/package.json", JSON.stringify({ private: true, version: pkg.version }) + "\n");
  fs.writeFileSync(root + "/" + marker, fingerprint(root, staging + "/new"), { flag: "wx", mode: 0o600 });
}

const current = installation();
if (origin && current.kind !== "new" && allowRestart !== "1") {
  reject("Upgrade refused. Restarting web and app can interrupt chats and terminals. Re-run with --allow-restart when ready.");
}
const previous = stat(envFile) ? trustedFile(envFile) : null;
const state = JSON.stringify([current, previous && createHash("sha256").update(previous).digest("hex")]);
const snapshot = staging + "/snapshot";
if (phase === "stage") {
  fs.writeFileSync(snapshot, state, { flag: "wx", mode: 0o600 });
  if (origin) {
    settings(current.kind, previous);
    stage();
  }
  console.log(current.kind);
} else if (state !== fs.readFileSync(snapshot, "utf8")) {
  reject("Installation changed during preparation. Inspect the files and retry.");
}
NODE
}

KIND=$(prepare stage "$@")
if [ "$UNINSTALL" -eq 0 ] && [ "$KIND" != new ]; then
  previous_user=""
  for unit_file in "$SYSTEMD_DIR/$SERVICE" "$SYSTEMD_DIR/$WEB"; do
    [ -f "$unit_file" ] || continue
    unit_owner=$(awk -F= '/^User=/{print $2; exit}' "$unit_file")
    if [ -n "$unit_owner" ]; then
      if [ -n "$previous_user" ] && [ "$previous_user" != "$unit_owner" ]; then
        die "Existing web and app units have mismatched User accounts ($previous_user vs $unit_owner). Inspect systemd units before continuing."
      fi
      previous_user=$unit_owner
    fi
  done
  if [ -n "$previous_user" ] && [ "$previous_user" != "$RUN_USER" ]; then
    valid_name "$previous_user" || die "Check the previous service account and specify --user explicitly."
    if [ "$previous_user" = root ]; then
      die "The previous service ran as root. Pass --as-root explicitly to keep the existing service owner."
    fi
    die "Upgrade would change the service account from $previous_user to $RUN_USER. Pass --user $previous_user to keep your bots and sessions."
  fi
fi
# Check compatibility without creating a profile. Recheck under the same
# account immediately before building, with installer lock descriptors closed.
profile_phase() {
  runuser -u "$RUN_USER" -- /usr/bin/env -i HOME="$RUN_HOME" PATH=/usr/local/bin:/usr/bin:/bin PROFILE_PHASE="$1" \
    /bin/sh -eu 7<&- 8<&- 9<&- <<'PROFILES' || die "Check profiles as $RUN_USER, then retry the mobile installer."
cd "$HOME"
umask 077
export HERMES_HOME="$HOME/.hermes"
agent=$HERMES_HOME/hermes-agent
if [ ! -x "$agent/.hermes/bin/hermes" ] && [ ! -x "$agent/venv/bin/python" ] && [ ! -x "$agent/.venv/bin/python" ]; then
  echo "Install Hermes Agent under ~/.hermes and run hermes -p default setup." >&2
  exit 1
fi
if [ ! -s "$HERMES_HOME/config.yaml" ]; then
  echo "Run hermes -p default setup and configure a model before installing." >&2
  exit 1
fi
profile=$HERMES_HOME/profiles/omh-tui
# Match setup/inspect.mjs before trusting even an existing profile. Resolve
# each link before consuming '..'; realpath alone loses intermediate owners.
selection=$(python3 -ISB - <<'SELECT'
import json, os, re, stat
from pathlib import Path

home = Path.home()
uid = os.getuid()

def owned(path):
    info = path.lstat()
    if info.st_uid != uid:
        raise ValueError('foreign owner')
    return info

def tool(relative):
    current = home
    pending = relative.split('/')
    hops = 0
    while pending:
        part = pending.pop(0)
        if part == '..':
            if current == home:
                raise ValueError('outside home')
            current = current.parent
            continue
        current /= part
        info = owned(current)
        if stat.S_ISLNK(info.st_mode):
            hops += 1
            if hops > 8:
                raise ValueError('too many links')
            target = Path(os.readlink(current))
            if target.is_absolute():
                target = target.relative_to(home)
                current = home
            else:
                current = current.parent
            pending = list(target.parts) + pending
        elif not pending:
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('not a file')
            if info.st_size and info.st_mode & stat.S_IXUSR and os.access(current, os.X_OK):
                return current
        elif not stat.S_ISDIR(info.st_mode):
            raise ValueError('not a directory')

def select():
    if home.resolve() != home or not owned(home).st_mode & stat.S_IXUSR:
        raise ValueError('unsafe home')
    for candidate in ('.local/bin/omh', '.bun/bin/omh'):
        try:
            entry = tool(candidate)
        except FileNotFoundError:
            continue
        if entry:
            break
    else:
        raise ValueError('missing executable')
    if os.path.lexists(home / '.hermes/profiles/omh-tui'):
        return 'existing'
    python = entry.with_name('python')
    if entry.name == 'omh' and python.is_file() and os.access(python, os.X_OK):
        return 'venv:' + str(python)
    manifest = entry.parent.parent / 'package.json'
    if entry.parent.name != 'bin' or not stat.S_ISREG(owned(manifest).st_mode):
        raise ValueError('missing distribution')
    data = json.loads(manifest.read_text(encoding='utf-8'))
    version = data['version']
    wheel = data['omhDistribution']['wheelSha256']
    if (data['name'] != 'oh-my-hermes' or not re.fullmatch(r'\d+\.\d+\.\d+([-+][\w.+-]+)?', version)
            or not re.fullmatch(r'[0-9a-f]{64}', wheel)):
        raise ValueError('invalid distribution')
    site = home
    for part in ('.cache', 'oh-my-hermes', 'npm', f'{version}-{wheel}', 'site', 'omh'):
        site /= part
        if not stat.S_ISDIR(owned(site).st_mode):
            raise ValueError('invalid cache')
    return 'cache:' + str(site.parent)

try:
    print(select())
except (OSError, ValueError, KeyError, TypeError):
    raise SystemExit('Check the Oh My Hermes installation and cache in your home, or open omh once in a terminal to prepare omh-tui.')
SELECT
) || exit 1
if [ ! -d "$HERMES_HOME/plugins/omh" ]; then
  echo "Install Oh My Hermes (~/.local/bin/omh or ~/.bun/bin/omh) and run omh setup --scope user." >&2
  exit 1
fi
if [ ! -e "$profile" ] && [ ! -L "$profile" ]; then
  # Bare omh needs a terminal. Use its own profile builder, not a generic Hermes clone.
  case "$selection" in
    venv:*) set -- "${selection#venv:}" -IB ;;
    cache:*) export OMH_SITE="${selection#cache:}"; set -- python3 -ISB ;;
    *) exit 1 ;;
  esac
  "$@" - <<'PY' || {
import sys
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory

if 'OMH_SITE' in environ:
    sys.path.insert(0, environ['OMH_SITE'])
from omh.paths import default_omh_home
from omh.skin_pack import RUNTIME_OWN, effective_runtime
from omh.tui.own_runtime import build_tui_home, preflight_tui_home

root = Path.home() / ".hermes"
if effective_runtime(default_omh_home()) != RUNTIME_OWN:
    raise SystemExit("Shared OMH runtime selected. To opt into a separate profile, run omh theme runtime own.")
if preflight_tui_home(root):
    raise SystemExit("OMH refuses messaging settings under platforms: in ~/.hermes/config.yaml. Review them first.")
# The builder also cleans up legacy tui-home under its first argument. Never give it that store.
if environ["PROFILE_PHASE"] == "build":
    with TemporaryDirectory(dir=root) as scratch:
        build_tui_home(Path(scratch), root)
PY
    echo "Use a compatible Oh My Hermes installation or open omh once in a terminal to prepare omh-tui." >&2
    exit 1
  }
  if [ "$PROFILE_PHASE" = check ]; then exit 0; fi
fi
if [ ! -s "$profile/config.yaml" ] || [ ! -f "$profile/omh-tui-home.json" ]; then
  echo "Incomplete or unrecognized omh-tui profile. Back it up and inspect it with omh doctor." >&2
  exit 1
fi
PROFILES
}

# Uninstall keeps remote.env. Never provision again on reinstall or upgrade.
if [ "$KIND" = new ] && [ ! -e "$ENV" ]; then
  profile_phase check
  if [ ! -e "$RUN_HOME/.hermes/profiles/omh-tui" ] && [ ! -L "$RUN_HOME/.hermes/profiles/omh-tui" ]; then
    check_service_manager
    profile_phase build
  fi
fi
if [ "$UNINSTALL" -eq 0 ]; then
  check_service_manager
else
  SYSTEMCTL=$(command -v systemctl || true)
fi
if [ -n "$SYSTEMCTL" ] && [ "$KIND" != new ]; then
  for unit in "$WEB" "$SERVICE"; do
    if systemctl is-active --quiet "$unit"; then ACTIVE="${ACTIVE} $unit"; else
      [ "$?" -eq 3 ] || die "could not check running services"
    fi
    if systemctl is-enabled --quiet "$unit"; then ENABLED="${ENABLED} $unit"; else
      [ "$?" -eq 1 ] || die "could not check enabled services"
    fi
  done
fi

PUBLISHING=1
if [ "$UNINSTALL" -eq 1 ] && [ -n "$SYSTEMCTL" ]; then
  SYSTEMD_ACTION=disable
  systemctl disable --now "$SERVICE" "$WEB"
fi
prepare verify "$@"
if [ "$UNINSTALL" -eq 0 ]; then replace "$ENV" "$CONFIG" remote.env; fi
replace "$DEST" "$PAYLOAD" tree
replace "$SYSTEMD_DIR/$WEB" "$UNITS" "$WEB"
replace "$SYSTEMD_DIR/$SERVICE" "$UNITS" "$SERVICE"

if [ -n "$SYSTEMCTL" ]; then
  if [ "$UNINSTALL" -eq 0 ]; then SYSTEMD_ACTION=reload; fi
  systemctl daemon-reload
  if [ "$UNINSTALL" -eq 0 ]; then
    SYSTEMD_ACTION=activate
    systemctl enable "$WEB" "$SERVICE"
    for unit in "$WEB" "$SERVICE"; do
      systemctl is-enabled --quiet "$unit" || die "$unit is not enabled for automatic startup"
    done
    systemctl restart "$WEB"
    systemctl restart "$SERVICE"
    check_started "$RUN_USER" "$WEB" "$SERVICE"
  fi
elif [ "$UNINSTALL" -eq 0 ]; then
  echo "systemd service manager disappeared before activation." >&2
  exit 1
else
  echo "Could not find systemctl. Service units and files were removed; check running services manually." >&2
fi
if [ "$KIND" = legacy ]; then KEEP_OLD=1; fi
PUBLISHING=0

if [ "$UNINSTALL" -eq 1 ]; then
  echo "omher remote web: uninstalled ($DEST and systemd units removed; $ENV kept)"
else
  echo "omher remote web: installed as user $RUN_USER ($RUN_GROUP). Web server on 127.0.0.1:$PORT for $ORIGIN"
fi
