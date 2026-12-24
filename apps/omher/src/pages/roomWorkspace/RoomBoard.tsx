// Room-embedded 5-column Factory Board (`To do · Working · Checking · Needs you · Done`):
// - Top bar: member roster strip (with live activity dots & Lead badge) + optional Hermes board selector.
// - Inline actions on Needs you cards only: existing safe writes (`rooms.approve`, `rooms.retry/discard`,
//   `kanban.unblock` + optional `kanban.comment`), preserving Deny-first for risky commands.
// - Click a Kanban card to open the existing `ItemPage` modal; click a /dag card to jump to that bot's Plans tab.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Bot, OpMap } from "../../lib/protocol";
import type { KanbanBoard } from "../../lib/kanbanBoard";
import { t, type Key } from "../../i18n";
import { Avatar, CloseIcon, IconButton, ModelIcon } from "../../ui";
import { PoseAvatar } from "../../ui/LiveAvatar";
import { poseForTool, type Pose } from "../../state/avatarScene";
import { resolveRoomBot } from "../../sidebar/RoomsSection";
import { ItemPage } from "../../items/ItemsView";
import { kanbanComment, kanbanUnblock } from "../../items/client";
import {
  ROOM_BOARD_COLUMNS,
  type RoomBoardCard,
  type RoomBoardColumn,
  type RoomMemberActivity,
  type RoomPendingAction,
} from "./roomBoardModel";
import { errorLine } from "../kit";

type RoomMemberMeta = NonNullable<OpMap["rooms.state"]["result"]["room_members"]>[number];

const COL_LABEL: Record<RoomBoardColumn, Key> = {
  todo: "rmw.colTodo",
  working: "rmw.colWorking",
  checking: "rmw.colChecking",
  needs_you: "rmw.colNeeds",
  done: "rmw.colDone",
};

function ColIcon({ col }: { col: RoomBoardColumn }) {
  const p = { width: 12, height: 12, viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", strokeWidth: 1.6, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
  if (col === "working") {
    return (
      <svg {...p} aria-hidden="true">
        <path d="M8 2.5a5.5 5.5 0 1 1-4.8 2.8" />
      </svg>
    );
  }
  if (col === "checking") {
    return (
      <svg {...p} aria-hidden="true">
        <path d="M1.8 8s2.4-4.2 6.2-4.2S14.2 8 14.2 8s-2.4 4.2-6.2 4.2S1.8 8 1.8 8Z" />
        <circle cx="8" cy="8" r="1.8" />
      </svg>
    );
  }
  if (col === "needs_you") {
    return (
      <svg {...p} aria-hidden="true">
        <circle cx="8" cy="8" r="5.5" />
        <path d="M8 5.2v3.3M8 10.9v.01" />
      </svg>
    );
  }
  if (col === "done") {
    return (
      <svg {...p} aria-hidden="true">
        <circle cx="8" cy="8" r="5.5" />
        <path d="M5.4 8.2 7.2 10l3.5-3.8" />
      </svg>
    );
  }
  return (
    <svg {...p} aria-hidden="true">
      <circle cx="8" cy="8" r="5.5" strokeDasharray="2.5 2.5" />
    </svg>
  );
}

export interface RoomBoardProps {
  roomMembers: RoomMemberMeta[];
  localBots: Bot[];
  leadMemberId: string;
  memberActivity: RoomMemberActivity[];
  buckets: Record<RoomBoardColumn, RoomBoardCard[]>;
  linkedBoardSlug: string | null;
  availableBoards: string[];
  activeBoard: KanbanBoard | null;
  actionBusy: boolean;
  onSelectBoardSlug: (slug: string | null) => void;
  onApprovePending: (pa: RoomPendingAction, choice: "once" | "deny") => Promise<void>;
  onResolvePendingTask: (pa: RoomPendingAction, op: "retry" | "discard") => Promise<void>;
  onOpenDagRun: (bot: string, runId: string) => void;
  onRefreshBoard: () => void;
  onFillDagPrompt: () => void;
}

export function RoomBoard({
  roomMembers,
  localBots,
  leadMemberId,
  memberActivity,
  buckets,
  linkedBoardSlug,
  availableBoards,
  actionBusy,
  onSelectBoardSlug,
  onApprovePending,
  onResolvePendingTask,
  onOpenDagRun,
  onRefreshBoard,
  onFillDagPrompt,
}: RoomBoardProps) {
  const [openKanban, setOpenKanban] = useState<{ bot: string; task: string; board?: string } | null>(null);
  const [unblockBusy, setUnblockBusy] = useState<string | null>(null);
  const [unblockNotes, setUnblockNotes] = useState<Record<string, string>>({});
  const [boardErr, setBoardErr] = useState<string | null>(null);
  const wrapRef = useRef<HTMLElement>(null);
  const flipLayerRef = useRef<HTMLDivElement>(null);
  const cardElsRef = useRef<Map<string, HTMLElement>>(new Map());
  const prevRectsRef = useRef<Map<string, DOMRect>>(new Map());
  const prevColRef = useRef<Map<string, RoomBoardColumn>>(new Map());
  const activeFlipsRef = useRef<Array<() => void>>([]);

  const registerCardEl = useCallback((id: string, el: HTMLElement | null) => {
    if (el) cardElsRef.current.set(id, el);
    else cardElsRef.current.delete(id);
  }, []);

  // FLIP card motion: when a board card changes column (e.g. To do -> Working -> Checking -> Done)
  // or reorders, glide smoothly from its previous bounding rect using standard WAAPI (automatically
  // skipped under prefers-reduced-motion and safe when element.animate is absent in unit tests).
  const layoutSig = useMemo(
    () => ROOM_BOARD_COLUMNS.map((c) => `${c}:${buckets[c].map((x) => x.id).join(",")}`).join("|"),
    [buckets],
  );

  useLayoutEffect(() => {
    for (const cleanup of activeFlipsRef.current) cleanup();
    activeFlipsRef.current = [];

    const wrap = wrapRef.current;
    const layer = flipLayerRef.current;
    const prevRects = prevRectsRef.current;
    const prevCols = prevColRef.current;
    const nextRects = new Map<string, DOMRect>();
    const nextCols = new Map<string, RoomBoardColumn>();

    for (const col of ROOM_BOARD_COLUMNS) {
      for (const card of buckets[col]) nextCols.set(card.id, col);
    }

    const wrapRect = wrap?.getBoundingClientRect() ?? null;
    const hadPrev = prevRects.size > 0;
    const reduced =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    for (const [id, el] of cardElsRef.current.entries()) {
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) continue;
      nextRects.set(id, rect);
      if (reduced || typeof el.animate !== "function") continue;

      const prev = prevRects.get(id);
      const prevCol = prevCols.get(id);
      const curCol = nextCols.get(id);

      if (prev && prevCol && curCol && prevCol !== curCol && wrapRect && layer) {
        const dx = prev.left - rect.left;
        const dy = prev.top - rect.top;
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) {
          const ghost = el.cloneNode(true) as HTMLElement;
          ghost.removeAttribute("data-testid");
          ghost.querySelectorAll("[data-testid]").forEach((node) => node.removeAttribute("data-testid"));
          ghost.classList.add("rmb-flip-ghost");
          ghost.style.left = `${rect.left - wrapRect.left}px`;
          ghost.style.top = `${rect.top - wrapRect.top}px`;
          ghost.style.width = `${rect.width}px`;
          ghost.style.height = `${rect.height}px`;
          layer.appendChild(ghost);
          el.style.visibility = "hidden";

          let cleaned = false;
          const finish = () => {
            if (cleaned) return;
            cleaned = true;
            el.style.visibility = "";
            ghost.remove();
          };
          const anim = ghost.animate(
            [
              { transform: `translate3d(${dx}px, ${dy}px, 0) scale(1.02)`, opacity: 0.98 },
              { transform: "translate3d(0, 0, 0) scale(1)", opacity: 1 },
            ],
            { duration: 360, easing: "cubic-bezier(0.22, 1, 0.36, 1)" },
          );
          anim.onfinish = finish;
          anim.oncancel = finish;
          activeFlipsRef.current.push(() => {
            try {
              anim.cancel();
            } catch {
              /* ignore */
            }
            finish();
          });
        }
      } else if (prev && prevCol === curCol) {
        const dy = prev.top - rect.top;
        if (Math.abs(dy) > 2) {
          const anim = el.animate(
            [{ transform: `translate3d(0, ${dy}px, 0)` }, { transform: "translate3d(0, 0, 0)" }],
            { duration: 240, easing: "cubic-bezier(0.22, 1, 0.36, 1)" },
          );
          activeFlipsRef.current.push(() => {
            try {
              anim.cancel();
            } catch {
              /* ignore */
            }
          });
        }
      } else if (hadPrev && !prev) {
        const anim = el.animate(
          [
            { opacity: 0, transform: "translate3d(0, 8px, 0) scale(0.985)" },
            { opacity: 1, transform: "translate3d(0, 0, 0) scale(1)" },
          ],
          { duration: 220, easing: "cubic-bezier(0.22, 1, 0.36, 1)" },
        );
        activeFlipsRef.current.push(() => {
          try {
            anim.cancel();
          } catch {
            /* ignore */
          }
        });
      }
    }

    prevRectsRef.current = nextRects;
    prevColRef.current = nextCols;

    return () => {
      for (const cleanup of activeFlipsRef.current) cleanup();
      activeFlipsRef.current = [];
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layoutSig]);

  const activeByMember = useMemo(() => {
    const map = new Map<string, RoomMemberActivity>();
    for (const a of memberActivity) {
      if (a.status === "running" || a.status === "stopping") {
        map.set((a.profile || a.member_id).toLowerCase(), a);
        map.set(a.member_id.toLowerCase(), a);
      }
    }
    return map;
  }, [memberActivity]);

  const totalCards = ROOM_BOARD_COLUMNS.reduce((n, col) => n + buckets[col].length, 0);

  const handleUnblock = async (card: RoomBoardCard) => {
    const info = card.kanban;
    if (!info || unblockBusy) return;
    setUnblockBusy(card.id);
    setBoardErr(null);
    try {
      const note = (unblockNotes[card.id] ?? "").trim();
      if (note) {
        await kanbanComment(info.task.assignee, info.task.id, note);
      }
      await kanbanUnblock(info.task.assignee, info.task.id);
      setUnblockNotes((prev) => {
        const next = { ...prev };
        delete next[card.id];
        return next;
      });
      onRefreshBoard();
    } catch (e) {
      setBoardErr(errorLine(e, "Hermes"));
    } finally {
      setUnblockBusy(null);
    }
  };

  return (
    <section ref={wrapRef} className="rmb-wrap" data-testid="room-board" aria-label={t("rmw.boardToggle")}>
      <div ref={flipLayerRef} className="rmb-flip-layer" aria-hidden="true" />
      <div className="rmb-bar">
        <div className="rmb-roster" data-testid="room-board-roster">
          {roomMembers.map((m) => {
            const prof = resolveRoomBot(m.profile || m.member_id, localBots);
            const act = activeByMember.get(prof.toLowerCase()) ?? activeByMember.get(m.member_id.toLowerCase());
            const isActive = !!act;
            const isLead =
              !!leadMemberId &&
              (m.member_id.toLowerCase() === leadMemberId.toLowerCase() || prof.toLowerCase() === leadMemberId.toLowerCase());
            return (
              <span key={m.member_id} className={`rmb-member${isActive ? " live" : ""}`} data-testid={`room-roster-${m.member_id}`}>
                <PoseAvatar bot={prof} size={20} pose={isActive ? poseForTool(act.tool) : undefined} />
                <span className="rmb-member-name">{m.display_name || prof}</span>
                {isLead && <span className="rmb-lead-tag">{t("rmw.leadTag")}</span>}
                {isActive && <i className="rmb-live-dot" aria-hidden="true" />}
              </span>
            );
          })}
        </div>

        <div className="rmb-bar-right">
          {availableBoards.length > 0 && (
            <select
              className="rmb-board-select"
              aria-label={t("rmw.boardLabel")}
              value={linkedBoardSlug ?? ""}
              onChange={(e) => onSelectBoardSlug(e.target.value || null)}
              data-testid="room-board-select"
            >
              <option value="">{t("rmw.boardAuto")}</option>
              {availableBoards.map((slug) => (
                <option key={slug} value={slug}>
                  {slug}
                </option>
              ))}
            </select>
          )}
        </div>
      </div>

      {boardErr && (
        <div className="rmb-err" role="alert">
          {boardErr}
        </div>
      )}

      {totalCards === 0 ? (
        <div className="rmb-empty" data-testid="room-board-empty">
          <div className="rmb-cols rmb-cols-ghost" aria-hidden="true">
            {ROOM_BOARD_COLUMNS.map((col) => (
              <div key={col} className="rmb-col">
                <div className="rmb-col-h">
                  <ColIcon col={col} />
                  <span>{t(COL_LABEL[col])}</span>
                  <span className="rmb-col-n">0</span>
                </div>
              </div>
            ))}
          </div>
          <div className="rmb-empty-cta">
            <strong>{t("rmw.emptyTitle")}</strong>
            <p>{t("rmw.emptyHint")}</p>
            <button
              type="button"
              className="pg-btn"
              onClick={onFillDagPrompt}
              data-testid="room-board-try-dag"
            >
              {t("rmw.tryDag")}
            </button>
          </div>
        </div>
      ) : (
        <div className="rmb-cols" data-testid="room-board-cols">
          {ROOM_BOARD_COLUMNS.map((col) => {
            const cards = buckets[col];
            const needsAttn = col === "needs_you" && cards.length > 0;
            return (
              <div
                key={col}
                className={`rmb-col${needsAttn ? " attn" : ""}`}
                data-col={col}
                data-live={cards.length > 0 ? "1" : undefined}
                data-testid={`room-board-col-${col}`}
                aria-label={t(COL_LABEL[col])}
              >
                <div className="rmb-col-h">
                  <span className="rmb-col-ic"><ColIcon col={col} /></span>
                  <span>{t(COL_LABEL[col])}</span>
                  <span className="rmb-col-n">{cards.length}</span>
                </div>
                <div className="rmb-col-list">
                  {cards.map((card) => (
                    <BoardCard
                      key={card.id}
                      card={card}
                      cardRef={(el) => registerCardEl(card.id, el)}
                      localBots={localBots}
                      activePose={
                        card.column === "checking"
                          ? "search"
                          : card.column === "working"
                            ? poseForTool(
                                card.assignee ? activeByMember.get(card.assignee)?.tool : undefined,
                                "write",
                              )
                            : undefined
                      }
                      actionBusy={actionBusy}
                      unblockBusy={unblockBusy === card.id}
                      unblockNote={unblockNotes[card.id] ?? ""}
                      onNoteChange={(val) => setUnblockNotes((prev) => ({ ...prev, [card.id]: val }))}
                      onApprovePending={onApprovePending}
                      onResolvePendingTask={onResolvePendingTask}
                      onUnblock={() => void handleUnblock(card)}
                      onOpenDetails={() => {
                        if (card.kanban) {
                          setOpenKanban({
                            bot: card.kanban.task.assignee,
                            task: card.kanban.task.id,
                            board: linkedBoardSlug ? card.kanban.board : undefined,
                          });
                        } else if (card.dag) {
                          onOpenDagRun(card.dag.bot, card.dag.runId);
                        }
                      }}
                    />
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {openKanban &&
        createPortal(
          <KanbanItemDialog
            bot={openKanban.bot}
            task={openKanban.task}
            board={openKanban.board}
            onChanged={onRefreshBoard}
            onClose={() => {
              const wasNamed = !!openKanban.board;
              setOpenKanban(null);
              if (wasNamed) onRefreshBoard();
            }}
          />,
          document.body,
        )}
    </section>
  );
}

function BoardCard({
  card,
  cardRef,
  localBots,
  activePose,
  actionBusy,
  unblockBusy,
  unblockNote,
  onNoteChange,
  onApprovePending,
  onResolvePendingTask,
  onUnblock,
  onOpenDetails,
}: {
  card: RoomBoardCard;
  cardRef: (el: HTMLElement | null) => void;
  localBots: Bot[];
  activePose?: Pose;
  actionBusy: boolean;
  unblockBusy: boolean;
  unblockNote: string;
  onNoteChange: (val: string) => void;
  onApprovePending: (pa: RoomPendingAction, choice: "once" | "deny") => Promise<void>;
  onResolvePendingTask: (pa: RoomPendingAction, op: "retry" | "discard") => Promise<void>;
  onUnblock: () => void;
  onOpenDetails: () => void;
}) {
  const canOpen = !!card.kanban || !!card.dag;
  const botKey = card.assignee ? resolveRoomBot(card.assignee, localBots) : "";

  return (
    <article
      ref={cardRef}
      className={`rmb-card${card.column === "needs_you" ? " needs" : ""}${card.column === "checking" ? " checking" : ""}`}
      data-col={card.column}
      data-testid={`room-board-card-${card.id}`}
    >
      <div className="rmb-card-top">
        {canOpen ? (
          <button
            type="button"
            className="rmb-card-title-btn"
            onClick={onOpenDetails}
            title={t("rmw.openItem")}
          >
            {card.title}
          </button>
        ) : (
          <div className="rmb-card-title">{card.title}</div>
        )}
      </div>

      <div className="rmb-card-meta">
        <span className="rmb-code mono">{card.code}</span>
        {card.crossModel && (
          <span className="rmb-chip cross" data-testid="room-card-cross-model">
            {t("rmw.crossModel")}
          </span>
        )}
        {!card.crossModel && card.badge && <span className="rmb-chip">{card.badge}</span>}
        {botKey && (
          <span className="rmb-who" title={card.assigneeLabel}>
            {activePose ? <PoseAvatar bot={botKey} size={21} pose={activePose} /> : <Avatar bot={botKey} size={17} />}
          </span>
        )}
      </div>

      {card.model && (
        <div className="rmb-model">
          <ModelIcon model={card.model} size={12} />
          <span>{card.model}</span>
        </div>
      )}

      {card.alert && (
        <div
          className={card.source === "pending" && card.pending?.request_id ? "rmb-reason" : "rmb-alert"}
          data-testid="room-card-alert"
        >
          <span aria-hidden="true">{card.source === "pending" && card.pending?.request_id ? "!" : "✕"}</span>
          <span>{card.alert}</span>
        </div>
      )}

      {card.step && !card.alert && (
        <div className="rmb-step">
          {card.column === "working" && <span className="rmb-step-dot" aria-hidden="true" />}
          <span className={card.source === "pending" ? "mono" : undefined}>{card.step}</span>
        </div>
      )}

      {card.evidence && (
        <div className={`rmb-ev${card.evidence.verified ? " ok" : ""}`} data-testid="room-card-evidence">
          <span aria-hidden="true">{card.evidence.verified ? "✓" : "·"}</span>
          <span>{card.evidence.text}</span>
        </div>
      )}

      {card.pending?.deny_only && <div className="rmb-reason">{t("rooms.denyOnly")}</div>}

      {card.source === "pending" && card.pending && (
        <div className="rmb-acts" data-testid="room-card-inline-acts">
          {card.pending.request_id ? (
            card.denyFirst ? (
              <>
                <button
                  type="button"
                  className="rmb-btn danger"
                  disabled={actionBusy}
                  onClick={() => void onApprovePending(card.pending!, "deny")}
                  data-testid="room-card-deny"
                >
                  {t("rooms.deny")}
                </button>
                {!card.pending.deny_only && (
                  <button
                    type="button"
                    className="rmb-btn pri"
                    disabled={actionBusy}
                    onClick={() => void onApprovePending(card.pending!, "once")}
                    data-testid="room-card-allow"
                  >
                    {t("rooms.allowOnce")}
                  </button>
                )}
              </>
            ) : (
              <>
                {!card.pending.deny_only && (
                  <button
                    type="button"
                    className="rmb-btn pri"
                    disabled={actionBusy}
                    onClick={() => void onApprovePending(card.pending!, "once")}
                    data-testid="room-card-allow"
                  >
                    {t("rooms.allowOnce")}
                  </button>
                )}
                <button
                  type="button"
                  className="rmb-btn danger"
                  disabled={actionBusy}
                  onClick={() => void onApprovePending(card.pending!, "deny")}
                  data-testid="room-card-deny"
                >
                  {t("rooms.deny")}
                </button>
              </>
            )
          ) : (
            <>
              <button
                type="button"
                className="rmb-btn pri"
                disabled={actionBusy}
                onClick={() => void onResolvePendingTask(card.pending!, "retry")}
                data-testid="room-card-retry"
              >
                {t("rooms.retry")}
              </button>
              {!card.pending.task_id.startsWith("prepare-stall:") && (
                <button
                  type="button"
                  className="rmb-btn"
                  disabled={actionBusy}
                  onClick={() => void onResolvePendingTask(card.pending!, "discard")}
                  data-testid="room-card-discard"
                >
                  {t("rooms.discard")}
                </button>
              )}
            </>
          )}
        </div>
      )}

      {card.source === "kanban" && card.kanban?.canUnblock && (
        <div className="rmb-unblock" data-testid="room-card-unblock-box">
          <input
            type="text"
            className="rmb-note-in"
            value={unblockNote}
            placeholder={t("rmw.commentPh")}
            aria-label={t("rmw.commentPh")}
            onChange={(e) => onNoteChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                e.preventDefault();
                onUnblock();
              }
            }}
          />
          <button
            type="button"
            className="rmb-btn pri"
            disabled={unblockBusy}
            onClick={onUnblock}
            data-testid="room-card-unblock"
          >
            {unblockBusy ? t("rmw.unblocking") : t("rmw.unblock")}
          </button>
        </div>
      )}
    </article>
  );
}

function KanbanItemDialog({
  bot,
  task,
  board,
  onChanged,
  onClose,
}: {
  bot: string;
  task: string;
  board?: string;
  onChanged: () => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [curTask, setCurTask] = useState(task);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog ref={ref} className="kb-task-dialog rmb-item-dialog" onCancel={onClose} data-testid="room-board-item-dialog">
      <header>
        <strong className="mono">{curTask}</strong>
        {board && <span className="mono">{board}</span>}
        <IconButton label={t("page.close")} onClick={onClose}>
          <CloseIcon />
        </IconButton>
      </header>
      {board ? (
        <ItemPage
          key={curTask}
          bot={bot}
          board={board}
          task={curTask}
          onOpen={setCurTask}
          onClose={onClose}
        />
      ) : (
        <ItemPage
          key={curTask}
          bot={bot}
          task={curTask}
          onOpen={setCurTask}
          onChanged={onChanged}
          onClose={onClose}
        />
      )}
    </dialog>
  );
}
