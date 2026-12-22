import "./first-reply.css";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { lang } from "../i18n";
import { BridgeClient } from "../lib/bridge";
import type { Bot } from "../lib/protocol";
import { openNewSessionMenu } from "../sessions/newMenu";
import { getStore } from "../state/store";
import {
  clearGreetingSnapshot, greetingTarget, readGreetingSnapshot, saveGreetingDraft, saveGreetingReview,
  sendGreeting, type GreetingStorage, type ReplyState,
} from "./firstReply";
import { firstReplyLabels } from "./firstReplyLabels";

type Choice = Pick<Bot, "name" | "display_name" | "host">;
export type Interruption = "review" | "cleared" | null;
type OnRisk = (reason: Interruption) => void;
type SavedDraft = { bot: string; text: string } | null;

function greetingStorage(): GreetingStorage | null {
  try { return typeof sessionStorage === "undefined" ? null : sessionStorage; } catch { return null; }
}

function SleepHelp() {
  return (
    <p className="fr-sleep">
      <svg width="36" height="32" viewBox="0 0 36 32" fill="none" stroke="currentColor"
        strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M17 5H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h22a2 2 0 0 0 2-2v-3M16 23v5m-6 0h12" />
        <path d="M25 2a7 7 0 1 0 9 9 8 8 0 0 1-9-9Z" />
      </svg>
      {firstReplyLabels[lang()].sleep}
    </p>
  );
}

export function FirstReply({ bots, onEnter, state, owner = null, initialNotice, onRisk, onVisibility }: {
  bots: Choice[];
  onEnter: () => void;
  state: "connected" | "nobots" | "unreachable" | "offline";
  owner?: string | null;
  initialNotice: Interruption;
  onRisk: OnRisk;
  onVisibility: (visible: boolean) => void;
}) {
  const l = firstReplyLabels[lang()];
  const [panel, setPanel] = useState<"closed" | "open" | "paused">("closed");
  const local = bots.filter(b => !b.host);
  const [initial] = useState<{ notice: Interruption; restored: SavedDraft; syncRisk: Interruption }>(() => {
    if (state !== "connected") return { notice: initialNotice, restored: null, syncRisk: null };
    const storage = greetingStorage();
    const saved = readGreetingSnapshot(storage, owner);
    if (saved?.kind === "review") return { notice: "review", restored: null, syncRisk: "review" };
    if (saved?.kind === "draft") {
      if (greetingTarget(local, saved.bot)) return { notice: null, restored: { bot: saved.bot, text: saved.text }, syncRisk: "cleared" };
      clearGreetingSnapshot(storage);
      return { notice: "cleared", restored: null, syncRisk: "cleared" };
    }
    return { notice: initialNotice, restored: null, syncRisk: null };
  });
  // Sample only on mount. A brief offline hint keeps this instance and its form.
  const [notice, setNotice] = useState<Interruption>(initial.notice);
  const [restored, setRestored] = useState<SavedDraft>(initial.restored);
  const warning = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (initial.syncRisk) onRisk(initial.syncRisk);
  }, [initial.syncRisk, onRisk]);
  useEffect(() => {
    if (state === "offline") setPanel(p => p === "open" ? "paused" : p);
    if (state === "connected" && panel === "open") warning.current?.scrollIntoView({ block: "nearest" });
  }, [state, panel]);
  const visible = state === "connected" && panel === "open" && local.length > 0;
  useLayoutEffect(() => {
    if (!visible) return;
    onVisibility(true);
    return () => onVisibility(false);
  }, [visible, onVisibility]);
  if (state === "unreachable") return <div className="fr"><SleepHelp /></div>;
  if (state === "nobots") {
    return (
      <button type="button" className="ps-btn fr-link" data-testid="first-add" onClick={() => {
        window.dispatchEvent(new Event("omher:new-bot"));
      }}>{l.add}</button>
    );
  }
  if (!local.length) return null;
  return (
    <>
      {!visible && state === "connected" && (
        <button type="button" className="ps-btn fr-link" data-testid="first-greeting" onClick={() => setPanel("open")}>
          {l.open}
        </button>
      )}
      {visible && notice && (
        <div ref={warning} className="fr ps-guide" data-testid="first-interruption" data-reason={notice}>
          <p role="status">{l[notice]}</p>
          <button type="button" className="ps-btn hm-open" data-testid="first-new" onClick={() => {
            clearGreetingSnapshot(greetingStorage());
            setRestored(null);
            onRisk(null);
            setNotice(null);
          }}>{l.writeNew}</button>
          <button type="button" className="ps-btn fr-link" data-testid="first-close" onClick={() => setPanel("closed")}>
            {l.close}
          </button>
        </div>
      )}
      {panel !== "closed" && !notice && (
        <Greeting visible={visible} bots={local} owner={owner} initialDraft={restored} onRisk={onRisk} onClose={needsReview => {
          if (!needsReview) clearGreetingSnapshot(greetingStorage());
          setRestored(null);
          const reason = needsReview ? "review" : null;
          onRisk(reason);
          setNotice(reason);
          setPanel("closed");
        }} onEnter={() => {
          clearGreetingSnapshot(greetingStorage());
          setRestored(null);
          onEnter();
        }} />
      )}
    </>
  );
}

function Greeting({ visible, bots, owner, initialDraft, onClose, onEnter, onRisk }: {
  visible: boolean;
  bots: Choice[];
  owner: string | null;
  initialDraft: SavedDraft;
  onClose: (needsReview: boolean) => void;
  onEnter: () => void;
  onRisk: OnRisk;
}) {
  const l = firstReplyLabels[lang()];
  const [bot, setBot] = useState(() => (initialDraft && greetingTarget(bots, initialDraft.bot) ? initialDraft.bot : bots[0].name));
  const [draft, setDraft] = useState(() => initialDraft?.text ?? l.example);
  const [result, setResult] = useState<ReplyState>();
  const cost = useId();
  const stop = useRef<(() => boolean) | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const selected = greetingTarget(bots, bot);
  const names = new Map<string, number>();
  for (const b of bots) names.set(b.display_name, (names.get(b.display_name) ?? 0) + 1);
  function label(b: Choice) {
    if (!b.display_name) return b.name;
    return names.get(b.display_name) === 1 ? b.display_name : `${b.display_name} · ${b.name}`;
  }
  const waiting = result?.kind === "sending" || result?.kind === "checking";
  const version = getStore().getState().hello?.version;

  // Fence late replies from the old client before the replacement can open.
  useLayoutEffect(() => () => { stop.current?.(); }, []);
  const unknown = result?.kind === "unknown";
  useEffect(() => {
    if (!selected) onClose(stop.current?.() === true || unknown);
  }, [selected, onClose, unknown]);
  useEffect(() => {
    panel.current?.scrollIntoView({ block: "nearest" });
  }, [result?.kind, visible]);

  function send() {
    if (stop.current || !selected || !draft.trim()) return;
    const sentBot = bot;
    const sentDraft = draft;
    let settled = false;
    saveGreetingReview(greetingStorage(), owner);
    const cancel = sendGreeting(new BridgeClient(), sentBot, l.title, sentDraft.trim(), next => {
      const active = next.kind === "sending" || next.kind === "checking";
      if (!active) {
        settled = true;
        stop.current = null;
      }
      const uncertain = next.kind === "sending" || next.kind === "checking" || next.kind === "unknown";
      if (uncertain) {
        onRisk("review");
        saveGreetingReview(greetingStorage(), owner);
      } else if ("editable" in next && next.editable) {
        onRisk("cleared");
        saveGreetingDraft(greetingStorage(), owner, sentBot, sentDraft);
      } else {
        onRisk(null);
        clearGreetingSnapshot(greetingStorage());
        if ("ownerMismatch" in next && next.ownerMismatch) setDraft("");
      }
      setResult(next);
    }, { expectedOwner: owner });
    if (!settled) stop.current = cancel;
  }
  if (!visible || !selected) return null;
  return (
    <div ref={panel} className="fr ps-guide" data-testid="first-reply" data-state={result?.kind ?? "draft"}>
      {!result ? (
        <>
          <label>{l.bot}
            <select className="hm-connection ps-btn" value={bot} onChange={event => {
              const nextBot = event.target.value;
              onRisk("cleared");
              saveGreetingDraft(greetingStorage(), owner, nextBot, draft);
              setBot(nextBot);
            }}>
              {bots.map(b => <option key={b.name} value={b.name}>{label(b)}</option>)}
            </select>
          </label>
          <label>{l.draft}
            <textarea className="hm-connection ps-btn" rows={3} value={draft} onChange={event => {
              const nextDraft = event.target.value;
              onRisk("cleared");
              saveGreetingDraft(greetingStorage(), owner, bot, nextDraft);
              setDraft(nextDraft);
            }} />
          </label>
          <p id={cost} data-testid="first-cost">
            <bdi>{selected && label(selected)}</bdi> · {l.cost}
          </p>
          <button type="button" className="ps-btn hm-open" data-testid="first-send" aria-describedby={cost}
            disabled={!selected || !draft.trim()} onClick={send}>{l.send}</button>
        </>
      ) : (
        <>
          <strong role="status">{l[result.kind]}</strong>
          {waiting && <p>{l.waiting}</p>}
          {"editable" in result && result.editable && (
            <button type="button" className="ps-btn hm-open" data-testid="first-edit" onClick={() => setResult(undefined)}>
              {l.edit}
            </button>
          )}
          {result.kind === "received" && (
            <>
              <blockquote className="hm-connection">{result.text}</blockquote>
              <p>{l.phoneOnly}</p>
              <details>
                <summary className="ps-btn">{l.tomorrow}</summary>
                <p>{l.reopen}</p>
                <SleepHelp />
                <p>{l.startup}</p>
                {version && <p>{l.version} · {version}</p>}
              </details>
              <p>{l.practice}</p>
              <button type="button" className="ps-btn hm-open" data-testid="first-next" onClick={() => {
                // The narrow picker lives inside the sidebar, which is inert
                // until App's own menu button opens it.
                panel.current?.closest(".window.narrow")
                  ?.querySelector<HTMLButtonElement>(':scope > button.menu-b[aria-expanded="false"]')?.click();
                onEnter();
                openNewSessionMenu();
              }}>{l.next}</button>
            </>
          )}
        </>
      )}
      <button type="button" className="ps-btn fr-link" data-testid="first-close" onClick={() => {
        onClose(stop.current?.() === true || unknown);
      }}>{l.close}</button>
    </div>
  );
}
