// A bot's page › Where to reply (BOUNDARY rule 75 for the read, rule 23 for the terminal, rule 29 for Restart).
// - The routes: the host gateway's Slack and Discord routes (`gateway.profile_routes`, Hermes' multiplex routing) that
//   send a shared app's new messages to this bot, read-only through `bots.routes`, one line each: the place (channel
//   names from the bot's own sessions, labelled as names seen before, never a full channel list), which profile's app
//   receives them, and the other bots the same place routes to. Saved is not running: the page says a route applies
//   once the host gateway has restarted since it was saved, because no Hermes command reads the running gateway's routes.
// - The apps a route can go through: the Slack and Discord rows rule 43's read shows connected, per profile.
// - Assigning a channel here is not built: Hermes 0.23.5 has no command that adds or removes one route without
//   rewriting the whole list and no readback of the routes the gateway applies, and omher never edits Hermes' config by
//   hand. The page says so instead of offering a control that could clobber other routes.
// - Advanced: its own app. A separate visible @name needs its own platform app: Make the app (the platform's own page,
//   rule 22's external-link rule), Enter the token in the terminal (`hermes -p <bot> gateway setup`, rule 23; omher never
//   sees the token), Restart the bot (rule 29's Restart, which names every bot on that gateway before it runs).
import { useEffect, useState } from "react";
import type { Bot, BotRoute, BotRoutes, LinkPlaces } from "../lib/protocol";
import { useStore } from "../state/store";
import { listText, t } from "../i18n";
import { Spinner } from "../ui";
import { platformName } from "../platforms/platforms";
import { ConnectSteps } from "../platforms/PlatformSection";
import { withBridge } from "../addbot/bots";
import "./bots.css";

/** One place a route covers, in words: the channel (a name seen in the bot's sessions, else its id), narrowed to a
 *  thread or a person when the route says so, or the whole workspace/server when it names no channel. */
export function routePlace(r: BotRoute, places: LinkPlaces | null): string {
  const named = r.chat ? (places?.[r.platform as "slack" | "discord"]?.[r.chat] ?? null) : null;
  const chan = r.chat ? (named ?? t("wr.chan", { id: r.chat })) : t("wr.everywhere");
  const parts = [chan];
  if (r.thread) parts.push(t("wr.thread"));
  if (r.user) parts.push(t("wr.user"));
  return parts.join(" · ");
}

/** The apps on this computer a route can go through: each bot whose own Slack or Discord row rule 43 shows connected. */
export function connectedApps(read: ReturnType<typeof useStore>["platforms"], bots: readonly Bot[]): { platform: string; owner: string; display: string }[] {
  if (!read?.available) return [];
  const out: { platform: string; owner: string; display: string }[] = [];
  for (const b of bots) {
    if (b.host) continue;
    for (const p of read.bots[b.name]?.platforms ?? []) {
      if ((p.platform === "slack" || p.platform === "discord") && p.status === "connected") out.push({ platform: p.platform, owner: b.name, display: b.display_name });
    }
  }
  return out;
}

export function WhereToReply({ bot }: { bot: Bot }) {
  const s = useStore();
  const [read, setRead] = useState<BotRoutes | null | undefined>(undefined);
  const [places, setPlaces] = useState<LinkPlaces | null>(null);
  useEffect(() => {
    let live = true;
    setRead(undefined);
    withBridge((b) => b.request("bots.routes", { bot: bot.name })).then(
      (r) => live && setRead(r),
      () => live && setRead(null),
    );
    // channel names the bot already met (its own sessions, read-only): a name, never proof of access
    s.linkPlaces(bot.name).then(
      (p) => live && setPlaces(p),
      () => undefined,
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bot.name]);
  if (bot.host) return null;
  const owners = connectedApps(s.platforms, s.bots);
  const name = (n: string) => s.bots.find((b) => b.name === n)?.display_name ?? n;
  return (
    <>
      <div className="st-gh">{t("wr.title")}</div>
      <div className="st-grp bp-grp wr" data-testid="bp-where">
        {read === undefined ? (
          <Spinner size={12} label={t("id.loading")} />
        ) : read === null || read.state === "unreadable" ? (
          <p className="bp-empty" data-testid="wr-unreadable">
            {t("wr.unreadable")}
          </p>
        ) : read.state === "off" ? (
          <p className="bp-empty" data-testid="wr-off">
            {t("wr.noMultiplex")}
          </p>
        ) : read.routes.length === 0 ? (
          <p className="bp-empty" data-testid="wr-none">
            {t("wr.none", { name: bot.display_name })}
          </p>
        ) : (
          <ul className="wr-list" data-testid="wr-routes">
            {read.routes.map((r, i) => (
              <li key={`${r.name}-${i}`} className="wr-row" data-testid={`wr-route-${i}`} data-enabled={r.enabled}>
                <b>{platformName(r.platform)}</b>
                <span className="wr-place">{routePlace(r, places)}</span>
                <span className="wr-via">{t("wr.via", { owner: name(r.owner) })}</span>
                {!r.enabled && <span className="wr-via">{t("wr.off")}</span>}
                {r.also.length > 0 && (
                  <span className="wr-warn" data-testid={`wr-also-${i}`}>
                    {t("wr.also", { names: listText(r.also.map(name)) })}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        <p className="bp-note" data-testid="wr-owners">
          {owners.length
            ? t("wr.owners", { list: listText(owners.map((o) => t("wr.ownerItem", { platform: platformName(o.platform), owner: o.display }))) })
            : t("wr.noOwners")}
        </p>
        <p className="bp-note">{t("wr.scopeNote")}</p>
        {read?.state === "ok" && read.routes.length > 0 && <p className="bp-note">{t("wr.savedNote")}</p>}
        <p className="bp-note wr-blocked" data-testid="wr-blocked">
          {t("wr.blocked")}
        </p>
        <details className="wr-adv" data-testid="wr-adv">
          <summary>{t("wr.adv")}</summary>
          <p className="bp-note">{t("wr.advWhy")}</p>
          <ConnectSteps bot={bot} />
        </details>
      </div>
    </>
  );
}
