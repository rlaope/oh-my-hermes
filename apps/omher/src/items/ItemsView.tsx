// Tasks › Items: a bot's ongoing work as Hermes keeps it on its Kanban board (BOUNDARY rule 74). The list groups the
// bot's tasks by status; a row opens the item: title, id, status, what "done" means, its links (parent and child
// tasks, the pull request, the session it came from), its activity, and a comment box. A blocked item has Unblock.
// The only writes are the person's comment and Unblock, each one bridge call on their own click.
// A gray switch picks "This bot" (this list, then the bot's dag-ulw plans as cards of their own, PlanCards.tsx) or
// "All bots" (the whole board, BoardView.tsx, rule 77). A blocked task picked in Needs you opens here on its bot with its
// item page open (blocked.ts).
//
// After Orca's item page (stablyai/orca, MIT License, Copyright (c) 2026 Lovecast Inc.: components/bots/items,
// BotActivityPanel.tsx); the behaviour is borrowed, the code is omher's.
import { useCallback, useEffect, useRef, useState } from "react";
import { useStore } from "../state/store";
import { t } from "../i18n";
import { CloseIcon, IconButton, PrIcon, Spinner } from "../ui";
import { BrandIcon } from "../ui/brandIcons";
import { BotChip } from "../pages/kit";
import { openExternal } from "../lib/openExternal";
import { shortTime } from "../app/time";
import { kanbanComment, kanbanList, kanbanShow, kanbanUnblock } from "./client";
import { withBridge } from "../addbot/bots";
import { notePool } from "../settings/accounts/poolWait";
import { COMMENT_MAX, doneMeans, GROUP_KEY, grouped, kanbanVersionOk, markOf, prLabel, STATUS_KEY, waitingLine, type KanbanDetail, type KanbanStatus, type KanbanTask } from "./items";
import { setItemsView, useTasks } from "../tasks/state";
import { takeItemsTarget, useItemsTarget } from "./blocked";
import { BoardView } from "./BoardView";
import { PlanCards, SourceTag } from "./PlanCards";
import { refreshRuns } from "../runs/live";
import "./items.css";

/** The bridge refused because its Hermes is older than 0.21.4 (it ran nothing). */
const isOld = (e: unknown) => !!e && typeof e === "object" && (e as { code?: unknown }).code === "old_hermes";
const errText = (e: unknown) => (e && typeof e === "object" && "message" in e ? String((e as { message: unknown }).message) : String(e));

export function StatusIcon({ status }: { status: KanbanStatus }) {
  const mark = markOf(status);
  if (mark === "spin") return <span className="it-mark it-spin" data-mark="spin" aria-hidden="true" />;
  return (
    <svg className="it-mark" data-mark={mark} viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {mark === "check" ? (
        <path d="M3.5 8.4l3 3 6-6.4" />
      ) : mark === "x" ? (
        <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
      ) : mark === "wait" ? (
        <>
          <circle cx="8" cy="8" r="6" />
          <path d="M8 5v3.2l2 1.3" />
        </>
      ) : mark === "you" ? (
        <>
          <circle cx="8" cy="8" r="6" />
          <path d="M8 5v3.5M8 11v.01" />
        </>
      ) : (
        <circle cx="8" cy="8" r="5.5" />
      )}
    </svg>
  );
}

function PrChip({ pr }: { pr: NonNullable<KanbanTask["pr"]> }) {
  return (
    <button type="button" className="it-chip" onClick={() => void openExternal(pr.url)} title={t("items.prUnknown")} data-testid="items-pr">
      <BrandIcon service="github" size={12} />
      <PrIcon state="unknown" size={12} />
      <span>{prLabel(pr)}</span>
      <span className="it-chip-q">{t("items.prState")}</span>
    </button>
  );
}

/** "This bot | All bots": gray, remembered in the Tasks page's own state. */
export function ViewSwitch() {
  const view = useTasks().itemsView;
  return (
    <div className="tk-seg" role="group" aria-label={t("kv.view")} data-testid="items-view">
      {(["bot", "all"] as const).map((v) => (
        <button key={v} type="button" className={view === v ? "on" : undefined} aria-pressed={view === v} onClick={() => setItemsView(v)} data-testid={`items-view-${v}`}>
          {v === "bot" ? t("kv.thisBot") : t("kv.allBots")}
        </button>
      ))}
    </div>
  );
}

export function ItemsView() {
  return useTasks().itemsView === "all" ? <BoardView /> : <BotItems />;
}

function BotItems() {
  const s = useStore();
  const version = s.hello?.hermes.version;
  const local = s.bots.filter((b) => !b.host);
  const [pick, setPick] = useState<string | null>(null);
  const bot = local.find((b) => b.name === pick) ?? local.find((b) => b.name === s.selectedBot) ?? local[0];
  const [tasks, setTasks] = useState<KanbanTask[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [refused, setRefused] = useState(false);
  // the page's own word (hello) first, so an old Hermes is never asked; the bridge's refusal as well
  const old = !kanbanVersionOk(version) || refused;

  // keyed on the bot's name: the bot record changes on every status event of the bot (running, online), and a read
  // keyed on the record blanked the list to a spinner and closed the open item each time
  const botName = bot?.name;
  // one token per read: a reply that lands after another read started (another bot picked, or Refresh) is dropped,
  // so a slow read of bot A never draws A's rows under bot B
  const reads = useRef(0);
  const load = useCallback(async () => {
    const read = ++reads.current;
    if (!botName || old) return;
    setErr(null);
    try {
      const list = await kanbanList(botName);
      if (read !== reads.current) return;
      // a running item may wait on a spent subscription: read the bot's pool (rule 73) once, before the list shows
      if (list.some((r) => r.status === "running"))
        await withBridge((b) => b.request("accounts.pool", { bot: botName })).then(notePool, () => undefined);
      if (read !== reads.current) return;
      setTasks(list);
    } catch (e) {
      if (read !== reads.current) return;
      setTasks(null);
      if (isOld(e)) setRefused(true);
      else setErr(errText(e));
    }
  }, [botName, old]);
  useEffect(() => {
    setTasks(null);
    setSel(null);
    void load();
  }, [load]);
  // a blocked task picked in Needs you (or ⌘J): its bot, then its item page (after the reset above, in the same commit)
  const target = useItemsTarget();
  useEffect(() => {
    if (!target) return;
    if (target.bot !== bot?.name && local.some((b) => b.name === target.bot)) setPick(target.bot);
    const task = takeItemsTarget(bot?.name);
    if (task) setSel(task);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, bot?.name, load]);

  if (old)
    return (
      <div className="tk-empty" data-testid="items-old">
        <ViewSwitch />
        <p>{t("items.needsHermes")}</p>
      </div>
    );
  return (
    <div className={`tk-body${sel ? " has-detail" : ""}`} data-testid="items">
      <div className="tk-main">
        <div className="tk-chrome">
          <ViewSwitch />
          <BotChip bots={local} bot={bot} onPick={setPick} testId="items-bot" />
          <span className="it-ro">{t("items.from")}</span>
          <button
            type="button"
            className="tk-btn ghost"
            onClick={() => {
              void load();
              if (botName) void refreshRuns(botName);
            }}
            data-testid="items-refresh"
          >
            {t("pn.refresh")}
          </button>
        </div>
        <div className="tk-list" data-testid="items-list">
          {!bot ? (
            <div className="tk-empty">
              <p>{t("items.noBot")}</p>
            </div>
          ) : err ? (
            <div className="tk-empty tk-err" data-testid="items-error">
              <p>{t("page.failed", { error: err })}</p>
            </div>
          ) : !tasks ? (
            <div className="tk-empty">
              <Spinner />
            </div>
          ) : (
            <>
            {tasks.length === 0 && (
            <div className="tk-empty" data-testid="items-none">
              <p>{t("items.none", { bot: bot.display_name })}</p>
            </div>
            )}
            {grouped(tasks).map(({ group, tasks: rows }) => (
              <section key={group} className="it-group" data-testid={`items-group-${group}`}>
                <div className="tk-dr-sh it-gh">
                  {t(GROUP_KEY[group])} <span>{rows.length}</span>
                </div>
                {rows.map((r) => {
                  const wait = waitingLine(r, bot.name);
                  return (
                    <button key={r.id} type="button" className={`tk-row it-row${sel === r.id ? " on" : ""}`} onClick={() => setSel(r.id)} data-testid={`items-row-${r.id}`}>
                      <span className="tk-row-st">
                        <StatusIcon status={r.status} />
                      </span>
                      <span className="tk-row-t it-row-t">
                        <span className="tk-row-title">{r.title}</span>
                        {wait && (
                          <span className="it-wait" data-testid="items-wait">
                            {wait}
                          </span>
                        )}
                      </span>
                      {r.pr && <span className="it-row-pr">#{r.pr.number}</span>}
                      <SourceTag kind="board" />
                      <span className="tk-age">{shortTime(r.completed_at ?? r.started_at ?? r.created_at ?? 0)}</span>
                    </button>
                  );
                })}
              </section>
            ))}
            <PlanCards bot={bot} />
            </>
          )}
        </div>
      </div>
      {sel && bot && <ItemPage bot={bot.name} task={sel} onOpen={setSel} onChanged={() => void load()} onClose={() => setSel(null)} />}
    </div>
  );
}

type ItemPageProps = { bot: string; task: string; onOpen: (id: string) => void; onClose: () => void } & (
  | { board: string; onChanged?: never }
  | { board?: never; onChanged: () => void }
);

export function ItemPage({ bot, task, board, onOpen, onChanged, onClose }: ItemPageProps) {
  const [d, setD] = useState<KanbanDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [actErr, setActErr] = useState<string | null>(null);
  const read = useCallback(async () => {
    try {
      setD(await kanbanShow(bot, task, board));
      setErr(null);
    } catch (e) {
      setErr(board !== undefined ? t("layout.taskUnavailable") : errText(e));
    }
  }, [bot, task, board]);
  useEffect(() => {
    setD(null);
    setText("");
    setActErr(null);
    void read();
  }, [read]);

  const act = async (run: () => Promise<unknown>) => {
    if (busy || !onChanged) return;
    setBusy(true);
    setActErr(null);
    try {
      await run();
      await read();
      onChanged();
      return true;
    } catch (e) {
      setActErr(errText(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const send = async () => {
    const body = text.trim();
    if (!body || body.length > COMMENT_MAX) return;
    if (await act(() => kanbanComment(bot, task, body))) setText("");
  };
  const done = d ? doneMeans(d) : "";
  const wait = d ? waitingLine(d, bot) : null;
  return (
    <aside className="tk-drawer" aria-label={d?.title ?? task} data-testid="items-page">
      <div className="tk-dr-head">
        {d && <StatusIcon status={d.status} />}
        <span className="tk-dr-n mono" data-testid="items-page-id">
          {task}
        </span>
        {d && <span data-testid="items-page-status">{t(STATUS_KEY[d.status])}</span>}
        <span className="tk-dr-sp" />
        <IconButton label={t("tasks.closeDetail")} onClick={onClose}>
          <CloseIcon />
        </IconButton>
      </div>
      {err ? (
        <p className="tk-err it-pad">{t("page.failed", { error: err })}</p>
      ) : !d ? (
        <div className="it-pad">
          <Spinner />
        </div>
      ) : (
        <>
          <h2 className="tk-dr-title" data-testid="items-page-title">
            {d.title}
          </h2>
          {wait && (
            <div className="it-waitline" data-testid="items-page-wait">
              {d.status === "running" ? wait : t("items.waitsOn", { what: wait })}
            </div>
          )}
          {board === undefined && d.status === "blocked" && (
            <div className="tk-dr-acts">
              <button type="button" className="tk-btn primary it-primary" disabled={busy} onClick={() => void act(() => kanbanUnblock(bot, task))} data-testid="items-unblock">
                {t("items.unblock")}
              </button>
            </div>
          )}
          <div className="tk-dr-body">
            <section className="tk-dr-sec" data-testid="items-done-means">
              <div className="tk-dr-sh">{t("items.doneMeans")}</div>
              {done ? <p className="it-text">{done}</p> : <p className="tk-quiet">{t("items.noDoneMeans")}</p>}
              {(d.result || d.summary) && <p className="it-text it-result">{d.result || d.summary}</p>}
            </section>
            {(d.pr || d.parents.length > 0 || d.children.length > 0 || d.session_id) && (
              <section className="tk-dr-sec" data-testid="items-links">
                <div className="tk-dr-sh">{t("items.links")}</div>
                <div className="it-chips">
                  {d.pr && <PrChip pr={d.pr} />}
                  {d.parents.map((p) => (
                    <button key={p} type="button" className="it-chip mono" onClick={() => onOpen(p)} title={t("items.waitsForTask")} data-testid="items-link-task">
                      ↑ {p}
                    </button>
                  ))}
                  {d.children.map((c) => (
                    <button key={c} type="button" className="it-chip mono" onClick={() => onOpen(c)} title={t("items.childTask")} data-testid="items-link-task">
                      ↓ {c}
                    </button>
                  ))}
                  {d.session_id && (
                    <span className="it-chip mono" title={t("items.fromSession")} data-testid="items-link-session">
                      {d.session_id}
                    </span>
                  )}
                </div>
              </section>
            )}
            <section className="tk-dr-sec" data-testid="items-activity">
              <div className="tk-dr-sh">{t("items.activity")}</div>
              {[...d.events.map((e) => ({ at: e.at ?? 0, who: "", kind: e.kind, text: e.line })), ...d.comments.map((c) => ({ at: c.at ?? 0, who: c.author, kind: "", text: c.body }))]
                .sort((a, b) => a.at - b.at)
                .map((a, i) => (
                  <div key={i} className={`it-act${a.who ? " it-cmt" : ""}`} data-testid={a.who ? "items-comment" : "items-event"}>
                    <span className="tk-age">{a.at ? shortTime(a.at) : ""}</span>
                    <span className="it-act-k">{a.who || a.kind.replace(/_/g, " ")}</span>
                    {a.text && <span className="it-act-t">{a.text}</span>}
                  </div>
                ))}
            </section>
          </div>
          {board === undefined && <form
            className="it-compose"
            onSubmit={(e) => {
              e.preventDefault();
              void send();
            }}
          >
            <textarea value={text} maxLength={COMMENT_MAX} autoCapitalize="off" autoCorrect="off" onChange={(e) => setText(e.target.value)} placeholder={t("items.commentPh")} aria-label={t("items.comment")} rows={2} data-testid="items-comment-box" />
            {actErr && <p className="tk-err">{t("page.failed", { error: actErr })}</p>}
            <button type="submit" className="tk-btn" disabled={busy || !text.trim()} data-testid="items-comment-send">
              {t("items.comment")}
            </button>
          </form>}
        </>
      )}
    </aside>
  );
}
