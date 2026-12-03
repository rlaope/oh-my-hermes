// A bot's page › Where to reply (BOUNDARY rule 75 for the read, rule 78 for a change; rule 23 for the terminal, rule 29 for Restart).
// - Assign leads: pick a channel this bot's own sessions already met (labelled as seen before, never a list of every
//   channel) or paste a Slack/Discord channel link (ids read from the text, nothing fetched), and the app that receives
//   it (one rule 43's read shows connected on this computer). A preview says what changes and that replies appear as
//   that existing app, then Assign. A channel another bot holds is never taken silently: the button becomes Replace and
//   names that bot. Remove takes away only a route omher made, never the app or its credential.
// - Every change goes through `bots.routes_set`: the bridge reads the list again through Hermes, refuses when it changed
//   since this page read it (`changed`: reload), changes one entry, writes with Hermes' `config set` and reads it back.
//   Saved is not active: the page says it applies once the gateway serving the app's owner restarts, shows Hermes' own
//   note on what a running gateway did, and offers Restart now, whose confirm names every bot on that gateway (rule 29);
//   nothing restarts without that press.
// - The routes: one line each (the place, which profile's app receives them, the other bots there), then one line on
//   what a route does and does not do.
// - Advanced: its own app, three numbered steps with one Restart (ConnectSteps).
// Not on a bot of another computer (rule 31) or in remote-only mode (rule 47): routes are set where the bot runs.
import { useEffect, useMemo, useRef, useState } from "react";
import type { Bot, BotRoute, BotRoutes, BotRoutesSetParams, LinkPlaces, TakenRoute } from "../lib/protocol";
import { useStore } from "../state/store";
import { listText, t } from "../i18n";
import { Spinner } from "../ui";
import { platformName } from "../platforms/platforms";
import { ConnectSteps } from "../platforms/PlatformSection";
import { withBridge } from "../addbot/bots";
import { useServerMode } from "../app/remote";
import { RestartAction, RestartLine } from "../sidebar/RestartLine";
import { useMates } from "../sidebar/restart";
import { parseChannelLink, routeId } from "./channelLink";
import "./bots.css";

type Plat = "slack" | "discord";
type Chosen = { platform: Plat; guild: string | null; chat: string; label: string };
type Phase =
  | { step: "idle" }
  | { step: "saving" }
  | { step: "saved"; note: string; owner: string }
  | { step: "error"; line: string; changed: boolean };

/** One place a route covers, in words: the channel (a name seen in the bot's sessions, else its id), narrowed to a
 *  thread or a person when the route says so, or the whole workspace/server when it names no channel. */
export function routePlace(r: Pick<BotRoute, "platform" | "chat" | "thread" | "user">, places: LinkPlaces | null): string {
  const named = r.chat ? (places?.[r.platform as Plat]?.[r.chat] ?? null) : null;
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

/** The enabled route of another bot that holds this channel through this app now (the bridge's own rule: the same
 *  channel and app, no thread or person, a workspace that is the same or left out on either side), or null. */
export function holder(taken: readonly TakenRoute[], platform: string, owner: string, guild: string | null, chat: string): TakenRoute | null {
  return taken.find((r) => r.platform === platform && r.owner === owner && r.chat === chat && !r.thread && !r.user && (r.guild === guild || !r.guild || !guild)) ?? null;
}

export function WhereToReply({ bot }: { bot: Bot }) {
  const s = useStore();
  const remote = useServerMode().mode === "remote";
  const [read, setRead] = useState<BotRoutes | null | undefined>(undefined);
  const [places, setPlaces] = useState<LinkPlaces | null>(null);
  const [rev, setRev] = useState(0);
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState("");
  const [link, setLink] = useState("");
  const [owner, setOwner] = useState("");
  const [phase, setPhase] = useState<Phase>({ step: "idle" });
  const [removing, setRemoving] = useState<number | null>(null);
  const [askRestart, setAskRestart] = useState(false);
  const mates = useMates(bot.name);
  // the bot whose routes are on screen: a Reload of the same bot keeps them shown while it reads; only another bot blanks
  const readFor = useRef(bot.name);
  useEffect(() => {
    let live = true;
    if (readFor.current !== bot.name) {
      readFor.current = bot.name;
      setRead(undefined);
    }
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
  }, [bot.name, rev]);
  const seen = useMemo<Chosen[]>(() => {
    const out: Chosen[] = [];
    for (const plat of ["slack", "discord"] as Plat[]) {
      for (const [chat, label] of Object.entries(places?.[plat] ?? {})) if (routeId(chat)) out.push({ platform: plat, guild: null, chat, label });
    }
    return out;
  }, [places]);
  if (bot.host) return null;
  const owners = connectedApps(s.platforms, s.bots);
  const name = (n: string) => s.bots.find((b) => b.name === n)?.display_name ?? n;
  const pasted = choice === "link" ? parseChannelLink(link) : null;
  // a seen channel carries no workspace id (a session names the channel only): Hermes then matches it in any workspace
  const picked: Chosen | null = choice === "link" ? (pasted ? { ...pasted, label: "" } : null) : (seen.find((x) => `${x.platform}:${x.chat}` === choice) ?? null);
  const apps = picked ? owners.filter((o) => o.platform === picked.platform) : [];
  const app = apps.find((o) => o.owner === owner) ?? apps[0] ?? null;
  const held = picked && app && read ? holder(read.taken, picked.platform, app.owner, picked.guild, picked.chat) : null;
  const mine =
    !!picked && !!app && !!read?.routes.some((r) => r.enabled && r.platform === picked.platform && r.owner === app.owner && r.chat === picked.chat && !r.thread && !r.user);
  const canWrite = !remote && !bot.is_default && !!read && read.state !== "unreadable" && read.editable && !!read.base;
  const busy = phase.step === "saving";
  const placeWords = (p: Chosen) => p.label || routePlace({ platform: p.platform, chat: p.chat, thread: null, user: null }, places);

  const run = async (params: Omit<BotRoutesSetParams, "bot" | "base">, appOwner: string) => {
    if (!read?.base) return;
    const base = read.base;
    setPhase({ step: "saving" });
    setAskRestart(false);
    try {
      const r = await withBridge((b) => b.request("bots.routes_set", { bot: bot.name, base, ...params }));
      setRead(r);
      if (r.outcome === "ok") {
        setPhase({ step: "saved", note: r.note, owner: appOwner });
        setOpen(false);
        setChoice("");
        setLink("");
      } else setPhase({ step: "error", line: r.line, changed: false });
    } catch (e) {
      const err = (typeof e === "object" && e ? e : {}) as { code?: string; message?: string };
      const changed = err.code === "changed";
      setPhase({ step: "error", line: changed ? t("wr.changed") : (err.message ?? String(e)), changed });
    }
    setRemoving(null);
  };
  const assign = () => {
    if (!picked || !app) return;
    const target = { platform: picked.platform, owner: app.owner, guild: picked.guild, chat: picked.chat };
    void run(held ? { action: "replace", index: held.index, ...target } : { action: "add", ...target }, app.owner);
  };
  const reload = () => {
    setPhase({ step: "idle" });
    setRev((n) => n + 1);
  };

  return (
    <>
      <div className="st-gh">{t("wr.title")}</div>
      <div className="st-grp bp-grp wr" data-testid="bp-where">
        {canWrite && !open && (
          <div className="wr-lead">
            <button type="button" className="st-btn wr-go" data-testid="wr-assign" onClick={() => setOpen(true)} disabled={busy}>
              {t("wr.assign")}
            </button>
            <span className="bt-hint">{t("wr.assignWhat", { name: bot.display_name })}</span>
          </div>
        )}
        {canWrite && open && (
          <div className="wr-form" data-testid="wr-form">
            <label className="wr-field">
              <span className="wr-lab">{t("wr.channel")}</span>
              <select className="ab-input wr-sel" data-testid="wr-channel" value={choice} onChange={(e) => setChoice(e.target.value)} disabled={busy}>
                <option value="">{t("wr.pick")}</option>
                {seen.length > 0 && (
                  <optgroup label={t("wr.seenGroup")}>
                    {seen.map((x) => (
                      <option key={`${x.platform}:${x.chat}`} value={`${x.platform}:${x.chat}`}>
                        {t("wr.seenItem", { platform: platformName(x.platform), place: x.label })}
                      </option>
                    ))}
                  </optgroup>
                )}
                <option value="link">{t("wr.pasteLink")}</option>
              </select>
            </label>
            {choice === "link" && (
              <label className="wr-field">
                <span className="wr-lab">{t("wr.link")}</span>
                <input className="ab-input wr-link" data-testid="wr-link" value={link} placeholder={t("wr.linkPh")} disabled={busy} onChange={(e) => setLink(e.target.value)} />
              </label>
            )}
            {choice === "link" && link.trim() !== "" && !pasted && (
              <p className="del-err" data-testid="wr-link-bad">
                {t("wr.linkBad")}
              </p>
            )}
            {picked && apps.length > 1 && (
              <label className="wr-field">
                <span className="wr-lab">{t("wr.app")}</span>
                <select className="ab-input wr-sel" data-testid="wr-app" value={app?.owner ?? ""} onChange={(e) => setOwner(e.target.value)} disabled={busy}>
                  {apps.map((o) => (
                    <option key={o.owner} value={o.owner}>
                      {t("wr.ownerItem", { platform: platformName(o.platform), owner: o.display })}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {picked && !app && (
              <p className="bp-note" data-testid="wr-no-app">
                {t("wr.noApp", { platform: platformName(picked.platform) })}
              </p>
            )}
            {picked && app && (
              <div className="wr-preview" data-testid="wr-preview">
                <p>{t("wr.preview", { name: bot.display_name, place: placeWords(picked), app: app.display })}</p>
                {held && (
                  <p className="wr-warn" data-testid="wr-held">
                    {t("wr.held", { other: name(held.profile), name: bot.display_name })}
                  </p>
                )}
                {mine && (
                  <p className="bp-note" data-testid="wr-already">
                    {t("wr.already", { name: bot.display_name })}
                  </p>
                )}
              </div>
            )}
            <div className="bt-acts">
              <button type="button" className="st-btn" onClick={() => setOpen(false)} disabled={busy}>
                {t("id.cancel")}
              </button>
              <button type="button" className="st-btn wr-go" data-testid="wr-confirm" disabled={!picked || !app || mine || busy} onClick={assign}>
                {held ? t("wr.replace", { other: name(held.profile) }) : t("wr.confirm")}
              </button>
            </div>
          </div>
        )}
        {busy && <Spinner size={12} label={t("wr.saving")} />}
        {phase.step === "saved" && (
          <div className="wr-saved" role="status" data-testid="wr-saved">
            <p data-testid="wr-saved-line">{t("wr.saved", { owner: name(phase.owner) })}</p>
            {phase.note && (
              <p className="bp-note" data-testid="wr-gw-note">
                {t("wr.gwSaid", { note: phase.note })}
              </p>
            )}
            {!askRestart ? (
              <button type="button" className="st-btn" data-testid="wr-restart-ask" onClick={() => setAskRestart(true)}>
                {t("wr.restartNow")}
              </button>
            ) : (
              <div className="wr-ask" data-testid="wr-restart-confirm">
                <p>{t("wr.restartAsk", { owner: name(phase.owner), list: listText([bot.display_name, ...mates.map((m) => m.display_name)]) })}</p>
                <div className="bt-acts">
                  <button type="button" className="st-btn" onClick={() => setAskRestart(false)}>
                    {t("id.cancel")}
                  </button>
                  <RestartAction bot={bot} label={t("wr.restartGo")} testId="wr-restart" />
                </div>
              </div>
            )}
            <RestartLine bot={bot} testId="wr-restart-line" />
          </div>
        )}
        {phase.step === "error" && (
          <div className="del-err" role="alert" data-testid={phase.changed ? "wr-changed" : "wr-failed"}>
            {phase.line}
            {phase.changed && (
              <button type="button" className="st-btn wr-reload" data-testid="wr-reload" onClick={reload}>
                {t("wr.reload")}
              </button>
            )}
          </div>
        )}
        {read === undefined ? (
          <Spinner size={12} label={t("id.loading")} />
        ) : read === null || read.state === "unreadable" ? (
          <p className="bp-empty" data-testid="wr-unreadable">
            {t("wr.unreadable")}
          </p>
        ) : read.routes.length === 0 ? (
          <p className="bp-empty" data-testid="wr-none">
            {t("wr.none", { name: bot.display_name })}
          </p>
        ) : (
          <ul className="wr-list" data-testid="wr-routes">
            {read.routes.map((r, i) => (
              <li key={`${r.index}-${r.name}`} className="wr-row" data-testid={`wr-route-${i}`} data-enabled={r.enabled}>
                <b>{platformName(r.platform)}</b>
                <span className="wr-place">{routePlace(r, places)}</span>
                <span className="wr-via">{t("wr.via", { owner: name(r.owner) })}</span>
                {!r.enabled && <span className="wr-via">{t("wr.off")}</span>}
                {canWrite && r.owned && removing !== r.index && (
                  <button type="button" className="st-btn wr-rm" data-testid={`wr-remove-${i}`} onClick={() => setRemoving(r.index)} disabled={busy}>
                    {t("wr.remove")}
                  </button>
                )}
                {removing === r.index && (
                  <span className="wr-ask" data-testid="wr-remove-ask">
                    <span>{t("wr.removeAsk", { place: routePlace(r, places), name: bot.display_name })}</span>
                    <button type="button" className="st-btn" onClick={() => setRemoving(null)} disabled={busy}>
                      {t("id.cancel")}
                    </button>
                    <button type="button" className="st-btn wr-go" data-testid="wr-remove-yes" disabled={busy} onClick={() => void run({ action: "remove", index: r.index }, r.owner)}>
                      {t("wr.remove")}
                    </button>
                  </span>
                )}
                {r.also.length > 0 && (
                  <span className="wr-warn" data-testid={`wr-also-${i}`}>
                    {t("wr.also", { names: listText(r.also.map(name)) })}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        {read?.state === "off" && (
          <p className="bp-note" data-testid="wr-off">
            {t("wr.standalone", { why: read.why })}
          </p>
        )}
        {read && read.blocked !== "" && read.blocked !== "unreadable" && (
          <p className="bp-note" data-testid="wr-blocked">
            {t(read.blocked === "top_level" ? "wr.blockedTop" : "wr.blockedShape")}
          </p>
        )}
        {remote && (
          <p className="bp-note" data-testid="wr-remote">
            {t("wr.offRemote")}
          </p>
        )}
        <p className="bp-note" data-testid="wr-owners">
          {owners.length
            ? t("wr.owners", { list: listText(owners.map((o) => t("wr.ownerItem", { platform: platformName(o.platform), owner: o.display }))) })
            : t("wr.noOwners")}
        </p>
        <p className="bp-note" data-testid="wr-scope">
          {t("wr.scope")}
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
