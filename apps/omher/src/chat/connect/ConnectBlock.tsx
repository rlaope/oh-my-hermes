// The chat's connect block: one quiet line in the bot's timeline when Hermes says the bot cannot answer
// (`bots.ready`, ready.ts), with a short row of sign-ins. Each opens the person's own system terminal running exactly
// `hermes auth add <id>` (src-tauri hermes_auth.rs, BOUNDARY rule 23), where Hermes runs that provider's sign-in; "API
// key…" opens Settings › Providers, whose Add key menu is the `--type api-key` form (an Anthropic key goes there).
// There is no Claude sign-in: Hermes' Anthropic OAuth answers only on Claude Max with purchased extra-usage credits,
// so most people who picked it got a 400 "out of extra usage". omher sees nothing typed in the terminal.
// After a pick the line says to finish in the terminal and the bot is asked again until it can answer; then the
// block goes and the composer gets focus. The composer stays usable the whole time.
import { useEffect, useRef, useState } from "react";
import type { Bot } from "../../lib/protocol";
import { getStore, useStore } from "../../state/store";
import { t, tx } from "../../i18n";
import { signInHost } from "../../settings/providers/authHost";
import { useServerMode } from "../../app/remote";
import { SIGN_IN, getReady, useBotReady, type SignIn } from "./ready";
import "./connect.css";

const LABEL: Record<SignIn, "cn.codex" | "cn.nous"> = {
  "openai-codex": "cn.codex",
  nous: "cn.nous",
};

export const signInCommand = (provider: SignIn, bot?: string) =>
  bot ? `hermes -p ${bot} auth add ${provider}` : `hermes auth add ${provider}`;

export function ConnectBlock({ bot }: { bot: Bot }) {
  const r = useBotReady(bot.name);
  // Each direct bot's setup reads follow its own connection.
  const remote = useServerMode().mode === "remote";
  const primaryConn = useStore().conn;
  const conn = remote && bot.host ? (bot.status === "offline" ? "closed" : "open") : primaryConn;
  const [problem, setProblem] = useState<{ provider: SignIn; error?: string } | null>(null);
  const was = useRef(r.status);
  const prevConn = useRef(conn);
  // on a server (rule 47) the sign-in runs there: the block says so instead of offering this computer's `hermes`
  useEffect(() => {
    const reconnected = prevConn.current !== "open" && conn === "open";
    prevConn.current = conn;
    if (conn === "open" && bot.status !== "offline") {
      void getReady().ensure(bot.name, reconnected ? { force: true } : undefined);
    }
  }, [conn, bot.name, bot.status, r.stale]);
  // ready again after a wait: the block goes and the composer takes the focus
  useEffect(() => {
    if (was.current === "not" && r.status === "ready") {
      setProblem(null);
      document.querySelector<HTMLTextAreaElement>('[data-testid="composer"]')?.focus();
    }
    was.current = r.status;
  }, [r.status]);
  useEffect(() => setProblem(null), [bot.name]);
  if (r.status !== "not" || bot.status === "offline") return null;

  const open = (provider: SignIn) => {
    const host = signInHost();
    if (!host) return setProblem({ provider });
    setProblem(null);
    getReady().waitFor(bot.name, provider);
    host.open(provider, bot.name).catch((e: unknown) => {
      getReady().stop(bot.name);
      setProblem({ provider, error: e instanceof Error ? e.message : String(e) });
    });
  };

  return (
    <div className="cn" role="note" data-testid="connect-block" data-bot={bot.name}>
      <div className="cn-t" data-testid="connect-text">
        {r.waiting ? t("cn.finish") : t("cn.needs", { bot: bot.display_name })}
      </div>
      {remote ? (
        <div className="cn-t cn-sub" data-testid="connect-on-server">
          {tx("remote.authOnServer", { cmd: <code>{signInCommand("nous", bot.name.slice(bot.name.indexOf(":") + 1))}</code> })}
        </div>
      ) : (
      <div className="cn-row">
        {SIGN_IN.map((p) => (
          <button
            key={p}
            type="button"
            className={`cn-go${r.waiting === p ? " on" : ""}`}
            title={signInCommand(p, bot.name)}
            onClick={() => open(p)}
            data-testid={`connect-${p}`}
          >
            {t(LABEL[p])}
          </button>
        ))}
        <button type="button" className="cn-go" onClick={() => getStore().actions.openSettings("providers")} data-testid="connect-key">
          {t("cn.key")}
        </button>
      </div>
      )}
      {problem && (
        <div className="cn-t cn-sub" role="status" data-testid="connect-problem">
          {problem.error
            ? tx("cn.openFailed", { error: problem.error, cmd: <code>{signInCommand(problem.provider, bot.name)}</code> })
            : tx("cn.manual", { cmd: <code>{signInCommand(problem.provider, bot.name)}</code> })}
        </div>
      )}
    </div>
  );
}
