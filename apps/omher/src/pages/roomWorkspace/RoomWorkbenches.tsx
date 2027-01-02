// Bottom Workbenches tray inside a Room: one tile per member bot.
// - Idle members stay calm in an `Asleep` solid-matte tile (zero polling).
// - Active members show live Bot Desktop thumbnail (`display.thumbnail`, refreshed every 8s ONLY while running
//   and visible) when Hermes virtual display is running, otherwise an honest live activity workbench card
//   (active tool, current board task/branch, model mark, elapsed time).
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Bot, OpMap } from "../../lib/protocol";
import { getStore } from "../../state/store";
import { t } from "../../i18n";
import { AV, Avatar, ChevronDown, ModelIcon } from "../../ui";
import { PoseAvatar } from "../../ui/LiveAvatar";
import { poseForTool } from "../../state/avatarScene";
import { resolveRoomBot } from "../../sidebar/RoomsSection";
import {
  readWorkbenchesOpen,
  writeWorkbenchesOpen,
  type RoomBoardCard,
  type RoomBoardColumn,
  type RoomMemberActivity,
} from "./roomBoardModel";

type RoomMemberMeta = NonNullable<OpMap["rooms.state"]["result"]["room_members"]>[number];
type DisplayStatus = OpMap["display.status"]["result"];

const THUMB_POLL_MS = 4_000;

function formatElapsedShort(startedAt: number | undefined, nowSec: number): string {
  if (!startedAt || startedAt <= 0) return "";
  const secs = Math.max(0, Math.floor(nowSec - startedAt));
  if (secs < 60) return `${secs}s`;
  return `${Math.floor(secs / 60)}m ${secs % 60}s`;
}

export interface RoomWorkbenchesProps {
  roomMembers: RoomMemberMeta[];
  localBots: Bot[];
  memberActivity: RoomMemberActivity[];
  buckets: Record<RoomBoardColumn, RoomBoardCard[]>;
  nowSec: number;
  refreshToken?: number;
  onFocusBot: (botName: string) => void;
}

export function RoomWorkbenches({
  roomMembers,
  localBots,
  memberActivity,
  buckets,
  nowSec,
  refreshToken = 0,
  onFocusBot,
}: RoomWorkbenchesProps) {
  const [open, setOpen] = useState<boolean>(() => readWorkbenchesOpen());
  const [displays, setDisplays] = useState<Record<string, { status: DisplayStatus; thumb: string }>>({});
  const aliveRef = useRef(true);
  const pollSeq = useRef(0);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const toggleOpen = () => {
    setOpen((prev) => {
      const next = !prev;
      writeWorkbenchesOpen(next);
      return next;
    });
  };

  const activityByProfile = useMemo(() => {
    const map = new Map<string, RoomMemberActivity>();
    for (const a of memberActivity) {
      map.set((a.profile || a.member_id).toLowerCase(), a);
    }
    return map;
  }, [memberActivity]);

  const activeCardByProfile = useMemo(() => {
    const map = new Map<string, RoomBoardCard>();
    for (const col of ["working", "checking", "needs_you"] as const) {
      for (const card of buckets[col]) {
        if (card.assignee && !map.has(card.assignee)) {
          map.set(card.assignee, card);
        }
      }
    }
    return map;
  }, [buckets]);

  const membersWithState = useMemo(() => {
    return roomMembers.map((m) => {
      const prof = resolveRoomBot(m.profile || m.member_id, localBots);
      const key = prof.toLowerCase();
      const botObj = localBots.find((b) => b.name.toLowerCase() === key);
      const act = activityByProfile.get(key) ?? activityByProfile.get(m.member_id.toLowerCase());
      const card = activeCardByProfile.get(key);
      const isRunning = act?.status === "running" || act?.status === "stopping" || (!!card && card.column !== "needs_you");
      const isWaiting = !isRunning && !!card && card.column === "needs_you";
      const model = card?.model || botObj?.model || "";
      const provider = botObj?.provider;
      return {
        meta: m,
        profile: prof,
        botObj,
        act,
        card,
        awake: isRunning,
        waiting: isWaiting,
        model,
        provider,
      };
    });
  }, [roomMembers, localBots, activityByProfile, activeCardByProfile]);

  const awakeCount = membersWithState.filter((m) => m.awake).length;
  const awakeOnlineProfiles = useMemo(
    () =>
      membersWithState
        .filter((m) => m.awake && m.botObj?.status === "online")
        .map((m) => m.profile),
    [membersWithState],
  );
  const awakeKey = awakeOnlineProfiles.join("\0");

  const pollDisplays = useCallback(async (profiles: string[]) => {
    if (!profiles.length) return;
    const seq = ++pollSeq.current;
    const actions = getStore().actions;
    await Promise.all(
      profiles.map(async (prof) => {
        try {
          const st = await actions.displayStatus(prof);
          if (!aliveRef.current || seq !== pollSeq.current) return;
          let thumb = "";
          if (st.supported && st.running) {
            try {
              const res = await actions.displayThumbnail(prof);
              if (!res.suppressed && res.data_url) thumb = res.data_url;
            } catch {
              /* ignore thumbnail errors */
            }
          }
          if (!aliveRef.current || seq !== pollSeq.current) return;
          setDisplays((prev) => ({ ...prev, [prof]: { status: st, thumb } }));
        } catch {
          /* bot does not support display.* */
        }
      }),
    );
  }, []);

  // Poll display thumbnails ONLY while tray is open, bots are awake, and the window is visible.
  useEffect(() => {
    if (!open || awakeOnlineProfiles.length === 0) return;
    void pollDisplays(awakeOnlineProfiles);
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void pollDisplays(awakeOnlineProfiles);
      }
    }, THUMB_POLL_MS);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, awakeKey, refreshToken, pollDisplays]);

  if (roomMembers.length === 0) return null;

  return (
    <section className={`rmw-tray${open ? " open" : ""}`} data-testid="room-workbenches" aria-label={t("rmw.workbenches")}>
      <div className="rmw-tray-head">
        <button
          type="button"
          className="rmw-tray-toggle"
          aria-expanded={open}
          onClick={toggleOpen}
          data-testid="room-workbenches-toggle"
        >
          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="2" y="2.5" width="12" height="8.5" rx="1.5" />
            <path d="M5.5 13.5h5M8 11v2.5" />
          </svg>
          <span className="rmw-tray-title">{t("rmw.workbenches")}</span>
          <span className={`rmw-awake-pill${awakeCount > 0 ? " on" : ""}`} data-testid="room-workbenches-awake">
            {t("rmw.awakeCount", { count: awakeCount })}
          </span>
          <span className={`rmw-tray-chev${open ? " open" : ""}`} aria-hidden="true">
            <ChevronDown size={11} />
          </span>
        </button>
      </div>

      {open && (
        <div className="rmw-tiles" data-testid="room-workbenches-tiles">
          {membersWithState.map((item) => {
            const disp = displays[item.profile];
            const hasThumb = item.awake && !!disp?.thumb;
            const elapsed = formatElapsedShort(item.act?.started_at, nowSec);
            const toolLabel = item.waiting
              ? t("rmw.waitingApproval")
              : item.act?.tool || (item.card?.column === "checking" ? t("rmw.colChecking") : item.card?.step) || t("rmw.working");
            const taskText = item.card?.title || (item.act?.tool ? `${t("rmw.working")} · ${item.act.tool}` : t("rmw.working"));

            return (
              <button
                key={item.meta.member_id}
                type="button"
                className={`rmw-tile${item.awake ? " awake" : item.waiting ? " waiting" : " asleep"}`}
                onClick={() => onFocusBot(item.profile)}
                data-testid={`room-workbench-${item.meta.member_id}`}
              >
                <div className="rmw-screen">
                  {!item.awake && !item.waiting ? (
                    <div className="rmw-asleep">
                      <Avatar bot={item.profile} size={AV.sm} />
                      <span>{t("rmw.asleep")}</span>
                    </div>
                  ) : hasThumb ? (
                    <div className="rmw-thumb-wrap">
                      <img className="rmw-thumb" src={disp.thumb} alt={item.meta.display_name || item.profile} />
                      <span className="rmw-thumb-badge mono">
                        <i aria-hidden="true" />
                        {elapsed || toolLabel}
                      </span>
                    </div>
                  ) : (
                    <div className={`rmw-live-screen${item.waiting ? " waiting" : ""}`}>
                      <div className="rmw-live-top">
                        <span className="rmw-live-dots" aria-hidden="true">
                          <i /><i /><i />
                        </span>
                        <span className="rmw-live-tool mono">{toolLabel}</span>
                        {elapsed && <span className="rmw-live-el mono">{elapsed}</span>}
                      </div>
                      {item.awake && <div className="rmw-live-scan" aria-hidden="true" />}
                      <div className="rmw-live-body">
                        <div className="rmw-live-task">{taskText}</div>
                        <div className="rmw-live-meta-row">
                          {item.card?.code && <span className="rmw-live-code mono">{item.card.code}</span>}
                          {item.card?.step && !item.waiting && (
                            <span className="rmw-live-step">{item.card.step}</span>
                          )}
                        </div>
                      </div>
                    </div>
                  )}
                </div>

                <div className="rmw-tile-foot">
                  <PoseAvatar
                    bot={item.profile}
                    size={AV.sm}
                    pose={item.awake ? poseForTool(item.act?.tool, item.card?.column === "checking" ? "search" : "write") : undefined}
                  />
                  <span className="rmw-tile-name">{item.meta.display_name || item.profile}</span>
                  {item.model && (
                    <span className="rmw-tile-model">
                      <ModelIcon model={item.model} provider={item.provider} size={11} />
                      <span>{item.model}</span>
                    </span>
                  )}
                  <i className={`rmw-tile-dot${item.awake ? " on" : item.waiting ? " wait" : ""}`} aria-hidden="true" />
                </div>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}
