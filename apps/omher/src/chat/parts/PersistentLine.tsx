// Rule 108. The mounted foreground chat is the only clock. The bridge grants one ticket per
// waiting turn and checks the session, gateway and current human decisions again when it is used.
import { useCallback, useEffect, useRef, useState } from "react";
import { getDraft } from "../../app/drafts";
import { phonePage } from "../../app/remote";
import { t } from "../../i18n";
import { bridgeErrorText } from "../../lib/bridge";
import type { OpMap } from "../../lib/protocol";
import type { Chat } from "../../state/store";
import "../connect/connect.css";

type Request = OpMap["chat.persistent"]["params"];
type View = OpMap["chat.persistent"]["result"];
type Control = "pause" | "stop" | "resume";
const DIRECT_CONTROL = /^\/(?:persistent|ulw-loop)(?:\s|$)/i;

/** A broad prefilter only. The Python contract alone recognizes a command or grants a turn. */
export function persistentCandidate(text: string, state?: View["state"], natural = false) {
  const raw = text.trim();
  if (DIRECT_CONTROL.test(raw)) return true;
  if (!raw || /^[!/$]/.test(raw)) return false;
  if (state === "armed" || state === "active" || state === "waiting") return true;
  if (!natural || raw.length > 4000) return false;
  if (/^persistent(?:\s|$)/i.test(raw)) return true;
  return /(?:\b(?:keep (?:working|going)|continue working|stop) until |때까지 |끝까지 |검증까지 |最後まで続けて|请一直执行直到完成)/i.test(raw.normalize("NFKC"));
}

export function persistentPoll(view: View, chat: Chat, blocked: boolean): "status" | "tick" | "pause" {
  if (blocked || chat.stale || chat.lost?.length || chat.queue?.length || chat.steering || chat.pendingTurn || chat.bgWaiting) return "pause";
  return view.state === "waiting" && !!view.ticket && !chat.turn ? "tick" : "status";
}

export function PersistentLine({ view, control, dismiss }: { view: View; control: (action: Control) => void; dismiss: () => void }) {
  const live = view.state === "active" || view.state === "waiting" || view.state === "armed";
  const paused = view.state === "paused";
  return (
    <div className="cn" data-testid="persistent-mode">
      <div className="cn-t" role="status">{view.line}</div>
      <div className="cn-row">
        {live && <button className="cn-go" type="button" onClick={() => control("pause")}>{t("auto.pause")}</button>}
        {paused && !phonePage() && <button className="cn-go" type="button" onClick={() => control("resume")}>{t("auto.resume")}</button>}
        {live || paused
          ? <button className="cn-go" type="button" onClick={() => control("stop")}>{t("cmp.stop")}</button>
          : <button className="cn-go" type="button" onClick={dismiss}>{t("page.close")}</button>}
      </div>
    </div>
  );
}

export function usePersistentChat(bot: string | null, chat: Chat | undefined, asking: boolean, request: (p: Request) => Promise<View>) {
  const session = bot && !chat?.stale ? chat?.sessionId : null;
  const [view, setView] = useState<View | null>(null);
  const sequence = useRef(0);
  const generation = useRef(0);
  const engaged = useRef(false);
  // Streaming updates replace the chat object many times per second. They must not reset the clock.
  const latest = useRef({ chat, asking });
  latest.current = { chat, asking };
  const busy = !!(asking || chat?.queue?.length || chat?.lost?.length || chat?.pendingTurn || chat?.steering || chat?.turn || chat?.bgWaiting);
  const run = useCallback(async (action: Request["action"], options: Partial<Request> = {}) => {
    if (!session || !bot) return false;
    const id = ++sequence.current;
    const current = generation.current;
    // A pending start already needs a leave, even before the bridge returns its admission.
    const previous = engaged.current;
    if (action === "input") engaged.current = true;
    try {
      const result = await request({ bot, session, action, ...options });
      if (generation.current !== current) return true;
      if (!result?.handled) {
        if (id === sequence.current) engaged.current = previous;
        if (action === "input" && DIRECT_CONTROL.test(options.text?.trim() ?? "")) {
          throw new Error(t("cmp.updatePersistent"));
        }
        return false;
      }
      if (action === "input" && result.state === "unavailable") throw new Error(result.line);
      if (id === sequence.current) {
        engaged.current = ["armed", "active", "waiting", "paused"].includes(result.state ?? "");
        const hidden = action === "status" && (result.state === "idle" || result.state === "unavailable");
        setView(hidden ? null : result);
      }
      return true;
    } catch (error) {
      if (generation.current !== current) return true;
      const code = (error as { code?: string })?.code;
      if (code === "unsupported" || code === "unknown_op") {
        if (id === sequence.current) engaged.current = previous;
        if (action === "input" && DIRECT_CONTROL.test(options.text?.trim() ?? "")) throw new Error(bridgeErrorText(error));
        return false;
      }
      if (action === "input") throw new Error(bridgeErrorText(error));
      if (id === sequence.current) setView({ handled: true, line: bridgeErrorText(error) });
      return true;
    }
  }, [bot, session, request]);

  useEffect(() => {
    setView(null);
    if (!bot || !session) return;
    engaged.current = !!latest.current.chat?.persistent;
    const leave = () => {
      ++generation.current;
      ++sequence.current;
      if (engaged.current) void request({ bot, session, action: "leave" }).catch(() => {});
    };
    const visibility = () => {
      if (document.hidden) leave();
      else if (engaged.current) void run("status");
    };
    if (!document.hidden && engaged.current) void run("status");
    document.addEventListener("visibilitychange", visibility);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      leave();
    };
  }, [bot, session, request, run]);

  useEffect(() => {
    if (!bot || !session || !view || !["active", "armed", "waiting"].includes(view.state ?? "")) return;
    const timer = setTimeout(() => {
      const { chat, asking } = latest.current;
      if (document.hidden || !chat || chat.sessionId !== session) return;
      const action = persistentPoll(view, chat, asking || (view.state === "waiting" && !!getDraft(bot).trim()));
      void run(action, action === "tick" ? { ticket: view.ticket } : {});
    }, 1000);
    return () => clearTimeout(timer);
  }, [bot, session, view, run]);

  return {
    // a phone neither starts nor resumes it (rule 113): said here, before the bridge is asked
    input: bot && session ? (text: string) => phonePage() && DIRECT_CONTROL.test(text.trim())
      ? Promise.reject(new Error(t("phone.persistentOnComputer"))) : persistentCandidate(text, view?.state, chat?.persistentNatural)
      ? run("input", { text, busy }) : undefined : undefined,
    line: view && session && <PersistentLine view={view} control={(action) => void run(action, { busy })} dismiss={() => setView(null)} />,
  };
}
