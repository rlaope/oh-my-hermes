// Settings › Memory: 1-click memory organization (Reflect), Obsidian wiki export,
// Discord Star Codex application emoji sync, and Slack icon export.
import { useEffect, useRef, useState } from "react";
import { t } from "../../i18n";
import { errorLine } from "../../pages/kit";
import { getSessions } from "../../sessions/sessions";
import { useStore } from "../../state/store";
import { OmhBookIcon } from "../../ui";
import { memoryApi, type MemoryApi, type MemorySummary } from "./client";
import "./memory.css";

export type ActionNote = { ok: boolean; text: string };
type BusyKey = "reflect" | "wiki" | "discord" | "slack" | null;

export interface MemoryPageProps {
  /** Tests: inject a mock MemoryApi instead of opening a bridge WebSocket. */
  api?: MemoryApi;
  /** Tests: inject a mock folder picker instead of Tauri/sessions pickFolder. */
  pickFolder?: (defaultPath: string) => Promise<string | null>;
  /** Tests: initial summary snapshot for static render assertions. */
  initialSummary?: MemorySummary | null;
}

export async function runReflectAction(api: MemoryApi, bot: string): Promise<ActionNote> {
  try {
    const res = await api.reflect(bot);
    return { ok: true, text: t("mem.reflectDone", { edges: res.edges, duplicates: res.duplicate_clusters }) };
  } catch (e) {
    return { ok: false, text: t("mem.reflectFailed", { error: errorLine(e, "OMH") }) };
  }
}

export async function runWikiExportAction(api: MemoryApi, folder: string, bot: string): Promise<ActionNote> {
  try {
    const res = await api.exportWiki(folder, true, bot);
    return { ok: true, text: t("mem.wikiDone", { records: res.record_count, files: res.files_written }) };
  } catch (e) {
    return { ok: false, text: t("mem.wikiFailed", { error: errorLine(e, "OMH") }) };
  }
}

export async function runDiscordSyncAction(api: MemoryApi, bot: string): Promise<ActionNote> {
  try {
    const res = await api.syncDiscordEmoji(bot);
    return { ok: true, text: t("mem.discordSyncDone", { glyph: res.glyph }) };
  } catch (e) {
    return { ok: false, text: t("mem.discordSyncFailed", { error: errorLine(e, "Discord") }) };
  }
}

export async function runSlackIconsAction(api: MemoryApi, folder: string, bot: string): Promise<ActionNote> {
  try {
    const res = await api.exportIcons(folder, bot);
    return { ok: true, text: t("mem.slackDone", { dir: res.dir }) };
  } catch (e) {
    return { ok: false, text: t("mem.slackFailed", { error: errorLine(e, "OMH") }) };
  }
}

/** True only when an async memory response still matches the mounted component, latest request, and selected bot. */
export function isCurrentMemoryReply(
  seq: number,
  latestSeq: number,
  targetBot: string,
  activeBot: string,
  alive: boolean,
): boolean {
  return alive && seq === latestSeq && targetBot === activeBot;
}

/** Run a folder-picker + export flow with pre-picker busy guard, try/finally cleanup, and stale-bot drop. */
export async function runGuardedFolderExport(opts: {
  kind: "wiki" | "slack";
  targetBot: string;
  getBusy: () => BusyKey;
  setBusy: (next: BusyKey) => void;
  chooseFolder: () => Promise<string | null>;
  run: (folder: string, targetBot: string) => Promise<ActionNote>;
  isStillActive: () => boolean;
  onNote: (note: ActionNote | null) => void;
  onPickError: (err: unknown) => ActionNote;
}): Promise<void> {
  if (opts.getBusy() !== null) return;
  opts.setBusy(opts.kind);
  opts.onNote(null);
  try {
    let folder: string | null;
    try {
      folder = await opts.chooseFolder();
    } catch (e) {
      if (opts.isStillActive()) opts.onNote(opts.onPickError(e));
      return;
    }
    if (!folder || !opts.isStillActive()) return;
    const note = await opts.run(folder, opts.targetBot);
    if (opts.isStillActive()) opts.onNote(note);
  } finally {
    opts.setBusy(null);
  }
}

export function MemoryPage({ api = memoryApi, pickFolder, initialSummary = null }: MemoryPageProps = {}) {
  const s = useStore();
  const localBots = s.bots.filter((b) => !b.host);
  const initialBot = localBots.find((b) => b.name === s.selectedBot)?.name ?? localBots[0]?.name ?? "default";
  const [bot, setBot] = useState(initialBot);
  const [summary, setSummary] = useState<MemorySummary | null>(initialSummary);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [busy, setBusyState] = useState<BusyKey>(null);
  const [reflectNote, setReflectNote] = useState<ActionNote | null>(null);
  const [wikiNote, setWikiNote] = useState<ActionNote | null>(null);
  const [discordNote, setDiscordNote] = useState<ActionNote | null>(null);
  const [slackNote, setSlackNote] = useState<ActionNote | null>(null);

  const alive = useRef(true);
  const reqSeq = useRef(0);
  const activeBotRef = useRef(bot);
  activeBotRef.current = bot;
  const busyRef = useRef<BusyKey>(null);
  const setBusy = (next: BusyKey) => {
    busyRef.current = next;
    if (alive.current) setBusyState(next);
  };

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // Keep selected bot valid if bots list changes
  useEffect(() => {
    if (localBots.length > 0 && !localBots.some((b) => b.name === bot)) {
      setBot(localBots[0].name);
    }
  }, [localBots, bot]);

  const refresh = async (targetBot = activeBotRef.current) => {
    const seq = ++reqSeq.current;
    try {
      const next = await api.summary(targetBot);
      if (!isCurrentMemoryReply(seq, reqSeq.current, targetBot, activeBotRef.current, alive.current)) return;
      setSummary(next);
      setLoadErr(null);
    } catch (e) {
      if (!isCurrentMemoryReply(seq, reqSeq.current, targetBot, activeBotRef.current, alive.current)) return;
      setLoadErr(t("mem.loadFailed", { error: errorLine(e, "OMH") }));
    }
  };

  useEffect(() => {
    setSummary(initialSummary);
    setLoadErr(null);
    setReflectNote(null);
    setWikiNote(null);
    setDiscordNote(null);
    setSlackNote(null);
    void refresh(bot);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bot]);

  const chooseFolder = async (): Promise<string | null> => {
    const picker = pickFolder ?? ((at: string) => getSessions().pickFolder(at));
    return picker(s.hello?.hermes.home ?? "");
  };

  const onReflect = async () => {
    if (busyRef.current !== null) return;
    const targetBot = activeBotRef.current;
    setBusy("reflect");
    setReflectNote(null);
    try {
      const note = await runReflectAction(api, targetBot);
      if (!alive.current || targetBot !== activeBotRef.current) return;
      setReflectNote(note);
      if (note.ok) await refresh(targetBot);
    } finally {
      setBusy(null);
    }
  };

  const onExportWiki = async () => {
    const targetBot = activeBotRef.current;
    await runGuardedFolderExport({
      kind: "wiki",
      targetBot,
      getBusy: () => busyRef.current,
      setBusy,
      chooseFolder,
      run: (folder, b) => runWikiExportAction(api, folder, b),
      isStillActive: () => alive.current && targetBot === activeBotRef.current,
      onNote: setWikiNote,
      onPickError: (e) => ({ ok: false, text: t("mem.wikiFailed", { error: errorLine(e, "OMH") }) }),
    });
  };

  const onSyncDiscord = async () => {
    if (busyRef.current !== null) return;
    const targetBot = activeBotRef.current;
    setBusy("discord");
    setDiscordNote(null);
    try {
      const note = await runDiscordSyncAction(api, targetBot);
      if (!alive.current || targetBot !== activeBotRef.current) return;
      setDiscordNote(note);
      if (note.ok) await refresh(targetBot);
    } finally {
      setBusy(null);
    }
  };

  const onExportIcons = async () => {
    const targetBot = activeBotRef.current;
    await runGuardedFolderExport({
      kind: "slack",
      targetBot,
      getBusy: () => busyRef.current,
      setBusy,
      chooseFolder,
      run: (folder, b) => runSlackIconsAction(api, folder, b),
      isStillActive: () => alive.current && targetBot === activeBotRef.current,
      onNote: setSlackNote,
      onPickError: (e) => ({ ok: false, text: t("mem.slackFailed", { error: errorLine(e, "OMH") }) }),
    });
  };

  const discordSynced = !!summary?.discord_emoji_synced;
  const discordConnected = summary ? summary.discord_connected : true;

  return (
    <div className="st-page" data-testid="memory-settings">
      <div className="mem-head">
        <div className="mem-head-id">
          <span className="mem-head-ic" aria-hidden="true">
            <OmhBookIcon size={16} />
          </span>
          <div>
            <b>{t("set.memory")}</b>
            <span>{t("mem.subtitle")}</span>
          </div>
        </div>
        {localBots.length > 1 && (
          <select
            className="mem-bot-select"
            aria-label={t("mem.profileLabel")}
            value={bot}
            disabled={busy !== null}
            onChange={(e) => setBot(e.target.value)}
            data-testid="memory-bot-select"
          >
            {localBots.map((b) => (
              <option key={b.name} value={b.name}>
                {b.display_name}
              </option>
            ))}
          </select>
        )}
      </div>

      <div className="mem-stats" data-testid="memory-stats">
        {loadErr ? (
          <div className="mem-stats-msg err" role="alert" data-testid="memory-load-error">
            {loadErr}
          </div>
        ) : summary === null ? (
          <div className="mem-stats-msg" data-testid="memory-loading">
            {t("mem.loading")}
          </div>
        ) : (
          <>
            <div className="mem-stat" data-testid="memory-stat-approved">
              <b>{summary.approved_count.toLocaleString()}</b>
              <span>{t("mem.statApproved")}</span>
            </div>
            <div className="mem-stat" data-testid="memory-stat-drawers">
              <b>{summary.drawer_count.toLocaleString()}</b>
              <span>{t("mem.statDrawers")}</span>
            </div>
            <div className="mem-stat" data-testid="memory-stat-links">
              <b>{summary.graph_edges.toLocaleString()}</b>
              <span>{t("mem.statLinks")}</span>
            </div>
          </>
        )}
      </div>

      <div className="st-gh">{t("mem.sectionStore")}</div>
      <div className="st-grp">
        <div className="mem-row-wrap" data-testid="memory-row-reflect">
          <div className="st-row">
            <div className="st-k">
              <b>{t("mem.reflectTitle")}</b>
              <span>{t("mem.reflectHint")}</span>
            </div>
            <div className="st-v">
              <button
                type="button"
                className="st-btn"
                disabled={busy !== null}
                onClick={() => void onReflect()}
                data-testid="memory-reflect-btn"
              >
                {busy === "reflect" ? t("mem.reflecting") : t("mem.reflectBtn")}
              </button>
            </div>
          </div>
          {reflectNote && (
            <p className={`mem-status ${reflectNote.ok ? "ok" : "err"}`} role={reflectNote.ok ? "status" : "alert"} data-testid="memory-reflect-status">
              {reflectNote.text}
            </p>
          )}
        </div>

        <div className="mem-row-wrap" data-testid="memory-row-wiki">
          <div className="st-row">
            <div className="st-k">
              <b>{t("mem.wikiTitle")}</b>
              <span>{t("mem.wikiHint")}</span>
            </div>
            <div className="st-v">
              <button
                type="button"
                className="st-btn"
                disabled={busy !== null}
                onClick={() => void onExportWiki()}
                data-testid="memory-wiki-btn"
              >
                {busy === "wiki" ? t("mem.wikiExporting") : t("mem.wikiBtn")}
              </button>
            </div>
          </div>
          {wikiNote && (
            <p className={`mem-status ${wikiNote.ok ? "ok" : "err"}`} role={wikiNote.ok ? "status" : "alert"} data-testid="memory-wiki-status">
              {wikiNote.text}
            </p>
          )}
        </div>
      </div>

      <div className="st-gh">{t("mem.sectionIcons")}</div>
      <div className="st-grp">
        <div className="mem-row-wrap" data-testid="memory-row-discord">
          <div className="st-row">
            <div className="st-k">
              <b>{t("mem.discordTitle")}</b>
              <span>{t("mem.discordHint")}</span>
            </div>
            <div className="st-v">
              <span className="mem-act">
                {discordSynced ? (
                  <span className="mem-badge ok" data-testid="memory-discord-badge">
                    <i className="st-dot online" aria-hidden="true" />
                    {t("mem.discordSynced")}
                  </span>
                ) : !discordConnected ? (
                  <span className="mem-badge" data-testid="memory-discord-badge">
                    {t("mem.discordNotConnected")}
                  </span>
                ) : null}
                <button
                  type="button"
                  className="st-btn"
                  disabled={busy !== null || !discordConnected}
                  onClick={() => void onSyncDiscord()}
                  data-testid="memory-discord-sync-btn"
                >
                  {busy === "discord" ? t("mem.discordSyncing") : t("mem.discordSyncBtn")}
                </button>
              </span>
            </div>
          </div>
          {discordNote && (
            <p className={`mem-status ${discordNote.ok ? "ok" : "err"}`} role={discordNote.ok ? "status" : "alert"} data-testid="memory-discord-status">
              {discordNote.text}
            </p>
          )}
        </div>

        <div className="mem-row-wrap" data-testid="memory-row-slack">
          <div className="st-row">
            <div className="st-k">
              <b>{t("mem.slackTitle")}</b>
              <span>{t("mem.slackHint")}</span>
            </div>
            <div className="st-v">
              <button
                type="button"
                className="st-btn"
                disabled={busy !== null}
                onClick={() => void onExportIcons()}
                data-testid="memory-slack-export-btn"
              >
                {busy === "slack" ? t("mem.slackSaving") : t("mem.slackBtn")}
              </button>
            </div>
          </div>
          {slackNote && (
            <p className={`mem-status ${slackNote.ok ? "ok" : "err"}`} role={slackNote.ok ? "status" : "alert"} data-testid="memory-slack-status">
              {slackNote.text}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
