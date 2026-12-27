// Settings › Bots › <bot> › Work › Waiting time for questions (BOUNDARY rule 123): how long Hermes waits for an answer
// in this bot. Read from the bot's config.yaml (`clarify.limit`) and set only on a press, by Hermes' own `config set`
// (`clarify.limit_set`); the row shows the time read back. Hermes' older `clarify.timeout` wins where it is set: then
// the row says so and changes nothing.
import { useEffect, useRef, useState } from "react";
import type { Bot, ClarifyLimit } from "../lib/protocol";
import { useStore } from "../state/store";
import { useServerMode } from "../app/remote";
import { t } from "../i18n";
import { errorLine } from "../pages/kit";
import { Seg } from "../chat/model/Seg";

const TIMES = [90, 300, 900, 0] as const;
const timeText = (s: number) => (!s ? t("wait.none") : s % 60 ? t("wait.sec", { n: s }) : t("wait.min", { n: s / 60 }));

export function WaitTime({ bot }: { bot: Bot }) {
  const s = useStore();
  const remote = useServerMode().mode === "remote";
  const away = !!bot.host || remote;
  const [read, setRead] = useState<ClarifyLimit | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const saving = useRef(false);
  const asked = useRef(0); // the newest read or change: an older answer is dropped
  const linked = s.conn === "open";

  // read again when the link is back, and when the person comes back to the window (from a terminal, for one)
  useEffect(() => {
    if (away || !linked) return;
    let gone = false;
    const load = () => {
      if (saving.current) return;
      const id = ++asked.current;
      const current = () => !gone && id === asked.current;
      s.clarifyLimit(bot.name).then(
        (r) => {
          if (!current()) return;
          setRead(r);
          setErr("");
        },
        (e) => {
          if (!current()) return;
          setRead(null);
          setErr(errorLine(e, bot.display_name));
        },
      );
    };
    load();
    window.addEventListener("focus", load);
    return () => {
      gone = true;
      window.removeEventListener("focus", load);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bot.name, away, linked]);

  const save = async (seconds: (typeof TIMES)[number]) => {
    saving.current = true;
    asked.current++;
    setBusy(true);
    setErr("");
    try {
      const out = await s.clarifyLimitSet(bot.name, seconds);
      setRead({ seconds: out.seconds, old: out.old });
      if (out.outcome !== "ok") setErr(t("page.failed", { error: out.line ?? "" }));
    } catch (e) {
      // the write may have happened: only a fresh read says which time is in force
      const now = await s.clarifyLimit(bot.name).catch(() => null);
      setRead(now);
      // the older key was written since this page read the config: the row says it, not an error
      if (!now?.old) setErr(errorLine(e, bot.display_name));
    } finally {
      saving.current = false;
      setBusy(false);
    }
  };

  const unset = `hermes -p ${bot.name} config unset clarify.timeout`;
  const known = !!read && TIMES.some((n) => n === read.seconds);
  return (
    <div className="st-row ap-row-col bk" data-testid="wait-time" aria-busy={busy}>
      <div className="st-k">
        <b>{t("wait.title")}</b>
        <span>{t("wait.hint")}</span>
      </div>
      {away && <p className="bp-empty">{bot.host ? t("wait.offPeer", { bot: bot.display_name, label: bot.host.label }) : t("wait.offRemote")}</p>}
      {read?.old && (
        <p className="bp-note" data-testid="wait-old">
          {t("wait.old", { time: timeText(read.seconds) })} <code>{unset}</code>
        </p>
      )}
      {read && !read.old && (
        <div className="bk-acts">
          <Seg
            small
            label={t("wait.title")}
            value={String(read.seconds)}
            options={TIMES.map((n) => ({ value: String(n), label: timeText(n) }))}
            disabled={busy}
            onChange={(v) => void save(TIMES.find((n) => String(n) === v)!)}
            testId="wait-seg"
          />
          <span className="bk-st" role="status">{busy ? t("backup.saving") : !read.seconds ? t("wait.forever") : known ? "" : t("wait.now", { time: timeText(read.seconds) })}</span>
        </div>
      )}
      {err && <p className="bp-empty bad" role="alert" data-testid="wait-error">{err}</p>}
    </div>
  );
}
