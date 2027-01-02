import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { t } from "../i18n";
import { Flow } from "./Flow";
import { SwarmPage } from "./SwarmPage";
import * as controller from "./useSwarm";
import { SwarmResult } from "./SwarmResult";
import type { SwarmRun, SwarmTicket } from "./types";

const work: SwarmTicket = { id:"t1", title:"Check totals", role:"work", status:"running",
  bot:"lead", depends:[], attempt:1, started:100 };
const review: SwarmTicket = { ...work, id:"review", role:"review", bot:"check", status:"pending", depends:["t1"] };
function render(tickets: SwarmTicket[], status: SwarmRun["status"], paused = false) {
  const run = { id:"r", goal:"Goal", updated:1, status, paused, tickets, messages:[], bots:["lead","check"] };
  return renderToStaticMarkup(<Flow run={run} bots={[]} pick={() => {}} show={() => {}} busy={false} mutate={async () => true}/>);
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("keeps the four stages in the same order from planning through completion", () => {
  vi.spyOn(Date, "now").mockReturnValue(112_000);
  const plan = render([{...work, role:"plan", id:"plan"}], "planning");
  const running = render([work, review], "working");
  const done = render([work, review].map(ticket => ({...ticket,status:"done"})), "done");
  for (const html of [plan, running, done]) {
    expect([...html.matchAll(/data-role="([^"]+)"/g)].map(m => m[1])).toEqual(["plan","work","review","synthesis"]);
  }
  expect(plan).not.toContain("aria-valuenow");
  expect(running).toContain('aria-valuenow="0" aria-valuemax="2"');
  expect(running.match(/class="sw-live"/g)).toHaveLength(1);
  expect(running).toContain(t("unit.s", { n: 12 }));
  expect(done).toContain('aria-valuenow="2" aria-valuemax="2"');
  expect(done).not.toContain("sw-live");
});

it("distinguishes paused, blocked and cancelled tickets in place without ticking", () => {
  for (const state of ["paused","blocked","cancelled"] as const) {
    const paused = state === "paused";
    const html = render([{...work, status: paused ? "running" : state}], paused ? "working" : state, paused);
    expect(html).toContain(`data-state="${state}"`);
    expect(html).toContain(t(`swarm.${state}`));
    expect(html).toContain('aria-valuenow="0"');
    expect(html).not.toContain("sw-live");
  }
});

it("offers one retry for everything a stopped run waits on, and none while another ticket still works", () => {
  const stuck = [{...work, status:"blocked" as const, error:"Wrong unit"}, {...work, id:"t2", status:"blocked" as const, error:"Wrong unit"}, review];
  const html = render(stuck, "blocked");
  expect(html).toContain(t("swarm.retryAll", {n: 2}));
  expect(html.split("Wrong unit")).toHaveLength(2);
  const mixed = render([stuck[0], {...work, id:"t2"}, review], "working");
  expect(mixed).toContain("Wrong unit");
  expect(mixed).not.toContain("swarm-retry-all");
});

it("names the work a ticket waits for instead of its ID", () => {
  expect(render([work, review], "working")).toContain(t("swarm.after", {names: work.title}));
  const many = ["a","b","c"].map(id => ({...work, id}));
  expect(render([...many, {...review, depends:["a","b","c"]}], "working")).toContain(t("swarm.afterCount", {n: 3}));
});

it("leads with the answer on completion and keeps the conversation beside it", () => {
  const run: SwarmRun = { id:"r", goal:"Can we ship?", updated:1, status:"working", tickets:[work],
    messages:[{text:"Check inventory."}], bots:["lead", "check"] };
  const state = vi.spyOn(controller, "useSwarm");
  const page = () => {
    state.mockReturnValue({run, history:[run], loading:false, busy:false, readError:"", actionError:"",
      mutate: vi.fn(), open: vi.fn()});
    return renderToStaticMarkup(<SwarmPage/>).split('data-testid="swarm-panel"');
  };
  const [, talking] = page();
  expect(talking).toContain(t("swarm.scope"));
  expect(talking).toContain("swarm-input");
  run.status = "done";
  run.tickets = [{...work, status:"done"}];
  run.result = "Short by 200 units.";
  const [main, side] = page();
  expect(main).toContain(run.result);
  expect(main.indexOf(run.result)).toBeLessThan(main.indexOf(t("swarm.how")));
  expect(main).not.toContain("swarm-stop");
  expect(side).not.toContain("swarm-input");
  expect(side).toContain("Check inventory.");
});

it("asks for the goal first and holds Start until the goal and team are ready", () => {
  vi.spyOn(controller, "useSwarm").mockReturnValue({run:undefined, history:[], loading:false, busy:false, readError:"", actionError:"",
    mutate: vi.fn(), open: vi.fn()});
  const html = renderToStaticMarkup(<SwarmPage/>);
  expect(html.indexOf("swarm-input")).toBeLessThan(html.indexOf("swarm-sources"));
  expect(html.indexOf("swarm-sources")).toBeLessThan(html.indexOf("swarm-send"));
  expect(html).toMatch(/form="swarm-brief"[^>]*disabled=""/);
  expect(html).toContain(t("swarm.choose"));
  // Enter in the source search must not submit the goal.
  expect(html.indexOf("</form>")).toBeLessThan(html.indexOf("swarm-sources"));
  expect(html).not.toContain(t("swarm.scope"));
});

it("puts the conclusion ahead of the supporting evidence in older reports", () => {
  const answer = "The two orders total 4,800 units.";
  const evidence = "Seoul: 128 × 24 = 3,072 units.\n\nBusan: 96 × 18 = 1,728 units.";
  const html = renderToStaticMarkup(<SwarmResult text={answer + "\n\n" + evidence} final/>);
  expect(html.split(answer)).toHaveLength(2);
  expect(html.split("<details")[0]).toContain(answer);
  expect(html).toContain(`<details class="sw-more"><summary>${t("swarm.details")}</summary>`);
  expect(html.split("</summary>")[1]).toContain("Seoul:");
  expect(html.split("</summary>")[1]).toContain("Busan:");
});

it("keeps key facts beside the answer and preserves the longer report with its original code", () => {
  const text = "Short by 200 units.\r\n\r\n- **Seoul** 3,072\r\n- Busan 1,728\r\n- Total 4,800\r\n\r\n" +
    "Independent check\n\n```\n128 * 24\n\n\n96 * 18\n```\n\n![preview](https://example.org/photo.png)";
  const html = renderToStaticMarkup(<SwarmResult text={text} final/>);
  const [summary, extra] = html.split("<details");
  expect(summary).toContain("Short by 200 units.");
  expect(summary.match(/<li>/g)).toHaveLength(3);
  expect(summary).toContain("<strong>Seoul</strong>");
  expect(extra).toContain("Independent check");
  expect(extra).toContain("128 * 24\n\n\n96 * 18");
  expect(html).not.toContain("<img");
});

it("never folds a worker report or splits a structured answer across renderers", () => {
  const work = renderToStaticMarkup(<SwarmResult text={"Blocked.\n\nInput missing."} final={false}/>);
  expect(work).toContain("Input missing.");
  expect(work).not.toContain("<details");
  for (const text of ["# Report\n\nBody", "No. ".repeat(60) + "\n\nWhy", "A [link][l].\n\n[l]: /code", "Plain\nwrapped\n\nBody"]) {
    const html = renderToStaticMarkup(<SwarmResult text={text} final/>);
    expect(html).not.toContain("sw-answer");
    expect(html).not.toContain("<details");
  }
});

it("does not add an empty disclosure for short reports or partially show a long list", () => {
  const short = renderToStaticMarkup(<SwarmResult text={"We can ship.\n\n- Stock available"} final/>);
  expect(short).toContain("Stock available");
  expect(short).not.toContain("<details");
  const multi = renderToStaticMarkup(<SwarmResult text={"Checks complete.\n\n- One\n- Two\n- Three\n- Four"} final/>);
  expect(multi.split("<details")[0]).not.toContain("One");
  expect(multi.split("<details")[1].match(/<li>/g)).toHaveLength(4);
});

it("emphasizes a short conclusion but keeps caveats at reading size, including CJK and decimals", () => {
  for (const [answer, qualifier] of [
    ["No, stock is 200 units short.", "This uses the supplied box counts."],
    ["The price is $12.75.", "Tax is extra."],
    ["재고가 200개 부족합니다.", "입력한 수량만 확인했습니다."],
    ["在庫は200個不足しています。", "実在庫は未確認です。"],
  ]) {
    const html = renderToStaticMarkup(<SwarmResult text={answer + " " + qualifier + "\n\n- Stock 4,800"} final/>);
    expect(html).toContain(`<p class="sw-headline">${answer}</p>`);
    expect(html).toContain(`<p>${qualifier}</p>`);
    expect(html).not.toContain("<details");
    expect(html).toContain("<li>Stock 4,800</li>");
  }
});

it("avoids headline fragments for abbreviations, Markdown, long prose or missing sentence support", () => {
  for (const text of ["Dr. Kim reviewed it.", "The **stock** is low. Check again.", "a".repeat(106)]) {
    expect(renderToStaticMarkup(<SwarmResult text={text} final/>)).not.toContain("sw-headline");
  }
  vi.stubGlobal("Intl", Object.create(Intl, { Segmenter: { value: undefined } }));
  const html = renderToStaticMarkup(<SwarmResult text="Ready. Inventory may vary." final/>);
  expect(html).toContain("<p>Ready. Inventory may vary.</p>");
});
