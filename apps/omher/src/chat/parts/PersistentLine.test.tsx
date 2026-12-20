import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { t } from "../../i18n";
import type { Chat } from "../../state/store";
import { PersistentLine, persistentPoll } from "./PersistentLine";

describe("foreground Persistent Mode", () => {
  const waiting = { handled: true, state: "waiting" as const, ticket: "turn-1" };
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
});
