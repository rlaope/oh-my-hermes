// A phone's key row under a terminal (as ovis has one): the keys a soft keyboard lacks (Esc, Tab, Ctrl, the arrows, ^C,
// ^D, / | ~ -) and Paste, in a row that scrolls sideways. Each key is typed at the terminal's program as xterm types it
// (sessions.ts `pressKey`: `term.input`, so the program's own cursor mode and the bot-prompt key hold apply).
//
// The line field (a whole line typed with the soft keyboard, Korean included, then sent) is above the keys only while
// it is in use: the Keyboard key at the row's start opens it with the keyboard, and it closes again when it is left
// empty. At rest the terminal has its rows.
//
// Ctrl is a latch: a tap lights it and the next key (one of this row's, or a character from the soft or a hardware
// keyboard) goes with Ctrl, then it lets go. A press never takes the focus: the terminal's input field keeps it, so
// the soft keyboard stays open (pointerdown and mousedown are cancelled; the click still comes). An arrow held down
// repeats. The row sits above the soft keyboard: SessionView lifts it by the keyboard's height (app/keyboard.ts).
import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type FormEvent, type PointerEvent, type ReactNode, type RefObject } from "react";
import { flushSync } from "react-dom";
import "./term-keys.css";
import { lang, t } from "../../i18n";
import { getStore, useStore } from "../../state/store";
import { useVoiceMic } from "../../chat/voice/useVoiceMic";
import { insertTranscript } from "../../chat/voice/voice";
import { buildVoicePromptHint } from "../../chat/voice/tidy";
import { resolveLocalVoiceBot } from "../../chat/voice/browserVoice";
import { getSessions } from "../sessions";
import type { KeyPress, NamedKey } from "./keys";
import {
  consumeArmedLatches,
  emptyLatches,
  latchActive,
  readKeyBarConfig,
  subscribeKeyBarConfig,
  toggleLatch,
  type KeyBarItem,
  type LatchState,
  type ModifierLatches,
  type ModifierName,
} from "./keyBarConfig";
import { KeyBarEditor } from "./KeyBarEditor";
import { TerminalSelectOverlay } from "./TerminalSelectOverlay";
import type { SelectSnapshot } from "./selectLines";
import { SecretInputSheet } from "./SecretInputSheet";
import { composing, holdImeEnter } from "../../lib/ime";
import { readPaste } from "./paste-guard";
import { clipboardImages, type TermFile } from "./clipboardImages";
import { isWindows } from "../../terminal/terms";

type Target = NonNullable<ReturnType<ReturnType<typeof getSessions>["inputTarget"]>>;
type SavedLine = { owner: Target; text: string; multi: boolean; focus: boolean; start: number; end: number; pending: Promise<boolean> | null };
// A run owns one ordinary draft. A new program in that run must not inherit its editor.
const lines = new WeakMap<Target["runKey"], SavedLine>();
type SecretTarget = NonNullable<ReturnType<ReturnType<typeof getSessions>["secretTarget"]>>;

function sameSecretTarget(a: SecretTarget | null, b: SecretTarget): boolean {
  return a?.target === b.target && a.output === b.output && a.input === b.input && a.prompt === b.prompt;
}

const REPEAT_AFTER_MS = 420;
const REPEAT_EVERY_MS = 70;

export function createRepeatController(getGo: () => () => void, afterMs = REPEAT_AFTER_MS, everyMs = REPEAT_EVERY_MS) {
  let after: ReturnType<typeof setTimeout> | null = null;
  let every: ReturnType<typeof setInterval> | null = null;
  let repeated = false;
  const stop = () => {
    if (after !== null) { clearTimeout(after); after = null; }
    if (every !== null) { clearInterval(every); every = null; }
  };
  return {
    start() {
      stop();
      repeated = false;
      after = setTimeout(() => {
        repeated = true;
        getGo()();
        every = setInterval(() => getGo()(), everyMs);
      }, afterMs);
    },
    stop,
    wasRepeated: () => repeated,
    clearRepeated: () => { repeated = false; },
  };
}

/** One key: a press does `go`; with `repeat`, holding it goes on doing it. Never takes the focus. */
function KeyButton({ label, name, go, repeat, pressed, locked, wide, testId }: { label: ReactNode; name: string; go: () => void; repeat?: boolean; pressed?: boolean; locked?: boolean; wide?: boolean; testId: string }) {
  const goRef = useRef(go);
  goRef.current = go;
  const ctrlRef = useRef<ReturnType<typeof createRepeatController> | null>(null);
  if (!ctrlRef.current) ctrlRef.current = createRepeatController(() => goRef.current);
  const stop = () => ctrlRef.current?.stop();
  useLayoutEffect(() => {
    if (!repeat) return;
    window.addEventListener("blur", stop);
    window.addEventListener("pagehide", stop);
    window.addEventListener("omher-relay-down", stop);
    document.addEventListener("visibilitychange", stop);
    return () => {
      stop();
      window.removeEventListener("blur", stop);
      window.removeEventListener("pagehide", stop);
      window.removeEventListener("omher-relay-down", stop);
      document.removeEventListener("visibilitychange", stop);
    };
  }, [repeat]);
  const down = (e: PointerEvent<HTMLButtonElement>) => {
    // the terminal's input field keeps the focus (and so the soft keyboard stays up)
    e.preventDefault();
    ctrlRef.current?.clearRepeated();
    if (!repeat || e.pointerType === "mouse") return;
    ctrlRef.current?.start();
  };
  return (
    <button
      type="button"
      className={`term-key${wide ? " wide" : ""}${locked ? " locked" : ""}`}
      aria-label={name}
      title={name}
      aria-pressed={pressed}
      data-locked={locked ? "true" : undefined}
      data-testid={testId}
      onPointerDown={down}
      onPointerUp={stop}
      onPointerCancel={stop}
      onLostPointerCapture={stop}
      onPointerLeave={stop}
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => {
        // a held arrow already typed itself: the lift's click is not one more
        if (ctrlRef.current?.wasRepeated()) ctrlRef.current.clearRepeated();
        else goRef.current();
      }}
    >
      {label}
    </button>
  );
}

/** The row's right-edge fade (term-keys.css) stays while more keys wait past it. Used as a ref and as the scroll handler. */
function fadeEnd(el: HTMLElement | null) {
  if (el) el.classList.toggle("end", el.scrollLeft + el.clientWidth >= el.scrollWidth - 2);
}

type DockProps = { id: string; wrap: RefObject<HTMLElement | null>; lift: number };

export function TermKeys(props: DockProps) {
  const target = getSessions().inputTarget(props.id);
  if (!target) return null;
  return <Dock key={`${props.id}:${target.pty}:${target.run}:${target.revision}`} {...props} target={target} />;
}

function Dock({ id, wrap, lift, target }: DockProps & { target: Target }) {
  const cfg = useSyncExternalStore(subscribeKeyBarConfig, readKeyBarConfig, readKeyBarConfig);
  const [ctrl, setCtrl] = useState(false);
  const [latches, setLatches] = useState<ModifierLatches>(() => emptyLatches());
  const [line, setLine] = useState("");
  const [previous, setPrevious] = useState<SavedLine | null>(null);
  const [pending, setPending] = useState<Promise<boolean> | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const current = () => {
    const ui = getStore().getState().ui;
    return form.current?.isConnected && !document.hidden && ui.view === "session" && ui.session === id && getSessions().inputTarget(id) === target;
  };
  // the line field: above the keys while it is being typed in (`open`: it has the keyboard) or holds a line not sent yet
  const [open, setOpen] = useState(false);
  const [multiline, setMultiline] = useState(false);
  const [editingBar, setEditingBar] = useState(false);
  const [selectSnap, setSelectSnap] = useState<SelectSnapshot | null>(null);
  const [secretPrompt, setSecretPrompt] = useState<SecretTarget | null>(null);
  const secretRef = useRef<SecretTarget | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const cameraInputRef = useRef<HTMLInputElement>(null);
  const noticeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const dismissedPromptRef = useRef<SecretTarget | null>(null);

  const showNotice = (msg: string) => {
    setNotice(msg);
    if (noticeTimerRef.current) clearTimeout(noticeTimerRef.current);
    noticeTimerRef.current = setTimeout(() => setNotice(null), 2600);
  };
  useEffect(() => () => {
    if (noticeTimerRef.current) clearTimeout(noticeTimerRef.current);
  }, []);

  const micCancelRef = useRef<() => void>(() => {});
  const restore = (saved: SavedLine) => {
    setLine(saved.text);
    setMultiline(saved.multi);
    setPending(saved.pending);
    setOpen(saved.focus);
  };
  useLayoutEffect(() => {
    const saved = lines.get(target.runKey);
    if (!saved) return;
    if (saved.owner === target) restore(saved);
    else setPrevious(saved);
  }, [target]);

  const showSecret = (next: SecretTarget | null) => {
    if (next) micCancelRef.current();
    secretRef.current = next;
    setSecretPrompt(next);
  };
  useEffect(() => {
    const expire = () => {
      dismissedPromptRef.current = getSessions().secretTarget(id);
      showSecret(null);
    };
    const stop = getSessions().watchScreen(id, () => {
      const next = getSessions().secretTarget(id);
      if (next && sameSecretTarget(secretRef.current, next)) return;
      const ask = next?.prompt && !document.hidden && !sameSecretTarget(dismissedPromptRef.current, next);
      showSecret(ask ? next : null);
    });
    window.addEventListener("omher-relay-down", expire);
    window.addEventListener("pagehide", expire);
    document.addEventListener("visibilitychange", expire);
    return () => {
      stop();
      window.removeEventListener("omher-relay-down", expire);
      window.removeEventListener("pagehide", expire);
      document.removeEventListener("visibilitychange", expire);
    };
  }, [id]);

  const finishSecret = (shown: SecretTarget, secret?: string) => {
    if (secretRef.current !== shown) return;
    dismissedPromptRef.current = shown;
    showSecret(null);
    const sessions = getSessions();
    if (!current() || !sameSecretTarget(sessions.secretTarget(id), shown)) return;
    const receipt = (ok: boolean) => {
      if (!ok && current()) showNotice(t("tshare.pasted.write_failed"));
    };
    const sent = secret === undefined
      ? sessions.pressKey(id, { kind: "text", text: "c", ctrl: true }, { receipt })
      : sessions.pressKey(id, { kind: "text", text: `${secret}\r`, ctrl: false }, { shield: true, receipt });
    if (!sent) receipt(false);
  };

  const ctrlOn = ctrl || latchActive(latches.ctrl);
  const altOn = latchActive(latches.alt);
  const shiftOn = latchActive(latches.shift);

  const clearOneShot = () => {
    setCtrl(false);
    setLatches((prev) => consumeArmedLatches(prev));
  };

  const toggleMod = (mod: ModifierName) => {
    setLatches((prev) => {
      const next: LatchState = toggleLatch(prev[mod]);
      if (mod === "ctrl") setCtrl(next !== "off");
      return { ...prev, [mod]: next };
    });
  };

  const field = useRef<HTMLInputElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  // Only the ordinary line editor follows this live PTY through rotation and pane switches.
  const pendingRef = useRef(pending);
  pendingRef.current = pending;
  useLayoutEffect(() => {
    const saved = lines.get(target.runKey);
    const el = multiline ? area.current : field.current;
    if (saved?.owner === target && saved.text === line && saved.multi === multiline && el) {
      lines.delete(target.runKey);
      if (saved.focus) el.focus();
      el.setSelectionRange(saved.start, saved.end);
    }
  }, [target, line, multiline]);
  useLayoutEffect(() => () => {
    const el = area.current ?? field.current;
    if (!el?.value) return;
    lines.set(target.runKey, {
      owner: target, text: el.value, multi: !!area.current, pending: pendingRef.current, focus: document.activeElement === el,
      start: el.selectionStart ?? el.value.length, end: el.selectionEnd ?? el.value.length,
    });
  }, [target]);
  useEffect(() => {
    const receipt = previous?.pending ?? pending;
    if (!receipt) return;
    let active = true;
    void receipt.then(ok => {
      if (!active) return;
      if (previous) {
        if (lines.get(target.runKey) !== previous) return;
        const remaining = ok ? null : { ...previous, pending: null };
        if (remaining) lines.set(target.runKey, remaining);
        else lines.delete(target.runKey);
        setPrevious(remaining);
      } else {
        setPending(null);
        if (ok) {
          setLine("");
          setMultiline(false);
        }
      }
      if (!ok) showNotice(t("tshare.pasted.write_failed"));
    });
    return () => { active = false; };
  }, [target, pending, previous]);

  const reviewDraft = (keep: boolean) => {
    if (!previous || previous.pending || !current() || secretRef.current || lines.get(target.runKey) !== previous) return;
    setPrevious(null);
    if (!keep) {
      lines.delete(target.runKey);
      return;
    }
    const saved = { ...previous, owner: target, focus: true };
    lines.set(target.runKey, saved);
    restore(saved);
  };
  const lineRef = useRef(line);
  lineRef.current = line;
  const store = useStore();
  const localVoiceBot = useMemo(() => resolveLocalVoiceBot(store.bots), [store.bots]);
  const voiceHint = useMemo(() => buildVoicePromptHint({ lang: lang() }), []);

  // Voice dictation in TermKeys inserts transcribed words into the TermIme draft at the caret — NEVER auto-sending to PTY.
  const insertLineWords = (words: string) => {
    if (!current() || secretRef.current || previous || pendingRef.current) return;
    const el = multiline ? area.current : field.current;
    const cur = el?.value ?? lineRef.current;
    const start = el && typeof el.selectionStart === "number" ? el.selectionStart : cur.length;
    const end = el && typeof el.selectionEnd === "number" ? el.selectionEnd : cur.length;
    const put = insertTranscript(cur, start, end, words);
    setLine(put.text);
    if (put.text.includes("\n")) setMultiline(true);
    setOpen(true);
    requestAnimationFrame(() => {
      const target = multiline || put.text.includes("\n") ? area.current : field.current;
      if (target && current() && !secretRef.current) {
        target.focus();
        target.setSelectionRange(put.caret, put.caret);
      }
    });
  };
  const mic = useVoiceMic({
    bot: localVoiceBot,
    target: id,
    allowBrowserFallback: true,
    promptHint: voiceHint,
    defaultTidy: true,
    compact: true,
    offline: false,
    insert: insertLineWords,
    focusBox: () => {
      setOpen(true);
      if (multiline) area.current?.focus();
      else field.current?.focus();
    },
  });
  micCancelRef.current = mic.cancel;
  const toggleLine = () => {
    if (open) {
      field.current?.blur();
      area.current?.blur();
      return;
    }
    // shown and focused inside the tap itself, so the soft keyboard comes up with it
    flushSync(() => setOpen(true));
    if (multiline) area.current?.focus();
    else field.current?.focus();
  };
  const toggleMultiline = () => {
    if (pending || /[\r\n]/.test(line)) return;
    flushSync(() => {
      setMultiline((v) => !v);
      setOpen(true);
    });
    requestAnimationFrame(() => {
      if (!multiline) area.current?.focus();
      else field.current?.focus();
    });
  };
  const composingLine = useRef(false);
  const explicitSend = useRef(false);
  const press = (p: KeyPress) => current() && !secretRef.current && !composingLine.current && getSessions().pressKey(id, p);
  const sendLine = (e: FormEvent) => {
    e.preventDefault();
    const forced = explicitSend.current;
    explicitSend.current = false;
    if (!current() || secretRef.current || previous || pendingRef.current || mic.busy) return;
    if (composingLine.current && !forced) return;
    const activeEl = multiline ? area.current : field.current;
    const rawLine = forced && activeEl ? activeEl.value : line;
    if (forced && composingLine.current) {
      composingLine.current = false;
      if (rawLine !== line) setLine(rawLine);
    }
    const hasBreaks = /[\r\n]/.test(rawLine);
    const text = `${rawLine.replace(/\r?\n/g, "\r")}\r`;
    const result = new Promise<boolean>(receipt => {
      if (!getSessions().pressKey(id, { kind: "text", text, ctrl: false }, { multiline: hasBreaks, receipt })) receipt(false);
    });
    pendingRef.current = result;
    setPending(result);
  };
  const named = (key: NamedKey, preset?: { ctrl?: boolean; alt?: boolean; shift?: boolean }) => () => {
    press({
      kind: "named",
      key,
      ctrl: Boolean(preset?.ctrl || ctrlOn),
      alt: Boolean(preset?.alt || altOn),
      shift: Boolean(preset?.shift || shiftOn),
    });
    clearOneShot();
  };
  const text = (s: string, preset?: { ctrl?: boolean; alt?: boolean; shift?: boolean }) => () => {
    press({
      kind: "text",
      text: s,
      ctrl: Boolean(preset?.ctrl || ctrlOn),
      alt: Boolean(preset?.alt || altOn),
      shift: Boolean(preset?.shift || shiftOn),
    });
    clearOneShot();
  };
  const paste = () => readPaste(
    text => press({ kind: "paste", text }),
    () => { if (current()) showNotice(t("tkeys.pasteDenied")); },
  );

  // a picked or pasted file goes where a dropped one does (sessions.ts dropOnTerminal); `saved` says it arrived
  const sendToTerminal = async (files: TermFile[], saved: string) => {
    if (!current() || secretRef.current) return;
    const sent = await getSessions().dropOnTerminal(id, files, isWindows(), "toolbar");
    if (!current()) return;
    if (sent === null) return showNotice(t("tq.uncertain"));
    if (sent) return showNotice(saved);
    const rec = getSessions().getState().list.find((r) => r.id === id);
    showNotice(rec?.remote ? t("rterm.noFiles") : t("tkeys.uploadFailed"));
  };

  const sendTerminalFiles = async (picked: File[]) => {
    if (!picked.length) return;
    const files = picked.map((f) => ({ name: f.name || "attachment.bin", read: async () => new Uint8Array(await f.arrayBuffer()) }));
    await sendToTerminal(files, t("tkeys.uploadSaved", { n: picked.length }));
  };
  // the file picker and the camera both hand what they took to the terminal the same way
  const pickedFiles = (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = [...(e.target.files ?? [])];
    e.target.value = "";
    void sendTerminalFiles(picked);
  };

  // a browser without clipboard read, or one that refuses it, says so in the notice above the keys
  const pasteImage = async () => {
    // the one clipboard read (rule 97), on this press only; clipboardImages.ts sorts what it returns
    const got = await clipboardImages(navigator.clipboard?.read?.());
    if (got.kind === "files") await sendToTerminal(got.files, t("tkeys.pasteImageSaved"));
    else showNotice(t(got.kind === "empty" ? "tkeys.pasteImageEmpty" : "tkeys.pasteImageUnsupported"));
  };

  // Sticky Ctrl/Alt/Shift lit: intercept the next single character from soft or hardware keyboard
  useEffect(() => {
    if (!ctrlOn && !altOn && !shiftOn) return;
    const els = [wrap.current, form.current].filter((el): el is HTMLElement => !!el);
    const take = (e: Event, ch: string) => {
      e.preventDefault();
      e.stopPropagation();
      press({ kind: "text", text: ch, ctrl: ctrlOn, alt: altOn, shift: shiftOn });
      clearOneShot();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey && !e.isComposing) take(e, e.key);
    };
    const input = (e: InputEvent) => {
      if (e.inputType === "insertText" && e.data && e.data.length === 1) take(e, e.data);
      // a keyboard that types through composition (Gboard and most Android keyboards) cannot be held back mid-word:
      // the letter goes in plain and one-shot modifiers let go
      else if (e.inputType === "insertCompositionText") clearOneShot();
    };
    for (const el of els) {
      el.addEventListener("keydown", key, true);
      el.addEventListener("beforeinput", input as EventListener, true);
    }
    return () => {
      for (const el of els) {
        el.removeEventListener("keydown", key, true);
        el.removeEventListener("beforeinput", input as EventListener, true);
      }
    };
  }, [ctrlOn, altOn, shiftOn, wrap, id]);

  const openSelect = () => {
    // Freeze once: live output must never change what will be copied or quoted.
    setSelectSnap(getSessions().selectLines(id, 200));
  };

  const renderItem = (item: KeyBarItem) => {
    if (item.kind === "modifier") {
      const st = latches[item.mod];
      const active = item.mod === "ctrl" ? ctrlOn : latchActive(st);
      const labelKey = item.mod === "ctrl" ? "tkeys.ctrl" : item.mod === "alt" ? "tkeys.alt" : "tkeys.shift";
      return (
        <KeyButton
          key={item.id}
          testId={`tkey-${item.mod}`}
          name={t(labelKey)}
          label={item.label}
          pressed={active}
          locked={st === "locked"}
          go={() => toggleMod(item.mod)}
        />
      );
    }
    if (item.kind === "named") {
      const name =
        item.key === "up"
          ? t("tkeys.up")
          : item.key === "down"
            ? t("tkeys.down")
            : item.key === "left"
              ? t("tkeys.left")
              : item.key === "right"
                ? t("tkeys.right")
                : item.label;
      return (
        <KeyButton
          key={item.id}
          testId={`tkey-${item.id}`}
          name={name}
          label={item.label}
          repeat={item.repeat}
          wide={item.wide}
          go={named(item.key, { ctrl: item.ctrl, alt: item.alt, shift: item.shift })}
        />
      );
    }
    if (item.kind === "text") {
      const name =
        item.id === "int"
          ? t("tkeys.interrupt")
          : item.id === "eof"
            ? t("tkeys.eof")
            : item.label;
      return (
        <KeyButton
          key={item.id}
          testId={`tkey-${item.id}`}
          name={name}
          label={item.label}
          wide={item.wide}
          go={text(item.text, { ctrl: item.ctrl, alt: item.alt, shift: item.shift })}
        />
      );
    }
    switch (item.action) {
      case "paste":
        return <KeyButton key={item.id} testId="tkey-paste" name={t("tkeys.paste")} label={t("tkeys.paste")} wide go={paste} />;
      case "upload":
        return (
          <KeyButton
            key={item.id}
            testId="tkey-upload"
            name={t("tkeys.uploadFile")}
            label={
              <svg className="ic" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                <polyline points="17 8 12 3 7 8" />
                <line x1="12" y1="3" x2="12" y2="15" />
              </svg>
            }
            go={() => fileInputRef.current?.click()}
          />
        );
      case "camera":
        return (
          <KeyButton
            key={item.id}
            testId="tkey-camera"
            name={t("tkeys.camera")}
            label={
              <svg className="ic" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M4 8h3l1.6-2.4A1.5 1.5 0 0 1 9.9 5h4.2a1.5 1.5 0 0 1 1.3.6L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z" />
                <circle cx="12" cy="13" r="3.5" />
              </svg>
            }
            go={() => cameraInputRef.current?.click()}
          />
        );
      case "pasteImage":
        return (
          <KeyButton
            key={item.id}
            testId="tkey-paste-image"
            name={t("tkeys.pasteImage")}
            label={
              <svg className="ic" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <circle cx="8.5" cy="9.5" r="1.5" />
                <path d="M21 16l-5-5L5 20" />
              </svg>
            }
            go={() => void pasteImage()}
          />
        );
      case "select":
        return <KeyButton key={item.id} testId="tkey-select" name={t("tkeys.select")} label={t("tkeys.select")} wide go={openSelect} />;
      case "secret":
        return (
          <KeyButton
            key={item.id}
            testId="tkey-secret"
            name={t("tkeys.secret")}
            label={
              <svg className="ic" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <rect x="4" y="11" width="16" height="9" rx="2" />
                <path d="M8 11V7a4 4 0 0 1 8 0v4" />
              </svg>
            }
            go={() => showSecret(getSessions().secretTarget(id))}
          />
        );
      case "find":
        return (
          <KeyButton
            key={item.id}
            testId="session-term-find"
            name={t("nav.search")}
            label={
              <svg className="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <circle cx="11" cy="11" r="6.5" />
                <path d="M20 20l-4.2-4.2" />
              </svg>
            }
            go={() => getSessions().openFind(id)}
          />
        );
      case "edit":
        return (
          <KeyButton
            key={item.id}
            testId="tkey-edit-bar"
            name={t("tkeys.editBar")}
            label={
              <svg className="ic" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17v3z" />
              </svg>
            }
            go={() => setEditingBar(true)}
          />
        );
    }
  };

  return (
    <div className="term-dock" style={lift ? { marginBottom: lift } : undefined} data-testid="term-dock">
      {previous && !secretPrompt && (
        <div className="term-ime-review">
          <span role="status">{t(previous.pending ? "bt.sending" : "tkeys.changedTarget")}</span>
          {!previous.pending && <>
            <button type="button" onClick={() => reviewDraft(true)} data-testid="term-ime-recover">{t("tkeys.reviewDraft")}</button>
            <button type="button" onClick={() => reviewDraft(false)} data-testid="term-ime-discard">{t("oob.discard")}</button>
          </>}
        </div>
      )}
      {!secretPrompt && !pending && mic.line && (
        <div className="term-ime-voice" data-testid="term-ime-voice">
          {mic.line}
        </div>
      )}
      <form
        className={`term-ime${multiline ? " multi" : ""}`}
        id={`term-ime-${id}`}
        ref={form}
        onSubmit={sendLine}
        onKeyDown={e => {
          holdImeEnter(e);
          if (!mic.busy || e.defaultPrevented || composingLine.current || composing(e)) return;
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            mic.cancel();
          } else if (mic.recording && e.key === "Enter" && !e.shiftKey && (e.target === field.current || e.target === area.current)) {
            e.preventDefault();
            mic.stop();
          }
        }}
        onCompositionStart={() => { composingLine.current = true; }}
        onCompositionEnd={() => { composingLine.current = false; }}
        onBlur={() => { composingLine.current = false; }}
        hidden={!!previous || (!open && !line && !mic.busy)}
        data-testid="term-ime-form"
        data-multiline={multiline ? "true" : "false"}
      >
        <label className="term-ime-l">
          {multiline ? (
            <textarea
              ref={area}
              rows={3}
              readOnly={!!pending}
              className="field term-ime-in term-ime-area"
              value={line}
              onChange={(e) => setLine(e.target.value)}
              onFocus={() => setOpen(true)}
              onBlur={() => {
                if (!line) setOpen(false);
              }}
              placeholder={t("set.terminal")}
              aria-label={t("set.terminal")}
              autoComplete="off"
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              data-testid="term-ime-textarea"
            />
          ) : (
            <input
              ref={field}
              type="text"
              readOnly={!!pending}
              className="field term-ime-in"
              value={line}
              onChange={(e) => setLine(e.target.value)}
              onPaste={(e) => {
                const text = e.clipboardData.getData("text/plain").replace(/\r\n?/g, "\n");
                if (!text.includes("\n")) return;
                e.preventDefault();
                if (pending || composingLine.current) return;
                const { value, selectionStart, selectionEnd } = e.currentTarget;
                const at = selectionStart ?? value.length;
                flushSync(() => {
                  setLine(value.slice(0, at) + text + value.slice(selectionEnd ?? at));
                  setMultiline(true);
                  setOpen(true);
                });
                area.current?.focus();
                area.current?.setSelectionRange(at + text.length, at + text.length);
              }}
              onFocus={() => setOpen(true)}
              // left (the terminal was tapped, the keyboard put away): an empty row gives its place back to the terminal
              onBlur={() => setOpen(false)}
              placeholder={t("set.terminal")}
              aria-label={t("set.terminal")}
              autoComplete="off"
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              data-testid="term-ime-input"
            />
          )}
        </label>
        {!secretPrompt && !pending && mic.button}
        <button
          type="button"
          className="term-ime-expand"
          aria-label={t(multiline ? "tkeys.collapseIme" : "tkeys.expandIme")}
          title={t(multiline ? "tkeys.collapseIme" : "tkeys.expandIme")}
          aria-pressed={multiline}
          disabled={!!pending || /[\r\n]/.test(line)}
          onPointerDown={(e) => e.preventDefault()}
          onMouseDown={(e) => e.preventDefault()}
          onClick={toggleMultiline}
          data-testid="term-ime-expand"
        >
          {multiline ? "⤡" : "⤢"}
        </button>
        {/* a press never takes the focus from the field, so the keyboard stays for the next line */}
        <button
          type="submit"
          className="term-ime-send"
          disabled={!!previous || !!pending || mic.busy}
          aria-label={t("cmp.send")}
          title={t("cmp.send")}
          onPointerDown={(e) => e.preventDefault()}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => { explicitSend.current = true; }}
          data-testid="term-ime-send"
        >
          <svg className="ic" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M8 12.5V3.5M4.2 7.2 8 3.5l3.8 3.7" />
          </svg>
        </button>
      </form>
      {notice && (
        <div className="term-keys-notice" role="status" data-testid="term-keys-notice">
          {notice}
        </div>
      )}
      <input
        ref={fileInputRef}
        type="file"
        multiple
        hidden
        data-testid="tkey-upload-input"
        onChange={pickedFiles}
      />
      <input ref={cameraInputRef} type="file" accept="image/*" capture="environment" hidden data-testid="tkey-camera-input" onChange={pickedFiles} />
      <div className="term-keybar">
        <button
          type="button"
          className="term-key term-ime-toggle"
          aria-label={t("set.keyboard")}
          title={t("set.keyboard")}
          aria-pressed={open}
          aria-expanded={open}
          aria-controls={`term-ime-${id}`}
          onPointerDown={(e) => e.preventDefault()}
          onMouseDown={(e) => e.preventDefault()}
          disabled={!!previous}
          onClick={toggleLine}
          data-testid="term-ime-toggle"
        >
          <svg className="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="2.5" y="6" width="19" height="12" rx="2.5" />
            <path d="M6.5 10h.01M10.2 10h.01M13.8 10h.01M17.5 10h.01M8 14h8" />
          </svg>
        </button>
        <div
          className="term-keys"
          ref={fadeEnd}
          onScroll={(e) => fadeEnd(e.currentTarget)}
          role="toolbar"
          aria-label={t("tkeys.row")}
          data-testid="term-keys"
          data-ctrl={ctrlOn ? "on" : "off"}
          data-alt={altOn ? "on" : "off"}
          data-shift={shiftOn ? "on" : "off"}
        >
          {cfg.items.map(renderItem)}
        </div>
      </div>
      {editingBar && <KeyBarEditor modal onClose={() => setEditingBar(false)} />}
      {selectSnap !== null && (
        <TerminalSelectOverlay
          sessionId={id}
          lines={selectSnap.lines.slice(selectSnap.moreAbove)}
          moreAbove={Math.min(60, selectSnap.moreAbove)}
          onLoadMore={() => setSelectSnap({ ...selectSnap, moreAbove: Math.max(0, selectSnap.moreAbove - 60) })}
          onClose={() => setSelectSnap(null)}
        />
      )}
      {secretPrompt !== null && (
        <SecretInputSheet
          key={`${id}:${secretPrompt.target.run}:${secretPrompt.output}:${secretPrompt.input}`}
          prompt={secretPrompt.prompt ?? t("tkeys.secretPlaceholder")}
          onSubmit={(value) => finishSecret(secretPrompt, value)}
          onCancel={() => finishSecret(secretPrompt)}
        />
      )}
    </div>
  );
}
