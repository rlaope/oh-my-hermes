import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { t } from "../i18n";
import { type Assignment, activityLabel } from "../swarm/activity";
import { SidebarSearch, SwarmShortcut } from "./SidebarSearch";

const ticket: Assignment = {
  id: "A", title: "Check logs", bot: "lab:kami", role: "work", status: "running", run: "xyz", phase: "working",
};
const blocked: Assignment = {...ticket, id: "B", status: "blocked", phase: "blocked"};

function render(items: Assignment[], localDesktop = true) {
  return renderToStaticMarkup(<SidebarSearch items={items} current={false} open={vi.fn()} localDesktop={localDesktop}>
    <input type="search"/>
  </SidebarSearch>);
}

it("shares one search row with the idle shortcut, with no separate flex item or status", () => {
  const html = render([]);
  expect(html).toMatch(/^<div class="search"><input [^>]+\/><button .*data-testid="nav-swarm".*<\/button><\/div>$/);
  expect(html).toContain('aria-label="' + t("swarm.title") + '"');
  expect(html).not.toContain('role="status"');
  expect(render([ticket], false)).toBe('<div class="search"><input type="search"/></div>');
});

it("keeps live and blocked status in that same button and routes attention to the affected ticket", () => {
  const open = vi.fn();
  for (const items of [[], [ticket], [blocked, ticket]]) {
    const button = SwarmShortcut({items, current: true, open});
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
