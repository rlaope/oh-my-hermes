// Compact pill displaying active background subagents/tasks count with expandable list (BOUNDARY rule 97).
import { useEffect, useRef, useState } from "react";
import { t } from "../../i18n";
import { CloseIcon } from "../../ui";
import "./wave5.css";

export interface BackgroundTaskItem {
  id: string;
  label: string;
  kind: "subagent" | "command";
  state: string;
}

export function BackgroundTasksPill({
  tasks,
  planProgress,
  onOpenPlan,
}: {
  tasks: readonly BackgroundTaskItem[];
  planProgress?: { done: number; total: number } | null;
  onOpenPlan?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);
  const count = tasks.length;

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (count === 0 && !planProgress) return null;

  return (
    <span className="bg-pill-wrap" ref={wrapRef}>
      <button
        type="button"
        className={`bg-pill-btn${count > 0 ? " active" : ""}`}
        aria-label={t("bg.label")}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        data-testid="bg-tasks-pill"
        data-count={String(count)}
      >
        <span className={`bg-pill-dot${count > 0 ? " live" : ""}`} aria-hidden="true" />
        <span className="bg-pill-text">
          {count > 0 ? t("bg.running", { n: count }) : `${planProgress!.done}/${planProgress!.total}`}
        </span>
        {count > 0 && planProgress && (
          <span className="bg-pill-prog">
            {planProgress.done}/{planProgress.total}
          </span>
        )}
      </button>
      {open && (
        <div className="bg-pill-pop" role="dialog" aria-label={t("bg.label")} data-testid="bg-tasks-popover">
          <div className="bg-pop-head">
            <span>{t("bg.label")}</span>
            <button
              type="button"
              className="bg-pop-close"
              aria-label={t("bg.close")}
              onClick={() => setOpen(false)}
              data-testid="bg-tasks-close"
            >
              <CloseIcon />
            </button>
          </div>
          {tasks.length === 0 ? (
            <div className="bg-pop-empty">{t("bg.idle")}</div>
          ) : (
            <ul className="bg-pop-list">
              {tasks.map((task) => (
                <li key={task.id} className="bg-pop-row" data-testid={`bg-task-${task.id}`}>
                  <span className="bg-pop-kind">{t(task.kind === "subagent" ? "bg.subagent" : "bg.command")}</span>
                  <span className="bg-pop-label">{task.label}</span>
                </li>
              ))}
            </ul>
          )}
          {onOpenPlan && (
            <button
              type="button"
              className="bg-pop-open"
              onClick={() => {
                setOpen(false);
                onOpenPlan();
              }}
              data-testid="bg-tasks-open-plan"
            >
              {t("bg.openPlan")}
            </button>
          )}
        </div>
      )}
    </span>
  );
}
