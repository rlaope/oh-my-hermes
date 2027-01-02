import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { t } from "../i18n";
import { Board } from "./SwarmPage";
import type { SwarmRun, SwarmTicket } from "./types";

const work: SwarmTicket = { id:"t1", title:"Check totals", role:"work", status:"running",
  bot:"lead", depends:[], attempt:1, started:100 };
const review: SwarmTicket = { ...work, id:"review", role:"review", bot:"check", status:"pending", depends:["t1"] };
function render(tickets: SwarmTicket[], status: SwarmRun["status"], paused = false) {
  const run = { id:"r", goal:"Goal", updated:1, status, paused, tickets, messages:[], bots:["lead","check"] };
  return renderToStaticMarkup(<Board run={run} bots={[]} pick={() => {}}/>);
}

afterEach(() => vi.restoreAllMocks());

it("keeps all four lanes in the same order from planning through completion", () => {
  vi.spyOn(Date, "now").mockReturnValue(112_000);
  const plan = render([{...work, role:"plan", id:"plan"}], "planning");
  const running = render([work, review], "working");
  const done = render([work, review].map(ticket => ({...ticket,status:"done"})), "done");
  for (const html of [plan, running, done]) {
    expect([...html.matchAll(/data-column="([^"]+)"/g)].map(m => m[1])).toEqual(["pending","running","reviewing","done"]);
  }
  expect(plan).not.toContain("aria-valuenow");
  expect(running).toContain('aria-valuenow="0" aria-valuemax="2"');
  expect(running.match(/class="sw-live"/g)).toHaveLength(1);
  expect(running).toContain(t("unit.s", { n: 12 }));
  expect(done).toContain('aria-valuenow="2" aria-valuemax="2"');
  expect(done).not.toContain("sw-live");
});

it("distinguishes paused, blocked and cancelled cards without adding a lane or ticking", () => {
  for (const state of ["paused","blocked","cancelled"] as const) {
    const paused = state === "paused";
    const html = render([{...work, status: paused ? "running" : state}], paused ? "working" : state, paused);
    expect(html).toContain(`data-state="${state}"`);
    expect(html).toContain(t(`swarm.${state}`));
    expect(html).toContain('aria-valuenow="0"');
    expect(html).not.toContain("sw-live");
  }
});
