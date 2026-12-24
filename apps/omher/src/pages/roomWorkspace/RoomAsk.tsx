// What a Room approval asks, with its answers under it. askGate.tsx holds Allow back until all of it was seen.
import { useAskGate } from "../../chat/cards/askGate";
import { t } from "../../i18n";
import { denyOnlyWhy, isRiskyApproval, type RoomPendingAction } from "./roomBoardModel";

export function RoomAsk({
  pa,
  busy,
  onAnswer,
  cls,
  testid,
}: {
  pa: RoomPendingAction;
  busy: boolean;
  onAnswer: (pa: RoomPendingAction, choice: "once" | "deny") => Promise<void>;
  /** The button and button-row classes of the surface it is on. */
  cls: { btn: string; acts: string };
  testid: { allow: string; deny: string; acts?: string };
}) {
  const command = pa.command ?? "";
  const only = denyOnlyWhy(pa);
  const gate = useAskGate({ id: pa.request_id ?? "", command, also: [pa.description, pa.reason], allows: !only });
  const allow = !only && (
    <button
      key="allow"
      type="button"
      className={`${cls.btn} pri`}
      disabled={busy || gate.held}
      aria-disabled={gate.fresh || undefined}
      onClick={(e) => gate.takes(e) && void onAnswer(pa, "once")}
      data-testid={testid.allow}
    >
      {t("rooms.allowOnce")}
    </button>
  );
  const deny = (
    <button
      key="deny"
      type="button"
      className={`${cls.btn} danger`}
      disabled={busy}
      aria-disabled={gate.fresh || undefined}
      onClick={(e) => gate.takes(e) && void onAnswer(pa, "deny")}
      data-testid={testid.deny}
    >
      {t("rooms.deny")}
    </button>
  );
  return (
    <>
      {command && (
        <pre className="rm-ask-cmd" dir="ltr" data-testid="room-ask-command">
          {gate.shown}
        </pre>
      )}
      {gate.notes}
      {only && (
        <div className="ask-note" data-testid="room-ask-deny-only">
          {t(only)}
        </div>
      )}
      <div ref={gate.row} data-missed={gate.off} className={`${cls.acts} ask-row`} data-testid={testid.acts}>
        {gate.moved}
        {isRiskyApproval(pa) || gate.hidden ? [deny, allow] : [allow, deny]}
      </div>
    </>
  );
}
