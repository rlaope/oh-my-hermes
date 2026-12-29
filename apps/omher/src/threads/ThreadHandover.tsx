import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { ItemPage } from "../items/ItemsView";
import { useStore } from "../state/store";
import type { HandoverReceipt } from "./types";

async function receiptKey(bridge: string, home: string, scope: string) {
  const bytes = new TextEncoder().encode(JSON.stringify([bridge, home, scope]));
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))).join("-");
}

function message(state: string) {
  switch (state) {
    case "disabled": return t("handoff.disabled");
    case "session": return t("handoff.session");
    case "project": return t("handoff.project");
    case "context": case "clarify": return t("handoff.context");
    case "queued": case "reviewing": return t("handoff.queued");
    default: return t("handoff.checking");
  }
}

function Card({ bot, board, id, close }: { bot: string; board: string; id: string; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [task, setTask] = useState(id);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return createPortal(<dialog ref={ref} className="kb-task-dialog" aria-label={id} onCancel={close}>
    <ItemPage key={task} bot={bot} board={board} task={task} onOpen={setTask} onClose={close} />
  </dialog>, document.body);
}

type Entry = { ticket: string; result?: HandoverReceipt };

export function useHandover(bot: string, thread: string, cwd: string, local: boolean) {
  const { hello, projects, threadHandover, conn } = useStore();
  const list = projects[bot];
  const roots = list?.projects.filter((p) => cwd && (p.path === cwd || p.folders.includes(cwd))) ?? [];
  const project = list?.session_projects[thread] || (roots.length === 1 ? roots[0].id : "");
  const scope = JSON.stringify([bot, thread, project]);
  const [key, setKey] = useState("");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [card, setCard] = useState<HandoverReceipt>();
  const [error, setError] = useState("");
  const current = useRef("");
  useEffect(() => {
    setEntries([]);
    setCard(undefined);
    setError("");
    setKey("");
    if (!local || !hello || !project) return;
    let live = true;
    void receiptKey(hello.bridge, hello.hermes.home, scope).then((hash) => {
      if (!live) return;
      const storage = `handover.${hash}`;
      const saved: unknown = JSON.parse(localStorage.getItem(storage) || "[]");
      if (Array.isArray(saved)) setEntries(saved.filter((x) => typeof x === "string" && /^\d{10}-[a-f0-9]{32}$/.test(x)).slice(-8).map((ticket) => ({ ticket })));
      setKey(storage);
      current.current = storage;
    }).catch(() => { if (live) setError(t("handoff.session")); });
    return () => { live = false; current.current = ""; };
  }, [local, scope, hello?.bridge, hello?.hermes.home, project]);

  async function request(ticket: string, text?: string) {
    const result = await threadHandover({ bot, thread, project, ticket, ...(text ? { text } : {}) }).catch(() => ({ state: "checking" }));
    if (key && key === current.current) setEntries((rows) => rows.map((entry) => entry.ticket === ticket ? { ticket, result } : entry));
  }
  const waiting = entries.filter(({ result }) => !result || ["queued", "reviewing", "checking"].includes(result.state)).map((e) => e.ticket).join(",");
  useEffect(() => {
    if (!key || !waiting || conn !== "open") return;
    let live = true, timer: ReturnType<typeof setTimeout>;
    let attempts = 0;
    async function check() {
      await Promise.all(waiting.split(",").map((ticket) => request(ticket)));
      if (live && ++attempts < 60) timer = setTimeout(check, Math.min(attempts * 2000, 15000));
    }
    timer = setTimeout(check, 1500);
    return () => { live = false; clearTimeout(timer); };
  }, [key, waiting, conn]);

  function send(text: string) {
    if (!key || !project || current.current !== key) {
      setError(t("handoff.project"));
      return false;
    }
    const ticket = `${Math.floor(Date.now() / 1000)}-${crypto.randomUUID().replaceAll("-", "")}`;
    const next = [...entries, { ticket }].slice(-8);
    try {
      localStorage.setItem(key, JSON.stringify(next.map((e) => e.ticket)));
    } catch { setError(t("handoff.session")); return false; }
    setError("");
    setEntries(next);
    void request(ticket, text);
    return true;
  }
  const receipts = local && (entries.length || error) ? <div className="thread-receipts" aria-live="polite">
    {error && <span role="alert">{error}</span>}
    {entries.map(({ ticket, result }) => <div key={ticket} data-testid="handover-receipt">
      {result?.state === "filed" && /^t_[0-9a-f]{8}$/.test(result.task ?? "") && /^[a-z0-9][a-z0-9_-]{0,63}$/.test(result.board ?? "") ?
        <button type="button" onClick={() => setCard(result)}>{result.project} · {result.title} · {result.status} · {result.task} ↗</button>
        : <span>{message(result?.state ?? "queued")}</span>}
      <button type="button" onClick={() => void request(ticket)}>{t("handoff.refresh")}</button>
    </div>)}
    {card?.task && card.board && <Card bot={bot} board={card.board} id={card.task} close={() => setCard(undefined)} />}
  </div> : null;
  return { send: local ? send : undefined, receipts };
}
