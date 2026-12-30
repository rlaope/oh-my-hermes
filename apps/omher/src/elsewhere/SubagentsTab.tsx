import { useCallback, useEffect, useRef, useState } from "react";
import type { Bot, OpMap } from "../lib/protocol";
import { bridgeErrorText } from "../lib/bridge";
import { folderKey, getStore, useBridgeConnection, useStore } from "../state/store";
import { t } from "../i18n";
import { Spinner } from "../ui";
import { DelegatedFast } from "../settings/DelegatedFast";
import { Refresh } from "./PanelTabs";
import { actionButton, guardedButton } from "../ui/actionButton";
import { composing } from "../lib/ime";
import { usePromptDrafts } from "../state/promptDrafts";

type SubagentRow = OpMap["subagents.list"]["result"]["subagents"][number];
type DelegationStatus = OpMap["delegation.status"]["result"];

/** Right-panel Subagents inspector: live list, bounded tail viewer, steer input, interrupt, and profile-wide delegation controls (rules 86, 91). */
export function SubagentsTab({ bot }: { bot: Bot }) {
  const s = useStore();
  const session = s.ui.thread ?? undefined;
  const connection = useBridgeConnection();
  const chat = s.chats[session ? folderKey(bot.name, session) : bot.name];
  const chatId = `${chat?.sessionId ?? ""}:${chat?.resetSeq ?? 0}`;
  const [loading, setLoading] = useState(true);
  const [items, setItems] = useState<SubagentRow[]>([]);
  const [delegation, setDelegation] = useState<DelegationStatus | null>(null);
  const [pausing, setPausing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openTailId, setOpenTailId] = useState<string | null>(null);
  const [tailText, setTailText] = useState<string>("");
  const [tailLoading, setTailLoading] = useState(false);
  const steers = usePromptDrafts(bot.name, session);
  const [notice, setNotice] = useState<string | null>(null);
  const scopeGenRef = useRef(0);
  const loadGenRef = useRef(0);
  const loadBusyRef = useRef(false);
  const tailGenRef = useRef(0);
  const pauseGenRef = useRef(0);
  const pausingRef = useRef(false);

  const load = useCallback(
    async (silent = false) => {
      const scopeGen = scopeGenRef.current;
      const loadGen = ++loadGenRef.current;
      // a read that starts during a pause click may still hold the state from before it
      const pauseAtStart = pausingRef.current ? null : pauseGenRef.current;
      const staleLoad = () => scopeGenRef.current !== scopeGen || loadGenRef.current !== loadGen;
      loadBusyRef.current = true;
      if (!silent) {
        setLoading(true);
        setError(null);
      }
      const delPromise = getStore()
        .actions.delegationStatus(bot.name)
        .catch(() => null);
      try {
        const [res, del] = await Promise.all([getStore().actions.subagentsList(bot.name, session), delPromise]);
        if (staleLoad()) return;
        setError(null);
        setItems(res.subagents);
        if (pauseGenRef.current === pauseAtStart && !pausingRef.current) {
          setDelegation(del && del.supported ? del : null);
        }
      } catch (e) {
        if (staleLoad()) return;
        const del = await delPromise;
        if (staleLoad()) return;
        if (pauseGenRef.current === pauseAtStart && !pausingRef.current) {
          setDelegation(del && del.supported ? del : null);
        }
        setError(bridgeErrorText(e));
        setItems([]);
      } finally {
        // the newest read ends the spinner even when silent: it may have replaced the read that started it
        if (!staleLoad()) {
          loadBusyRef.current = false;
          setLoading(false);
        }
      }
    },
    [bot.name, session],
  );

  const toggleDelegationPause = async () => {
    if (!delegation || pausingRef.current) return;
    const scopeGen = scopeGenRef.current;
    const pauseGen = ++pauseGenRef.current;
    const targetBot = bot.name;
    pausingRef.current = true;
    setPausing(true);
    setNotice(null);
    try {
      const next = await getStore().actions.delegationPause(targetBot, !delegation.paused);
      if (scopeGenRef.current !== scopeGen || pauseGenRef.current !== pauseGen) return;
      if (next.supported) {
        setDelegation((prev) => (prev ? { ...prev, paused: next.paused } : prev));
        setNotice(next.paused ? t("sa.spawnsPaused") : t("sa.spawnsResumed"));
      }
    } catch (e) {
      if (scopeGenRef.current === scopeGen && pauseGenRef.current === pauseGen) {
        setNotice(bridgeErrorText(e));
      }
    } finally {
      if (scopeGenRef.current === scopeGen && pauseGenRef.current === pauseGen) {
        pausingRef.current = false;
        setPausing(false);
      }
    }
  };

  const readTail = async (id: string) => {
    const tailGen = ++tailGenRef.current;
    setTailLoading(true);
    let text: string;
    try {
      const res = await getStore().actions.subagentsTail(bot.name, id, session);
      text = res.available && res.text ? res.text : t("sa.tailEmpty");
    } catch (e) {
      text = bridgeErrorText(e);
    }
    if (tailGenRef.current !== tailGen) return;
    setTailText(text);
    setTailLoading(false);
  };

  // Before the scope effect, so a scope change in the same render drops these reads.
  const lastConnection = useRef(connection);
  useEffect(() => {
    if (connection === null || lastConnection.current === connection) return;
    lastConnection.current = connection;
    void load(true);
    if (openTailId) void readTail(openTailId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connection]);

  useEffect(() => {
    scopeGenRef.current += 1;
    tailGenRef.current += 1;
    pausingRef.current = false;
    setDelegation(null);
    setPausing(false);
    setOpenTailId(null);
    setTailText("");
    setTailLoading(false);
    setNotice(null);
    void load();
    return () => {
      scopeGenRef.current += 1;
      tailGenRef.current += 1;
      pausingRef.current = false;
    };
  }, [load, chatId]);

  const hasActive =
    items.some((sa) => sa.status === "running" || sa.status === "working") ||
    (delegation?.active.length ?? 0) > 0;
  useEffect(() => {
    if (!hasActive || connection === null) return;
    const timer = window.setInterval(() => {
      // a poll never replaces a read in flight: with replies slower than the interval none would ever land
      if (!loadBusyRef.current) void load(true);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [hasActive, connection, load]);

  const toggleTail = (id: string) => {
    if (openTailId === id) {
      tailGenRef.current += 1;
      setOpenTailId(null);
      setTailText("");
      setTailLoading(false);
      return;
    }
    setOpenTailId(id);
    void readTail(id);
  };

  const steer = (id: string) =>
    steers.submit(
      id,
      async (text) => {
        const res = await getStore().actions.subagentsSteer(bot.name, id, text, session);
        const sent = res.status === "queued";
        return { sent, note: sent ? t("sa.steered") : res.status || t("sa.notFound") };
      },
      setNotice,
    );

  const stop = async (id: string) => {
    const scopeGen = scopeGenRef.current;
    setNotice(null);
    try {
      const res = await getStore().actions.subagentsInterrupt(bot.name, id, session);
      if (scopeGenRef.current !== scopeGen) return;
      setNotice(res.found ? t("sa.stopped") : t("sa.notFound"));
      await load(true);
    } catch (e) {
      if (scopeGenRef.current === scopeGen) setNotice(bridgeErrorText(e));
    }
  };

  const sessionIds = new Set(items.map((sa) => sa.subagent_id));
  const extraActive = (delegation?.active ?? []).filter((sa) => !sessionIds.has(sa.subagent_id));

  return (
    <div className="pn-tool-body" data-testid="subagents-tab">
      <div className="pn-head-row">
        <span className="pn-h">{t("sa.title")}</span>
        <div className="pn-actions">
          {delegation && (
            guardedButton(
              "pn-btn", pausing,
              () => void toggleDelegationPause(),
              "delegation-pause-btn", delegation.paused ? t("sa.resumeSpawns") : t("sa.pauseSpawns"),
            )
          )}
          <Refresh onClick={() => void load()} disabled={loading} testId="subagents-refresh" label={t("sa.refresh")} />
        </div>
      </div>
      {!bot.host && <DelegatedFast key={JSON.stringify([bot.name, session, s.chats[bot.name]?.sessionId])}
        scope="session" bot={bot.name} session={session} expected={session ?? s.chats[bot.name]?.sessionId ?? undefined} />}
      {delegation && (
        <div className="pn-note" data-testid="delegation-bar">
          {delegation.paused
            ? t("sa.delegationPaused", { active: delegation.active.length, max: delegation.max_concurrent_children })
            : t("sa.delegationLimits", { active: delegation.active.length, max: delegation.max_concurrent_children })}
        </div>
      )}
      {notice && (
        <div className="pn-note" role="status" data-testid="subagents-notice">
          {notice}
        </div>
      )}
      {error && (
        <div className="pn-empty" role="alert">
          {error}
        </div>
      )}
      {loading && <Spinner />}
      {!loading && !error && items.length === 0 && extraActive.length === 0 && <div className="pn-empty">{t("sa.empty")}</div>}
      {!loading && items.length > 0 && (
        <ul className="pn-list">
          {items.map((sa) => (
            <li key={sa.subagent_id} className="pn-card" data-testid={`subagent-${sa.subagent_id}`}>
              <div className="pn-card-top">
                <span className="pn-badge">{sa.status}</span>
                {sa.tool_count > 0 && <span className="pn-sub">{t("sa.tools", { n: sa.tool_count })}</span>}
                {sa.model && <span className="pn-sub">{sa.model}</span>}
              </div>
              <div className="pn-card-title">{sa.goal || sa.subagent_id}</div>
              {sa.last_tool && <div className="pn-sub">{sa.last_tool}</div>}
              <div className="pn-actions">
                <button type="button" className="pn-btn" onClick={() => toggleTail(sa.subagent_id)}>
                  {openTailId === sa.subagent_id ? t("sa.hideTail") : t("sa.tail")}
                </button>
                {actionButton(
                  "pn-btn pn-btn-danger",
                  () => void stop(sa.subagent_id),
                  `subagent-stop-${sa.subagent_id}`, t("sa.stop"),
                )}
              </div>
              <div
                className="pn-steer-row"
                onKeyDown={(e) => {
                  // a held Enter presses the focused button again and again
                  if (e.key === "Enter" && e.repeat) e.preventDefault();
                }}
              >
                <input
                  type="text"
                  className="pn-input"
                  value={steers.text(sa.subagent_id)}
                  disabled={!sa.accepting_steer}
                  onChange={(e) => steers.edit(sa.subagent_id, e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.repeat && !composing(e) && sa.accepting_steer) void steer(sa.subagent_id);
                  }}
                  placeholder={t("sa.steerPh")}
                  data-testid={`subagent-steer-input-${sa.subagent_id}`}
                />
                <button
                  type="button"
                  className="pn-btn"
                  onClick={() => void steer(sa.subagent_id)}
                  disabled={!sa.accepting_steer || steers.sending(sa.subagent_id) || !steers.text(sa.subagent_id).trim()}
                  data-testid={`subagent-steer-btn-${sa.subagent_id}`}
                >
                  {t("sa.steer")}
                </button>
              </div>
              {openTailId === sa.subagent_id && (
                <pre className="pn-pre" data-testid="subagent-tail-view">
                  {tailLoading ? "…" : tailText}
                </pre>
              )}
            </li>
          ))}
        </ul>
      )}
      {!loading && extraActive.length > 0 && (
        <ul className="pn-list" data-testid="subagents-profile-active">
          {extraActive.map((sa) => (
            <li key={sa.subagent_id} className="pn-card" data-testid={`subagent-active-${sa.subagent_id}`}>
              <div className="pn-card-top">
                <span className="pn-badge">{sa.status}</span>
                {sa.tool_count > 0 && <span className="pn-sub">{t("sa.tools", { n: sa.tool_count })}</span>}
                {sa.model && <span className="pn-sub">{sa.model}</span>}
              </div>
              <div className="pn-card-title">{sa.goal || sa.subagent_id}</div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
