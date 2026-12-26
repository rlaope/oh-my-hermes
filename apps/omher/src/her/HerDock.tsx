// oh-my-her: the right panel's own tab. The character on top, and her own separate KakaoTalk-style companion chat
// under her (never mirroring or sending into the bot's main chat). She reacts to both her own chat and the open bot's
// activity (mood.ts), and tells what waits on the person. The drawing takes no clicks. A model that does not load, or
// a machine with no WebGL, leaves a quiet line in her place and the chat and the app as they were.
import { Component, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import type { Bot } from "../lib/protocol";
import { composing } from "../lib/ime";
import { folderKey, selectAsks, useStore, type MessageItem } from "../state/store";
import { t } from "../i18n";
import { ChevronDown, GearIcon } from "../ui";
import { chatText, DONE_MS, ERROR_MS, herState, isCommand, TYPING_MS, type HerState } from "./mood";
import { setSpeechTap, useMicBusy } from "../chat/voice/speech";
import { envelope, mouthAt, mouthFromSamples } from "./lipsync";
import { getHerPrefs, isCalm, setHerPrefs, useHerPrefs } from "./prefs";
import type { Stage, StageStatus } from "./stage";
import { builtins, choose, DEFAULT_ID, nameFromFile, type Character } from "./characters";
import { ownBlob, removeOwn, useOwnModels } from "./own";
import { Picker } from "./Picker";
import "./her.css";

/** The shipped characters, beside the page. */
const SHIPPED = builtins(import.meta.env.BASE_URL);
const FALLBACK = SHIPPED.find((c) => c.id === DEFAULT_ID) ?? SHIPPED[0];

/** How many of the chat's last messages the small chat shows. */
const SHOWN = 40;

const Chevron = ({ up }: { up: boolean }) => (
  <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={up ? "m6 15 6-6 6 6" : "m6 9 6 6 6-6"} />
  </svg>
);

/** A crash inside the dock stays inside it. */
class Guard extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false };
  static getDerivedStateFromError() {
    return { broken: true };
  }
  componentDidCatch(error: unknown) {
    console.warn("oh-my-her:", error);
  }
  render() {
    return this.state.broken ? null : this.props.children;
  }
}

/** The page is on screen (a hidden window or a background tab draws nothing). */
function usePageShown(): boolean {
  return useSyncExternalStore(
    (fn) => {
      document.addEventListener("visibilitychange", fn);
      return () => document.removeEventListener("visibilitychange", fn);
    },
    () => !document.hidden,
    () => true,
  );
}

/** When the person last typed in a composer (ms), cleared once it is older than TYPING_MS. Only the fact of typing is
 *  read, never the text. */
function useTyping(): number | null {
  const [at, setAt] = useState<number | null>(null);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onInput = (e: Event) => {
      const el = e.target as HTMLElement | null;
      if (!el?.closest?.('[data-testid="composer"], [data-testid="her-input"]')) return;
      setAt(Date.now());
      clearTimeout(timer);
      timer = setTimeout(() => setAt(null), TYPING_MS);
    };
    document.addEventListener("input", onInput, true);
    return () => {
      document.removeEventListener("input", onInput, true);
      clearTimeout(timer);
    };
  }, []);
  return at;
}

function Dock({ bot, open }: { bot: Bot; open: boolean }) {
  const s = useStore();
  const prefs = useHerPrefs();
  const shown = usePageShown();
  const typedAt = useTyping();
  const listening = useMicBusy();
  const host = useRef<HTMLDivElement>(null);
  const [stage, setStage] = useState<Stage | null>(null);
  const [menu, setMenu] = useState(false);
  const menuBox = useRef<HTMLDivElement>(null);
  const [picking, setPicking] = useState(false);
  const pickBtn = useRef<HTMLButtonElement>(null);
  const own = useOwnModels();
  const since = useRef(Date.now());
  const [, tick] = useState(0);

  const botChat = s.chats[bot.name];
  const herSid = s.herSession[bot.name];
  const herChat = herSid ? s.chats[folderKey(bot.name, herSid)] : undefined;
  const asks = selectAsks(s).length;
  // React to her own separate KakaoTalk turn as well as the open bot's work
  const last =
    herChat?.lastTurn?.endedAt && (!botChat?.lastTurn?.endedAt || herChat.lastTurn.endedAt >= botChat.lastTurn.endedAt)
      ? herChat.lastTurn
      : botChat?.lastTurn;
  const ended = useMemo(() => {
    if (!last?.endedAt || last.endedAt < since.current) return null;
    if (last.outcome === "error") return { ok: false, at: last.endedAt };
    if (last.outcome === "done" || last.outcome === "ended") return { ok: true, at: last.endedAt };
    return null;
  }, [last?.endedAt, last?.outcome]);
  const now = Date.now();
  const state: HerState = herState({ turn: Boolean(herChat?.turn || botChat?.turn), typedAt, listening, asks, ended, now });

  // the done and error states end by themselves: look again when they do
  useEffect(() => {
    if (!ended) return;
    const left = ended.at + (ended.ok ? DONE_MS : ERROR_MS) - Date.now();
    if (left <= 0) return;
    const a = setTimeout(() => tick((n) => n + 1), left + 30);
    return () => clearTimeout(a);
  }, [ended]);

  const drawing = open && shown && !prefs.folded;
  // three.js and the model load the first time the character is to be drawn
  useEffect(() => {
    if (!drawing || stage) return;
    let gone = false;
    import("./stage")
      .then((m) => {
        if (gone) return;
        const st = m.getStage();
        setStage(st);
        // for the tests and for measuring by hand: frames drawn and their cost
        (window as unknown as { __omherHer?: () => unknown }).__omherHer = () => st.stats();
        if (import.meta.env.DEV) (window as unknown as { __omherStage?: unknown }).__omherStage = st;
      })
      .catch((e) => console.warn("oh-my-her:", e));
    return () => {
      gone = true;
    };
  }, [drawing, stage]);

  // the chosen character, loaded once the stage is there and again on every pick; the shipped one stands in for a
  // file that does not load
  const choice = choose(prefs, SHIPPED);
  const want = choice.kind === "url" ? `url:${choice.url}` : choice.id;
  const choiceRef = useRef(choice);
  choiceRef.current = choice;
  useEffect(() => {
    if (!stage || stage.has(want)) return;
    const c = choiceRef.current;
    let gone = false;
    void (async () => {
      let made: string | null = null;
      let urls: string[];
      if (c.kind === "own") {
        let blob: Blob | null;
        try {
          blob = await ownBlob(c.id);
        } catch (e) {
          // transient IndexedDB read failure: fall back for this load without wiping the saved preference
          console.warn("oh-my-her: own model not read:", e);
          if (!gone) await stage.load([FALLBACK.url ?? ""], want);
          return;
        }
        if (gone) return;
        // the file is no longer kept (removed elsewhere, or the storage was cleared): back to the shipped one
        if (!blob) return setHerPrefs({ character: DEFAULT_ID, model: null });
        made = URL.createObjectURL(blob);
        urls = [made, FALLBACK.url ?? ""];
      } else urls = c.url === FALLBACK.url ? [c.url] : [c.url, FALLBACK.url ?? ""];
      try {
        await stage.load(urls, want);
      } finally {
        if (made) URL.revokeObjectURL(made);
      }
    })();
    return () => {
      gone = true;
    };
  }, [stage, want]);

  const characters: Character[] = useMemo(() => [...SHIPPED, ...own.map((o) => ({ id: o.id, name: o.name, url: null }))], [own]);
  const current = choice.kind === "url" ? null : choice.id;
  const currentName = choice.kind === "url" ? nameFromFile(choice.url) : (characters.find((c) => c.id === choice.id)?.name ?? "");
  const pick = useCallback((id: string) => {
    setHerPrefs({ character: id, model: null });
    setPicking(false);
    pickBtn.current?.focus();
  }, []);
  const closePicker = useCallback((restoreFocus = false) => {
    setPicking(false);
    if (restoreFocus) pickBtn.current?.focus();
  }, []);

  // close the gear options menu on outside pointer press or Escape
  useEffect(() => {
    if (!menu) return;
    const away = (e: PointerEvent) => {
      const el = e.target as HTMLElement | null;
      if (menuBox.current?.contains(el) || el?.closest?.('[data-testid="her-menu"]')) return;
      setMenu(false);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenu(false);
    };
    document.addEventListener("pointerdown", away, true);
    document.addEventListener("keydown", key, true);
    return () => {
      document.removeEventListener("pointerdown", away, true);
      document.removeEventListener("keydown", key, true);
    };
  }, [menu]);
  const remove = useCallback(async (id: string) => {
    await removeOwn(id);
    // the one drawn is gone: the shipped one comes back
    if (getHerPrefs().character === id) setHerPrefs({ character: DEFAULT_ID, model: null });
  }, []);

  const status: StageStatus = useSyncExternalStore(
    stage ? stage.subscribe : () => () => undefined,
    () => stage?.status ?? "loading",
    () => "loading",
  );

  useEffect(() => {
    if (!stage || !host.current || prefs.folded) return;
    stage.mount(host.current);
    return () => stage.unmount();
  }, [stage, prefs.folded]);
  useEffect(() => stage?.setActive(drawing), [stage, drawing]);
  useEffect(() => stage?.setOptions({ gaze: prefs.gaze, calm: isCalm(prefs) }), [stage, prefs]);
  useEffect(() => stage?.setState(state), [stage, state]);

  // her mouth moves only with a voice that really plays: an answer read aloud (rule 54) or a live voice call /
  // streaming PCM reply (rule 99).
  useEffect(() => {
    if (!stage) return;
    let turn = 0;
    setSpeechTap((playing) => {
      const mine = ++turn;
      stage.setMouth(null);
      if (!playing) return;
      if ("analyser" in playing) {
        const buf = new Float32Array(playing.analyser.fftSize);
        stage.setMouth(() => {
          playing.analyser.getFloatTimeDomainData(buf);
          return mouthFromSamples(buf);
        });
        return;
      }
      void (async () => {
        try {
          const ctx = new OfflineAudioContext(1, 1, 44100);
          const buf = await ctx.decodeAudioData(await playing.bytes.arrayBuffer());
          if (mine !== turn) return;
          const env = envelope(buf.getChannelData(0), buf.sampleRate);
          stage.setMouth(() => (playing.audio.paused ? null : mouthAt(env, playing.audio.currentTime)));
        } catch {
          // audio the page cannot decode plays as before, with a closed mouth
        }
      })();
    });
    return () => {
      turn += 1;
      setSpeechTap(null);
      stage.setMouth(null);
    };
  }, [stage]);

  // the pointer anywhere in the window; gone when it leaves the window or the window loses it
  useEffect(() => {
    if (!stage || !drawing) return;
    const move = (e: PointerEvent) => stage.pointer(e.clientX, e.clientY);
    const away = () => stage.pointer(null);
    window.addEventListener("pointermove", move, { passive: true });
    document.documentElement.addEventListener("pointerleave", away);
    window.addEventListener("blur", away);
    return () => {
      window.removeEventListener("pointermove", move);
      document.documentElement.removeEventListener("pointerleave", away);
      window.removeEventListener("blur", away);
      stage.pointer(null);
    };
  }, [stage, drawing]);

  // what she says herself: what waits on the person, or that a turn failed. Answers are in the chat under her.
  let bubble: { text: string; kind: "needs" | "error" } | null = null;
  if (asks > 0) bubble = { text: asks === 1 ? t("needs.one") : t("needs.many", { n: asks }), kind: "needs" };
  else if (ended && !ended.ok && now - ended.at < ERROR_MS) bubble = { text: t("her.failedTurn"), kind: "error" };

  if (prefs.hidden) return null;
  const failed = status === "failed" || status === "lost";
  const fellBack = status === "ready" && !!stage?.fellBack;
  return (
    <div
      className={`her-dock${prefs.folded ? " folded" : ""}`}
      data-testid="her-dock"
      data-status={status}
      data-state={state}
      data-character={want}
      data-fallback={fellBack || undefined}
    >
      {!prefs.folded && bubble && (
        bubble.kind === "needs" ? (
          <button type="button" className="her-bubble needs" data-testid="her-bubble" onClick={() => s.setPanelTab("needs")}>
            {bubble.text}
          </button>
        ) : (
          <div className="her-bubble error" data-testid="her-bubble" role="status">
            {bubble.text}
          </div>
        )
      )}
      {!prefs.folded && <div className="her-view" ref={host} aria-hidden="true" data-testid="her-view" />}
      {!prefs.folded && failed && (
        <div className="her-note" data-testid="her-note" title={stage?.reason || undefined}>
          {t("her.failed")}
        </div>
      )}
      {!prefs.folded && (
        <div className="her-foot">
          <button
            ref={pickBtn}
            type="button"
            className="her-pick-btn"
            aria-label={t("her.pick")}
            title={t("her.pick")}
            aria-haspopup="dialog"
            aria-expanded={picking}
            onClick={() => {
              setMenu(false);
              setPicking((v) => !v);
            }}
            data-testid="her-pick"
          >
            <span className="her-pick-cur">{currentName}</span>
            <ChevronDown size={9} />
          </button>
          {fellBack && (
            <span className="her-pick-fallback" role="status" title={stage?.reason || undefined} data-testid="her-pick-fallback">
              {t("her.pickFallback", { name: FALLBACK.name })}
            </span>
          )}
        </div>
      )}
      {!prefs.folded && picking && <Picker list={characters} current={current} onPick={pick} onRemove={remove} onClose={closePicker} />}
      {prefs.folded && <span className="her-name">{t("her.name")}</span>}
      <div className="her-ctl">
        <button
          type="button"
          className="ui-ib"
          aria-label={t("her.menu")}
          title={t("her.menu")}
          aria-expanded={menu}
          onClick={() => {
            setPicking(false);
            setMenu((v) => !v);
          }}
          data-testid="her-menu"
        >
          <GearIcon size={13} />
        </button>
        <button
          type="button"
          className="ui-ib"
          aria-label={prefs.folded ? t("her.unfold") : t("her.fold")}
          title={prefs.folded ? t("her.unfold") : t("her.fold")}
          onClick={() => {
            setPicking(false);
            setHerPrefs({ folded: !prefs.folded });
          }}
          data-testid="her-fold"
        >
          <Chevron up={prefs.folded} />
        </button>
      </div>
      {menu && (
        <div className="her-menu" ref={menuBox} role="menu" data-testid="her-menu-list" onMouseLeave={() => setMenu(false)}>
          <button type="button" role="menuitemcheckbox" aria-checked={prefs.gaze} onClick={() => setHerPrefs({ gaze: !prefs.gaze })} data-testid="her-gaze">
            <i aria-hidden="true">{prefs.gaze ? "✓" : ""}</i>
            {t("her.gaze")}
          </button>
          <button
            type="button"
            role="menuitemcheckbox"
            aria-checked={isCalm(prefs)}
            onClick={() => setHerPrefs({ calm: !isCalm(prefs) })}
            data-testid="her-calm"
          >
            <i aria-hidden="true">{isCalm(prefs) ? "✓" : ""}</i>
            {t("her.calm")}
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setMenu(false);
              setHerPrefs({ hidden: true });
              s.setPanelTab("details");
            }}
            data-testid="her-hide"
          >
            <i aria-hidden="true" />
            {t("her.hide")}
          </button>
        </div>
      )}
    </div>
  );
}

/** oh-my-her's own separate KakaoTalk-style chat room in the sidebar: read-only background companion chat,
 *  completely isolated from the bot's main chat and thread list. Tool logs never show here. */
function MiniChat({ bot, open }: { bot: Bot; open: boolean }) {
  const s = useStore();
  const openHer = s.openHer;
  const sendHer = s.sendHer;
  const sid = s.herSession[bot.name];
  const chatKey = sid ? folderKey(bot.name, sid) : null;
  const chat = chatKey ? s.chats[chatKey] : undefined;
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [note, setNote] = useState<string | null>(null);
  const text = drafts[bot.name] ?? "";
  const setText = (v: string) => setDrafts((d) => (d[bot.name] === v ? d : { ...d, [bot.name]: v }));
  const list = useRef<HTMLDivElement>(null);
  const offline = bot.status !== "online";
  const loaded = Boolean(chat?.loaded);
  const stale = Boolean(chat?.stale);
  const openError = chat?.openError ?? null;

  useEffect(() => {
    setNote(null);
  }, [bot.name]);

  useEffect(() => {
    if (!open || offline) return;
    if ((!sid || !loaded || stale) && !openError) void openHer(bot.name);
  }, [open, offline, bot.name, sid, loaded, stale, openError, openHer]);

  const items = useMemo(
    () =>
      (chat?.items ?? [])
        .filter((i): i is MessageItem => i.kind === "user" || i.kind === "assistant")
        .slice(-SHOWN),
    [chat?.items],
  );
  const live = chat?.turn ? chatText(chat.turn.streaming.slice(chat.turn.cut ?? 0)) : "";
  useLayoutEffect(() => {
    const el = list.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [items.length, live, bot.name, note, openError]);

  const send = () => {
    const v = text.trim();
    if (!v || offline) return;
    if (isCommand(v)) {
      setNote(t("her.noSlash"));
      return;
    }
    setNote(null);
    setText("");
    void sendHer(bot.name, v).then((ok) => {
      if (!ok) {
        setDrafts((d) => (d[bot.name] ? d : { ...d, [bot.name]: v }));
        setNote(t("her.failedTurn"));
      }
    });
  };
  return (
    <div className="her-chat" data-testid="her-chat">
      <div className="her-msgs" ref={list} data-testid="her-msgs">
        {items.length === 0 && !chat?.turn && (
          <div className="her-msg a" data-testid="her-greeting">
            {t("her.empty")}
          </div>
        )}
        {items.map((m) => {
          // a phone chat: short plain words; commands and pure code/links stay out
          const body = m.kind === "assistant" ? chatText(m.text) : isCommand(m.text) ? "" : m.text;
          if (!body) return null;
          const pending = m.kind === "user" && Boolean(m.held || m.waiting);
          const failed = m.kind === "user" && Boolean(m.error || m.steerUnknown);
          return (
            <div
              key={m.id}
              className={`her-msg ${m.kind === "user" ? "u" : "a"}${pending ? " pending" : ""}${failed ? " err" : ""}`}
              data-testid="her-msg"
              data-role={m.kind}
            >
              <span>{body}</span>
              {pending && <span className="her-meta">{t("row.waiting")}</span>}
              {failed && chatKey && (
                <span className="her-meta">
                  {(m.kind === "user" && m.unsure && t("bub.unsure")) || m.error || t("her.failedTurn")}{" "}
                  {!(m.kind === "user" && m.unsure && chat?.stale) && (
                    <button type="button" className="her-retry" onClick={() => void s.retryMessage(chatKey, m.id)}>
                      {t("bub.retry")}
                    </button>
                  )}
                </span>
              )}
            </div>
          );
        })}
        {chat?.turn && (
          <div className="her-msg a live" data-testid="her-live">
            {live || "…"}
          </div>
        )}
        {offline && <div className="her-sys">{t("bot.offline")}</div>}
        {openError && !offline && (
          <div className="her-sys">
            {openError}{" "}
            <button type="button" className="her-retry" onClick={() => void openHer(bot.name)}>
              {t("md.retry")}
            </button>
          </div>
        )}
        {chat?.lost?.length && sid ? (
          <div className="her-sys">
            {t("her.paused")}{" "}
            <button type="button" className="her-retry" onClick={() => void s.discardLost(bot.name, sid)}>
              {t("her.discard")}
            </button>
          </div>
        ) : null}
        {note && <div className="her-sys" role="status">{note}</div>}
      </div>
      <div className="her-say">
        <textarea
          rows={1}
          value={text}
          disabled={offline}
          autoCapitalize="off"
          autoCorrect="off"
          placeholder={t("her.say")}
          aria-label={t("her.say")}
          data-testid="her-input"
          onChange={(e) => {
            if (note) setNote(null);
            setText(e.target.value);
          }}
          onKeyDown={(e) => {
            // Enter sends; Shift+Enter breaks the line; an Enter that ends an IME composition is the IME's
            if (e.key !== "Enter" || e.shiftKey || composing(e)) return;
            e.preventDefault();
            send();
          }}
        />
        <button type="button" className="ui-ib" aria-label={t("her.send")} title={t("her.send")} disabled={!text.trim() || offline} onClick={send} data-testid="her-send">
          <Chevron up />
        </button>
      </div>
    </div>
  );
}

export function HerTab({ bot, open }: { bot: Bot; open: boolean }) {
  return (
    <Guard>
      <div className="her-tab" data-testid="her-tab">
        <Dock bot={bot} open={open} />
        <MiniChat bot={bot} open={open} />
      </div>
    </Guard>
  );
}
