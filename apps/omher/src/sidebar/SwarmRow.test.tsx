import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { lang, setLang, t } from "../i18n";
import { type Assignment, activityLabel } from "../swarm/activity";
import { SwarmRow } from "./SwarmRow";

const ticket: Assignment = {
  id: "A", title: "Check logs", bot: "lab:kami", role: "work", status: "running", run: "xyz", phase: "working",
};
const blocked: Assignment = {...ticket, id: "B", status: "blocked", phase: "blocked"};

const render = (items: Assignment[]) => renderToStaticMarkup(<SwarmRow items={items} current={false} open={vi.fn()}/>);

it("is one named row with no status while nothing runs", () => {
  const html = render([]);
  expect(html).toMatch(/^<button [^>]*data-testid="nav-swarm".*<\/button>$/);
  expect(html).toContain('aria-label="' + t("swarm.title") + '"');
  expect(html).toContain(">" + t("swarm.title") + "</span>");
  expect(html).not.toContain('role="status"');
});

it("keeps live and blocked status in that same button and routes attention to the affected ticket", () => {
  const open = vi.fn();
  for (const items of [[], [ticket], [blocked, ticket]]) {
    const button = SwarmRow({items, current: true, open});
    const html = renderToStaticMarkup(button);
    expect(html).toContain('aria-current="page"');
    if (items.length) {
      expect(html).toContain('role="status"');
      expect(html).toContain(activityLabel(items[0]));
    }
    button.props.onClick();
  }
  expect(open.mock.calls).toEqual([[], ["xyz", undefined], ["xyz", "B"]]);
});

it("counts active tickets across swarms, including when one bot owns both", () => {
  const before = lang();
  try {
    for (const language of ["en", "ko", "ja", "zh"] as const) {
      setLang(language);
      const active = render([ticket, {...ticket, run: "another"}]);
      expect(active).toContain('role="status">' + t("swarm.activeCount", {n: 2}) + "</span>");
      const mixed = render([blocked, ticket]);
      expect(mixed).toContain('role="status">' + t("swarm.blocked") + "</span>");
      expect(mixed).toContain(t("swarm.activeOne"));
      expect(mixed).not.toContain(t("swarm.activeCount", {n: 2}));
      expect(render([blocked])).not.toContain(t("swarm.activeCount", {n: 0}));
    }
  } finally {
    setLang(before);
  }
});

it("keeps a single review distinct from active work", () => {
  const review = render([{...ticket, role: "review", phase: "reviewing"}]);
  expect(review).toContain('role="status">' + t("swarm.reviewing") + "</span>");
});
