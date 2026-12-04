// The chat's computer-use line (BOUNDARY rule 52): one quiet line under a bot's latest answer when that answer shows it
// needed this computer's screen and its `computer_use` switch reads off ("Kami can't use this Mac's screen yet · Turn
// on"). Turn on is Settings › Computer's own `computer.toggle` (only the bot and `on: true` go out), then "This
// computer" is read again: a missing macOS grant offers Allow access…, a missing driver Set up…, both opening Settings ›
// Computer. Nothing is ever sent to the bot: the person asks again when they want to. Nothing is read for an answer
// without the signal, for a bot that is offline or on another computer, or while omher uses a server. An x hides the
// line for that bot until omher starts again. The rule itself is needsScreen.ts.
import { useEffect, useState } from "react";
import type { Bot, ComputerStatus } from "../../lib/protocol";
import type { MessageItem } from "../../state/store";
import { getStore } from "../../state/store";
import { useServerMode } from "../../app/remote";
import { CloseIcon } from "../../ui";
import { t, type Key } from "../../i18n";
import { afterOn, lineShows, needsScreen, placeOf, type BotSwitch } from "./needsScreen";
import "./computerLine.css";

/** How long the "on" confirmation stays before the line goes: it is Settings' own sentence (`cu.nowOn`), long enough
 *  to need a few seconds. An open session keeps its tools, so it says new threads have it now and the main chat after
 *  a restart, never "ask again" (which would fail in the chat the person is looking at). */
const DONE_MS = 8000;
const NEEDS: Record<ReturnType<typeof placeOf>, Key> = { mac: "cul.needsMac", pc: "cul.needsPc", other: "cul.needsOther" };

/** Bots whose line the person closed: hidden until omher starts again. */
const dismissed = new Set<string>();
/** "This computer", read once while omher runs (again after a Turn on); null when it could not be read. */
let statusRead: Promise<ComputerStatus | null> | null = null;
function readStatus(fresh = false): Promise<ComputerStatus | null> {
  if (fresh || !statusRead)
    statusRead = getStore()
      .actions.computerStatus()
      .catch(() => {
        statusRead = null;
        return null;
      });
  return statusRead;
}

type Phase = "ask" | "turning" | "done" | "allow" | "setup" | "failed" | "gone";

export function ComputerLine({ bot, answer, running }: { bot: Bot; answer: MessageItem; running: boolean }) {
  const remote = useServerMode().mode === "remote";
  const [closed, setClosed] = useState(() => dismissed.has(bot.name));
  const [status, setStatus] = useState<ComputerStatus | null>(null);
  const [read, setRead] = useState<BotSwitch | null>(null);
  const [phase, setPhase] = useState<Phase>("ask");
  const needs = needsScreen(answer.text);
  const offline = bot.status === "offline";
  // what the rule needs, read only for an answer with the signal and a bot whose switch could be pressed from here
  useEffect(() => {
    if (remote || bot.host || offline || running || closed || !needs) return;
    let alive = true;
    void (async () => {
      const st = await readStatus();
      if (!alive) return;
      setStatus(st);
      // the switch is asked only where Turn on could work: never with toolsets pinned or on a computer Hermes skips
      if (!st?.read || st.pinned || !st.platform_supported) return;
      try {
        const r = await getStore().actions.computerBot(bot.name);
        if (alive) setRead({ state: r.state, why: r.why });
      } catch {
        if (alive) setRead(null);
      }
    })();
    return () => {
      alive = false;
    };
  }, [remote, bot.host, bot.name, offline, running, closed, needs, answer.id]);
  useEffect(() => {
    if (phase !== "done") return;
    const id = setTimeout(() => setPhase("gone"), DONE_MS);
    return () => clearTimeout(id);
  }, [phase]);

  const shows = phase === "ask" ? lineShows({ remote, peer: !!bot.host, offline, running, dismissed: closed, needs, status, read }) : phase !== "gone" && !closed;
  if (!shows || !status?.read) return null;

  const turnOn = async () => {
    setPhase("turning");
    try {
      const out = await getStore().actions.computerToggle(bot.name, true);
      if (out.outcome !== "ok" || out.state !== "on") return setPhase("failed");
      const st = await readStatus(true);
      if (st) setStatus(st);
      setPhase(afterOn(st));
    } catch {
      setPhase("failed");
    }
  };
  const settings = (label: Key, testId: string) => (
    <button type="button" className="cul-go" onClick={() => getStore().actions.openSettings("computer")} data-testid={testId}>
      {t(label)}
    </button>
  );
  const close = (
    <button
      type="button"
      className="cul-x"
      aria-label={t("page.close")}
      title={t("page.close")}
      onClick={() => {
        dismissed.add(bot.name);
        setClosed(true);
      }}
      data-testid="computer-line-close"
    >
      <CloseIcon />
    </button>
  );
  const vars = { bot: bot.display_name };

  return (
    <div className="cul" role="status" data-testid="computer-line" data-phase={phase}>
      {phase === "ask" || phase === "turning" ? (
        <>
          <span className="cul-t" data-testid="computer-line-text">
            {t(NEEDS[placeOf(status.platform)], vars)}
          </span>
          <span className="cul-sep" aria-hidden="true">
            ·
          </span>
          <button type="button" className="cul-go" disabled={phase === "turning"} onClick={() => void turnOn()} data-testid="computer-line-on">
            {t(phase === "turning" ? "cul.turning" : "cul.turnOn")}
          </button>
        </>
      ) : phase === "done" ? (
        <span className="cul-t" data-testid="computer-line-text">
          {t("cu.nowOn", vars)}
        </span>
      ) : phase === "allow" ? (
        <>
          <span className="cul-t" data-testid="computer-line-text">
            {t("cul.allowNeeded")}
          </span>
          {settings("cul.allow", "computer-line-allow")}
        </>
      ) : phase === "setup" ? (
        <>
          <span className="cul-t" data-testid="computer-line-text">
            {t("cul.setupNeeded")}
          </span>
          {settings("cul.setup", "computer-line-setup")}
        </>
      ) : (
        <>
          <span className="cul-t" data-testid="computer-line-text">
            {t("cu.onFailed", vars)}
          </span>
          {settings("cul.open", "computer-line-open")}
        </>
      )}
      {close}
    </div>
  );
}
