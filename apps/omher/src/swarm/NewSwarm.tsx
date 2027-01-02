import { AV } from "../ui";
import { useRef, useState, useSyncExternalStore } from "react";
import { appendTextToDraft, draftRevision, getDraft, onDraftChange, setDraft, swarmDraftKey } from "../app/drafts";
import { t } from "../i18n";
import { composing } from "../lib/ime";
import type { Bot } from "../lib/protocol";
import { useStore } from "../state/store";
import type { Mutate } from "./Flow";
import { emptyTeam, MAX_TEXT, members, missingMembers, pinTeam, validTeam } from "./model";
import { Faces } from "./people";
import { Roster } from "./Roster";
import { clearStart, startKey } from "./submission";
import { SwarmSources } from "./SwarmSources";
import "./newSwarm.css";

// Keep unsubmitted roles across navigation in this desktop, without persisting remote consent.
let unsentTeam = pinTeam(emptyTeam, []);
const scope = swarmDraftKey();

export function NewSwarm({ bots, busy, mutate }: { bots: Bot[]; busy: boolean; mutate: Mutate }) {
  const [draft, setDraftTeam] = useState(() => unsentTeam);
  const text = useSyncExternalStore(onDraftChange, () => getDraft(scope), () => "");
  const listed = useStore().ui.roster ?? [];
  const sending = useRef(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const names = members(draft.team);
  const missing = missingMembers(draft, bots);
  const staffed = !missing.length && validTeam(draft.team, new Set(bots.map(b => b.name)));
  const ready = !busy && staffed && !!text.trim();
  const insert = (snippet: string) => {
    if (busy || sending.current) return false;
    const before = getDraft(scope);
    const next = appendTextToDraft(scope, snippet, MAX_TEXT);
    if (next === null) return false;
    if (next !== before) clearStart();
    requestAnimationFrame(() => {
      const el = input.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
      el.scrollTop = el.scrollHeight;
    });
    return true;
  };
  const submit = async () => {
    if (!ready || sending.current) return;
    sending.current = true;
    const revision = draftRevision(scope);
    try {
      const key = await startKey(text.trim(), names, draft.hosts);
      if (revision !== draftRevision(scope) || unsentTeam !== draft) {
        clearStart(key);
        return;
      }
      if (!await mutate({ action: "start", text: text.trim(), bots: names, key })) return;
      clearStart(key);
      if (unsentTeam === draft) {
        unsentTeam = pinTeam(emptyTeam, []);
        setDraftTeam(unsentTeam);
      }
      if (revision === draftRevision(scope)) setDraft(scope, "");
    } finally {
      sending.current = false;
    }
  };
  return <div className="sw-space sw-new" data-panel="true">
    <div className="sw-main">
      <div className="sw-brief">
        <form id="swarm-brief" onSubmit={e => { e.preventDefault(); void submit(); }}>
        <h2><label htmlFor="swarm-goal">{t("swarm.goal")}</label></h2>
        <textarea ref={input} id="swarm-goal" placeholder={t("swarm.briefHint")} rows={4} maxLength={MAX_TEXT} data-testid="swarm-input"
          value={text} onChange={e => { clearStart(); setDraft(scope, e.target.value); }}
          onKeyDown={e => {
            if (e.key !== "Enter" || e.shiftKey || composing(e)) return;
            e.preventDefault();
            void submit();
          }}/>
        </form>
        {/* Outside the form: Enter in the search below must never start the team. */}
        <h3>{t("swarm.startFrom")}</h3>
        <SwarmSources onInsert={insert} text={text}/>
      </div>
    </div>
    <aside className="sw-side" data-testid="swarm-panel" aria-label={t("swarm.teamName")}>
      <Roster {...{ bots, listed, missing }} team={draft.team} change={next => {
        unsentTeam = pinTeam(next, bots, draft);
        setDraftTeam(unsentTeam);
      }}/>
      <div className="sw-launch">
        {names.length > 0 && <Faces bots={bots} names={names} size={AV.sm}/>}
        <p>{t("swarm.share")}</p>
        <button type="submit" form="swarm-brief" className="sw-start" disabled={!ready} data-testid="swarm-send">{t("swarm.start")}</button>
        {(!staffed || !text.trim()) && <small role="status">{t(staffed ? "swarm.needGoal" : "swarm.choose")}</small>}
      </div>
    </aside>
  </div>;
}
