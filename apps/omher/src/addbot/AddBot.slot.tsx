// Add a bot from the sidebar `+` (and ⌘⇧N / Ctrl+Shift+N, shortcut.ts). The `+` opens New bot directly, as a centred
// dialog (NewBot.tsx; Create runs Hermes' own `hermes -p default profile create <name> --no-alias` with the optional
// `--description`, BOUNDARY rule 44). Its footer links to the two other ways: "Add a bot on this computer" opens the
// small popover listing the Hermes profiles here that are not in the sidebar yet (the roster, store.ts), each with one
// Add: the bot joins the list, its chat opens and its gateway is attached (addToList in bots.ts); "Connect over SSH"
// opens the attach card for a Hermes on another computer. The popover fits the window (fit.ts): its list scrolls inside
// it and its foot stays on screen; a long list gets a search and folds same-prefix profiles into groups (list.ts); OMH's
// own runtime profile is never listed.
import { useEffect, useRef, useState } from "react";
import "./addbot.css";
import type { SlotProps } from "../features";
import type { Bot } from "../lib/protocol";
import { getStore, selectUnlisted, useStore } from "../state/store";
import { AV, Avatar, ChevronDown, ChevronRight, Popover, SearchIcon } from "../ui";
import { addAllToList, addToList, refreshBots } from "./bots";
import { NewBotDialog } from "./NewBot";
import { t } from "../i18n";
import { SshIcon, SshMarker } from "../peers/SshMarker";
import { listable, listRows, SEARCH_FROM } from "./list";
import { useFitWindow } from "./fit";

export const slot = "addBot";

export default function AddBot({ onClose, onSsh }: SlotProps["addBot"]) {
  const [view, setView] = useState<"new" | "here">("new");
  // a Hermes on another computer: the same confirm card a bot's draft opens (the sidebar holds it)
  const ssh = () => {
    // the link pressed here goes away: the card gives the keyboard back to the +
    document.querySelector<HTMLElement>(".side-add-bot")?.focus();
    onClose();
    onSsh?.();
  };
  if (view === "new") return <NewBotDialog onClose={onClose} onHere={() => setView("here")} onSsh={ssh} />;
  return <HerePopover onClose={onClose} onNew={() => setView("new")} onSsh={ssh} />;
}

function HerePopover({ onClose, onNew, onSsh }: { onClose: () => void; onNew: () => void; onSsh: () => void }) {
  const s = useStore();
  const others = listable(selectUnlisted(s));
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<readonly string[]>([]);
  const inner = useRef<HTMLDivElement>(null);
  useFitWindow(inner, []);

  useEffect(() => {
    void refreshBots(getStore()).catch(() => undefined);
  }, []);

  const rows = listRows(others, q);
  const row = (b: Bot, nested = false) => (
    <div key={b.name} className={`ab-row${nested ? " ab-nested" : ""}`} data-testid={`addbot-${b.name}`}>
      <Avatar bot={b.name} size={AV.sm} />
      <span className="ab-m">
        <span className="ab-n">
          {b.display_name}
          {b.host && <SshMarker bot={b} testId={`addbot-ssh-${b.name}`} />}
        </span>
        <span className="ab-s">{b.model || b.name}</span>
      </span>
      <button
        type="button"
        className="ab-btn"
        aria-label={t("ab.addOf", { name: b.display_name })}
        onClick={() => {
          onClose();
          void addToList(getStore(), b.name);
        }}
      >
        {t("ab.add")}
      </button>
    </div>
  );

  return (
    <Popover open onClose={onClose} align="left" width="min(340px, 92vw)" label={t("ab.label")} className="ab-pop">
      <div data-testid="addbot" ref={inner} className="ab-in">
        <div className="ab-head">
          <div className="ab-h">{t("ab.tabHere")}</div>
          {others.length > 1 && (
            <button
              type="button"
              className="ab-btn ab-addall"
              data-testid="addbot-add-all"
              onClick={() => {
                onClose();
                void addAllToList(getStore(), others.map((b) => b.name), { open: true });
              }}
            >
              {t("ab.addAll", { n: others.length })}
            </button>
          )}
        </div>
        {others.length > SEARCH_FROM && (
          <label className="ab-search">
            <SearchIcon />
            <input
              type="search"
              data-testid="addbot-search"
              placeholder={t("ab.search")}
              aria-label={t("ab.search")}
              value={q}
              spellCheck={false}
              autoComplete="off"
              onChange={(e) => setQ(e.target.value)}
            />
          </label>
        )}
        <div className="ab-list" data-testid="addbot-list">
          {others.length === 0 && (
            <div className="ab-empty" data-testid="addbot-empty">
              <span>{s.bots.length ? t("ab.allHere") : t("ab.none")}</span>
              <span className="ab-hint">{t("ab.newHint")}</span>
            </div>
          )}
          {others.length > 0 && rows.length === 0 && (
            <div className="ab-empty" data-testid="addbot-nomatch">
              {t("ab.noMatch", { q: q.trim() })}
            </div>
          )}
          {rows.map((r) => {
            if (r.kind === "bot") return row(r.bot);
            const shown = open.includes(r.prefix);
            return (
              <div key={`g:${r.prefix}`} className="ab-group" role="group" aria-label={r.prefix}>
                <button
                  type="button"
                  className="ab-row ab-grow"
                  data-testid={`addbot-group-${r.prefix}`}
                  aria-expanded={shown}
                  onClick={() => setOpen((o) => (shown ? o.filter((p) => p !== r.prefix) : [...o, r.prefix]))}
                >
                  <span className="ab-gic">{shown ? <ChevronDown /> : <ChevronRight />}</span>
                  <span className="ab-n">{t("ab.group", { prefix: r.prefix, n: r.bots.length })}</span>
                </button>
                {shown && r.bots.map((b) => row(b, true))}
              </div>
            );
          })}
        </div>
        <div className="ab-foot">
          <button type="button" className="ab-ssh" data-testid="addbot-new-open" onClick={onNew}>
            {t("ab.newDots")}
          </button>
          <button type="button" className="ab-ssh" data-testid="addbot-ssh" title={t("ab.sshSub")} onClick={onSsh}>
            <SshIcon size={11} />
            {t("ab.ssh")}
          </button>
        </div>
      </div>
    </Popover>
  );
}
