// Add-a-bot popover from the sidebar `+`. It lists the Hermes profiles on this computer that are not in the sidebar
// yet (the roster, store.ts), each with one Add: the bot joins the list, its chat opens and its gateway is attached
// (addToList in bots.ts). New bot opens the template gallery (NewBot.tsx): Create runs Hermes' own
// `hermes -p default profile create <name> --no-alias` (BOUNDARY rule 44); nothing else is copied, created or
// deleted on disk. The popover fits the window (fit.ts): the list scrolls inside it and New bot and SSH stay pinned
// under it; a long list gets a search and folds same-prefix profiles into groups (list.ts); OMH's own runtime profile
// is never listed.
import { useEffect, useRef, useState } from "react";
import "./addbot.css";
import type { SlotProps } from "../features";
import type { Bot } from "../lib/protocol";
import { getStore, selectUnlisted, useStore } from "../state/store";
import { Avatar, ChevronDown, ChevronRight, PlusIcon, Popover, SearchIcon } from "../ui";
import { addToList, refreshBots } from "./bots";
import { NewBot } from "./NewBot";
import { t } from "../i18n";
import { SshIcon, SshMarker } from "../peers/SshMarker";
import { listable, listRows, SEARCH_FROM } from "./list";
import { useFitWindow } from "./fit";

export const slot = "addBot";

export default function AddBot({ onClose, onSsh }: SlotProps["addBot"]) {
  const s = useStore();
  const others = listable(selectUnlisted(s));
  const [making, setMaking] = useState(false);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<readonly string[]>([]);
  const inner = useRef<HTMLDivElement>(null);
  useFitWindow(inner, [making]);

  useEffect(() => {
    void refreshBots(getStore()).catch(() => undefined);
  }, []);

  if (making) {
    return (
      <Popover open onClose={onClose} align="left" width="min(340px, 92vw)" label={t("ab.new")} className="ab-pop">
        <div data-testid="addbot" ref={inner} className="ab-in ab-in-scroll">
          <NewBot onBack={() => setMaking(false)} onDone={onClose} />
        </div>
      </Popover>
    );
  }

  const rows = listRows(others, q);
  const row = (b: Bot, nested = false) => (
    <div key={b.name} className={`ab-row${nested ? " ab-nested" : ""}`} data-testid={`addbot-${b.name}`}>
      <Avatar bot={b.name} size={22} />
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
    <Popover open onClose={onClose} align="left" width={272} label={t("ab.label")} className="ab-pop">
      <div data-testid="addbot" ref={inner} className="ab-in">
        <div className="ab-h">{t("ab.label")}</div>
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
          <div className="ab-sep" />
          {/* a new Hermes profile on this computer, from one of OMH's bot templates or empty */}
          <button type="button" className="ab-ssh" onClick={() => setMaking(true)} data-testid="addbot-new-open">
            <span className="ab-gic">
              <PlusIcon size={13} />
            </span>
            <span className="ab-m">
              <span className="ab-n">{t("ab.new")}</span>
              <span className="ab-s">{t("ab.newSub")}</span>
            </span>
          </button>
          {/* a Hermes on another computer: the same confirm card a bot's draft opens (the sidebar holds it) */}
          <button type="button" className="ab-ssh" onClick={() => (onClose(), onSsh?.())} data-testid="addbot-ssh">
            <span className="ab-gic">
              <SshIcon size={13} />
            </span>
            <span className="ab-m">
              <span className="ab-n">{t("ab.ssh")}</span>
              <span className="ab-s">{t("ab.sshSub")}</span>
            </span>
          </button>
        </div>
      </div>
    </Popover>
  );
}
