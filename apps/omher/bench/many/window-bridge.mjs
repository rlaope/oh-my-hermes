#!/usr/bin/env node
// Stand-in for Hermes' Python in a window bench (window.mjs points OMHER_HERMES_PYTHON here). The app runs it as
// `<python> <omher_bridge.py> --port 0 --app --exit-on-stdin-eof` with the token in `OMHER_BRIDGE_TOKEN`; this starts
// the e2e mock bridge on a free port with that token instead, prints the ready line the app waits for, and stops the
// mock when the app closes stdin.
// No Hermes home, no bots of the person's: the mock's own.
import { spawn } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const argv = process.argv.slice(2);
const token = process.env.OMHER_BRIDGE_TOKEN || (argv.includes("--token") ? argv[argv.indexOf("--token") + 1] : "") || "dev";
const mock = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "e2e", "mock-bridge.mjs");
const child = spawn(process.execPath, [mock, "--port", "0", "--token", token], { stdio: ["ignore", "pipe", "inherit"] });
let ready = false;
child.stdout.setEncoding("utf8").on("data", (d) => {
  const m = !ready && /MOCK_READY (\d+)/.exec(d);
  if (m) {
    ready = true;
    process.stdout.write(`OMHER_BRIDGE_READY {"port": ${m[1]}}\n`);
  }
});
const stop = () => (child.kill("SIGTERM"), setTimeout(() => process.exit(0), 300));
process.stdin.on("end", stop).resume();
process.on("SIGTERM", stop);
child.on("exit", () => process.exit(0));
