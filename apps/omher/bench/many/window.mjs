// Many-terminals bench in the real app window (macOS): the debug Tauri app (WKWebView) on real PTYs, measured from
// outside with `ps`. The page drives the scenario itself (src/bench/windowBench.ts, in dev builds only, switched on by
// VITE_OMHER_BENCH); this script serves it, launches the app and samples every 500 ms the RSS and CPU time of:
//   app     - the omher process
//   webkit  - the WebKit XPC processes macOS starts for it (WebContent, Networking, GPU). Their parent is launchd, so
//             they are the com.apple.WebKit.* processes that appeared after the launch and that macOS holds the same
//             pid responsible for as the app (a binary started from a terminal is charged to that terminal's app, so
//             the app's own responsible pid is compared, not the app's pid)
//   shells  - the app's other descendants: the N shells and what they run (not the bridge stand-in)
// Phases (the page POSTs each to /__omher_bench): idle (after the bots load), opened, filled (after fill), bg (N-1
// hidden terminals print a status line every 100 ms), parked (after the park wait, thresholds shortened). Per phase:
// median RSS (MB) and CPU % from the CPU time the processes used in it (100 = one core).
//
// Isolation: the app runs with HOME set to a fresh scratch folder (an empty .zshrc, nothing of ~/.omher or ~/.hermes),
// OMHER_HERMES_PYTHON pointing at window-bridge.mjs (the e2e mock bridge instead of Hermes), and a binary built with
// the identifier `dev.ohmyhermes.omher.bench`, so its webview data is not the installed omher's.
//
// usage (apps/omher):
//   node bench/many/window.mjs --n 20 --mb 2 --secs 8 --runs 3 --label w20 [--port 5315] [--hold 5000] [--bin <omher>]
// Without --bin it builds the debug binary first (cargo, with TAURI_CONFIG setting the identifier and the dev URL).
import { spawn, spawnSync, execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { mkdirSync, mkdtempSync, writeFileSync, rmSync, copyFileSync, chmodSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import os from "node:os";

const here = dirname(fileURLToPath(import.meta.url));
const app = join(here, "..", "..");
const require = createRequire(join(app, "package.json"));
const argv = process.argv.slice(2);
const arg = (n, d) => {
  const i = argv.indexOf(`--${n}`);
  return i >= 0 && argv[i + 1] !== undefined ? argv[i + 1] : d;
};
const N = Number(arg("n", "20"));
const MB = Number(arg("mb", "2"));
const SECS = Number(arg("secs", "8"));
const RUNS = Number(arg("runs", "3"));
const HOLD = Number(arg("hold", "5000"));
const LABEL = arg("label", "window");
const CONTROL = argv.includes("--no-park");
const OBSERVE = Number(arg("observe", String(HOLD)));
const CYCLES = Number(arg("cycles", "1"));
const OUT = arg("out", join(here, "raw"));
if (!Number.isSafeInteger(CYCLES) || CYCLES < 1 || !Number.isSafeInteger(OBSERVE) || OBSERVE < 0) {
  throw new Error("--cycles must be a positive integer and --observe a non-negative duration in ms");
}
const PORT = Number(arg("port", "5315"));
const SCRATCH = process.env.TMPDIR || os.tmpdir();
const IDENT = "dev.ohmyhermes.omher.bench";

if (process.platform !== "darwin") throw new Error("window.mjs measures the macOS window only");

function build() {
  const target = process.env.CARGO_TARGET_DIR || join(app, "src-tauri", "target");
  const env = { ...process.env, TAURI_CONFIG: JSON.stringify({ identifier: IDENT, build: { devUrl: `http://127.0.0.1:${PORT}` } }) };
  const r = spawnSync("cargo", ["build", "--manifest-path", join(app, "src-tauri", "Cargo.toml")], { env, stdio: "inherit" });
  if (r.status !== 0) throw new Error("cargo build failed");
  // a copy: other builds in the same target folder replace debug/omher with their own dev URL
  const bin = join(SCRATCH, `omher-window-bench-${PORT}`);
  copyFileSync(join(target, "debug", "omher"), bin);
  chmodSync(bin, 0o755);
  return bin;
}

// ---- processes ----
const cpuSecs = (s) => {
  // [[dd-]hh:]mm:ss.cc
  const [d, rest] = s.includes("-") ? s.split("-") : ["0", s];
  return rest.split(":").reduce((a, p) => a * 60 + Number(p), 0) + Number(d) * 86400;
};
function psAll() {
  const out = execFileSync("ps", ["-axo", "pid=,ppid=,rss=,time=,comm="], { encoding: "utf8", maxBuffer: 1 << 24 });
  return out
    .trim()
    .split("\n")
    .map((l) => {
      const m = /^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(.*)$/.exec(l);
      return m && { pid: +m[1], ppid: +m[2], rss: +m[3], cpu: cpuSecs(m[4]), comm: m[5] };
    })
    .filter(Boolean);
}
// macOS keeps, for each XPC service, the pid of the app it works for: asked once per new WebKit pid (stdlib ctypes)
const responsible = new Map();
function responsibleFor(pids) {
  const ask = pids.filter((p) => !responsible.has(p));
  if (!ask.length) return;
  const py = `import ctypes,sys\nf=ctypes.CDLL('/usr/lib/libSystem.B.dylib').responsibility_get_pid_responsible_for_pid\nf.restype=ctypes.c_int;f.argtypes=[ctypes.c_int]\nprint(' '.join(str(f(int(p))) for p in sys.argv[1:]))`;
  const r = execFileSync("/usr/bin/python3", ["-c", py, ...ask.map(String)], { encoding: "utf8" }).trim().split(" ");
  ask.forEach((p, i) => responsible.set(p, Number(r[i])));
}
function sample(appPid, before) {
  const all = psAll();
  const kids = new Map();
  for (const p of all) (kids.get(p.ppid) ?? kids.set(p.ppid, []).get(p.ppid)).push(p);
  const groups = { app: [], webkit: [], shells: [], bridge: [] };
  const walk = (pid, group) => {
    for (const c of kids.get(pid) ?? []) {
      // the bridge stand-in is a node process (window-bridge.mjs and its mock): not part of what omher costs
      const g = group === "bridge" || /(^|\/)node$/.test(c.comm) ? "bridge" : "shells";
      groups[g].push(c);
      walk(c.pid, g);
    }
  };
  const me = all.find((p) => p.pid === appPid);
  if (!me) return null;
  groups.app.push(me);
  walk(appPid, "shells");
  const wk = all.filter((p) => /com\.apple\.WebKit\./.test(p.comm) && !before.has(p.pid));
  responsibleFor([appPid, ...wk.map((p) => p.pid)]);
  for (const p of wk) if (responsible.get(p.pid) === responsible.get(appPid)) groups.webkit.push(p);
  const sum = (l, k) => l.reduce((a, p) => a + p[k], 0);
  const r = { t: Date.now() };
  for (const [g, l] of Object.entries(groups)) r[g] = { rssMB: Math.round((sum(l, "rss") / 1024) * 10) / 10, cpuS: Math.round(sum(l, "cpu") * 100) / 100, procs: l.length };
  r.webkitNames = [...new Set(groups.webkit.map((p) => p.comm.split("/").pop()))];
  return r;
}

// ---- one run ----
async function run(k, bin, marks) {
  const home = mkdtempSync(join(SCRATCH, "omher-window-home-"));
  // no zsh first-run menu, a plain prompt, and no history file (shells closing would write it while it is removed)
  writeFileSync(join(home, ".zshrc"), "PS1='$ '\nunset HISTFILE\n");
  writeFileSync(join(home, ".zshenv"), "");
  marks.length = 0;
  const env = { ...process.env, HOME: home, SHELL: "/bin/zsh", ZDOTDIR: home, OMHER_HERMES_PYTHON: join(here, "window-bridge.mjs") };
  delete env.HERMES_HOME;
  const before = new Set(psAll().filter((p) => /com\.apple\.WebKit\./.test(p.comm)).map((p) => p.pid));
  const child = spawn(bin, [], { env, stdio: ["ignore", "ignore", "pipe"] });
  let errTail = "";
  child.stderr.setEncoding("utf8").on("data", (d) => (errTail = (errTail + d).slice(-4000)));
  const samples = [];
  const t0 = Date.now();
  const load = os.loadavg().map((x) => x.toFixed(1));
  try {
    while (!marks.some((m) => m.phase === "done" || m.phase === "error")) {
      if (child.exitCode !== null || child.signalCode !== null) throw new Error(`app exited ${child.exitCode ?? child.signalCode}: ${errTail.split("\n").slice(-15).join("\n")}`);
      if (Date.now() - t0 > 15 * 60_000 + CYCLES * (OBSERVE + Math.max(60_000, N * 3000))) throw new Error(`timed out; marks ${JSON.stringify(marks.map((m) => m.phase))}; stderr ${errTail.slice(-1500)}`);
      const s = sample(child.pid, before);
      if (s) samples.push(s);
      await new Promise((r) => setTimeout(r, 500));
    }
  } finally {
    child.kill("SIGTERM");
    await new Promise((r) => setTimeout(r, 1500));
    if (child.exitCode === null) child.kill("SIGKILL");
    rmSync(home, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
  }
  const err = marks.find((m) => m.phase === "error");
  if (err) throw new Error(`page: ${err.error}`);
  const at = (p) => marks.find((m) => m.phase === p)?.t;
  // quiet holds after a mark, and bg from its start to its end
  const windows = { idle: ["ready", "open-start"], opened: ["opened", "fill-start"], filled: ["filled", "bg-start"], bg: ["bg-start", "bg-end"], parked: ["parked", CYCLES > 1 ? "restore-1" : "done"] };
  if (CONTROL) {
    windows.control = ["control", "done"];
    delete windows.parked;
  } else {
    for (let i = 2; i <= CYCLES; i++) windows[`parked-${i}`] = [`parked-${i}`, i < CYCLES ? `restore-${i}` : "done"];
  }
  const phases = {};
  const med = (v) => (v.sort((a, b) => a - b), v[Math.floor(v.length / 2)]);
  for (const [name, [a, b]] of Object.entries(windows)) {
    const ta = at(a);
    const tb = at(b);
    if (!ta || !tb) continue;
    const in_ = samples.filter((s) => s.t >= ta && s.t <= tb);
    if (in_.length < 2) continue;
    const ph = { samples: in_.length };
    for (const g of ["app", "webkit", "shells"]) {
      ph[`${g}PeakMB`] = Math.max(...in_.map((s) => s[g].rssMB));
      ph[`${g}EndMB`] = in_.at(-1)[g].rssMB;
      ph[`${g}RssMB`] = med(in_.map((s) => s[g].rssMB));
      ph[`${g}Cpu`] = Math.round(((in_.at(-1)[g].cpuS - in_[0][g].cpuS) / ((in_.at(-1).t - in_[0].t) / 1000)) * 1000) / 10;
    }
    ph.totalRssMB = Math.round((ph.appRssMB + ph.webkitRssMB + ph.shellsRssMB) * 10) / 10;
    ph.uiRssMB = Math.round((ph.appRssMB + ph.webkitRssMB) * 10) / 10;
    ph.uiCpu = Math.round((ph.appCpu + ph.webkitCpu) * 10) / 10;
    phases[name] = ph;
  }
  const page = Object.fromEntries(marks.map((m) => [m.phase, m]));
  return { run: k, load, phases, page, webkitNames: [...new Set(samples.flatMap((s) => s.webkitNames))], samples };
}

async function main() {
  const bin = arg("bin", "") || build();
  const marks = [];
  const work = mkdtempSync(join(SCRATCH, "omher-window-work-"));
  process.env.VITE_OMHER_BENCH = `n=${N},mb=${MB},secs=${SECS},park=${CONTROL ? 0 : 1},hold=${HOLD},observe=${OBSERVE},cycles=${CYCLES},dir=${work}`;
  const { createServer } = require("vite");
  const vite = await createServer({
    root: app,
    configFile: join(app, "vite.config.ts"),
    server: { port: PORT, strictPort: true, host: "127.0.0.1", hmr: false, watch: null },
    plugins: [
      {
        name: "omher-window-bench",
        configureServer(server) {
          server.middlewares.use("/__omher_bench", (req, res) => {
            let b = "";
            req.on("data", (d) => (b += d));
            req.on("end", () => {
              try {
                const m = JSON.parse(b);
                marks.push(m);
                console.log("phase", m.phase, JSON.stringify({ ...m, opts: undefined, ua: undefined }));
              } catch {}
              res.end("ok");
            });
          });
        },
      },
    ],
  });
  await vite.listen();
  const out = [];
  const meta = {
    label: LABEL, n: N, mb: MB, secs: SECS, hold: HOLD, observe: OBSERVE, cycles: CYCLES, control: CONTROL,
    commit: execFileSync("git", ["rev-parse", "--short", "HEAD"], { cwd: app, encoding: "utf8" }).trim(),
    dirty: Boolean(execFileSync("git", ["status", "--porcelain", "--", "src", "src-tauri", "bench/many"], { cwd: app, encoding: "utf8" }).trim()),
    macos: execFileSync("sw_vers", ["-productVersion"], { encoding: "utf8" }).trim(),
    cpu: execFileSync("sysctl", ["-n", "machdep.cpu.brand_string"], { encoding: "utf8" }).trim(),
    memGB: Math.round(Number(execFileSync("sysctl", ["-n", "hw.memsize"], { encoding: "utf8" })) / 2 ** 30),
    measuredOn: "the debug Tauri app window (WKWebView), real PTYs, mock bridge; ps every 500 ms",
  };
  try {
    for (let k = 1; k <= RUNS; k++) {
      const r = await run(k, bin, marks);
      mkdirSync(OUT, { recursive: true });
      writeFileSync(join(OUT, `window-${LABEL}-r${k}.json`), JSON.stringify({ meta, ...r }, null, 2));
      console.log(LABEL, `r${k}`, JSON.stringify({ load: r.load, phases: r.phases, webkit: r.webkitNames }));
      out.push(r);
    }
  } finally {
    await vite.close();
    rmSync(work, { recursive: true, force: true });
  }
  // median (min-max) over the runs, per phase and metric
  const summary = { ...meta, runs: out.length, loads: out.map((r) => r.load[0]), phases: {} };
  const mmm = (v) => (v.sort((a, b) => a - b), v.length ? { median: v[Math.floor(v.length / 2)], min: v[0], max: v.at(-1) } : undefined);
  for (const p of Object.keys(out[0].phases)) {
    const keys = Object.keys(out[0].phases[p] ?? {}).filter((x) => x !== "samples");
    summary.phases[p] = {};
    for (const key of keys) summary.phases[p][key] = mmm(out.map((r) => r.phases[p]?.[key]).filter((x) => typeof x === "number"));
  }
  const pageKeys = { filled: ["fillMs", "bufMB"], "bg-end": ["updates", "selHidden"], parked: ["parked", "parkMs", "bufParkMB", "snapMB"] };
  for (const [ph, keys] of Object.entries(pageKeys)) for (const key of keys) summary[key] = mmm(out.map((r) => r.page[ph]?.[key]).filter((x) => typeof x === "number"));
  summary.webkitNames = [...new Set(out.flatMap((r) => r.webkitNames))];
  writeFileSync(join(OUT, `window-${LABEL}-summary.json`), JSON.stringify(summary, null, 2));
  const f = (x) => (x ? `${x.median} (${x.min}-${x.max})` : "-");
  console.log("| phase | app+WebKit RSS MB | shells RSS MB | app+WebKit CPU % |");
  for (const [p, m] of Object.entries(summary.phases)) console.log(`| ${p} | ${f(m.uiRssMB)} | ${f(m.shellsRssMB)} | ${f(m.uiCpu)} |`);
  console.log("SUMMARY", JSON.stringify({ ...summary, phases: undefined }));
}
main().catch((e) => (console.error(e), process.exit(1)));
