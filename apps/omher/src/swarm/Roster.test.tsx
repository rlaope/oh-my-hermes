import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { t } from "../i18n";
import type { Bot } from "../lib/protocol";
import { emptyTeam } from "./model";
import { Roster } from "./Roster";

const local: Bot = { name:"alpha", display_name:"Alpha", is_default:false, model:"claude-opus-5-6",
  provider:"anthropic", description:"", status:"online", running:false };
const peer: Bot = { ...local, name:"lab:alpha", host:{kind:"ssh", label:"Lab", peer:"lab", host:"first"} };
const offline: Bot = { ...local, name:"beta", display_name:"Beta", model:"other", provider:"local", status:"offline" };

function render(bots: Bot[], team = emptyTeam, missing: string[] = []) {
  return renderToStaticMarkup(<Roster bots={bots} team={team} missing={missing} change={() => {}}/>);
}

it("starts with no assignments, displays connected bots first and formats known model names", () => {
  const html = render([offline, local, peer]);
  expect(html).toContain(t("swarm.pickLead"));
  expect(html).not.toContain("<select");
  expect(html).not.toContain("swarm-role-");
  expect(html.match(/aria-pressed="false"/g)).toHaveLength(3);
  expect(html.indexOf("swarm-pick-lab:alpha")).toBeLessThan(html.indexOf("swarm-pick-beta"));
  expect(html).toContain("Opus 5.6");
  expect(html).toContain('data-mark="claude"');
  expect(html).not.toContain('data-mark="none"');
});

it("exposes role changes only for chosen members and preserves their position", () => {
  const team = {...emptyTeam, lead:peer.name};
  const html = render([offline, local, peer], team);
  expect(html).toContain(t("swarm.pickReviewer"));
  expect(html).toContain('data-testid="swarm-role-lab:alpha"');
  expect(html).not.toContain('data-testid="swarm-role-alpha"');
  expect(html.indexOf("swarm-pick-alpha")).toBeLessThan(html.indexOf("swarm-pick-lab:alpha"));
  expect(render([local, peer], {...team, reviewer:local.name})).toContain(t("swarm.pickWorkers"));
  const stale = render([local, peer], team, [peer.name]);
  expect(stale).not.toContain("swarm-role-lab:alpha");
  expect(stale).toContain(t("swarm.inactive"));
});

it("lists the bots kept in the sidebar first and says which seat the next click fills", () => {
  const html = renderToStaticMarkup(<Roster bots={[local, peer]} listed={[peer.name]} team={{...emptyTeam, lead:local.name}} missing={[]} change={() => {}}/>);
  expect(html.indexOf("swarm-pick-lab:alpha")).toBeLessThan(html.indexOf("swarm-pick-alpha"));
  expect(html.split("swarm-pick-lab:alpha")[1].split("swarm-pick-alpha")[0]).toContain(t("swarm.reviewer"));
});

it("keeps two peers distinguishable even when their visible bot and machine names match", () => {
  const duplicate = {...peer, name:"more:alpha", host:{...peer.host!, peer:"more", host:"second"}};
  const text = render([peer, duplicate]).replace(/<[^>]*>/g, "");
  expect(text).toContain("Lab · lab:alpha");
  expect(text).toContain("Lab · more:alpha");
});
