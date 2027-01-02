// Tasks › Items › All bots (K2): the whole Hermes Kanban board across bots, from rule 77's `bots.kanban_board` (the
// shared read in board.ts, also what Needs you lists blocked tasks from). Columns Triage · To do · Ready · In progress ·
// Needs you · Review · Done, each scrolling by itself; scheduled tasks wait in To do and archived ones are not shown.
// A card: its title and id, the assignee bot's face and name, the worker's model mark when one ran, a done card's
// evidence (a green check only when Hermes verified it, gray "reported done" otherwise) and the one waiting line.
// A click opens the existing item page on that bot (`kanban.show` there). With more than one board a switcher names
// them, the current one picked: rule 77's read takes nothing from the page, so it is always Hermes' current board and
// the others say how Hermes switches (`hermes kanban boards switch`). Read when shown, when the window comes back to
// the front, and every minute; nothing here writes.
import { useCallback, useEffect, useRef, useState } from "react";
import { useStore } from "../state/store";
import { t } from "../i18n";
import { AV, Avatar, ModelIcon, Spinner } from "../ui";
import { poolWaitFor } from "../settings/accounts/poolWait";
import type { KanbanTask as BoardTask } from "../lib/kanbanBoard";
import { BOARD_POLL_MS, boardColumns, boardWaitLine, COLUMN_KEY, doneEvidence, readBoard, sideOf, useBoard } from "./board";
import { ItemPage, ViewSwitch } from "./ItemsView";

export function BoardView() {
  const s = useStore();
  const read = useBoard();
  const [open, setOpen] = useState<{ bot: string; task: string } | null>(null);
  // read on open (a fresh read), on focus and every minute while shown; the shared read keeps each answer 30 s
  useEffect(() => {
    void readBoard(true);
    const id = setInterval(() => {
      if (document.visibilityState !== "hidden") void readBoard();
    }, BOARD_POLL_MS);
    const back = () => void readBoard();
    window.addEventListener("focus", back);
    return () => {
      clearInterval(id);
      window.removeEventListener("focus", back);
    };
  }, []);
  // the item page takes the right of the board: the card it opened scrolls back into view beside it, its whole column
  // at the board's left edge (the columns snap, so none stands half cut there)
  useEffect(() => {
    if (!open) return;
    const raf = requestAnimationFrame(() =>
      document
        .querySelector(`[data-testid="kv-card-${CSS.escape(open.task)}"]`)
        ?.closest(".kv-col")
        ?.scrollIntoView({ block: "nearest", inline: "start" }),
    );
    return () => cancelAnimationFrame(raf);
  }, [open]);
  const cols = useSideFade();
  const b = read?.omh === "ok" ? read.board : null;
  const local = new Map(s.bots.filter((x) => !x.host).map((x) => [x.name, x]));
  const boards = b?.boards ?? [];

  const note = !read ? null : read.omh === "missing" ? (
    <p data-testid="kv-note-omh">{t("kv.noOmh")}</p>
  ) : !b ? (
    <p data-testid="kv-note-unavailable">{t("kv.unavailable")}</p>
  ) : b.state === "needs_hermes" ? (
    <p data-testid="kv-note-hermes">{t("kv.needsHermes", { min: b.min || "0.23.5" })}</p>
  ) : b.state === "no_board" ? (
    <p data-testid="kv-note-empty">{t("kv.empty")}</p>
  ) : b.state !== "ok" ? (
    <p data-testid="kv-note-unavailable">{t("kv.unavailable")}</p>
  ) : null;

  return (
    <div className={`tk-body${open ? " has-detail" : ""}`} data-testid="items-board">
      <div className="tk-main">
        <div className="tk-chrome">
          <ViewSwitch />
          {boards.length > 1 && (
            <div className="tk-seg" role="group" aria-label={t("kv.boards")} data-testid="kv-boards">
              {boards.map((x) => (
                <button key={x} type="button" className={x === b?.board ? "on" : undefined} aria-pressed={x === b?.board} disabled={x !== b?.board} title={x === b?.board ? undefined : t("kv.boardOther")} data-testid={`kv-board-${x}`}>
                  {x}
                </button>
              ))}
            </div>
          )}
          <span className="it-ro">{t("kv.from")}</span>
          <button type="button" className="tk-btn ghost" onClick={() => void readBoard(true)} data-testid="kv-refresh">
            {t("pn.refresh")}
          </button>
        </div>
        {b?.state === "ok" && b.dispatcher_presence === "not_observed" && (
          <div className="kv-line" data-testid="kv-no-dispatcher">
            {t("kv.noDispatcher")}
          </div>
        )}
        {!read ? (
          <div className="tk-empty">
            <Spinner />
          </div>
        ) : note ? (
          <div className="tk-empty" data-testid="kv-note">
            {note}
          </div>
        ) : b!.tasks.length === 0 ? (
          <div className="tk-empty" data-testid="kv-note">
            <p data-testid="kv-note-empty">{t("kv.empty")}</p>
          </div>
        ) : (
          <div className="kv-cols" ref={cols} data-testid="kv-cols">
            {boardColumns(b!.tasks).map(({ column, tasks }) => (
              <section key={column} className="kv-col" data-testid={`kv-col-${column}`} aria-label={t(COLUMN_KEY[column])}>
                <div className="kv-col-h">
                  {t(COLUMN_KEY[column])} <span>{tasks.length}</span>
                </div>
                <div className="kv-col-list">
                  {tasks.map((x) => (
                    <Card key={x.id} task={x} name={local.get(x.assignee)?.display_name ?? x.assignee} mine={local.has(x.assignee)} on={open?.task === x.id} onOpen={() => setOpen({ bot: x.assignee, task: x.id })} />
                  ))}
                </div>
              </section>
            ))}
          </div>
        )}
      </div>
      {open && <ItemPage key={`${open.bot}:${open.task}`} bot={open.bot} task={open.task} onOpen={(id) => setOpen({ ...open, task: id })} onChanged={() => void readBoard(true)} onClose={() => setOpen(null)} />}
    </div>
  );
}

/** The board's sideways cue: `data-more` names the side(s) with columns out of view, and the CSS fades that edge. */
function useSideFade(): (el: HTMLDivElement | null) => void {
  const stop = useRef<(() => void) | null>(null);
  return useCallback((el: HTMLDivElement | null) => {
    stop.current?.();
    stop.current = null;
    if (!el) return;
    const read = () => {
      const m = sideOf(el);
      if (m) el.dataset.more = m;
      else delete el.dataset.more;
    };
    read();
    el.addEventListener("scroll", read, { passive: true });
    const ro = new ResizeObserver(read);
    ro.observe(el);
    stop.current = () => {
      el.removeEventListener("scroll", read);
      ro.disconnect();
    };
  }, []);
}

function Card({ task, name, mine, on, onOpen }: { task: BoardTask; name: string; mine: boolean; on: boolean; onOpen: () => void }) {
  const ev = doneEvidence(task);
  const wait = boardWaitLine(task, (bot) => poolWaitFor(bot));
  // a task no bot of this computer is assigned to has no item page to open here
  const can = mine;
  return (
    <button type="button" className={`kv-card${on ? " on" : ""}`} disabled={!can} onClick={onOpen} data-testid={`kv-card-${task.id}`} data-status={task.status}>
      <span className="kv-card-t">{task.title}</span>
      <span className="kv-card-m">
        <span className="kv-id mono">{task.id}</span>
        {ev && (
          <span className={`kv-ev${ev.verified ? " ok" : ""}`} data-testid="kv-evidence" data-verified={ev.verified}>
            {ev.verified && (
              <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M3.5 8.4l3 3 6-6.4" />
              </svg>
            )}
            {t(ev.key)}
          </span>
        )}
      </span>
      {wait && (
        <span className="kv-wait" data-testid="kv-wait">
          {wait}
        </span>
      )}
      <span className="kv-card-who">
        {task.assignee ? (
          <>
            <Avatar bot={task.assignee} size={AV.xs} />
            <span className="kv-who" data-testid="kv-who">
              {name}
            </span>
          </>
        ) : (
          <span className="kv-who quiet">{t("kv.unassigned")}</span>
        )}
        {task.worker?.model && (
          <span className="kv-model" title={task.worker.model} data-testid="kv-model">
            <ModelIcon model={task.worker.model} size={11} />
          </span>
        )}
      </span>
    </button>
  );
}
