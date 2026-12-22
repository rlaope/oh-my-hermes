// Collapsible Turn Changed-Files Summary Bar shown on narrow viewports after a turn completes.
// Tapping any file opens the Diff tab focused directly on that file.
import { useEffect, useRef, useState } from "react";
import { useNarrow } from "../app/narrow";
import { t } from "../i18n";
import type { ExtendedDiffFile } from "../lib/protocol";
import { getStore, useBridgeOpen } from "../state/store";
import { requestFocusDiffFile } from "./diffExt";
import "./diffPr.css";

export interface TurnFilesSummaryProps {
  botName?: string;
  cwd?: string;
  /** True while the agent or bot is actively running a turn. */
  running: boolean;
  /** Number of completed turns/messages; triggers refresh when a turn finishes. */
  turnSignal: number;
}

export function TurnFilesSummary({ botName, cwd, running, turnSignal }: TurnFilesSummaryProps) {
  const narrow = useNarrow();
  const bridgeOpen = useBridgeOpen();
  const [files, setFiles] = useState<ExtendedDiffFile[]>([]);
  const [totals, setTotals] = useState<{ adds: number; dels: number }>({ adds: 0, dels: 0 });
  const [expanded, setExpanded] = useState(false);
  const wasRunning = useRef(running);

  useEffect(() => {
    if (!narrow || !bridgeOpen) return;
    if (!botName && !cwd) return;
    const finishedNow = wasRunning.current && !running;
    wasRunning.current = running;
    if (running) return;
    if (!finishedNow && turnSignal <= 0) return;

    let live = true;
    const act = getStore().actions;
    const req = cwd
      ? act.panelSessionDiffExt({ cwd, mode: "working", context: 3 })
      : act.panelDiffExt({ bot: botName!, mode: "working", context: 3 });

    req
      .then((res) => {
        if (!live) return;
        setFiles(res.files ?? []);
        setTotals({ adds: res.total_adds ?? 0, dels: res.total_dels ?? 0 });
      })
      .catch(() => {
        if (!live) return;
        setFiles([]);
      });
    return () => {
      live = false;
    };
  }, [narrow, bridgeOpen, botName, cwd, running, turnSignal]);

  if (!narrow || running || files.length === 0) return null;

  const openFileInDiff = (filePath: string) => {
    requestFocusDiffFile(filePath);
    const st = getStore().actions;
    st.setPanelTab("diff");
    st.togglePanel(true);
  };

  return (
    <div className="tf-bar" data-testid="turn-files-summary">
      <button
        type="button"
        className="tf-head"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
        data-testid="turn-files-toggle"
      >
        <span>{files.length === 1 ? t("diff.turnSummary1") : t("diff.turnSummary", { n: files.length })}</span>
        <span className="tf-stats">
          <i className="n-add">+{totals.adds}</i>
          <i className="n-del">−{totals.dels}</i>
        </span>
      </button>
      {expanded && (
        <div className="tf-list" data-testid="turn-files-list">
          {files.map((f) => (
            <button
              key={f.path}
              type="button"
              className="tf-row"
              onClick={() => openFileInDiff(f.path)}
              data-testid="turn-files-item"
              data-path={f.path}
            >
              <span className="tf-badge">{f.status || (f.is_untracked ? "?" : "M")}</span>
              <span className="tf-path" title={f.path}>
                {f.path}
              </span>
              <span className="tf-stats">
                <i className="n-add">+{f.adds}</i>
                <i className="n-del">−{f.dels}</i>
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
