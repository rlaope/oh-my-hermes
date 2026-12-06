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

export function MemoryPage({ api = memoryApi, pickFolder, initialSummary = null }: MemoryPageProps = {}) {
  const s = useStore();
  const localBots = s.bots.filter((b) => !b.host);
  const initialBot = localBots.find((b) => b.name === s.selectedBot)?.name ?? localBots[0]?.name ?? "default";
  const [bot, setBot] = useState(initialBot);
  const [summary, setSummary] = useState<MemorySummary | null>(initialSummary);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<BusyKey>(null);
  const [reflectNote, setReflectNote] = useState<ActionNote | null>(null);
  const [wikiNote, setWikiNote] = useState<ActionNote | null>(null);
  const [discordNote, setDiscordNote] = useState<ActionNote | null>(null);
  const [slackNote, setSlackNote] = useState<ActionNote | null>(null);

  const alive = useRef(true);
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

  const refresh = async (targetBot = bot) => {
    try {
      const next = await api.summary(targetBot);
      if (!alive.current) return;
      setSummary(next);
      setLoadErr(null);
    } catch (e) {
      if (!alive.current) return;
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
    setBusy("reflect");
    setReflectNote(null);
    const note = await runReflectAction(api, bot);
    if (!alive.current) return;
    setReflectNote(note);
    if (note.ok) await refresh(bot);
    if (alive.current) setBusy(null);
  };

  const onExportWiki = async () => {
    const folder = await chooseFolder();
    if (!folder || !alive.current) return;
    setBusy("wiki");
    setWikiNote(null);
    const note = await runWikiExportAction(api, folder, bot);
    if (!alive.current) return;
    setWikiNote(note);
    if (alive.current) setBusy(null);
  };

  const onSyncDiscord = async () => {
    setBusy("discord");
    setDiscordNote(null);
    const note = await runDiscordSyncAction(api, bot);
    if (!alive.current) return;
    setDiscordNote(note);
    if (note.ok) await refresh(bot);
    if (alive.current) setBusy(null);
  };

  const onExportIcons = async () => {
    const folder = await chooseFolder();
    if (!folder || !alive.current) return;
    setBusy("slack");
    setSlackNote(null);
    const note = await runSlackIconsAction(api, folder, bot);
    if (!alive.current) return;
    setSlackNote(note);
    if (alive.current) setBusy(null);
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
