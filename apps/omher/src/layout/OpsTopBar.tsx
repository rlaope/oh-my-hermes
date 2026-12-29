// Live Ops top bar (Shape by Asking): rendered when `~/.omher/layout.json` has `topBar.enabled = true`.
// Reuses existing store selectors, workStatus helpers, CpuChip, DiskChip, and openExternal.
import { getStore, selectAsks, selectSidebarBots, useStore } from "../state/store";
import { nextWorking, workCounts, workingBots } from "../state/workStatus";
import { threadKey } from "../threads/types";
import { useNow } from "../elsewhere/useNow";
import { CpuChip } from "../sidebar/CpuChip";
import { DiskChip } from "../sidebar/DiskChip";
import { openExternal } from "../lib/openExternal";
import { parseTermLink } from "../sessions/termLink";
import { useSessions } from "../sessions/sessions";
import { GearIcon } from "../ui";
import { t } from "../i18n";
import { isValidQuickLinkUrl, type LayoutConfig, type QuickLink } from "./layoutConfig";

interface OpsTopBarProps {
  config: LayoutConfig;
  onReset: () => void;
  onJumpChat?: () => void;
  onExitFocus?: () => void;
}

export function OpsTopBar({ config, onReset, onJumpChat, onExitFocus }: OpsTopBarProps) {
  const s = useStore();
  const ss = useSessions();
  const { topBar, sidebar } = config;

  const order = selectSidebarBots(s).map((b) => b.name);
  const anyWorking = order.some(
    (n) =>
      s.bots.find((b) => b.name === n)?.running ||
      s.chats[n]?.turn ||
      (s.threads[n] ?? []).some((r) => s.chats[threadKey(n, r.thread)]?.turn),
  );
  const now = useNow(anyWorking, 5_000);
  const workingList = workingBots(s, order, now);
  const counts = workCounts(workingList);
  const activeCount = counts.working + counts.quiet;
  const asks = selectAsks(s);

  const openNextWorking = () => {
    const st = getStore().getState();
    const current =
      st.ui.view === "chat" && st.selectedBot
        ? st.ui.thread
          ? threadKey(st.selectedBot, st.ui.thread)
          : st.selectedBot
        : null;
    const next = nextWorking(workingList, current);
    if (!next) return;
    const thread =
      next.keys.includes(next.bot) || !next.keys.length ? null : next.keys[0].slice(`fold:${next.bot}:`.length);
    if (thread) void s.openThread(next.bot, thread);
    else void s.selectBot(next.bot);
    onJumpChat?.();
  };

  const openFirstAsk = () => {
    const first = asks[0];
    if (!first) return;
    if (first.bot.startsWith("fold:")) {
      const rest = first.bot.slice("fold:".length);
      const sep = rest.indexOf(":");
      if (sep > 0) {
        void s.openThread(rest.slice(0, sep), rest.slice(sep + 1));
        onJumpChat?.();
        return;
      }
    }
    void s.selectBot(first.bot);
    onJumpChat?.();
  };

  const openQuickLink = (link: QuickLink) => {
    if (!isValidQuickLinkUrl(link.url)) return;
    if (link.url.startsWith("omher://")) {
      const termId = parseTermLink(link.url);
      if (termId) {
        const rec = ss.list.find((r) => r.linkId === termId);
        if (rec) s.openSession(rec.id);
        return;
      }
      const rest = link.url.slice("omher://".length).replace(/\/+$/, "");
      if (rest === "settings") {
        s.openSettings();
      } else if (rest.startsWith("settings/")) {
        s.openSettings(rest.slice("settings/".length));
      } else if (rest === "threads") {
        s.openThreads();
      } else if (rest === "tasks") {
        s.openTasks();
      } else if (rest === "automations") {
        s.openAutomations();
      } else if (rest === "plugins") {
        s.openPlugins();
      } else if (rest === "apps") {
        s.openApps();
      } else if (rest.startsWith("bot/")) {
        const botName = rest.slice("bot/".length);
        if (botName) {
          void s.selectBot(botName);
          onJumpChat?.();
        }
      }
      return;
    }
    void openExternal(link.url);
  };

  return (
    <header className="ops-bar" role="region" aria-label={t("layout.opsAria")} data-testid="ops-top-bar">
      <span className="ops-bar-title" data-testid="ops-top-bar-title">
        {topBar.title || t("layout.opsTitle")}
      </span>

      {config.view === "focus-terminals" && (
        <button
          type="button"
          className="ops-bar-pill focus"
          title={t("layout.focusExit")}
          onClick={onExitFocus}
          data-testid="ops-focus-pill"
        >
          <span className="ops-bar-dot" aria-hidden="true" />
          <span>{t("layout.viewFocus")}</span>
          <span className="ops-bar-pill-x" aria-hidden="true">×</span>
        </button>
      )}

      {topBar.showWorkingCount && config.view !== "lead" && (
        <>
          <button
            type="button"
            className={`ops-bar-pill${activeCount > 0 ? " working" : ""}`}
            onClick={openNextWorking}
            disabled={activeCount === 0}
            data-testid="ops-working-pill"
          >
            <span className="ops-bar-dot" aria-hidden="true" />
            <span>{activeCount > 0 ? t("layout.opsWorking", { n: activeCount }) : t("layout.opsIdle")}</span>
          </button>

          {asks.length > 0 && (
            <button
              type="button"
              className="ops-bar-pill needs"
              onClick={openFirstAsk}
              data-testid="ops-needs-pill"
            >
              <span className="ops-bar-dot" aria-hidden="true" />
              <span>{t("layout.opsNeeds", { n: asks.length })}</span>
            </button>
          )}
        </>
      )}

      {(topBar.showCpu || topBar.showDisk) && (
        <span className="ops-bar-chips">
          {topBar.showCpu && <CpuChip />}
          {topBar.showDisk && <DiskChip />}
        </span>
      )}

      {topBar.quickLinks.length > 0 && (
        <nav className="ops-bar-links" aria-label={t("layout.opsQuickLinks")} data-testid="ops-quick-links">
          {topBar.quickLinks.map((link, idx) => (
            <button
              key={`${link.label}-${idx}`}
              type="button"
              className="ops-bar-link"
              title={link.url}
              onClick={() => openQuickLink(link)}
              data-testid={`ops-link-${idx}`}
            >
              {link.label}
            </button>
          ))}
        </nav>
      )}

      <span className="ops-bar-spacer" />

      <div className="ops-bar-actions">
        {sidebar.hidden && (
          <button
            type="button"
            className="ops-bar-reset"
            title={t("nav.settings")}
            aria-label={t("nav.settings")}
            onClick={() => s.openSettings()}
            data-testid="ops-settings-btn"
          >
            <GearIcon />
          </button>
        )}
        <button
          type="button"
          className="ops-bar-reset"
          onClick={onReset}
          data-testid="ops-reset-btn"
        >
          {t("layout.resetShort")}
        </button>
      </div>
    </header>
  );
}
