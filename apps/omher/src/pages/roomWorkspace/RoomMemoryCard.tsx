// Pinned top Memory card inside a Room: surfaces the Lead/host bot's OMH project-memory rules (`memory.list`),
// inline review actions for pending candidates (`memory.approve` / `memory.reject`), recall-anchor pinning
// (`memory.pin`), and click-to-trace provenance (`memory.lineage`), alongside any room-specific `context.notes`.
import { useCallback, useEffect, useRef, useState } from "react";
import { t } from "../../i18n";
import { ChevronDown, CloseIcon, OmhBookIcon, Spinner } from "../../ui";
import {
  memoryApi,
  type MemoryLineageResult,
  type MemoryListResult,
  type MemoryRuleItem,
  type RoomMemoryApi,
} from "../../settings/memory/client";
import { errorLine } from "../kit";

export interface RoomMemoryCardProps {
  /** Lead or host profile whose OMH memory store governs this room. */
  bot: string | null;
  /** Room-scoped standing notes from `rooms.context` (shown under a separate label). */
  roomNotes: string;
  /** Optional test injection for the memory bridge client. */
  api?: RoomMemoryApi;
  /** Incremented when the room refreshes so newly captured rules surface automatically. */
  refreshToken?: number;
}

export function RoomMemoryCard({ bot, roomNotes, api = memoryApi, refreshToken = 0 }: RoomMemoryCardProps) {
  const [data, setData] = useState<MemoryListResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [lineageId, setLineageId] = useState<string | null>(null);
  const [lineage, setLineage] = useState<MemoryLineageResult | null>(null);
  const [lineageLoading, setLineageLoading] = useState(false);

  const reqSeq = useRef(0);
  const lineageSeq = useRef(0);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    if (!bot) {
      setData(null);
      return;
    }
    const seq = ++reqSeq.current;
    setLoading(true);
    try {
      const res = await api.list(bot, { limit: 60 });
      if (!alive.current || seq !== reqSeq.current) return;
      setData(res);
      setErr(null);
    } catch {
      if (!alive.current || seq !== reqSeq.current) return;
      // Older OMH or unavailable memory store stays quiet so the Room remains usable.
      setData(null);
    } finally {
      if (alive.current && seq === reqSeq.current) setLoading(false);
    }
  }, [api, bot]);

  useEffect(() => {
    lineageSeq.current += 1;
    setLineageId(null);
    setLineage(null);
    setLineageLoading(false);
    void load();
  }, [load, refreshToken]);

  const records = data?.records ?? [];
  const candidates = data?.candidates ?? [];
  const recordTextSet = new Set(records.map((r) => r.summary.trim().toLowerCase()));
  const noteLines = roomNotes
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !recordTextSet.has(line.toLowerCase()));
  const totalRules = records.length + noteLines.length;
  const pendingCount = candidates.length;

  const onApprove = async (candidate: MemoryRuleItem) => {
    if (!bot || busyId) return;
    setBusyId(candidate.id);
    setErr(null);
    try {
      await api.approve(candidate.id, bot);
      await load();
    } catch (e) {
      if (alive.current) setErr(errorLine(e, "OMH"));
    } finally {
      if (alive.current) setBusyId(null);
    }
  };

  const onDismiss = async (candidate: MemoryRuleItem) => {
    if (!bot || busyId) return;
    setBusyId(candidate.id);
    setErr(null);
    try {
      await api.reject(candidate.id, "dismissed in room", bot);
      await load();
    } catch (e) {
      if (alive.current) setErr(errorLine(e, "OMH"));
    } finally {
      if (alive.current) setBusyId(null);
    }
  };

  const onTogglePin = async (rec: MemoryRuleItem) => {
    if (!bot || busyId) return;
    setBusyId(rec.id);
    setErr(null);
    try {
      await api.pin(rec.id, !rec.pinned, bot);
      await load();
    } catch (e) {
      if (alive.current) setErr(errorLine(e, "OMH"));
    } finally {
      if (alive.current) setBusyId(null);
    }
  };

  const openLineage = async (rec: MemoryRuleItem) => {
    if (!bot) return;
    if (lineageId === rec.id) {
      lineageSeq.current += 1;
      setLineageId(null);
      setLineage(null);
      setLineageLoading(false);
      return;
    }
    const seq = ++lineageSeq.current;
    setLineageId(rec.id);
    setLineage(null);
    setLineageLoading(true);
    try {
      const res = await api.lineage(rec.id, bot);
      if (alive.current && seq === lineageSeq.current) setLineage(res);
    } catch (e) {
      if (alive.current && seq === lineageSeq.current) setErr(errorLine(e, "OMH"));
    } finally {
      if (alive.current && seq === lineageSeq.current) setLineageLoading(false);
    }
  };

  const previewRecords = records.slice(0, pendingCount > 0 ? 1 : 2);
  const previewNotes = records.length < 2 && pendingCount === 0 ? noteLines.slice(0, 2 - records.length) : [];
  const countText = totalRules === 1 ? t("rmw.memoryOneRule") : t("rmw.memoryRules", { count: totalRules });

  return (
    <section className={`rmm-card${expanded ? " open" : ""}`} data-testid="room-memory-card" aria-label={t("rmw.memoryTitle")}>
      <div className="rmm-head">
        <button
          type="button"
          className="rmm-head-btn"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
          data-testid="room-memory-toggle"
        >
          <span className="rmm-ic" aria-hidden="true">
            <OmhBookIcon size={13} />
          </span>
          <span className="rmm-title">{t("rmw.memoryTitle")}</span>
          {pendingCount > 0 && (
            <span className="rmm-new-pill" data-testid="room-memory-new-count">
              {t("rmw.memoryNew", { count: pendingCount })}
            </span>
          )}
          <span className="rmm-count">{countText}</span>
          <span className={`rmm-chev${expanded ? " open" : ""}`} aria-hidden="true">
            <ChevronDown size={11} />
          </span>
        </button>
      </div>

      {err && (
        <div className="rmm-err" role="alert" data-testid="room-memory-err">
          {err}
        </div>
      )}

      {!expanded ? (
        <div className="rmm-preview" data-testid="room-memory-preview">
          {candidates.slice(0, 1).map((cand) => (
            <div key={cand.id} className="rmm-row cand" data-testid={`room-mem-cand-${cand.id}`}>
              <span className="rmm-mark new" aria-hidden="true">!</span>
              <span className="rmm-text" title={cand.summary}>{cand.summary}</span>
              <span className="rmm-inline-acts">
                <button
                  type="button"
                  className="rmm-act ok"
                  disabled={busyId !== null}
                  onClick={() => void onApprove(cand)}
                  data-testid={`room-mem-approve-${cand.id}`}
                >
                  {t("rmw.memoryApprove")}
                </button>
                <button
                  type="button"
                  className="rmm-act"
                  disabled={busyId !== null}
                  onClick={() => void onDismiss(cand)}
                  data-testid={`room-mem-dismiss-${cand.id}`}
                >
                  {t("rmw.memoryDismiss")}
                </button>
              </span>
            </div>
          ))}
          {previewRecords.map((rec) => (
            <button
              key={rec.id}
              type="button"
              className="rmm-row rec"
              onClick={() => {
                setExpanded(true);
                void openLineage(rec);
              }}
              data-testid={`room-mem-rec-${rec.id}`}
            >
              <span className={`rmm-mark${rec.pinned ? " pin" : ""}`} aria-hidden="true">
                {rec.pinned ? "★" : "✓"}
              </span>
              <span className="rmm-text" title={rec.summary}>{rec.summary}</span>
              {rec.recall_count > 0 && (
                <span className="rmm-recalled">{t("rmw.memoryRecalled", { count: rec.recall_count })}</span>
              )}
            </button>
          ))}
          {previewNotes.map((line, i) => (
            <div key={`note-${i}`} className="rmm-row note">
              <span className="rmm-mark" aria-hidden="true">·</span>
              <span className="rmm-text" title={line}>{line}</span>
              <span className="rmm-note-tag">{t("rmw.memoryRoomNotes")}</span>
            </div>
          ))}
          {totalRules === 0 && pendingCount === 0 && (
            <div className="rmm-empty">{loading ? t("rmw.memoryLoading") : t("rmw.memoryEmpty")}</div>
          )}
        </div>
      ) : (
        <div className="rmm-body" data-testid="room-memory-expanded">
          {candidates.length > 0 && (
            <div className="rmm-group">
              <div className="rmm-gh">{t("rmw.memoryPending")}</div>
              {candidates.map((cand) => (
                <div key={cand.id} className="rmm-row cand" data-testid={`room-mem-cand-${cand.id}`}>
                  <span className="rmm-mark new" aria-hidden="true">!</span>
                  <span className="rmm-text">{cand.summary}</span>
                  <span className="rmm-inline-acts">
                    <button
                      type="button"
                      className="rmm-act ok"
                      disabled={busyId !== null}
                      onClick={() => void onApprove(cand)}
                      data-testid={`room-mem-approve-${cand.id}`}
                    >
                      {t("rmw.memoryApprove")}
                    </button>
                    <button
                      type="button"
                      className="rmm-act"
                      disabled={busyId !== null}
                      onClick={() => void onDismiss(cand)}
                      data-testid={`room-mem-dismiss-${cand.id}`}
                    >
                      {t("rmw.memoryDismiss")}
                    </button>
                  </span>
                </div>
              ))}
            </div>
          )}

          {records.length > 0 && (
            <div className="rmm-group">
              {records.map((rec) => {
                const isSelected = lineageId === rec.id;
                return (
                  <div key={rec.id} className="rmm-rec-wrap">
                    <div className={`rmm-row rec${isSelected ? " active" : ""}`}>
                      <button
                        type="button"
                        className="rmm-rec-main"
                        onClick={() => void openLineage(rec)}
                        data-testid={`room-mem-rec-${rec.id}`}
                      >
                        <span className={`rmm-mark${rec.pinned ? " pin" : ""}`} aria-hidden="true">
                          {rec.pinned ? "★" : "✓"}
                        </span>
                        <span className="rmm-text">{rec.summary}</span>
                        {rec.recall_count > 0 && (
                          <span className="rmm-recalled">{t("rmw.memoryRecalled", { count: rec.recall_count })}</span>
                        )}
                      </button>
                      <button
                        type="button"
                        className={`rmm-pin-btn${rec.pinned ? " on" : ""}`}
                        disabled={busyId !== null}
                        aria-label={rec.pinned ? t("rmw.memoryUnpin") : t("rmw.memoryPin")}
                        title={rec.pinned ? t("rmw.memoryUnpin") : t("rmw.memoryPin")}
                        onClick={() => void onTogglePin(rec)}
                        data-testid={`room-mem-pin-${rec.id}`}
                      >
                        {rec.pinned ? "★" : "☆"}
                      </button>
                    </div>

                    {isSelected && (
                      <div className="rmm-lineage" data-testid="room-memory-lineage">
                        <div className="rmm-lineage-h">
                          <span>{t("rmw.memoryLineageTitle")}</span>
                          <button
                            type="button"
                            className="rmm-lineage-x"
                            aria-label={t("page.close")}
                            onClick={() => {
                              lineageSeq.current += 1;
                              setLineageId(null);
                              setLineage(null);
                              setLineageLoading(false);
                            }}
                          >
                            <CloseIcon />
                          </button>
                        </div>
                        {lineageLoading ? (
                          <div className="rmm-lineage-empty"><Spinner /></div>
                        ) : lineage && (lineage.ancestors.length > 0 || lineage.descendants.length > 0) ? (
                          <div className="rmm-lineage-list">
                            {lineage.ancestors.length > 0 && (
                              <div>
                                <div className="rmm-lineage-sub">{t("rmw.memoryDerivedFrom")}</div>
                                {lineage.ancestors.map((a) => (
                                  <div key={a.record_id} className="rmm-lineage-node">
                                    <span className="mono">{a.record_id}</span>
                                    <span>{a.summary}</span>
                                  </div>
                                ))}
                              </div>
                            )}
                            {lineage.descendants.length > 0 && (
                              <div>
                                <div className="rmm-lineage-sub">{t("rmw.memoryDerivedInto")}</div>
                                {lineage.descendants.map((d) => (
                                  <div key={d.record_id} className="rmm-lineage-node">
                                    <span className="mono">{d.record_id}</span>
                                    <span>{d.summary}</span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        ) : (
                          <div className="rmm-lineage-empty">{t("rmw.memoryLineageEmpty")}</div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {noteLines.length > 0 && (
            <div className="rmm-group">
              <div className="rmm-gh">{t("rmw.memoryRoomNotes")}</div>
              {noteLines.map((line, i) => (
                <div key={`exp-note-${i}`} className="rmm-row note">
                  <span className="rmm-mark" aria-hidden="true">·</span>
                  <span className="rmm-text">{line}</span>
                </div>
              ))}
            </div>
          )}

          {totalRules === 0 && pendingCount === 0 && (
            <div className="rmm-empty">{t("rmw.memoryEmpty")}</div>
          )}
        </div>
      )}
    </section>
  );
}
