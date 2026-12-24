// What has to happen before a command can be allowed, the same on the chat card, in a Room and on its board: a long command
// is opened to its end, and a hidden part is acknowledged.
import "./askGate.css";
import { useState } from "react";
import { t } from "../../i18n";
import { HIDDEN_PART } from "./hiddenPart";

const LONG = { chars: 400, lines: 8 };
const START = { chars: 240, lines: 4 };

/** `command` is what the card draws of the command, `also` the other words it asks with, `allows` whether it
 *  offers an Allow. */
export function useAskGate({ id, command, also = [], allows = true }: {
  id: string; command: string; also?: readonly (string | undefined)[]; allows?: boolean;
}) {
  // Each step is done for these very words: another ask, or other words under the same id, starts over.
  const what = JSON.stringify([id, command, ...also]);
  const [opened, setOpened] = useState<string | null>(null);
  const [known, setKnown] = useState<string | null>(null);
  const lines = command.split("\n");
  const cut = opened !== what && (command.length > LONG.chars || lines.length > LONG.lines);
  const start = cut ? lines.slice(0, START.lines).join("\n").slice(0, START.chars) : command;
  const hidden = allows && [command, ...also].some((text) => !!text && HIDDEN_PART.test(text));
  const notes = (
    <>
      {cut && (
        <div className="ask-note" data-testid="ask-cut">
          {t("ask.cut", { shown: start.length, total: command.length })}{" "}
          <button type="button" className="ask-all" onClick={() => setOpened(what)} data-testid="ask-show-all">
            {t("ask.showAll")}
          </button>
        </div>
      )}
      {hidden && (
        <div className="ask-note" data-testid="ask-hidden">
          {t("ask.hidden")}
          <label className="ask-known">
            <input type="checkbox" checked={known === what} onChange={(e) => setKnown(e.target.checked ? what : null)} data-testid="ask-known" />
            <span>{t("ask.known")}</span>
          </label>
        </div>
      )}
    </>
  );
  return { shown: cut ? `${start}…` : command, notes, hidden, held: cut || (hidden && known !== what) };
}
