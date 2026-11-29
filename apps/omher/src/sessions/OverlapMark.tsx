// The same-file warning's faces (editOverlap.ts, rule 64): the small amber mark on a TERMINALS row whose agent edited
// a file another row's agent edited too, and the Needs-you entry for such a pair (Focus each row, Dismiss). Both only
// show; Focus opens a row with the keyboard in its terminal, as a terminal ask's entry does, and types nothing.
import { t } from "../i18n";
import { useNow } from "../elsewhere/useNow";
import { getStore } from "../state/store";
import { agentLabel, folderName, type AgentId, type AgentInfo } from "./agents";
import { dismissOverlap, overlapRow, shownFiles, useRowOverlap, type OverlapPair } from "./editOverlap";
import { getSessions } from "./sessions";

/** "just now", "2 min ago". */
export function overlapAgo(at: number, now: number): string {
  const min = Math.floor(Math.max(0, now - at) / 60_000);
  return min < 1 ? t("needs.overlapNow") : t("needs.overlapAgo", { n: min });
}

/** A row as the warning names it: "api · Claude Code" (its folder, then its CLI). */
export function overlapName(id: string, agents: AgentInfo[] | null): string {
  const r = overlapRow(id);
  return r ? `${folderName(r.cwd)} · ${agentLabel(r.agent as AgentId, agents)}` : "";
}

/** Row `id`'s mark, or nothing while its agent shares no file. Its hover says, per file, who else edited it and when;
 *  "N min ago" is read again every 5 s while the mark shows (the Needs-you list's clock), not only when the row
 *  re-renders. */
export function TermOverlapMark({ id, agents }: { id: string; agents: AgentInfo[] | null }) {
  const marks = useRowOverlap(id);
  const now = useNow(marks.length > 0, 5_000);
  if (!marks.length) return null;
  const lines = marks.map((m) => {
    const o = overlapRow(m.other);
    return t("needs.overlapLine", { file: m.path, agent: o ? agentLabel(o.agent as AgentId, agents) : "", folder: o ? folderName(o.cwd) : "", ago: overlapAgo(m.otherAt, now) });
  });
  return <span className="tr-overlap" role="img" data-testid="term-overlap" data-files={marks.length} aria-label={t("needs.overlapMark")} title={lines.join("\n")} />;
}

/** Open row `id` with the keyboard in its terminal (nothing is typed). */
function focusRow(id: string): void {
  const s = getSessions();
  if (!s.getState().list.some((r) => r.id === id)) return;
  getStore().actions.openSession(id);
  s.focusTerm(id);
}

/** One pair's Needs-you entry: both rows, the files (three, then "+N"), Focus for each row and Dismiss. */
export function OverlapEntry({ pair, onFocus }: { pair: OverlapPair; onFocus: () => void }) {
  const agents = getSessions().getState().agents;
  const a = overlapName(pair.a, agents);
  const b = overlapName(pair.b, agents);
  const { names, more } = shownFiles(pair.files);
  const files = names.join(", ") + (more ? ` +${more}` : "");
  const focus = (id: string) => () => {
    onFocus();
    focusRow(id);
  };
  return (
    <div className="needs-term" data-testid="needs-overlap" data-pair={pair.key}>
      <div role="listitem" className="needs-item needs-static">
        <span className="ss-face needs-overlap-ic" style={{ width: 20, height: 20 }} aria-hidden="true" />
        <span className="needs-m">
          <span className="needs-r1">
            <span className="needs-b">{`${a} ↔ ${b}`}</span>
            <span className="needs-tag needs-tag-overlap" data-testid="needs-tag">
              {t("needs.overlap")}
            </span>
          </span>
          <span className="needs-q" data-testid="needs-overlap-files" title={pair.files.map((f) => f.path).join("\n")}>
            {t("needs.overlapFiles", { files })}
          </span>
        </span>
      </div>
      <div className="needs-acts" role="group" aria-label={t("needs.overlap")}>
        <button type="button" className="needs-opt" data-testid="needs-overlap-focus" data-term={pair.a} onClick={focus(pair.a)}>
          {t("needs.overlapFocus", { name: a })}
        </button>
        <button type="button" className="needs-opt" data-testid="needs-overlap-focus" data-term={pair.b} onClick={focus(pair.b)}>
          {t("needs.overlapFocus", { name: b })}
        </button>
        <button type="button" className="needs-opt dismiss" data-testid="needs-overlap-dismiss" onClick={() => dismissOverlap(pair.key)}>
          {t("needs.termDismiss")}
        </button>
      </div>
    </div>
  );
}
