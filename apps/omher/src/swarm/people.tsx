import { t } from "../i18n";
import type { Bot } from "../lib/protocol";
import { AV, Avatar } from "../ui";

export const machine = (bot: Bot) => bot.host ? bot.host.label || bot.host.peer : t("swarm.local");
export const nameOf = (bots: Bot[], name: string) => bots.find(b => b.name === name)?.display_name || name;
export function caption(bots: Bot[], name: string) {
  const bot = bots.find(b => b.name === name);
  return bot ? (bot.display_name || bot.name) + " · " + machine(bot) : name;
}

export function Owner({ bots, name }: { bots: Bot[]; name: string }) {
  return <span className="sw-owner" title={name}>
    <Avatar bot={name} size={AV.sm}/><span>{caption(bots, name)}</span>
  </span>;
}

export function Faces({ bots, names, size }: { bots: Bot[]; names: string[]; size: number }) {
  return <span className="sw-faces">
    {names.map(name => <span key={name} title={caption(bots, name)}><Avatar bot={name} size={size}/></span>)}
  </span>;
}
