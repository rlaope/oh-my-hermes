import { useEffect, useRef, useState } from "react";
import type { OpMap } from "../lib/protocol";
import { t } from "../i18n";
import { Avatar } from "../ui";
import { resolveRoomBot } from "../sidebar/RoomsSection";
import type { Bot } from "../lib/protocol";

type RoomMemberMeta = NonNullable<OpMap["rooms.state"]["result"]["room_members"]>[number];
type RoomContext = NonNullable<OpMap["rooms.state"]["result"]["context"]>;
type RoutingMode = "everyone" | "auto" | "lead";

interface Props {
  roomName: string;
  roomMembers: RoomMemberMeta[];
  localBots: Bot[];
  eligibleBots: Bot[];
  canEditMembers: boolean;
  driverBusy: boolean;
  context: RoomContext;
  routingModes: string[];
  onRename: (name: string) => Promise<void>;
  onUpdateMembers?: (members: string[]) => Promise<void>;
  onSaveContext: (patch: {
    purpose: string;
    notes: string;
    routing: RoutingMode;
    lead_member_id: string;
  }) => Promise<void>;
  onDisband: () => Promise<void>;
  onError: (err: unknown) => void;
  triggerRef: React.RefObject<HTMLElement | null>;
  onClose: () => void;
}

export function RoomSettingsPopover({
  roomName,
  roomMembers,
  localBots,
  eligibleBots,
  canEditMembers,
  driverBusy,
  context,
  routingModes,
  onRename,
  onUpdateMembers,
  onSaveContext,
  onDisband,
  onError,
  triggerRef,
  onClose,
}: Props) {
  const [nameDraft, setNameDraft] = useState(roomName);
  const initialMemberProfiles = roomMembers.map((m) => m.profile || m.member_id);
  const initialMembersKey = initialMemberProfiles.join("\0");
  const [membersDraft, setMembersDraft] = useState<string[]>(initialMemberProfiles);
  const [membersDirty, setMembersDirty] = useState(false);
  const [routing, setRouting] = useState<RoutingMode>(
    context.routing === "auto" || context.routing === "lead" ? context.routing : "everyone",
  );
  const [leadId, setLeadId] = useState(context.lead_member_id || roomMembers[0]?.member_id || "");
  const [purpose, setPurpose] = useState(context.purpose || "");
  const [notes, setNotes] = useState(context.notes || "");
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const popRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!membersDirty) {
      setMembersDraft(initialMemberProfiles);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialMembersKey, membersDirty]);

  const memberBusy = driverBusy;
  const candidateMembers = (() => {
    const seen = new Set<string>();
    const out: { profile: string; member_id: string; display_name: string }[] = [];
    for (const rm of roomMembers) {
      const p = rm.profile || rm.member_id;
      const k = p.toLowerCase();
      if (seen.has(k)) continue;
      seen.add(k);
      out.push({ profile: p, member_id: rm.member_id || p, display_name: rm.display_name || p });
    }
    for (const b of eligibleBots) {
      const k = b.name.toLowerCase();
      if (seen.has(k)) continue;
      seen.add(k);
      out.push({ profile: b.name, member_id: b.name, display_name: b.display_name });
    }
    return out;
  })();

  const candidateByProfile = new Map(candidateMembers.map((c) => [c.profile.toLowerCase(), c]));
  const leadChoices = membersDraft.map((p) => {
    const hit = candidateByProfile.get(p.toLowerCase());
    return hit ?? { profile: p, member_id: p, display_name: p };
  });

  const toggleMember = (profile: string) => {
    if (memberBusy) return;
    const has = membersDraft.some((m) => m.toLowerCase() === profile.toLowerCase());
    const next = has
      ? membersDraft.filter((m) => m.toLowerCase() !== profile.toLowerCase())
      : membersDraft.length >= 6
        ? membersDraft
        : [...membersDraft, profile];
    if (next === membersDraft) return;
    setMembersDirty(true);
    setMembersDraft(next);
    const nextLeadChoices = next.map((p) => candidateByProfile.get(p.toLowerCase())?.member_id ?? p);
    if (leadId && !nextLeadChoices.some((id) => id.toLowerCase() === leadId.toLowerCase())) {
      setLeadId(nextLeadChoices[0] ?? "");
    }
  };

  const membersChanged = (() => {
    if (!canEditMembers || !onUpdateMembers) return false;
    if (membersDraft.length !== initialMemberProfiles.length) return true;
    const prevSet = new Set(initialMemberProfiles.map((m) => m.toLowerCase()));
    return membersDraft.some((m) => !prevSet.has(m.toLowerCase()));
  })();
  const membersBlocked = canEditMembers && membersChanged && (membersDraft.length < 2 || membersDraft.length > 6 || memberBusy);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented && !e.isComposing) {
        e.preventDefault();
        onClose();
      }
    };
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (popRef.current?.contains(target)) return;
      if (triggerRef.current?.contains(target)) return;
      onClose();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onDown);
    };
  }, [onClose, triggerRef]);

  const modes: RoutingMode[] = (["everyone", "auto", "lead"] as const).filter(
    (m) => routingModes.length === 0 || routingModes.includes(m),
  );

  const hintKey =
    routing === "auto"
      ? "rooms.routingHintAuto"
      : routing === "lead"
        ? "rooms.routingHintLead"
        : "rooms.routingHintEveryone";

  const saveAll = async () => {
    if (saving || membersBlocked) return;
    setSaving(true);
    try {
      if (membersChanged && onUpdateMembers) {
        await onUpdateMembers(membersDraft);
      }
      const cleanName = nameDraft.trim();
      if (cleanName && cleanName !== roomName) {
        await onRename(cleanName);
      }
      const effectiveLead = leadChoices.some((c) => c.member_id === leadId)
        ? leadId
        : leadChoices[0]?.member_id ?? roomMembers[0]?.member_id ?? "";
      await onSaveContext({
        purpose: purpose.trim(),
        notes: notes.trim(),
        routing,
        lead_member_id: routing === "lead" ? effectiveLead : "",
      });
      onClose();
    } catch (e) {
      onError(e);
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!confirmDelete) {
      setConfirmDelete(true);
      return;
    }
    if (deleting) return;
    setDeleting(true);
    try {
      await onDisband();
      onClose();
    } catch (e) {
      onError(e);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div ref={popRef} className="rm-set-pop" role="dialog" aria-label={t("rooms.settings")} data-testid="room-settings-pop">
      <div className="rm-set-sec">
        <label className="rm-set-lbl" htmlFor="rm-set-name">{t("rooms.rename")}</label>
        <input
          id="rm-set-name"
          type="text"
          className="rm-set-in"
          autoCapitalize="off"
          autoCorrect="off"
          value={nameDraft}
          onChange={(e) => setNameDraft(e.target.value)}
          data-testid="room-rename-input"
        />
      </div>

      {canEditMembers && candidateMembers.length > 0 && (
        <div className="rm-set-sec" data-testid="room-members-edit">
          <span className="rm-set-lbl">
            {t("rooms.membersEdit")} ({membersDraft.length}/6)
          </span>
          <div className="rm-set-lead-row">
            {candidateMembers.map((cm) => {
              const picked = membersDraft.some((m) => m.toLowerCase() === cm.profile.toLowerCase());
              const atCap = !picked && membersDraft.length >= 6;
              return (
                <button
                  key={cm.profile}
                  type="button"
                  aria-pressed={picked}
                  disabled={memberBusy || atCap}
                  className={`rm-bot-pill${picked ? " on" : ""}`}
                  onClick={() => toggleMember(cm.profile)}
                  data-testid={`room-member-toggle-${cm.profile}`}
                >
                  <Avatar bot={resolveRoomBot(cm.profile, localBots)} size={16} />
                  <span>{cm.display_name}</span>
                </button>
              );
            })}
          </div>
          <div className="rm-set-hint">
            {memberBusy
              ? t("rooms.membersBusyHint")
              : membersDraft.length < 2
                ? t("rooms.membersMinHint")
                : t("rooms.membersEditHint")}
          </div>
        </div>
      )}

      <div className="rm-set-sec">
        <span className="rm-set-lbl">{t("rooms.routing")}</span>
        <div className="rm-set-seg" role="radiogroup" aria-label={t("rooms.routing")}>
          {modes.map((m) => (
            <button
              key={m}
              type="button"
              role="radio"
              aria-checked={routing === m}
              className={`rm-set-seg-btn${routing === m ? " on" : ""}`}
              onClick={() => setRouting(m)}
              data-testid={`room-routing-${m}`}
            >
              {m === "auto"
                ? t("rooms.routingAuto")
                : m === "lead"
                  ? t("rooms.routingLead")
                  : t("rooms.routingEveryone")}
            </button>
          ))}
        </div>
        <div className="rm-set-hint">{t(hintKey)}</div>
        {routing === "lead" && leadChoices.length > 0 && (
          <div className="rm-set-leads">
            <span className="rm-set-sub">{t("rooms.leadBot")}</span>
            <div className="rm-set-lead-row">
              {leadChoices.map((rm) => (
                <button
                  key={rm.member_id}
                  type="button"
                  className={`rm-bot-pill${leadId === rm.member_id ? " on" : ""}`}
                  onClick={() => setLeadId(rm.member_id)}
                  data-testid={`room-lead-${rm.member_id}`}
                >
                  <Avatar bot={resolveRoomBot(rm.profile || rm.display_name, localBots)} size={16} />
                  <span>{rm.display_name}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="rm-set-sec">
        <label className="rm-set-lbl" htmlFor="rm-set-purpose">{t("rooms.purpose")}</label>
        <input
          id="rm-set-purpose"
          type="text"
          className="rm-set-in"
          autoCapitalize="off"
          autoCorrect="off"
          value={purpose}
          onChange={(e) => setPurpose(e.target.value)}
          placeholder={t("rooms.purposePh")}
          data-testid="room-purpose-input"
        />
      </div>

      <div className="rm-set-sec">
        <label className="rm-set-lbl" htmlFor="rm-set-notes">{t("rooms.notes")}</label>
        <textarea
          id="rm-set-notes"
          rows={3}
          className="rm-set-ta"
          autoCapitalize="off"
          autoCorrect="off"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder={t("rooms.notesPh")}
          data-testid="room-notes-input"
        />
      </div>

      <div className="rm-set-foot">
        <button
          type="button"
          className={`pg-btn${confirmDelete ? " danger" : ""}`}
          disabled={deleting}
          onClick={() => void handleDelete()}
          data-testid="room-disband-btn"
        >
          {confirmDelete ? t("rooms.deleteConfirm") : t("rooms.delete")}
        </button>
        <div className="rm-head-actions">
          <button type="button" className="pg-btn" onClick={onClose}>
            {t("page.cancel")}
          </button>
          <button
            type="button"
            className="pg-btn pri"
            disabled={saving || !nameDraft.trim() || membersBlocked}
            onClick={() => void saveAll()}
            data-testid="room-settings-save"
          >
            {saving ? t("rooms.saving") : t("rooms.save")}
          </button>
        </div>
      </div>
    </div>
  );
}
