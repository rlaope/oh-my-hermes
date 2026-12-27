// Site logins › Recent use (BOUNDARY rule 124): when the bot last filled in or saved a login, from its own chat history.
// Read only when the person opens this part, each time anew, and kept only while it is open.
import { useEffect, useRef, useState } from "react";
import type { LoginUse, SavedLogin } from "../../lib/protocol";
import { locale, t } from "../../i18n";
import { useStore, VaultFail } from "../../state/store";
import { MANAGER, unread } from "./vault";

const when = (at: number) => new Date(at * 1000).toLocaleString(locale(), { dateStyle: "medium", timeStyle: "short" });

export function RecentUse({ bot, botName, rows }: { bot: string; botName: string; /** null while no list was read. */ rows: readonly SavedLogin[] | null }) {
  const s = useStore();
  const [open, setOpen] = useState(false);
  const [uses, setUses] = useState<LoginUse[] | null>(null);
  const [fail, setFail] = useState("");
  const latest = useRef(0);
  useEffect(() => () => void latest.current++, []);

  const toggle = async () => {
    const n = ++latest.current; // an answer for a part that was closed meanwhile is not taken
    setUses(null);
    setFail("");
    setOpen(!open);
    if (open) return;
    try {
      const got = await s.vault("logins.used", { bot });
      if (n === latest.current) setUses(got.rows);
    } catch (e) {
      if (n === latest.current) setFail(e instanceof VaultFail ? e.code : "failed");
    }
  };
  const line = (u: LoginUse) => {
    // two logins of one site look alike here: the username as the list has it now, and only while it is for that site
    const saved = rows?.find((r) => r.id === u.login);
    // not "no longer": the bot can have saved it after the list was read
    const which = !rows || !u.login ? "" : !saved ? t("vl.use.gone") : saved.origin === u.origin ? t("vl.use.now", { user: saved.identifier }) : t("vl.use.moved");
    const from = u.backend === "browser" ? t("vl.use.browser") : u.backend === "local" ? "" : t("vl.use.from", { name: MANAGER[u.backend] });
    return [t(u.action === "fill" ? "vl.use.fill" : "vl.use.saved", { at: when(u.at) }), from, which].filter(Boolean).join(" · ");
  };

  return (
    <>
      <h3 className="st-gh">{t("vl.use")}</h3>
      <button type="button" className="st-btn" aria-expanded={open} onClick={() => void toggle()} data-testid="vl-use">
        {t(open ? "vl.use.hide" : "vl.use.show")}
      </button>
      {open && (
        <div data-testid="vl-uses">
          <div className="st-grp vl-uses">
            {uses?.map((u) => (
              <div key={`${u.action} ${u.backend} ${u.origin} ${u.login}`} className="vl-row" data-testid="vl-used">
                <span className="svc-name">
                  <b dir="ltr">{u.origin.startsWith("http://") ? u.origin : u.host}</b>
                  {u.reads_as && <span className="vl-warn">{t("secure.readsAs", { name: u.reads_as })}</span>}
                  <span>{line(u)}</span>
                </span>
              </div>
            ))}
            {!uses?.length && (
              <p className="svc-none" role={fail ? "alert" : "status"} data-testid="vl-use-none">
                {fail ? t(fail === "forbidden" || fail === "unsupported" ? unread(fail) : "vl.use.fail", { bot: botName }) : t(uses ? "vl.use.none" : "vl.use.reading")}
              </p>
            )}
          </div>
          <p className="st-note" data-testid="vl-use-about">{t("vl.use.about")}</p>
          {!rows && uses?.some((u) => u.login) && <p className="st-note" data-testid="vl-use-names">{t("vl.use.names", { bot: botName })}</p>}
        </div>
      )}
    </>
  );
}
