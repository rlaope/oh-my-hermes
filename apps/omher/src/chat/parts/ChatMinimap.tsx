// Slim interactive turn minimap rail and in-conversation search bar (BOUNDARY rule 97).
// Works cleanly on narrow mobile viewports without overlapping the composer or altering desktop layout.
import { useEffect, useMemo, useState } from "react";
import { t } from "../../i18n";
import { CloseIcon, SearchIcon } from "../../ui";
import "./wave5.css";

export interface MinimapTurn {
  id: string;
  role: "user" | "assistant";
  text: string;
}

/** Pure case-insensitive search returning indices of matching turns. */
export function findTurnMatches(turns: readonly MinimapTurn[], query: string): number[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const out: number[] = [];
  for (let i = 0; i < turns.length; i++) {
    if (turns[i].text.toLowerCase().includes(q)) out.push(i);
  }
  return out;
}

export function ChatMinimap({
  turns,
  searchOpen,
  onSearchOpenChange,
  onJumpToTurn,
}: {
  turns: readonly MinimapTurn[];
  searchOpen: boolean;
  onSearchOpenChange: (open: boolean) => void;
  onJumpToTurn: (turnIndex: number, turn: MinimapTurn) => void;
}) {
  const [query, setQuery] = useState("");
  const [selection, setSelection] = useState<string | null>(null);
  const matches = useMemo(() => findTurnMatches(turns, query), [turns, query]);
  const matchCursor = selection === null ? 0 : Math.max(0, matches.findIndex(i => turns[i].id === selection));
  const activeMatchTurn = matches[matchCursor] ?? -1;

  const stepMatch = (delta: -1 | 1) => {
    if (!matches.length) return;
    const next = matches[(matchCursor + delta + matches.length) % matches.length];
    if (next === activeMatchTurn) onJumpToTurn(next, turns[next]);
    else setSelection(turns[next].id);
  };

  useEffect(() => {
    if (searchOpen && activeMatchTurn >= 0 && turns[activeMatchTurn]) {
      onJumpToTurn(activeMatchTurn, turns[activeMatchTurn]);
    }
    // Jump only when active match index changes while searching
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeMatchTurn, searchOpen]);

  if (!searchOpen) return null;

  return (
    <div className="mmap-search-bar" role="search" aria-label={t("mmap.search")} data-testid="chat-search-bar">
      <SearchIcon />
      <input
        type="search"
        className="field mmap-search-in"
        value={query}
        onChange={(e) => {
          setSelection(null);
          setQuery(e.target.value);
        }}
        placeholder={t("mmap.searchPlaceholder")}
        aria-label={t("mmap.searchPlaceholder")}
        data-testid="chat-search-input"
        autoFocus
      />
      <span className="mmap-search-count" data-testid="chat-search-count">
        {query.trim()
          ? matches.length > 0
            ? t("mmap.matches", { cur: matchCursor + 1, total: matches.length })
            : t("mmap.noMatches")
          : ""}
      </span>
      <button
        type="button"
        className="mmap-search-btn"
        aria-label={t("mmap.prev")}
        disabled={matches.length === 0}
        onClick={() => stepMatch(-1)}
        data-testid="chat-search-prev"
      >
        ↑
      </button>
      <button
        type="button"
        className="mmap-search-btn"
        aria-label={t("mmap.next")}
        disabled={matches.length === 0}
        onClick={() => stepMatch(1)}
        data-testid="chat-search-next"
      >
        ↓
      </button>
      <button
        type="button"
        className="mmap-search-btn"
        aria-label={t("mmap.close")}
        onClick={() => {
          setSelection(null);
          setQuery("");
          onSearchOpenChange(false);
        }}
        data-testid="chat-search-close"
      >
        <CloseIcon />
      </button>
    </div>
  );
}
