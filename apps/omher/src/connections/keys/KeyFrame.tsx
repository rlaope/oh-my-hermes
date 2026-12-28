// The top of the views of model keys and app keys: the way back, the title, and why there is no list.
import type { ReactNode } from "react";
import { t } from "../../i18n";
import { serverLabel, useServerMode } from "../../app/remote";
import { off } from "../vault/VaultView";
import type { useKeyList } from "./useKeyList";
import "../../settings/accounts/accounts.css";
import "../vault/vault.css";

export function KeyFrame({ list, title, reading, unread, testid, onBack, children }: {
  list: Omit<ReturnType<typeof useKeyList>, "rows"> & { rows: readonly unknown[] | null };
  title: string;
  reading: string;
  unread: string;
  testid: string;
  onBack: () => void;
  children: ReactNode;
}) {
  const server = useServerMode();
  const { said, busy, blocked, fail, rows } = list;
  return (
    <div ref={list.root} className="vl" data-testid={testid} {...list.keys}>
      <p className="vh" role="alert">{said?.bad ? said.text : ""}</p>
      <p className="vh" role="status">{said && !said.bad ? said.text : ""}</p>
      <div className="svc-dhead">
        <button type="button" className="st-btn" {...off(busy)} onClick={() => list.leave(onBack)} autoFocus data-testid="vl-back">
          {t("cn.back")}
        </button>
        {!list.phone && (
          <button type="button" className="st-btn" {...off(list.reading || busy)} onClick={() => !list.reading && !busy && void list.read()} data-testid="vl-again">
            {t(list.reading ? "cn.checking" : "cn.again")}
          </button>
        )}
      </div>
      <div className="svc-title">
        <h2>{title}</h2>
      </div>
      {server.mode === "remote" && <p className="st-note">{t("secure.on", { server: serverLabel(server) })}</p>}
      {blocked && <p className="st-grp svc-none" data-testid="vl-blocked">{t(blocked)}</p>}
      {fail && !list.reading && (
        <p className="st-grp svc-none" role="alert" data-testid="vl-fail">
          {[fail === "forbidden" ? t("kv.phone") : unread, rows ? t("vl.before") : ""].filter(Boolean).join(" ")}
        </p>
      )}
      {!rows && list.reading && <p className="st-grp svc-none" role="status">{reading}</p>}
      {rows && children}
    </div>
  );
}

/** What came of a change, in the form or above the list. */
export const Result = ({ said }: { said: { text: string; bad: boolean } | null }) =>
  said && (
    <p className={said.bad ? "vl-said bad" : "vl-said"} data-testid="vl-said">
      {said.text}
    </p>
  );
