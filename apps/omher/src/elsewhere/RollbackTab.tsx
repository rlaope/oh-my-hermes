import { useCallback, useEffect, useState } from "react";
import type { Bot, OpMap } from "../lib/protocol";
import { getStore, useStore } from "../state/store";
import { t } from "../i18n";
import { Spinner } from "../ui";

type Checkpoint = OpMap["rollback.list"]["result"]["checkpoints"][number];

function formatTs(ts: Checkpoint["ts"]): string {
  if (ts === null || ts === undefined || ts === "") return "";
  if (typeof ts === "number") {
    const ms = ts > 1e12 ? ts : ts * 1000;
    return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  return String(ts);
}

/** Right-panel Checkpoints viewer: shadow-git rollback list, diff inspection, and confirm-gated restore (rule 86). */
export function RollbackTab({ bot }: { bot: Bot }) {
  const s = useStore();
  const session = s.ui.thread ?? undefined;
  const [loading, setLoading] = useState(true);
  const [enabled, setEnabled] = useState(true);
  const [items, setItems] = useState<Checkpoint[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [diffHash, setDiffHash] = useState<string | null>(null);
  const [diffText, setDiffText] = useState<string>("");
  const [diffLoading, setDiffLoading] = useState(false);
  const [confirmHash, setConfirmHash] = useState<string | null>(null);
  const [busyHash, setBusyHash] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(
    async (cancelled?: () => boolean) => {
      setLoading(true);
      setError(null);
      try {
        const res = await getStore().actions.rollbackList(bot.name, session);
        if (cancelled?.()) return;
        setEnabled(res.enabled);
        setItems(res.checkpoints);
      } catch (e) {
        if (cancelled?.()) return;
        setError(e instanceof Error ? e.message : String(e));
        setItems([]);
      } finally {
        if (!cancelled?.()) setLoading(false);
      }
    },
    [bot.name, session],
  );

  useEffect(() => {
    let dead = false;
    setDiffHash(null);
    setDiffText("");
    setConfirmHash(null);
    setNotice(null);
    void load(() => dead);
    return () => {
      dead = true;
    };
  }, [load]);

  const openDiff = async (hash: string) => {
    if (diffHash === hash) {
      setDiffHash(null);
      setDiffText("");
      return;
    }
    setDiffHash(hash);
    setDiffLoading(true);
    try {
      const res = await getStore().actions.rollbackDiff(bot.name, hash, session);
      setDiffText([res.stat, res.diff].filter(Boolean).join("\n\n") || "(empty diff)");
    } catch (e) {
      setDiffText(e instanceof Error ? e.message : String(e));
    } finally {
      setDiffLoading(false);
    }
  };

  const restore = async (hash: string) => {
    setBusyHash(hash);
    setNotice(null);
    try {
      const res = await getStore().actions.rollbackRestore(bot.name, hash, { session });
      if (res.success) {
        setNotice(t("rb.restored", { hash: (res.restored_to || hash).slice(0, 8) }));
        setConfirmHash(null);
        await load();
      } else {
        setNotice(t("rb.failed", { error: res.error || res.reason || "unknown" }));
      }
    } catch (e) {
      setNotice(t("rb.failed", { error: e instanceof Error ? e.message : String(e) }));
    } finally {
      setBusyHash(null);
    }
  };

  return (
    <div className="pn-tool-body" data-testid="rollback-tab">
      <div className="pn-head-row">
        <span className="pn-h">{t("rb.title")}</span>
        <button type="button" className="pn-btn" onClick={() => void load()} disabled={loading} data-testid="rollback-refresh">
          {t("rb.refresh")}
        </button>
      </div>
      {notice && (
        <div className="pn-note" role="status" data-testid="rollback-notice">
          {notice}
        </div>
      )}
      {error && (
        <div className="pn-empty" role="alert">
          {error}
        </div>
      )}
      {loading && <Spinner />}
      {!loading && !error && !enabled && <div className="pn-empty">{t("rb.disabled")}</div>}
      {!loading && !error && enabled && items.length === 0 && <div className="pn-empty">{t("rb.empty")}</div>}
      {!loading && items.length > 0 && (
        <ul className="pn-list">
          {items.map((cp) => {
            const when = formatTs(cp.ts);
            return (
              <li key={cp.hash} className="pn-card" data-testid={`checkpoint-${cp.hash}`}>
                <div className="pn-card-top">
                  <code className="pn-mono">{cp.hash.slice(0, 8)}</code>
                  {when && <span className="pn-sub">{when}</span>}
                </div>
                {cp.label && <div className="pn-card-title">{cp.label}</div>}
                <div className="pn-actions">
                  <button type="button" className="pn-btn" onClick={() => void openDiff(cp.hash)}>
                    {t("rb.diff")}
                  </button>
                  {confirmHash === cp.hash ? (
                    <>
                      <button
                        type="button"
                        className="pn-btn pn-btn-danger"
                        disabled={busyHash === cp.hash}
                        onClick={() => void restore(cp.hash)}
                        data-testid={`checkpoint-confirm-${cp.hash}`}
                      >
                        {t("rb.confirmRestore")}
                      </button>
                      <button type="button" className="pn-btn" onClick={() => setConfirmHash(null)}>
                        {t("rb.cancel")}
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="pn-btn"
                      onClick={() => setConfirmHash(cp.hash)}
                      data-testid={`checkpoint-restore-${cp.hash}`}
                    >
                      {t("rb.restore")}
                    </button>
                  )}
                </div>
                {diffHash === cp.hash && (
                  <pre className="pn-pre" data-testid="rollback-diff-view">
                    {diffLoading ? "…" : diffText}
                  </pre>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
