// What a Room approval asks, with its answers under it. The command is shown whole. A long one shows its start and says
// so, and Allow waits until the person has opened the rest.
import { useState } from "react";
import { t } from "../../i18n";
import { denyOnlyWhy, isRiskyApproval, type RoomPendingAction } from "./roomBoardModel";

const LONG = { chars: 400, lines: 8 };
const START = { chars: 240, lines: 4 };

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
  // The command whose rest was opened: another one arriving in this place starts closed again.
  const [opened, setOpened] = useState<string | null>(null);
  const cut = opened !== command && (command.length > LONG.chars || command.split("\n").length > LONG.lines);
  const start = cut ? command.split("\n").slice(0, START.lines).join("\n").slice(0, START.chars) : command;
  const only = denyOnlyWhy(pa);
  const allow = !only && (
    <button
      key="allow"
      type="button"
      className={`${cls.btn} pri`}
      disabled={busy || cut}
      onClick={() => void onAnswer(pa, "once")}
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
      onClick={() => void onAnswer(pa, "deny")}
      data-testid={testid.deny}
    >
      {t("rooms.deny")}
    </button>
  );
  return (
    <>
      {command && (
        <pre className="rm-ask-cmd" dir="ltr" data-testid="room-ask-command">
          {start}
          {cut && "…"}
        </pre>
      )}
      {cut && (
        <div className="rm-ask-note" data-testid="room-ask-cut">
          {t("rooms.askCut", { shown: start.length, total: command.length })}{" "}
          <button type="button" className="rm-ask-all" onClick={() => setOpened(command)} data-testid="room-ask-show-all">
            {t("rooms.askShowAll")}
          </button>
        </div>
      )}
      {only && (
        <div className="rm-ask-note" data-testid="room-ask-deny-only">
          {t(only)}
        </div>
      )}
      <div className={cls.acts} data-testid={testid.acts}>
        {isRiskyApproval(pa) ? [deny, allow] : [allow, deny]}
      </div>
    </>
  );
}
