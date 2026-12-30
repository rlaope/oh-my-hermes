import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { afterEach } from "vitest";

const ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const INSTALLER = path.join(ROOT, "remote/install-service.sh");
const TEMP = fs.realpathSync(os.tmpdir());
const cleanup = [];

export function scratch(prefix) {
  const dir = fs.mkdtempSync(path.join(TEMP, prefix));
  cleanup.push(dir);
  return dir;
}

export function makeFakeBundle(layout = "bundle") {
  const dir = scratch("omher-bundle-");
  fs.mkdirSync(path.join(dir, "remote/pwa"), { recursive: true });
  fs.mkdirSync(path.join(dir, "dist"), { recursive: true });
  fs.copyFileSync(INSTALLER, path.join(dir, "remote/install-service.sh"));
  for (const file of ["LICENSE", "THIRD_PARTY_NOTICES.md"]) {
    fs.writeFileSync(path.join(dir, file), `Terms for ${file}\n`);
  }
  for (const f of ["server.mjs", "relay.mjs", "access.mjs", "push.mjs", "wire.js", "phone.js"]) {
    fs.writeFileSync(path.join(dir, "remote", f), `// ${f}\n`);
  }
  fs.writeFileSync(path.join(dir, "remote", "phone-allow.json"), fs.readFileSync(new URL("./phone-allow.json", import.meta.url)));
  for (const f of ["manifest.webmanifest", "sw.js", "icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"]) {
    fs.writeFileSync(path.join(dir, "remote/pwa", f), "x");
  }
  fs.writeFileSync(path.join(dir, "dist/index.html"), "<!doctype html><head></head><body></body>");
  fs.writeFileSync(path.join(dir, "dist/remote-host.html"), "<!doctype html><body></body>");
  fs.mkdirSync(path.join(dir, "dist/phone"));
  fs.writeFileSync(path.join(dir, "dist/phone/phone.html"), "<!doctype html><head></head><body></body>");
  fs.writeFileSync(path.join(dir, "package.json"), JSON.stringify({ name: "omher", version: "1.3.7" }) + "\n");
  if (layout === "bundle") {
    fs.mkdirSync(path.join(dir, "bin"), { recursive: true });
    fs.mkdirSync(path.join(dir, "lib/omher/bridge"), { recursive: true });
    fs.writeFileSync(path.join(dir, "bin/omher"), "#!/bin/sh\nexit 0\n", { mode: 0o755 });
    fs.writeFileSync(path.join(dir, "lib/omher/bridge/omher_bridge.py"), "# bridge\n");
  } else {
    fs.mkdirSync(path.join(dir, "src-tauri/target/release"), { recursive: true });
    fs.mkdirSync(path.join(dir, "bridge"), { recursive: true });
    fs.writeFileSync(path.join(dir, "src-tauri/target/release/omher"), "#!/bin/sh\nexit 0\n", { mode: 0o755 });
    fs.writeFileSync(path.join(dir, "src-tauri/tauri.conf.json"), JSON.stringify({ productName: "omher" }) + "\n");
    fs.writeFileSync(path.join(dir, "bridge/omher_bridge.py"), "# bridge\n");
  }
  return dir;
}

export function profileHome() {
  const home = scratch("omher-home-");
  for (const dir of [".hermes/hermes-agent/venv/bin", ".hermes/plugins/omh", ".local/bin"]) {
    fs.mkdirSync(path.join(home, dir), { recursive: true });
  }
  for (const file of [".hermes/hermes-agent/venv/bin/python", ".local/bin/omh"]) {
    fs.writeFileSync(path.join(home, file), "#!/bin/sh\nexit 1\n", { mode: 0o755 });
  }
  fs.writeFileSync(path.join(home, ".hermes/config.yaml"), "model: local-test\n");
  return home;
}

function makeFakeBin(logFile, home, extraEnv = {}) {
  const bin = scratch("omher-bin-");
  const writeExec = (name, body) => fs.writeFileSync(path.join(bin, name), body, { mode: 0o755 });
  // The settle watch polls once a second. Record each requested pause instead of waiting it out, so the
  // recovery tests depend on the order of service states, never on how fast the host runs.
  const sleepLog = `${logFile}.sleep`;
  writeExec("sleep", `#!/bin/sh
echo "$*" >> "${sleepLog}"
[ "$*" = 1 ] || exit 1
# Advance *between* snapshots. is-active, SubState, MainPID and ps must
# all see the same first running process before simulating a delayed exit.
if [ "$SERVICE_STATE" ] && [ -f "${logFile}.armed" ] && [ ! -f "${logFile}.exited" ]; then
  rm "$SERVICE_STATE/$EXIT_AFTER_CHECK.active" || exit 1
  : > "${logFile}.exited"
fi
`);
  writeExec("id", `#!/bin/sh
case "$1:$2" in
  -gn:alice) echo alicegrp ;;
  -gn:bob) echo bobgrp ;;
  -gn:root|-gn:zero) echo root ;;
  -u:alice) echo 1000 ;;
  -u:bob) echo 1001 ;;
  -u:root|-u:zero) echo 0 ;;
  *) exit 1 ;;
esac
`);
  // Process owner of a fake MainPID: the unit's own User=, unless one check is told to see another account.
  writeExec("ps", `#!/bin/sh
[ "$1 $2 $3" = "-o uid= -p" ] || exit 1
case "$4" in
  4241) unit=omher-remote-web.service ;;
  4242|9999) unit=omher-remote-app.service ;;
  *) exit 1 ;;
esac
if [ "$unit" = "$OWNER_TARGET" ] && [ ! -e "${logFile}.owner" ]; then
  : > "${logFile}.owner"
  echo "  \${OWNER_UID-1001}"
  exit 0
fi
while IFS= read -r line; do
  case "$line" in
    User=alice) echo "  1000"; exit 0 ;;
    User=bob) echo "  1001"; exit 0 ;;
    User=root) echo "  0"; exit 0 ;;
  esac
done < "$OMHER_INSTALL_SYSTEMD/$unit"
exit 1
`);
  writeExec("ss", `#!/bin/sh
echo "ss $*" >> "${logFile}.listen"
[ "$#" = 2 ] && [ "$1" = -Hltnp ] || exit 1
port=\${2#sport = :}
if [ "\${WEB_LISTEN_AFTER-0}" -gt 0 ]; then
  seen=$(wc -l < "${logFile}.listen")
  [ "$seen" -gt "$WEB_LISTEN_AFTER" ] || exit 0
fi
case "\${WEB_LISTENER-web}" in
  web) echo "LISTEN 0 511 127.0.0.1:$port 0.0.0.0:* users:((\\"node\\",pid=4241,fd=20))" ;;
  other) echo "LISTEN 0 511 127.0.0.1:$port 0.0.0.0:* users:((\\"python3\\",pid=7777,fd=3))" ;;
  public) echo "LISTEN 0 511 0.0.0.0:$port 0.0.0.0:* users:((\\"node\\",pid=4241,fd=20))" ;;
  suffix) echo "LISTEN 0 511 1127.0.0.1:$port 0.0.0.0:* users:((\\"node\\",pid=4241,fd=20))" ;;
esac
`);
  writeExec("getent", `#!/bin/sh
[ "$1" = passwd ] || exit 2
case "$2" in
  alice) echo "alice:x:\${ACCOUNT_UID-1000}:1000::${home}:/bin/bash" ;;
  bob) echo "bob:x:1001:1001::${home}:/bin/bash" ;;
  root|zero) echo "$2:x:0:0::${home}:/bin/bash" ;;
  *) exit 2 ;;
esac
`);
  writeExec("runuser", `#!/bin/sh
[ "$1" = -u ] && [ "$2" = "$TEST_ACCOUNT" ] && [ "$3" = -- ] || exit 1
shift 3
exec "$@"
`);
  if (!extraEnv.NO_SYSTEMCTL) {
    writeExec("systemctl", `#!/bin/sh
echo "$*" >> "${logFile}"
if [ "$*" = "$FAIL_ONCE" ] && [ ! -e "${logFile}.failed" ]; then
  touch "${logFile}.failed"
  exit 1
fi
if [ "$1" = is-system-running ]; then
  state="\${SYSTEMD_STATE-running}"
  [ -n "$state" ] && echo "$state"
  if [ "$SYSTEMD_STATUS" ]; then exit "$SYSTEMD_STATUS"; fi
  case "$state" in
    running) exit 0 ;;
    *) exit 1 ;;
  esac
fi
if [ "$1" = is-active ] && [ "$EDIT_DURING_UPGRADE" ]; then
  echo changed > "$EDIT_DURING_UPGRADE"
fi
if [ "$1" = show ]; then
  prop="$3"
  unit="$5"
  case "$prop" in
    NRestarts)
      if [ "$unit" = omher-remote-app.service ] && [ ! -e "${logFile}.count" ]; then
        : > "${logFile}.count"
        echo "\${APP_RESTART_COUNT-0}"
      else echo 0; fi
      exit 0 ;;
    SubState)
      if [ "$unit" = "$UNIT_SUBSTATE_TARGET" ] && [ ! -e "${logFile}.substate" ]; then
        touch "${logFile}.substate"
        echo "\${UNIT_SUBSTATE_OVERRIDE-dead}"
      elif [ "$SERVICE_STATE" ] && [ ! -f "$SERVICE_STATE/$unit.active" ]; then
        echo "dead"
      else
        echo "running"
      fi
      exit 0 ;;
    MainPID)
      if [ "$unit" = "$UNIT_PID_TARGET" ] && [ ! -e "${logFile}.pid" ]; then
        touch "${logFile}.pid"
        echo "\${UNIT_MAIN_PID_OVERRIDE-0}"
      elif [ "$unit" = "$UNIT_PID_CHANGE_TARGET" ] && [ -e "${logFile}.pid_seen" ] && [ ! -e "${logFile}.pid_changed" ]; then
        touch "${logFile}.pid_changed"
        echo "9999"
      elif [ "$SERVICE_STATE" ] && [ ! -f "$SERVICE_STATE/$unit.active" ]; then
        echo "0"
      else
        [ "$unit" = "$UNIT_PID_CHANGE_TARGET" ] && touch "${logFile}.pid_seen"
        if [ "$unit" = omher-remote-web.service ]; then echo "4241"; else echo "4242"; fi
      fi
      exit 0 ;;
    Result)
      if [ "$unit" = "$UNIT_RESULT_TARGET" ] && [ ! -e "${logFile}.result" ]; then
        touch "${logFile}.result"
        echo "\${UNIT_RESULT_OVERRIDE-exit-code}"
      else
        echo "success"
      fi
      exit 0 ;;
  esac
fi
if [ "$SERVICE_STATE" ]; then
  case "$1" in
    enable) shift; for unit in "$@"; do : > "$SERVICE_STATE/$unit.enabled"; done ;;
    disable) shift 2; for unit in "$@"; do rm -f "$SERVICE_STATE/$unit.enabled" "$SERVICE_STATE/$unit.active"; done ;;
    is-enabled) test -f "$SERVICE_STATE/$3.enabled" ;;
    is-active) test -f "$SERVICE_STATE/$3.active" || exit 3 ;;
    restart)
      while IFS= read -r line; do
        case "$line" in OMHER_WEB_ORIGIN=*) echo "$line"; break ;; esac
      done < "$OMHER_INSTALL_ETC/remote.env" > "$SERVICE_STATE/$2.active" || exit 1
      if [ "$2" = "$EXIT_AFTER_CHECK" ]; then : > "${logFile}.armed"; fi
      if [ "$2" = "$EXIT_AFTER_START" ] && [ ! -e "${logFile}.exited" ]; then
        touch "${logFile}.exited"
        rm "$SERVICE_STATE/$2.active"
      fi ;;
  esac
fi
`);
  }
  writeExec("xvfb-run", "#!/bin/sh\nexit 0\n");
  writeExec("dbus-run-session", "#!/bin/sh\nexit 0\n");
  writeExec("hermes", "#!/bin/sh\nexit 0\n");
  return { bin, sleepLog };
}

export function runInstaller(bundleDir, args, extraEnv = {}) {
  const sysLog = path.join(scratch("omher-log-"), "systemctl.log");
  const home = extraEnv.TEST_HOME ?? profileHome();
  if (!home.startsWith(TEMP + path.sep) || fs.realpathSync(home) !== home) throw Error("unsafe service home");
  if (!extraEnv.TEST_HOME) {
    const profile = path.join(home, ".hermes/profiles/omh-tui");
    fs.mkdirSync(profile, { recursive: true });
    fs.writeFileSync(path.join(profile, "config.yaml"), "model: existing\n");
    fs.writeFileSync(path.join(profile, "omh-tui-home.json"), "{}");
  }
  const { bin: fakeBin, sleepLog } = makeFakeBin(sysLog, home, extraEnv);
  if (extraEnv.NO_SYSTEMCTL) {
    // Provide all standard commands except systemctl so host /usr/bin/systemctl cannot leak in.
    for (const cmd of ["awk", "cat", "chmod", "cp", "dirname", "env", "flock", "grep", "ln", "mkdir", "mktemp", "mv", "printf", "readlink", "rm", "sh", "test", "touch"]) {
      const target = [`/usr/bin/${cmd}`, `/bin/${cmd}`].find(p => fs.existsSync(p));
      if (target && !fs.existsSync(path.join(fakeBin, cmd))) {
        fs.symlinkSync(target, path.join(fakeBin, cmd));
      }
    }
    if (!fs.existsSync(path.join(fakeBin, "node"))) fs.symlinkSync(process.execPath, path.join(fakeBin, "node"));
  }
  const base = scratch("omher-install-");
  const dest = extraEnv.OMHER_INSTALL_DEST ?? path.join(base, "dest");
  const etcDir = extraEnv.OMHER_INSTALL_ETC ?? path.join(base, "etc");
  const systemdDir = extraEnv.OMHER_INSTALL_SYSTEMD ?? path.join(base, "systemd");
  const inTemp = dir => dir.startsWith(TEMP + path.sep) && path.normalize(dir) === dir;
  if (!inTemp(etcDir) || !inTemp(systemdDir)) throw Error("unsafe installer test fixture");
  if (!inTemp(dest)) {
    if (args.join(" ") !== "--uninstall invalid") throw Error("unsafe installer test fixture");
    for (const command of ["rm", "mv", "install", "mkdir", "chmod", "cp"]) {
      fs.writeFileSync(path.join(fakeBin, command), "#!/bin/sh\nexit 99\n", { mode: 0o755 });
    }
  } else if (extraEnv.REQUIRE_LIVE_FILES || extraEnv.FAIL_RESTORE) {
    fs.writeFileSync(path.join(fakeBin, "mv"), `#!/bin/sh
for target do :; done
if [ "$FAIL_RESTORE" ] && [ -e "${sysLog}.failed" ] && [ "$target" = "$OMHER_INSTALL_SYSTEMD/omher-remote-app.service" ]; then
  exit 1
fi
case "$target" in
  "$OMHER_INSTALL_ETC/remote.env"|"$OMHER_INSTALL_SYSTEMD/"*.service)
    test -f "$target" || { echo "live file disappeared before replacement" >&2; exit 1; } ;;
esac
exec /bin/mv "$@"
`, { mode: 0o755 });
  }
  const env = {
    HOME: home,
    TMPDIR: TEMP,
    PATH: extraEnv.NO_SYSTEMCTL ? fakeBin : `${fakeBin}:${path.dirname(process.execPath)}:/usr/bin:/bin`,
    TEST_ACCOUNT: args.includes("--as-root") ? "root" : "alice",
    OMHER_INSTALL_DEST: dest,
    OMHER_INSTALL_ETC: etcDir,
    OMHER_INSTALL_SYSTEMD: systemdDir,
    // The post-start watch sleeps; only the test that exercises it turns it on.
    OMHER_INSTALL_SETTLE: "0",
    ...extraEnv,
  };
  const res = spawnSync("sh", [path.join(bundleDir, "remote/install-service.sh"), ...args], {
    env,
    encoding: "utf8",
  });
  return { res, dest, etcDir, systemdDir, sysLog, sleepLog, home };
}

export const installArgs = ["--user", "alice", "https://omher.example.org", "team.cloudflareaccess.com", "aud-123"];

afterEach(async () => {
  while (cleanup.length) await fs.promises.rm(cleanup.pop(), { recursive: true, force: true });
});
