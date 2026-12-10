import { afterEach, describe, expect, it } from "vitest";
import type { Automation, CronProofJob, CronProofProfile, CronProofRead } from "../lib/protocol";
import { setLang } from "../i18n";
import { statusOf } from "./Automations";
import {
  consumerHealthLabel,
  consumerHealthOf,
  findProofJob,
  nearestExec,
  notUsefulQuote,
  proofGap,
  reasonWords,
  WATCH_SOURCES,
  watchOf,
  watchSentence,
  whereOf,
  type WatchInfo,
} from "./watch";

const W: WatchInfo = {
  name: "og-outage",
  platform: "slack",
  channels: ["#og", "#ops"],
  what: "posts about an outage",
  interval: "every 5m",
  last_check: 1_800_000_000,
  last_alert: null,
  state: "ok",
  reason: null,
};
const job = (watch: WatchInfo | null, over: Partial<Automation> = {}): Automation =>
  ({
    bot: "kami", id: "w1", name: "og-outage", schedule: "every 5m", next_run_at: null, last_run_at: 1_800_000_000,
    last_status: "ok", enabled: true, paused: false, prompt: "", script: "channel_watch_og-outage.py", deliver: "bot-chat:kami",
    origin: null, created_at: null, last_error: null, repeat: { times: null, completed: 1 }, watch, ...over,
  }) as Automation;

afterEach(() => setLang("en"));

describe("channel watch rows", () => {
  it("reads the watch facts only from a collector job", () => {
    expect(watchOf(job(W))?.name).toBe("og-outage");
    expect(watchOf(job(null))).toBeNull();
    expect(whereOf(W)).toBe("Slack #og, #ops");
    expect(whereOf({ ...W, platform: null, channels: [] })).toBe("");
  });

  it("never shows a watch the bot can't read as done, even when the run itself said ok", () => {
    const bad = { ...W, state: "not_readable" as const, reason: { code: "not_in_channel", channel: "C0123" } };
    expect(statusOf(job(W))).toBe("ok");
    expect(statusOf(job(bad))).toBe("failed");
    expect(statusOf(job(bad, { paused: true }))).toBe("paused");
  });

  it("says why it can't read the channel, by the collector's reason", () => {
    const r = (code: string, channel: string | null = null) => reasonWords({ ...W, state: "not_readable", reason: { code, channel } });
    expect(r("not_in_channel", "C0123")).toContain("C0123");
    expect(r("missing_access")).toContain("#og, #ops");
    expect(r("invalid_auth")).toContain("Slack bot token was rejected");
    expect(r("missing_scope")).toContain("channels:history");
    expect(r("no_token")).toContain("No Slack bot token");
    expect(r("config")).toContain("settings file");
    expect(r("exit_1")).toBe(r("failed"));
    setLang("ko");
    expect(r("not_in_channel", "C0123")).toContain("C0123");
    expect(r("not_in_channel", "C0123")).not.toMatch(/[A-Za-z]{4,}/);
  });

  it("fills one sentence for the bot in each language", () => {
    const p = { platform: "discord" as const, channel: " #deploys ", what: "someone asks for a deploy.", minutes: 15 };
    expect(watchSentence(p)).toBe("Watch Discord #deploys and tell me first when a post is about: someone asks for a deploy. Check every 15 min.");
    setLang("ko");
    expect(watchSentence({ ...p, what: "배포 요청" })).toBe("Discord #deploys 채널을 지켜보다가 배포 요청 관련 글이 올라오면 나한테 먼저 알려 줘. 15분마다 확인해 줘.");
    for (const l of ["ja", "zh"] as const) {
      setLang(l);
      const s = watchSentence(p);
      expect(s).toContain("#deploys");
      expect(s).not.toContain("{");
    }
  });
});

describe("Not useful quote", () => {
  it("quotes the item verbatim: markdown marks, __init__ and backticks stay; only whitespace is collapsed", () => {
    expect(notUsefulQuote("og down: `__init__` failed in #og\n**see** the thread")).toBe(
      "og down: `__init__` failed in #og **see** the thread",
    );
  });
  it("caps a long item at 300 characters with an ellipsis", () => {
    const q = notUsefulQuote("x".repeat(400));
    expect(q).toHaveLength(300);
    expect(q.endsWith("…")).toBe(true);
  });
});

describe("10-source watch templates, 4-state health, and proof helpers", () => {
  it("supports all 10 sources and formats plain-language sentences without raw slots", () => {
    expect(WATCH_SOURCES).toHaveLength(10);
    for (const source of WATCH_SOURCES) {
      for (const l of ["en", "ko", "ja", "zh"] as const) {
        setLang(l);
        const s = watchSentence({ source, target: "my-target", what: "something changes", minutes: 15 });
        expect(s).toContain("my-target");
        expect(s).not.toContain("{");
      }
    }
  });

  it("maps 4-state consumer health from job, watch, and proof state", () => {
    const baseProof: CronProofJob = {
      id: "w1",
      name: "og-outage",
      enabled: true,
      schedule: "every 5m",
      deliver: "bot-chat:kami",
      monitor_script: "channel_watch_og-outage.py",
      health_state: "healthy_quiet",
      execution_state: "ok",
      delivery_state: "delivered",
      last_status: "ok",
      last_run_at: "",
      next_run_at: "",
      failure_streak: 0,
      last_error: "",
      last_delivery_error: "",
      paused_at: "",
      paused_reason: "",
      retry_pending: null,
      monitor_signal: null,
      executions: [],
      incidents: [],
    };
    expect(consumerHealthOf(job(W), baseProof)).toBe("healthy_quiet");
    expect(consumerHealthOf(job(W), { ...baseProof, health_state: "retrying_transient" })).toBe("retrying_transient");
    expect(consumerHealthOf(job(W), { ...baseProof, health_state: "needs_action" })).toBe("needs_action");
    expect(consumerHealthOf(job(W, { paused: true }), baseProof)).toBe("paused");
    expect(consumerHealthLabel("healthy_quiet")).toBe("Healthy & quiet");
    expect(consumerHealthLabel("retrying_transient")).toBe("Retrying transiently");
    expect(consumerHealthLabel("needs_action")).toBe("Needs your action");
    expect(consumerHealthLabel("paused")).toBe("Paused");
  });

  it("renders plain-language reasonWords for SWE, Google, and Obsidian watch codes", () => {
    const r = (code: string, extra: Partial<WatchInfo> = {}) =>
      reasonWords({
        ...W,
        family: "api_watch",
        platform: "github" as WatchInfo["platform"],
        channels: ["org/repo"],
        state: "not_readable",
        reason: { code, channel: "org/repo" },
        ...extra,
      });
    expect(r("token_rejected")).toContain("token");
    expect(r("bad_token")).toContain("token");
    expect(r("no_token")).toContain("token");
    expect(r("sign_in_expired")).toContain("Sign-in expired");
    expect(r("not_signed_in")).toContain("signed in");
    expect(r("forbidden")).toContain("Access was denied");
    expect(r("not_found")).toContain("org/repo");
    expect(r("vault_missing")).toContain("Obsidian vault");
    expect(r("folder_missing")).toContain("watched folder");
    expect(r("state_unreadable")).toContain("watch status file");
    expect(r("config")).toContain("settings file");
  });

  it("finds exact proof job by (bot, job_id) and nearest execution by timestamp", () => {
    const proof: CronProofRead = {
      omh: "ok",
      proof: {
        schema_version: "omh_cron_proof/v1",
        state: "ok",
        generated_at: "2026-01-01T00:00:00Z",
        truncated: false,
        proof_boundary: {
          read_only: true,
          local_ledger_only: true,
          missing_row_meaning: "no_recorded_execution",
          execution_separate_from_delivery: true,
        },
        counts: {
          profiles: 1,
          jobs: 1,
          healthy_quiet: 1,
          retrying_transient: 0,
          needs_action: 0,
          paused: 0,
          never_ran: 0,
          unreadable: 0,
          open_incidents: 0,
          pending_deliveries: 0,
        },
        profiles: [
          {
            profile: "kami",
            state: "ok",
            error: "",
            deliveries_present: true,
            deliveries_queue: { pending: 0, delivering: 0, failed: 0, unknown: 0 },
            jobs: [
              {
                id: "w1",
                name: "og-outage",
                enabled: true,
                schedule: "every 5m",
                deliver: "bot-chat:kami",
                monitor_script: "",
                health_state: "healthy_quiet",
                execution_state: "ok",
                delivery_state: "delivered",
                last_status: "ok",
                last_run_at: "",
                next_run_at: "",
                failure_streak: 0,
                last_error: "",
                last_delivery_error: "",
                paused_at: "",
                paused_reason: "",
                retry_pending: null,
                monitor_signal: null,
                executions: [
                  { id: "e1", status: "ok", started_at: "2026-01-01T00:00:00Z" },
                  { id: "e2", status: "error", started_at: "2026-01-01T00:10:00Z" },
                ],
                incidents: [],
              },
            ],
          },
        ],
      },
    };
    const found = findProofJob(proof, "kami", "w1");
    expect(found?.id).toBe("w1");
    expect(findProofJob(proof, "kami", "missing")).toBeNull();
    const near = nearestExec(found!.executions, Date.parse("2026-01-01T00:09:50Z") / 1000);
    expect(near?.id).toBe("e2");
  });

  it("a channel watch the bot can't read is never 'Healthy & quiet', whatever the proof says", () => {
    const unread: WatchInfo = { ...W, state: "not_readable", reason: { code: "not_in_channel", channel: "#og" } };
    const healthy = { id: "w1", health_state: "healthy_quiet" } as CronProofJob;
    expect(consumerHealthOf(job(unread), healthy)).toBe("needs_action");
    expect(consumerHealthOf(job(unread), { ...healthy, health_state: "never_ran" })).toBe("needs_action");
    expect(consumerHealthOf(job(unread, { paused: true }), healthy)).toBe("paused");
  });

  it("says 'no recorded execution' only when the bot's own ledger was read", () => {
    const read = (state: CronProofProfile["state"]): CronProofRead => ({
      omh: "ok",
      proof: {
        schema_version: "omh_cron_proof/v1", state: "ok", generated_at: "", truncated: false,
        proof_boundary: { read_only: true, local_ledger_only: true, missing_row_meaning: "", execution_separate_from_delivery: true },
        counts: { profiles: 1, jobs: 0, healthy_quiet: 0, retrying_transient: 0, needs_action: 0, paused: 0, never_ran: 0, unreadable: 0, open_incidents: 0, pending_deliveries: 0 },
        profiles: [{ profile: "kami", state, error: "", deliveries_present: false, deliveries_queue: { pending: 0, delivering: 0, failed: 0, unknown: 0 }, jobs: [] }],
      },
    });
    expect(proofGap(read("ok"), "kami")).toBe("noExec");
    expect(proofGap(read("no_ledger"), "kami")).toBe("noExec");
    for (const st of ["unreadable", "refused", "needs_hermes"] as const) expect(proofGap(read(st), "kami")).toBe("unavailable");
    // a bot this computer's proof does not list (a peer's `host:bot`, or past the profile cap)
    expect(proofGap(read("ok"), "vps:kami")).toBe("unavailable");
    expect(proofGap({ omh: "unavailable", proof: null }, "kami")).toBe("unavailable");
    expect(proofGap(null, "kami")).toBe("unavailable");
  });
});
