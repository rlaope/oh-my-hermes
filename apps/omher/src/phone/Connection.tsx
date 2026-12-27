import { useEffect, useState } from "react";
import { LABEL, signInAsked, startState, useOnline, type StartState } from "../home/PhoneStart";
import { phoneApp, serverLabel, useServerMode } from "../app/remote";
import { useStore } from "../state/store";
import { t } from "../i18n";
import { onComputerScreen, openAppScreen, problemHelp, tryAgain, useAppProblem, type AppProblem } from "./appLink";
import { openAppSettings } from "./homeNetwork";

/** What stands between this phone and its bots (home/PhoneStart.tsx `startState`), read again on every change. */
export function useConnection(): { state: StartState; label: string; help: string; problem: AppProblem | null } {
  const { conn, botsRead, bots } = useStore();
  const online = useOnline();
  const failed = useAppProblem();
  const server = useServerMode();
  const [asked, setAsked] = useState(false);
  useEffect(() => {
    if (conn === "open") return setAsked(false);
    if (!online || conn !== "closed" || phoneApp()) return;
    let alive = true;
    void signInAsked().then((yes) => alive && yes && setAsked(true));
    return () => {
      alive = false;
    };
  }, [conn, online]);
  // bots of a server's Hermes are a normal list here, so `otherServer` is not a problem to report
  const state = startState({ online, conn, botsRead, bots: bots.length, signInAsked: asked, otherServer: false });
  const help = state === "connected" ? (server.mode === "remote" ? t("home.help.other", { server: serverLabel(server) }) : t("home.connectionHelp")) : t(`home.help.${state}` as Parameters<typeof t>[0]);
  if (!phoneApp()) return { state, label: t(LABEL[state]), help, problem: null };
  if (state === "connected") return { state, label: t(LABEL[state]), help: t("phone.app.connected"), problem: null };
  // between two tries the state goes back to "connecting": what is wrong stays on screen until one succeeds
  const problem = state === "unreachable" || state === "connecting" ? failed : null;
  return problem ? { state: "unreachable", label: t("phone.app.notConnected"), help: t(problemHelp(problem), { error: problem.message }), problem } : { state, label: t(LABEL[state]), help, problem };
}

/** Over a list, only while something is wrong: what it is and what to do. */
export function ConnectionLine() {
  const { state, label, help, problem } = useConnection();
  if (state === "connected" || state === "nobots") return null;
  return (
    <div className="ph-conn" role="status" data-testid="phone-connection" data-state={state}>
      <strong>{label}</strong>
      {state !== "connecting" && <span>{help}</span>}
      {problem?.kind === "no_network" && (
        <button type="button" className="ph-b on" onClick={openAppSettings}>
          {t("phone.app.phoneSettings")}
        </button>
      )}
      {problem && problem.kind !== "no_network" && (
        <button type="button" className="ph-b on" onClick={() => (onComputerScreen(problem) ? openAppScreen("setup") : tryAgain())}>
          {t(onComputerScreen(problem) ? "phone.app.checkComputer" : "phone.app.tryAgain")}
        </button>
      )}
      {state === "expired" && (
        <button type="button" className="ph-b on" onClick={() => location.reload()}>
          {t("home.signInAgain")}
        </button>
      )}
    </div>
  );
}
