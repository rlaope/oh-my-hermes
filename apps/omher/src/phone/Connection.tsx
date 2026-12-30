import { useEffect, useState } from "react";
import { LABEL, signInAsked, startState, useOnline, type StartState } from "../home/PhoneStart";
import { serverLabel, useServerMode } from "../app/remote";
import { useStore } from "../state/store";
import { t } from "../i18n";

/** What stands between this phone and its bots (home/PhoneStart.tsx `startState`), read again on every change. */
export function useConnection(): { state: StartState; help: string } {
  const { conn, botsRead, bots } = useStore();
  const online = useOnline();
  const server = useServerMode();
  const [asked, setAsked] = useState(false);
  useEffect(() => {
    if (conn === "open") return setAsked(false);
    if (!online || conn !== "closed") return;
    let alive = true;
    void signInAsked().then((yes) => alive && yes && setAsked(true));
    return () => {
      alive = false;
    };
  }, [conn, online]);
  // bots of a server's Hermes are a normal list here, so `otherServer` is not a problem to report
  const state = startState({ online, conn, botsRead, bots: bots.length, signInAsked: asked, otherServer: false });
  const help = state === "connected" ? (server.mode === "remote" ? t("home.help.other", { server: serverLabel(server) }) : t("home.connectionHelp")) : t(`home.help.${state}` as Parameters<typeof t>[0]);
  return { state, help };
}

/** Over a list, only while something is wrong: what it is and what to do. */
export function ConnectionLine() {
  const { state, help } = useConnection();
  if (state === "connected" || state === "nobots") return null;
  return (
    <div className="ph-conn" role="status" data-testid="phone-connection" data-state={state}>
      <strong>{t(LABEL[state])}</strong>
      {state !== "connecting" && <span>{help}</span>}
      {state === "expired" && (
        <button type="button" className="ph-b on" onClick={() => location.reload()}>
          {t("home.signInAgain")}
        </button>
      )}
    </div>
  );
}
