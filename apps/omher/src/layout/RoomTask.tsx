import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { readBoard } from "../items/board";
import { ItemPage } from "../items/ItemsView";
import type { KanbanBoardRead } from "../lib/kanbanBoard";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { CloseIcon, IconButton, Spinner } from "../ui";
import { readLink, roomTaskKey, saveLink, validLink, type RoomTaskLink } from "./roomTaskLink";
import "../tasks/tasks.css";

interface Props {
  bridge: string;
  home: string;
  room: string;
  title: string;
  localBots: ReadonlySet<string>;
}

/** Render alongside the room button. No board read or task lookup until a person clicks. */
export function RoomTask({ bridge, home, room, title, localBots }: Props) {
  const [key, setKey] = useState("");
  const [link, setLink] = useState<RoomTaskLink | null>(null);
  const [mode, setMode] = useState<"pick" | "show" | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let active = true;
    void roomTaskKey(bridge, home, room).then((k) => {
      if (!active) return;
      setKey(k);
      setLink(readLink(k));
    }).catch(() => { /* No secure storage namespace on this host. Keep the room usable. */ });
    return () => { active = false; };
  }, [bridge, home, room]);
  if (!key) return null;
  const close = () => { setMode(null); setError(false); };
  const save = (next: RoomTaskLink | null) => {
    if (!saveLink(key, next)) return setError(true);
    setLink(next);
    close();
  };
  return (
    <>
      <button type="button" className="kb-task-link" data-testid={`kb-task-${room}`}
        aria-haspopup="dialog" aria-label={link ? t("layout.taskOpen", { room: title, task: link.task }) : t("layout.taskAttach", { room: title })}
        onClick={() => setMode(link ? "show" : "pick")}>
        <span aria-hidden="true">{link ? "↗" : "+"}</span>
        {link ? <span className="mono">{link.task}</span> : t("layout.taskLink")}
      </button>
      {mode && createPortal(
        <TaskDialog title={title} link={link} pick={mode === "pick"} localBots={localBots}
          onPick={() => setMode("pick")} onSave={save} onClose={close} error={error} />,
        document.body,
      )}
    </>
  );
}

function TaskDialog({ title, link, pick, localBots, onSave, onPick, onClose, error }: {
  title: string;
  link: RoomTaskLink | null;
  pick: boolean;
  localBots: ReadonlySet<string>;
  onSave: (link: RoomTaskLink | null) => void;
  onPick: () => void;
  onClose: () => void;
  error: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [task, setTask] = useState(link?.task);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  const show = !pick && link && task && localBots.has(link.bot);
  return (
    <dialog ref={ref} className="kb-task-dialog" aria-label={title} onCancel={onClose} data-testid="kb-task-dialog">
      <header>
        <strong>{title}</strong>
        {link && <span className="mono">{link.board}</span>}
        {!show && <IconButton label={t("page.close")} onClick={onClose}><CloseIcon /></IconButton>}
      </header>
      {pick ? <TaskPicker localBots={localBots} onSave={onSave} /> : show ? (
        <ItemPage key={task} bot={link.bot} board={link.board} task={task} onOpen={setTask} onClose={onClose} />
      ) : <p role="alert">{t("layout.taskUnavailable")}</p>}
      {error && <p role="alert">{t("layout.taskSaveError")}</p>}
      <footer>
        <span>{t("layout.taskLocal")}</span>
        {link && !pick && <button type="button" onClick={onPick}>{t("layout.taskChange")}</button>}
        {link && <button type="button" onClick={() => onSave(null)} data-testid="kb-task-unlink">{t("layout.taskRemove")}</button>}
      </footer>
    </dialog>
  );
}

function TaskPicker({ localBots, onSave }: { localBots: ReadonlySet<string>; onSave: (link: RoomTaskLink) => void }) {
  const [read, setRead] = useState<KanbanBoardRead | null>(null);
  const [query, setQuery] = useState("");
  useEffect(() => {
    let active = true;
    void readBoard(true).then((value) => { if (active) setRead(value); });
    return () => { active = false; };
  }, []);
  if (!read) return <div className="it-pad"><Spinner /></div>;
  const board = read.board;
  if (!board || board.state !== "ok") {
    return <p role="status">{read.omh === "missing" ? t("kv.noOmh") : board?.state === "no_board" ? t("kv.empty") :
      board?.state === "needs_hermes" ? t("kv.needsHermes", { min: board.min }) : t("kv.unavailable")}</p>;
  }
  const needle = searchKey(query);
  const rows = board.tasks.filter((row) => localBots.has(row.assignee)
    && validLink({ board: board.board, bot: row.assignee, task: row.id })
    && (!needle || matchesSearch(needle, row.id, row.title, row.assignee)));
  return (
    <>
      <input type="search" aria-label={t("layout.taskFind")} placeholder={t("layout.taskFind")}
        value={query} onChange={(ev) => setQuery(ev.target.value)} />
      <div className="kb-task-options">
        {rows.length === 0 && <p>{t("layout.taskEmpty")}</p>}
        {rows.map((row) => (
          <button type="button" key={row.id} data-testid={`kb-task-pick-${row.id}`}
            onClick={() => onSave({ board: board.board, bot: row.assignee, task: row.id })}>
            <strong>{row.title}</strong>
            <span>{board.board} · {row.id} · {row.assignee}</span>
          </button>
        ))}
      </div>
    </>
  );
}
