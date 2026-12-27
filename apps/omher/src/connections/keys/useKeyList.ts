// What the views of model keys and app keys (BOUNDARY rules 126 and 127) share: the list, one open form, and one change at
// a time. A key stays in its input until Save: it is read once, the input is emptied, and it goes to the bridge in that
// one call. State here holds only whether the field has something. Nothing is sent again by itself.
import { useEffect, useRef, useState } from "react";
import { t, type Key } from "../../i18n";
import { composing } from "../../lib/ime";
import { VaultFail } from "../../state/store";
import { phonePage } from "../../app/remote";
import { holdLeave } from "../../state/leave";
import { late, type Late } from "../vault/late";

/** `id` "" is a new one that is not picked yet. */
export type Open = { on: "set" | "remove"; id: string; isNew: boolean } | null;
export type Failed = { kind: "nothing" | "changed" | "unknown"; text: Key };
interface Change<Row> {
  work: () => Promise<unknown>;
  /** What a success comes to; as a function, once more with the list as it was read after it. */
  done: string | ((rows: readonly Row[] | null) => string);
  failed: (code: string) => { kind: Failed["kind"]; text: string };
  /** What was emptied, said after a failure. */
  cleared: string;
  /** What else was typed, never the key: a failure told after the view was left can open the form with it again. */
  form?: Late["form"];
  /** What the list, read again, says after a failure that may have come late; `close`: the form has nothing left to do. */
  now: (rows: readonly Row[], kind: Failed["kind"]) => { text: string; close: boolean };
}

export function useKeyList<Row>({ bot, botName, about, load, drawn, more, onClose, onBack, reread }: {
  bot: string;
  botName: string;
  about: "keys" | "apps";
  load: () => Promise<readonly Row[]>;
  /** Whether the row of an open form or question is still in the list. */
  drawn: (rows: readonly Row[], id: string) => boolean;
  /** Something besides the key was typed. */
  more?: boolean;
  onClose?: () => void;
  onBack: () => void;
  /** After a change: what else on the Connections page shows it. */
  reread: () => void;
}) {
  const [rows, setRows] = useState<readonly Row[] | null>(null);
  const [fail, setFail] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [open, setOpen] = useState<Open>(null);
  const [has, setHas] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad: boolean } | null>(null);
  const [asking, setAsking] = useState<(() => void) | null>(null); // what waits for "drop what you typed?"
  const field = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const gone = useRef(false); // the person left, maybe with a change on its way
  const latest = useRef(0);
  const from = useRef<string | null>(null);
  const phone = phonePage();
  const blocked: Key | null = phone ? "kv.phone" : globalThis.isSecureContext ? null : "secure.insecure";
  const typed = has || !!more;

  /** The list as Hermes has it now. A read that fails leaves the last list and an open form as they are. */
  const read = async (): Promise<readonly Row[] | null> => {
    const n = ++latest.current;
    setReading(true);
    try {
      const got = await load();
      if (gone.current) return got;
      if (n !== latest.current) return null;
      setRows(got);
      setFail(null);
      return got;
    } catch (e) {
      if (n === latest.current) setFail(e instanceof VaultFail ? e.code : "failed");
      return null;
    } finally {
      if (n === latest.current) setReading(false);
    }
  };
  useEffect(() => {
    gone.current = false;
    if (!phone) void read();
    return () => {
      gone.current = true;
    };
  }, []);

  /** The key as it was typed, which leaves the field. */
  const empty = () => {
    if (field.current) field.current.value = "";
    setHas(false);
  };
  const close = () => {
    empty();
    onClose?.();
    setAsking(null);
    setOpen(null);
  };
  /** Goes on, after asking when something was typed. Not while a change runs: its result finds the person anyway. */
  const leave = (go: () => void) => {
    if (busy) return;
    if (typed) setAsking(() => go);
    else go();
  };
  useEffect(() =>
    holdLeave((go) => {
      if (busy || !typed) return false;
      setAsking(() => go);
      return true;
    }),
  );
  const show = (next: Open) =>
    leave(() => {
      from.current = next && `${next.on}:${next.isNew ? "" : next.id}`;
      setSaid(null);
      close();
      setOpen(next);
    });

  useEffect(() => {
    if (busy) return;
    const view = root.current;
    const at = document.activeElement;
    const lost = !at || at === document.body || at.matches(":disabled");
    if (!open && from.current !== null) {
      const opener = view?.querySelector<HTMLElement>(`[data-from="${from.current}"]`);
      from.current = null;
      (opener ?? view?.querySelector<HTMLElement>("[data-testid=vl-back]"))?.focus();
    } else if (asking) view?.querySelector<HTMLElement>("[data-testid=vl-keep]")?.focus();
    else if (open && (lost || !at.closest("form, [role=alertdialog]"))) view?.querySelector<HTMLElement>("form select, form input, [role=alertdialog] button")?.focus();
    view?.querySelector("[data-testid=vl-said]")?.scrollIntoView({ block: "nearest" });
  }, [open, busy, said, asking]);

  // the row of an open form or question is gone from the list: nothing would draw it
  useEffect(() => {
    if (!rows || !open || open.isNew || drawn(rows, open.id)) return;
    const lost = has;
    close();
    if (!busy) setSaid({ text: [t("kv.gone"), lost ? t("kv.cleared") : ""].filter(Boolean).join(" "), bad: true });
  }, [rows]);

  /** One change, sent once. When it is not known what came of it, the list is read again and says what is there now. */
  const act = async ({ work, done, failed, cleared, form, now }: Change<Row>) => {
    if (busy) return;
    const say = (text: string, bad: boolean, again?: Late["form"]) => {
      if (gone.current) late.add({ bot, about, name: botName, text, bad, form: again });
      else setSaid({ text, bad });
    };
    const did = (got: readonly Row[] | null) => (typeof done === "string" ? done : done(got));
    setBusy(true);
    setSaid(null);
    try {
      await work();
      close();
      say(did(null), false);
      const got = await read();
      if (!gone.current) say(got ? did(got) : `${did(null)} ${t("vl.now.unread")}`, false);
    } catch (e) {
      const { kind, text } = failed(e instanceof VaultFail ? e.code : "failed");
      if (kind === "nothing") return say([text, cleared].filter(Boolean).join(" "), true, form);
      const got = await read();
      const then = got ? now(got, kind) : { text: t("vl.now.unread"), close: false };
      if (then.close) close();
      say([text, then.text, then.close ? "" : cleared].filter(Boolean).join("\n"), true, then.close ? undefined : form);
    } finally {
      setBusy(false);
      reread();
    }
  };

  return {
    rows, fail, reading, open, has, busy, said, asking, field, root, blocked, phone,
    setOpen, setHas, setSaid, setAsking, read, empty, close, leave, show, act,
    /** For the box around the view. */
    keys: {
      onKeyDownCapture: (e: React.KeyboardEvent) => {
        if (e.key === "Enter" && e.repeat) e.preventDefault(); // held from the button that brought the focus here
      },
      onKeyDown: (e: React.KeyboardEvent) => {
        if (e.key !== "Escape" || composing(e)) return;
        e.preventDefault();
        e.stopPropagation();
        if (asking) setAsking(null);
        else leave(open ? close : onBack);
      },
    },
  };
}
