import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { t } from "../../i18n";
import type { Chat } from "../../state/store";
import { parseCommands, workflowMenu } from "./commands";
import { PersistentLine, persistentCandidate, persistentPoll } from "./PersistentLine";

describe("foreground Persistent Mode", () => {
  const waiting = { handled: true, state: "waiting" as const, ticket: "turn-1" };
  it("shows only installed workflow shortcuts and preserves host commands", () => {
    const native = parseCommands([{ name: "goal", description: "Host goal" }]);
    expect(workflowMenu(native, [], "ko")).toBe(native);
    const skills = ["ulw-loop", "ulw-work", "dag-ulw"];
    const rows = workflowMenu(native, skills, "ko");
    expect(rows.map((c) => c.name)).toEqual(["agents", "dag", "persistent", "goal"]);
    expect(rows[1].description).toBe(t("cmp.workflowDag", undefined, "ko"));
    expect(rows[2].hint).toBe("start <goal>");
    const withHost = parseCommands([{ name: "agents", description: "Hermes dashboard" }]);
    expect(workflowMenu(withHost, ["ulw-work"], "en")).toBe(withHost);
  });

  it("keeps ordinary and mid-answer text on the synchronous send path", () => {
    for (const text of ["first question", "sent mid-answer", "결과 요약해서 남겨줘", "/status", "/goal do more", "What is persistent mode?", "use /ulw-loop", "/ulw-loop-example", "ulw loop"]) {
      expect(persistentCandidate(text)).toBe(false);
      expect(persistentCandidate(text, "paused")).toBe(false);
    }
    for (const state of ["armed", "active", "waiting"] as const) {
      expect(persistentCandidate("first question", state)).toBe(true);
      expect(persistentCandidate("/status", state)).toBe(false);
    }
  });

  it("leaves consent to the shared parser for explicit and multilingual candidates", () => {
    for (const text of ["persistent dag-ulw finish it", "Keep working until done",
      "Do not stop until all tests pass", "Fix it, don’t stop until it’s done.", "끝날 때까지 계속해", "알아서 끝까지 해줘",
      "버그 다 찾아서 고치고 검증까지 해줘", "最後まで続けてください", "请一直执行直到完成"]) {
      expect(persistentCandidate(text), text).toBe(false);
      expect(persistentCandidate(text, undefined, true), text).toBe(true);
    }
    for (const text of ["/persistent", "/Persistent stop", "/persistent background Verify our build", "/ulw-loop Check the release", "/ULW-LOOP pause"]) {
      expect(persistentCandidate(text), text).toBe(true);
    }
  });

  it("uses a ticket only in an idle chat with no newer user action", () => {
    expect(persistentPoll(waiting, {} as Chat, false)).toBe("tick");
    expect(persistentPoll({ ...waiting, ticket: undefined }, {} as Chat, false)).toBe("status");
    expect(persistentPoll(waiting, { turn: {} } as Chat, false)).toBe("status");
    expect(persistentPoll(waiting, {} as Chat, true)).toBe("pause");
    for (const chat of [{ stale: true }, { queue: ["q"] }, { pendingTurn: "p" }, { steering: "s" }, { bgWaiting: 1 }])
      expect(persistentPoll(waiting, chat as Chat, false)).toBe("pause");
  });

  it("shows controls for the actual state, with the bridge status as text", () => {
    const render = (state: "waiting" | "paused" | "done") => renderToStaticMarkup(
      <PersistentLine view={{ handled: true, state, line: "4/50 rounds" }} control={() => {}} dismiss={() => {}} />,
    );
    expect(render("waiting")).toContain("4/50 rounds");
    expect(render("waiting")).toContain(t("auto.pause"));
    expect(render("waiting")).toContain(t("cmp.stop"));
    expect(render("paused")).toContain(t("auto.resume"));
    expect(render("done")).not.toContain(t("auto.resume"));
    expect(render("done")).toContain(t("page.close"));
  });

  it("offers no Resume on a phone, only Stop", () => {
    const paused = () => renderToStaticMarkup(<PersistentLine view={{ handled: true, state: "paused", line: "Paused" }} control={() => {}} dismiss={() => {}} />);
    expect(paused()).toContain(t("auto.resume"));
    vi.stubGlobal("window", { __OMHER_RELAY__: "test" });
    try {
      expect(paused()).not.toContain(t("auto.resume"));
      expect(paused()).toContain(t("cmp.stop"));
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
