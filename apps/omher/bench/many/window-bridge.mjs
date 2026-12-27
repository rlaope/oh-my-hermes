#!/usr/bin/env node
// Stand-in for Hermes' Python in a window bench (window.mjs points OMHER_HERMES_PYTHON here). The app runs it as
// `<python> <omher_bridge.py> --port 0 --app --token-stdin --exit-on-stdin-eof` with the token as the first line on stdin; this starts
// the e2e mock bridge on a free port with that token instead, prints the ready line the app waits for, and stops the
// mock when the app closes stdin.
// No Hermes home, no bots of the person's: the mock's own.
import { spawn } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const argv = process.argv.slice(2);
const firstLine = async () => {
  let text = "";
  for await (const chunk of process.stdin.iterator({ destroyOnReturn: false })) if ((text += chunk).includes("\n")) break;
  return text.split("\n")[0].trim();
};
const token = (argv.includes("--token-stdin") ? await firstLine() : "") || (argv.includes("--token") ? argv[argv.indexOf("--token") + 1] : "") || "dev";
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
