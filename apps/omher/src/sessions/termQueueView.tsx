import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { draftRevision, setDraft } from "../app/drafts";
import { NARROW_QUERY } from "../app/narrow";
import { append, change, copyOutbox, editOutbox, enqueueOutbox, makeItem, removeOutbox, useOfflineOutbox, type OutboxItem } from "../chat/offlineOutbox";
import { locale, t, type Key } from "../i18n";
import { replyUnconfirmed } from "../lib/bridge";
import type { TermQueueItem } from "../lib/protocol";
import { maskSecrets } from "../lib/secrets";
import { getStore } from "../state/store";
import type { SessionRec } from "./agents";
import { getSessions } from "./sessions";
import { changed, type DeliverState } from "./termDeliver";
import { getTermShare } from "./termShare";
import { beginQueueAdd, forgetQueue, mutateQueue, reviewTargets, savedQueues, watchOpenQueue, watchSavedQueues } from "./termQueueRecovery";
import { earlierTarget, formatScheduleClock, isQueueItemReady, mergeTermQueue, parseScheduleClock, queueIdentity, queueScope, serverRows, type QueueRow } from "./termQueue";

export function notSentWhy(st: DeliverState): string | null {
  if (st.phase === "waiting") return t(`tchat.hold.${st.hold}` as Key);
  if (st.phase === "typing" || st.phase === "placed") return t("tq.check");
  if (st.outcome === "typed") return null;
  return t(`tshare.${st.outcome}.${st.why}` as Key);
}

export function identityOf(rec: SessionRec) {
  return queueIdentity(rec, getSessions().deliverLook(rec.id)?.front);
}

const lockName = (scope: string) => "omher.outbox." + scope;
const queueTextLimit = 8_000; // Bridge _TERM_QUEUE_TEXT_MAX counts Unicode code points.
const queueFailure = () => new Error(t("tq.failed"));
const failureText = (error: unknown) => error instanceof Error ? error.message : t("tq.failed");

// Each visible copy waits for its own sender, including copies from closed terminals.
// The lock and attempt check let us flag an interruption without ever typing from an effect.
function SendingStatus({ item, onError }: { item: OutboxItem; onError: (message: string) => void }) {
  useEffect(() => {
    if (!navigator.locks) return;
    const controller = new AbortController();
    const { signal } = controller;
    void navigator.locks.request(lockName(item.target), { signal }, () =>
      editOutbox(rows => change(rows, item, "unknown"))
    ).catch(error => {
      if (!signal.aborted) onError(failureText(error));
    });
    return () => controller.abort();
  }, [item.target, item.id, item.attempt, onError]);
  return <span role="status">{t("oob.sending")}</span>;
}

async function claim(row: QueueRow) {
  return editOutbox(rows => {
    let source = row.local;
    if (!source) {
      if (rows.some(it => it.kind === "term" && it.serverId === row.id)) return;
      source = makeItem({ kind: "term", target: row.session_id, text: row.text, scheduledAt: row.scheduled_at, serverId: row.id });
      append(rows, source);
    }
    if (source.kind !== "term" || (source.phase !== "pending" && source.phase !== "failed")) return;
    if (!change(rows, source, "sending")) return;
    return { ...source, phase: "sending" as const, attempt: source.attempt + 1 };
  });
}

interface QueueProps {
  rec: SessionRec;
  identity: string | null;
  draftKey: string;
  narrow: boolean;
  connected: boolean;
  busy: boolean;
  onSent: (text: string) => void;
}

export function useTermQueue({ rec, identity, draftKey, narrow, connected, busy, onSent }: QueueProps) {
  const snapshot = useOfflineOutbox(narrow);
  const [scope, setScope] = useState("");
  const [saved, setSaved] = useState(false);
  const [server, setServer] = useState<TermQueueItem[]>([]);
  const [old, setOld] = useState<{ items: TermQueueItem[]; local: Set<string> } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [scheduling, setScheduling] = useState(false);
  const [clock, setClock] = useState("");
  const [now, setNow] = useState(Date.now);
  const [updating, setUpdating] = useState(false);
  const [textOnly, setTextOnly] = useState(true);
  const [hasDraft, setHasDraft] = useState(false);
  const input = useRef<{ text: string; restore?: () => void } | null>(null);
  const onScheduleInput = useCallback((text: string, plain: boolean, restore?: () => void) => {
    input.current = plain ? { text, restore } : null;
    setHasDraft(!!text.trim());
    setTextOnly(plain);
  }, []);
  const working = useRef(false);
  const active = useRef(false);
  const outstanding = useRef(0);
  const generation = useRef(0);
  const canSend = useRef(false);
  const { termQueueList, termQueueAdd, termQueueCancel } = getStore().actions;
  const rows = mergeTermQueue(server, snapshot.rows, scope);

  useLayoutEffect(() => {
    active.current = true;
    const store = getStore();
    const unsubscribe = store.subscribe(() => {
      const { conn, ui } = store.getState();
      if (conn !== "open" || ui.view !== "session" || ui.session !== rec.id) generation.current++;
    });
    const hidden = () => { if (document.hidden) generation.current++; };
    document.addEventListener("visibilitychange", hidden);
    return () => {
      document.removeEventListener("visibilitychange", hidden);
      unsubscribe();
      active.current = false;
      generation.current++;
    };
  }, [rec.id, narrow]);
  useLayoutEffect(() => { canSend.current = !busy && connected && narrow; }, [busy, connected, narrow]);

  useEffect(() => {
    if (!identity || !rec.linkId || !narrow) return;
    let alive = true;
    void queueScope(identity, rec.linkId).then(key => { if (alive) setScope(key); }).catch(() => setError(t("tq.target")));
    return () => { alive = false; };
  }, [identity, rec.linkId, narrow]);

  useEffect(() => {
    if (!narrow || !scope) return;
    const update = () => {
      const known = savedQueues();
      setSaved([...known.keys()].some(target => target !== scope));
      if (rec.linkId && (known.has(scope) || snapshot.rows.some(it => it.kind === "term" && it.target === scope))) watchOpenQueue(scope, rec.linkId);
    };
    update();
    return watchSavedQueues(update);
  }, [scope, narrow, rec.linkId, snapshot.rows]);

  const refresh = useCallback(async () => {
    if (!scope || !connected || !narrow) return;
    const n = ++outstanding.current;
    try {
      const result = await termQueueList(scope);
      if (n === outstanding.current) setServer(serverRows(result.items, scope));
    } catch { if (n === outstanding.current) setError(t("tq.failed")); }
  }, [scope, connected, narrow, termQueueList]);
  useEffect(() => {
    void refresh();
    return () => { outstanding.current++; };
  }, [refresh]);

  const nextTime = Math.min(...rows.flatMap(row => row.scheduled_at && row.scheduled_at > now ? [row.scheduled_at] : []));
  useEffect(() => {
    if (!narrow || !Number.isFinite(nextTime)) return;
    const h = setTimeout(() => setNow(Date.now()), Math.max(0, nextTime - Date.now()));
    return () => clearTimeout(h);
  }, [narrow, nextTime]);

  const current = () => {
    const { ui } = getStore().getState();
    const live = getSessions().getState().list.find(r => r.id === rec.id);
    return active.current && !document.hidden && matchMedia(NARROW_QUERY).matches && ui.view === "session" &&
      ui.session === rec.id && !!live?.termChat && live.linkId === rec.linkId &&
      live.termDraft === rec.termDraft && identityOf(live) === identity;
  };
  const deliveryGuard = () => {
    const at = generation.current;
    const bound = getSessions().deliverLook(rec.id)?.front;
    return () => {
      const front = getSessions().deliverLook(rec.id)?.front;
      return !!bound && !!front && !changed(bound, front) && current() && generation.current === at &&
        getStore().getState().conn === "open" && getSessions().canType(rec.id);
    };
  };

  const reportSent = (text: string, st: DeliverState) => {
    onSent(text);
    setError(st.phase === "done" && st.outcome === "typed" && "dropped" in st && st.dropped ? t("tshare.keysDropped") : null);
  };

  const run = async (job: () => Promise<void>): Promise<string | null> => {
    if (working.current) return t("tq.failed");
    working.current = true;
    setUpdating(true);
    setError(null);
    try {
      await job();
      return null;
    } catch (e) {
      const message = failureText(e);
      setError(message);
      return message;
    } finally {
      working.current = false;
      setUpdating(false);
    }
  };

  const add = (text: string, scheduledAt: number | null = null) => run(async () => {
    if (!scope || !identity || !rec.linkId || !current()) throw new Error(t("tq.target"));
    if (maskSecrets(text) !== text) throw new Error(t("oob.secret"));
    if (connected && [...text].length > queueTextLimit)
      throw new Error(t("tq.tooLong", { limit: queueTextLimit.toLocaleString(locale()) }));
    watchOpenQueue(scope, rec.linkId);
    if (!connected) {
      await enqueueOutbox(makeItem({ kind: "term", target: scope, text, scheduledAt }));
      return;
    }
    await mutateQueue(scope, queueFailure, async () => {
      if (!current()) throw new Error(t("tq.target"));
      let settle;
      try { settle = beginQueueAdd(scope); }
      catch { throw new Error(t("oob.storage")); }
      const n = ++outstanding.current;
      try {
        const { item, items } = await termQueueAdd(scope, text, scheduledAt);
        const next = serverRows(items, scope);
        if (!next.some(it => it.id === item.id && it.text === text && it.scheduled_at === scheduledAt)) throw queueFailure();
        settle(true);
        if (n === outstanding.current) setServer(next);
      } catch (e) {
        let reason: Key = "tq.failed";
        if (e && typeof e === "object" && "code" in e && !replyUnconfirmed(e)) {
          settle(false);
          reason = e.code === "limit_exceeded" ? "tq.full" : "tq.refused";
        }
        void refresh();
        throw new Error(t(reason));
      }
    });
  });

  const schedule = async () => {
    const draft = input.current;
    const revision = draftRevision(draftKey);
    const at = parseScheduleClock(clock);
    if (!draft?.text.trim() || at === null || await add(draft.text, at)) return;
    if (draft === input.current && revision === draftRevision(draftKey)) {
      if (draft.restore) draft.restore();
      else setDraft(draftKey, "");
    }
    setScheduling(false);
    setClock("");
  };

  const cancel = (row: QueueRow) => mutateQueue(row.session_id, queueFailure, async () => {
    const eligible = row.review ? await reviewTargets(scope, rec.id) : null;
    if (!current() || (eligible && !eligible(row.session_id))) throw new Error(t("tq.target"));
    const n = ++outstanding.current;
    const stamp = savedQueues().get(row.session_id);
    const result = await termQueueCancel(row.id);
    if (typeof result?.removed !== "boolean" || !Array.isArray(result.items) ||
        result.items.some(it => it.id === row.id)) throw queueFailure();
    if (!result.items.some(it => it.session_id === row.session_id)) forgetQueue(row.session_id, stamp);
    if (n === outstanding.current) {
      setServer(serverRows(result.items, scope));
      setOld(prev => prev && { ...prev, items: prev.items.filter(it => it.id !== row.id) });
    }
    return result.removed;
  });

  const discard = (row: QueueRow) => run(async () => {
    if (row.local) {
      if (!await removeOutbox(row.local)) throw queueFailure();
      if (row.local.kind === "term" && row.local.serverId) void refresh();
    } else await cancel(row);
  });

  // Rule 101. Reserve a local recovery copy before removing the server row. Only the
  // winner of that atomic removal can ask termShare for one screen-checked delivery.
  const send = (row: QueueRow) => run(async () => {
    const isCurrent = deliveryGuard();
    const stillReady = () => !!scope && !!identity && isCurrent() && canSend.current;
    if (!navigator.locks) throw new Error(t("oob.locks"));
    await navigator.locks.request(lockName(scope), { ifAvailable: true }, async lock => {
      if (!lock || row.review || row.session_id !== scope || !stillReady() || !isQueueItemReady(row, busy, connected))
        throw new Error(t("tq.target"));
      const item = await claim(row);
      if (!item) throw queueFailure();
      const finish = (phase: "failed" | "unknown" | null) => editOutbox(rows => change(rows, item, phase));
      if (!row.local) {
        if (!stillReady()) {
          await finish(null);
          throw new Error(t("tq.target"));
        }
        let removed;
        try { removed = await cancel(row); }
        catch {
          await finish("unknown");
          void refresh();
          throw queueFailure();
        }
        if (!removed) {
          await finish(null);
          throw queueFailure();
        }
      }
      if (!stillReady()) {
        await finish("failed");
        throw new Error(t("tq.target"));
      }
      const st = await getTermShare().send(rec.id, item.text, isCurrent);
      const why = notSentWhy(st);
      if (why) {
        await finish(st.phase === "waiting" || (st.phase === "done" && st.outcome === "refused") ? "failed" : "unknown");
        throw new Error(why);
      }
      reportSent(item.text, st);
      await finish(null);
    });
  });

  const review = () => run(async () => {
    if (old) return setOld(null);
    const known = savedQueues();
    const items = connected ? (await termQueueList()).items : [];
    const eligible = await reviewTargets(scope, rec.id);
    if (!current()) return;
    if (connected) {
      // A prior add may have been refused, or its last cancellation acknowledged on another tab.
      const remaining = new Set(items.map(item => item.session_id));
      for (const [target, stamp] of known) {
        if (!eligible(target) || remaining.has(target)) continue;
        await mutateQueue(target, queueFailure, async () => forgetQueue(target, stamp)).catch(() => undefined);
      }
    }
    const local = new Set(snapshot.rows.filter(it => it.kind === "term" && eligible(it.target)).map(it => it.id));
    setOld({ items: items.filter(it => eligible(it.session_id) &&
      (earlierTarget(it.session_id, scope) || known.has(it.session_id))), local });
  });

  // V1 terminal IDs cannot be associated with an active target. Older server queues
  // are read on request only and are never passed to the Send now handler.
  for (const it of snapshot.rows) {
    if ((it.kind === "legacy" && it.source === "term") ||
        (old?.local.has(it.id) && it.target !== scope)) {
      rows.push({ id: it.id, session_id: it.target, text: it.text, created_at: it.createdAt,
        scheduled_at: null, local: it, review: true });
    }
  }
  for (const it of old?.items ?? []) {
    if (!rows.some(row => row.local?.kind === "term" && row.local.serverId === it.id)) rows.push({ ...it, review: true });
  }
  const hasOlder = saved || snapshot.rows.some(it => it.kind === "term" && it.target !== scope);
  const olderButton = (
    <button type="button" className="tq-btn" disabled={updating} data-testid="term-queue-older"
      aria-expanded={!!old} onClick={() => void review()}>
      {old ? t("tq.hide") : t("tq.review")}
    </button>
  );
  const showOlder = !scheduling && (!!old || (hasOlder && !rows.length));
  const warning = error || snapshot.error || (rows.length && !navigator.locks ? t("oob.locks") : null);
  const panel = narrow && (rows.length > 0 || !connected || hasOlder || old || scheduling || warning) && (
    <section className="tq-bar" aria-label={t("tq.title")} data-testid="term-pending-queue">
      <div className="tq-head">
        {showOlder ? olderButton : <span>{rows.length ? t("tq.count", { n: rows.length }) : t("tq.title")}</span>}
        <button type="button" className="tq-btn" onClick={() => setScheduling(!scheduling)}
          data-testid="term-queue-schedule-toggle">{t("tq.scheduleBtn")}</button>
      </div>
      {!connected && <div>{t("tq.offlineHint")}</div>}
      {warning && <div role="alert">
        {warning}
        {error && <button type="button" className="tq-btn" aria-label={t("tchat.outcome.dismiss")} onClick={() => setError(null)}>✕</button>}
      </div>}
      {scheduling && (
        <div className="tq-sched-row" data-testid="term-queue-schedule-form">
          <input type="time" className="tq-sched-input" aria-label={t("tq.scheduleAt")} value={clock}
            onChange={e => setClock(e.target.value)} data-testid="term-queue-schedule-input" />
          <button type="button" className="tq-btn primary" disabled={!hasDraft || !textOnly || updating || !clock}
            onClick={() => void schedule()} data-testid="term-queue-schedule-apply">{t("tq.scheduleApply")}</button>
          {!textOnly && <span>{t("tq.textOnly")}</span>}
          {olderButton}
        </div>
      )}
      {old && !rows.some(row => row.review) && <span role="status">{t("tq.empty")}</span>}
      <div className="tq-list">
        {rows.map(item => {
          const inFlight = item.local?.phase === "sending" ? item.local : null;
          const ready = !item.review && !!navigator.locks && !inFlight && isQueueItemReady(item, busy, connected, now);
          return (
            <div key={item.local?.id ?? item.id} className="tq-item" data-testid="term-queue-item" data-ready={ready}>
              <span className="tq-text">{item.text}</span>
              <span className="tq-meta">
                {item.local && <span className="tq-badge">{t("tq.offlineTag")}</span>}
                {item.local?.phase === "failed" && <span>{t("tq.cancelled")}</span>}
                {inFlight && <SendingStatus item={inFlight} onError={setError} />}
                {item.scheduled_at !== null && <span className="tq-badge" data-testid="term-queue-scheduled-badge">
                  {t("tq.scheduledAt", { time: formatScheduleClock(item.scheduled_at) })}
                </span>}
                {ready && <span className="tq-badge ready" data-testid="term-queue-ready-badge">{t("tq.ready")}</span>}
                {item.review || !navigator.locks ? <>
                  <span>{item.local?.phase === "unknown" ? t("tq.uncertain") : t("tq.check")}</span>
                  <button type="button" className="tq-btn" data-testid="term-queue-copy"
                    onClick={() => void run(() => item.local ? copyOutbox(item.local) : navigator.clipboard.writeText(item.text))}>{t("oob.copy")}</button>
                </> : (
                  <button type="button" className="tq-btn primary" disabled={!ready || updating}
                    onClick={() => void send(item)} data-testid="term-queue-send-now">↑ {t("tq.sendNow")}</button>
                )}
                <button type="button" className="tq-btn" aria-label={t("tq.discard")}
                  disabled={updating || !!inFlight || (!item.local && !connected)}
                  onClick={() => void discard(item)} data-testid="term-queue-discard">✕</button>
              </span>
            </div>
          );
        })}
      </div>
    </section>
  );
  return { add, working, setError, onScheduleInput, openSchedule: () => setScheduling(true), panel, deliveryGuard, reportSent };
}
