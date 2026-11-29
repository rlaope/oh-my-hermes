import { describe, expect, it } from "vitest";
import { ISSUE_URL, REPORT_URL_MAX, reportBody, reportLines, reportUrl, versionNumbers, type ReportLineId, type ReportSource } from "./report";

const ALL = new Set<ReportLineId>(["version", "system", "lang", "mode", "clis"]);

const plain: ReportSource = {
  version: "1.2.4",
  system: { os: "macOS", version: "15.6.1", arch: "aarch64" },
  lang: "ko",
  mode: "local",
  hermesVersion: "0.12.0",
  agents: [
    { id: "claude", path: "/usr/local/bin/claude" },
    { id: "codex", path: null },
    { id: "gemini", path: "/opt/bin/gemini", acp: {} },
  ],
};

/** Everything a page holds that must never reach a report, each a value no check lets through. */
const SECRETS = [
  "/Users/alice-private",
  "C:\\Users\\alice-private",
  "alice-private",
  "alice-macbook.local",
  "alice@example.com",
  "kami-private-bot",
  "sk-live-private-key",
  "private terminal text",
  "ERROR private log line",
  "alice-server.example.net",
];

describe("the report's lines", () => {
  it("name only the allow-listed facts, in fixed words", () => {
    expect(reportLines(plain).map((l) => l.text)).toEqual([
      "omher 1.2.4",
      "macOS 15.6.1 (aarch64)",
      "Display language: ko",
      "Runs: on this computer",
      "CLIs found: hermes 0.12.0, claude, gemini",
    ]);
    expect(reportLines({ ...plain, mode: "remote" }).find((l) => l.id === "mode")?.text).toBe("Runs: on a server");
  });

  it("a version keeps its numbers only: a local kernel name or a build tag is left out", () => {
    expect(versionNumbers("6.8.0-45-alice-laptop")).toBe("6.8.0");
    expect(versionNumbers("v1.2.4")).toBe("1.2.4");
    expect(versionNumbers("15.6 (24G84)")).toBe("15.6");
    expect(versionNumbers("1.2.3.4.5")).toBe("1.2.3.4");
    expect(versionNumbers("1234567")).toBeNull();
    expect(versionNumbers("alice 1.2")).toBeNull();
    expect(versionNumbers(42)).toBeNull();
  });

  it("a source full of private values gives none of them back, whatever field holds them", () => {
    const leaky = {
      version: `1.2.4 ${SECRETS[0]}`,
      system: { os: "macOS", version: `15.6 ${SECRETS[3]}`, arch: SECRETS[2], host: SECRETS[3], user: SECRETS[2] },
      lang: SECRETS[2],
      mode: SECRETS[9],
      host: SECRETS[9],
      hermesVersion: SECRETS[4],
      home: SECRETS[0],
      hermes: { home: SECRETS[1] },
      bots: [{ name: SECRETS[5], display_name: SECRETS[5] }],
      terminal: SECRETS[7],
      log: SECRETS[8],
      key: SECRETS[6],
      agents: [
        { id: "claude", path: SECRETS[0], label: SECRETS[5] },
        { id: SECRETS[5], path: "/x" },
        { id: "gemini", path: "/x", acp: { custom: true, label: SECRETS[5] } },
        { id: "custom-alice-private", path: "/x", acp: { custom: true } },
      ],
    } as unknown as ReportSource;
    const lines = reportLines(leaky);
    const body = reportBody(lines, new Set([...ALL, "trace"]), [`12:00:00.000 agent claude key 1B text`]);
    const url = reportUrl(body);
    for (const s of SECRETS) {
      expect(body).not.toContain(s);
      expect(decodeURIComponent(url)).not.toContain(s);
    }
    // what is left is exactly what passed its check
    expect(lines.map((l) => l.text)).toEqual(["omher 1.2.4", "macOS 15.6", "CLIs found: claude"]);
  });

  it("an unknown system, language or mode is left out, not guessed", () => {
    const lines = reportLines({ version: "x", system: { os: "Plan 9", version: "4" }, lang: "fr", mode: "cloud", agents: null });
    expect(lines).toEqual([]);
  });
});

describe("the body and the address", () => {
  it("holds only the ticked lines; unticking one takes it out of the address", () => {
    const lines = reportLines(plain);
    const all = reportBody(lines, ALL);
    expect(all).toContain("- omher 1.2.4");
    expect(all).toContain("- Display language: ko");
    const fewer = reportBody(lines, new Set<ReportLineId>(["version", "system", "mode", "clis"]));
    expect(fewer).not.toContain("Display language");
    expect(reportUrl(fewer)).not.toBe(reportUrl(all));
    expect(reportUrl(all).startsWith(`${ISSUE_URL}?title=omher%3A%20&body=`)).toBe(true);
    expect(reportUrl(all).endsWith("&labels=omher")).toBe(true);
    expect(decodeURIComponent(reportUrl(all).split("&body=")[1]!.split("&labels=")[0]!)).toBe(all);
  });

  it("with every environment line unticked the body has no Environment heading over nothing", () => {
    const lines = reportLines(plain);
    const none = reportBody(lines, new Set());
    expect(none).not.toContain("Environment");
    expect(none).toBe("**What happened:**\n\n");
    expect(reportBody(lines, new Set<ReportLineId>(["lang"]))).toContain("**Environment**");
    // the trace alone keeps its own heading
    const trace = reportBody(lines, new Set<ReportLineId>(["trace"]), ["12:00:00 shell shell key 1B enter"]);
    expect(trace).not.toContain("Environment");
    expect(trace).toContain("**Input trace**");
  });

  it("the trace goes in only when it is ticked", () => {
    const lines = reportLines(plain);
    const trace = ["12:00:00.000 agent claude key 1B text"];
    expect(reportBody(lines, ALL, trace)).not.toContain("Input trace");
    expect(reportBody(lines, new Set([...ALL, "trace"]), trace)).toContain("12:00:00.000 agent claude key 1B text");
  });

  it("a long trace is cut from its oldest lines to fit, says how many, and never makes a broken address", () => {
    const lines = reportLines(plain);
    const trace = Array.from({ length: 500 }, (_, i) => `12:00:${String(i % 60).padStart(2, "0")}.${String(i).padStart(3, "0")} agent claude key 1B text`);
    const body = reportBody(lines, new Set([...ALL, "trace"]), trace);
    const url = reportUrl(body);
    expect(url.length).toBeLessThanOrEqual(REPORT_URL_MAX);
    const cut = /\(older lines left out to fit the address: (\d+)\)/.exec(body);
    expect(cut).not.toBeNull();
    const n = Number(cut![1]);
    expect(body).toContain(trace[n]!);
    expect(body).not.toContain(trace[n - 1]!);
    expect(body).toContain(trace[499]!);
    // the fewest left out: one more line would not fit
    const more = reportBody(lines, new Set([...ALL, "trace"]), trace, REPORT_URL_MAX + 200);
    expect(reportUrl(more).length).toBeGreaterThan(url.length);
    // every escape is whole
    expect(() => decodeURIComponent(url)).not.toThrow();
    // the environment lines always stay
    expect(body).toContain("- omher 1.2.4");
  });

  it("a cap too small for anything leaves lines out from the end, never cuts one", () => {
    const lines = reportLines(plain);
    const body = reportBody(lines, ALL, [], reportUrl(reportBody([], new Set())).length + 40);
    expect(reportUrl(body).length).toBeLessThanOrEqual(reportUrl(reportBody([], new Set())).length + 40);
    for (const l of body.split("\n").filter((x) => x.startsWith("- "))) expect(lines.map((x) => `- ${x.text}`)).toContain(l);
  });
});
