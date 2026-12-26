// "Move to project…" popover control for a bot thread (#4112): calls Hermes' `session.mutate` (`workspace`) via
// `store.moveThread`. Lists only projects Hermes assigned to this bot's profile (falling back to local Space
// folders when Hermes lacks `projects.*`).
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { t } from "../i18n";
import { folderName, tildePath } from "../sessions/agents";
import { addedFolders, pathKey, useFolderPrefs } from "../sessions/folders";
import { useSessions } from "../sessions/sessions";
import { useStore } from "../state/store";
import { Popover } from "../ui/Popover";
import { moveTargetsForBot } from "./spaceModel";

export function MoveToProjectButton({
  bot,
  thread,
  currentCwd,
  compact = false,
}: {
  bot: string;
  thread: string;
  currentCwd?: string;
  compact?: boolean;
}) {
  const s = useStore();
  const ss = useSessions();
  const folders = useFolderPrefs();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const panelId = useId();

  const extraFolders = useMemo(() => {
    const fromTerms = ss.list.filter((r) => r.cwd && !r.on).map((r) => r.cwd);
    const fromThreads = (s.threads[bot] ?? []).map((r) => r.cwd).filter(Boolean);
    return [...addedFolders(folders), ...fromTerms, ...fromThreads];
  }, [ss.list, folders, s.threads, bot]);

  const targets = useMemo(() => moveTargetsForBot(s, bot, extraFolders), [s, bot, extraFolders]);
  const curKey = currentCwd ? pathKey(currentCwd) : "";
  const botDisplay = s.bots.find((b) => b.name === bot)?.display_name ?? bot;

  useEffect(() => {
    if (open && !s.projects[bot]) void s.loadProjects(bot);
  }, [open, bot, s]);

  const pick = async (cwd: string) => {
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      await s.moveThread(bot, thread, cwd);
      setOpen(false);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String((e as { message?: string })?.message ?? e);
      setErr(t("space.moveFailed", { error: msg }));
    } finally {
      setBusy(false);
    }
  };

  const activeTarget = curKey ? targets.find((x) => pathKey(x.cwd) === curKey) : undefined;
  const label = activeTarget?.name ?? (currentCwd ? folderName(currentCwd) : t("space.moveToProject"));
  return (
    <span className="sp-move-wrap">
      <button
        ref={trigger}
        type="button"
        className={compact ? "sp-move-btn compact" : "sp-move-btn"}
        aria-label={t("space.moveToProject")}
        title={currentCwd ? `${t("space.moveToProject")} (${tildePath(currentCwd, ss.home)})` : t("space.moveToProject")}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-haspopup="menu"
        disabled={busy}
        data-testid={`thread-move-${thread}`}
        onClick={(e) => {
          e.stopPropagation();
          setErr(null);
          setOpen((v) => !v);
        }}
      >
        <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M2.25 4.25A1.5 1.5 0 0 1 3.75 2.75h3l1.3 1.5h4.2a1.5 1.5 0 0 1 1.5 1.5v5.5a1.5 1.5 0 0 1-1.5 1.5h-8.5a1.5 1.5 0 0 1-1.5-1.5Z" />
        </svg>
        {!compact && <span className="sp-move-label">{label}</span>}
      </button>
      <Popover
        id={panelId}
        open={open}
        anchor={trigger}
        initialFocus={listRef}
        width="min(260px, 100vw - 16px)"
        label={t("space.moveToProject")}
        className="sp-move-pop"
        onClose={() => setOpen(false)}
      >
        <div ref={listRef} tabIndex={-1} className="sp-move-menu" role="menu" data-testid="thread-move-menu">
          <div className="sp-move-head">{t("space.moveToProject")}</div>
          {targets.length === 0 ? (
            <div className="sp-move-empty">{t("space.moveNone", { bot: botDisplay })}</div>
          ) : (
            targets.map((target) => {
              const active = !!curKey && pathKey(target.cwd) === curKey;
              return (
                <button
                  key={target.id}
                  type="button"
                  role="menuitem"
                  className={`sp-move-item${active ? " active" : ""}`}
                  disabled={busy || active}
                  data-testid={`thread-move-target-${target.id}`}
                  onClick={() => void pick(target.cwd)}
                >
                  <span className="sp-move-item-n">{target.name}</span>
                  <span className="sp-move-item-p">{tildePath(target.cwd, ss.home)}</span>
                </button>
              );
            })
          )}
          {err && (
            <div className="sp-move-err" role="alert">
              {err}
            </div>
          )}
        </div>
      </Popover>
    </span>
  );
}
