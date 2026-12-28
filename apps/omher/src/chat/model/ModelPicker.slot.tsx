// Composer bottom-left model control. `● <Model> | <Reasoning> ⌄` opens a popover above the composer with the
// providers' models and a reasoning control. Changes go to `chat.set_model` for the bot's main chat; when the bridge refuses
// (e.g. `unsupported`) the old value stays and a one-line note says to change it in Hermes.
// In a thread's composer (`thread`) the same control shows and changes that thread's own model and level
// (`chat.set_model` with its `session`). A pick affects only that thread. The model list is the bot's
// (`models.options`), while the current pick and the route's levels are the thread's own.
// The list has a search field (focused on open; Up/Down/Enter pick, Esc closes) and one chip per vendor.
// A bot Hermes says cannot answer (ready.ts, the chat's connect block) has a gray dot, not the green one.
// Rows and the button name a model as people say it ("Opus 5.5", "GPT-6.1 Terra"); the id is the title. The chat may
// carry a display name ("Opus 5.5") where the catalog has the id, so the current row is found by name as well.
// An empty catalog still allows a session restore without guessing a profile model.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import "./model.css";
import type { SlotProps } from "../../features";
import { getStore, useStore, type ModelChange as Change } from "../../state/store";
import { ChevronDown, ModelIcon, Popover, SearchIcon } from "../../ui";
import { SessionSpeed } from "./SessionSpeed";
import { Seg } from "./Seg";
import { CheckIcon } from "./CheckIcon";
import { levelOptions, reasoningLabel, sentLevel } from "./levels";
import { filterRows, isCurrent, matchesModel, modelRows, vendorsPresent, type ModelRow } from "./modelSearch";
import { isModelFavorite, modelFavKey, toggleModelFavorite, useModelFavorites } from "./modelFavorites";
import { modelName } from "../../runs/format";
import { t, tx } from "../../i18n";
import { composing } from "../../lib/ime";
import { useBotReady } from "../connect/ready";
import { OPEN_MODEL_PICKER, type OpenModelPickerDetail } from "../../lib/modelPickerEvent";
import { phonePage } from "../../app/remote";
import { threadKey } from "../../threads/types";

export const slot = "modelPicker";

const decisionKeys = {
  deferred: ["mp.pending", "mp.pendingNote"],
  refused: ["mp.refused", "mp.refusedNote"],
  confirmation_required: ["mp.confirm", "mp.confirmNote"],
} as const;

const StarIcon = ({ filled }: { filled: boolean }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden="true">
    <path
      d="M8 1.6l1.95 4.02 4.43.62-3.22 3.1.78 4.41L8 11.65 4.06 13.75l.78-4.41-3.22-3.1 4.43-.62L8 1.6z"
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.35"
      strokeLinejoin="round"
    />
  </svg>
);

export default function ModelPicker({ bot, chat, thread }: SlotProps["modelPicker"]) {
  const s = useStore();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<"restore" | "pick" | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const opts = s.models[bot.name];
  // the chat this control works on: the bot's main chat, or one thread of it
  const key = thread ? threadKey(bot.name, thread) : bot.name;
  // `models.options`' current pick and the bot's row are the main chat's: a thread reads its own chat only. Until
  // that chat is read (thread.open), and while its first read failed, its model is not known, and the bot's would be
  // a guess (the main chat may run another one), so the control shows none and stays shut. A thread already read
  // keeps the model it had when a later read of it fails
  const main = thread ? undefined : opts?.current;
  const pending = !!thread && (!chat?.loaded || (!!chat.openError && !chat.model));
  const model = thread ? chat?.model || "" : chat?.model || main?.model || bot.model;
  const provider = thread ? chat?.provider || "" : chat?.provider || main?.provider || bot.provider;
  const reasoning = chat?.reasoning || main?.reasoning || "";
  const threadDefaults = thread ? t("mp.threadDefaults") : undefined;
  const decision = chat?.modelDecision;
  const decisionNote = decision && [
    t(decisionKeys[decision.status][1], { model: modelName(decision.target_model) }),
    decision.message,
  ].filter(Boolean).join(" ");
  // what the route sends for that level, from the same source as the level itself
  const wire = chat?.reasoning ? chat.reasoningWire : main?.reasoning_wire;
  // the levels of the route this chat runs on. A thread's own (thread.open, a pick here); from a bridge that sends
  // none, the main chat's only while the thread runs the same model, else Hermes' whole ladder (levelOptions)
  const sameRoute = !!opts && opts.current.model === model && opts.current.provider === provider;
  const levels = thread ? (chat?.reasoningLevels ?? (sameRoute ? opts?.reasoning_levels : undefined)) : opts?.reasoning_levels;
  // the control selects the level the route sends: a saved `ultra` on a route that sends max selects max, and a
  // saved `none` on a route that cannot send it selects nothing
  const sent = sentLevel(reasoning, wire, levels);
  const offline = bot.status === "offline";
  const noAccount = useBotReady(bot.name).status === "not";
  const [query, setQuery] = useState("");
  const [vendor, setVendor] = useState("all");
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);
  const chipsRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  // which edge of the chip row has more chips past it ("start", "end", "both"); the row fades there (model.css)
  const [more, setMore] = useState("");
  const measureChips = () => {
    const el = chipsRef.current;
    if (!el) return;
    const start = el.scrollLeft > 1;
    const end = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
    setMore(start && end ? "both" : start ? "start" : end ? "end" : "");
  };
  // the same for the model list, top and bottom ("above", "below", "both")
  const [listMore, setListMore] = useState("");
  const measureList = () => {
    const el = listRef.current;
    if (!el) return;
    const above = el.scrollTop > 1;
    const below = el.scrollTop + el.clientHeight < el.scrollHeight - 1;
    setListMore(above && below ? "both" : above ? "above" : below ? "below" : "");
  };
  const pillRef = useRef<HTMLButtonElement>(null);
  const extAnchorRef = useRef<HTMLElement | null>(null);
  const [hasExtAnchor, setHasExtAnchor] = useState(false);
  const [anchorSide, setAnchorSide] = useState<"top" | "bottom" | null>(null);
  const favs = useModelFavorites();
  const rows = useMemo(() => modelRows(opts?.providers ?? []), [opts]);
  const vendors = useMemo(() => vendorsPresent(rows), [rows]);
  const favRows = useMemo(() => rows.filter((r) => isModelFavorite(favs, r.provider.slug, r.model)), [rows, favs]);
  const hasFavs = favRows.length > 0;
  const pinFavs = vendor === "all" && !query.trim() && hasFavs;
  const shown = useMemo(() => {
    if (vendor === "favorites") return favRows.filter((r) => matchesModel(query, r));
    const base = filterRows(rows, query, vendor);
    if (!pinFavs) return base;
    const rest = base.filter((r) => !isModelFavorite(favs, r.provider.slug, r.model));
    return [...favRows, ...rest];
  }, [rows, favRows, favs, query, vendor, pinFavs]);
  const isOn = (r: ModelRow) => isCurrent(r, model, provider);
  // loaded, and nothing to pick from: the popover says so and offers Bot settings, nothing else
  const empty = !!opts && !rows.length;

  useEffect(() => {
    if (vendor === "favorites" && !hasFavs) setVendor("all");
  }, [vendor, hasFavs]);

  const applySeqRef = useRef(0);
  useLayoutEffect(() => {
    applySeqRef.current++;
    setBusy(null);
    setOpen(false);
    setNote(null);
    extAnchorRef.current = null;
    setHasExtAnchor(false);
    setAnchorSide(null);
  }, [key, chat?.sessionId]);
  useEffect(() => {
    const onOpen = (e: Event) => {
      const raw = (e as CustomEvent<string | OpenModelPickerDetail>).detail;
      const detail: OpenModelPickerDetail = typeof raw === "string" ? { chat: raw } : raw;
      if (detail.chat !== key || pending) return;
      if (detail.anchor) {
        if (detail.toggle && open && extAnchorRef.current === detail.anchor) {
          setOpen(false);
          extAnchorRef.current = null;
          setHasExtAnchor(false);
          setAnchorSide(null);
          return;
        }
        extAnchorRef.current = detail.anchor;
        setHasExtAnchor(true);
        setAnchorSide(detail.side ?? "top");
        setOpen(true);
      } else {
        extAnchorRef.current = null;
        setHasExtAnchor(false);
        setAnchorSide(null);
        setOpen(true);
      }
    };
    window.addEventListener(OPEN_MODEL_PICKER, onOpen);
    return () => window.removeEventListener(OPEN_MODEL_PICKER, onOpen);
  }, [key, pending, open]);
  useEffect(() => {
    if (!open) return;
    setQuery("");
    setVendor("all");
  }, [open]);
  // The keyboard highlight starts on the current model when it is in view, else on the first row; it follows the
  // current model when that arrives after the list (the chat's own model and provider can land after the catalog).
  useEffect(() => {
    const i = shown.findIndex(isOn);
    setActive(i < 0 ? 0 : i);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, model, provider]);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: "nearest" });
    measureList();
  }, [active, open, shown]);
  // the chosen chip in view, then the fades for where the row now stands
  useEffect(() => {
    chipsRef.current?.querySelector<HTMLElement>(".mp-chip.on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
    measureChips();
  }, [vendor, open, vendors.length]);
  useEffect(() => {
    if (open && !offline) void s.loadModels(bot.name, { maxAgeMs: 60_000 });
    // revalidate when stale without blocking Hermes' serial lane right before a model pick
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, bot.name, offline]);

  const apply = async (change: Change) => {
    const store = getStore();
    const seq = ++applySeqRef.current;
    setBusy(change.restore_default ? "restore" : "pick");
    setNote(null);
    // Ordinary picks use lastError. Restore reports its own outcome on the originating chat.
    if (!change.restore_default) store.dispatch({ type: "error", message: null });
    if (thread) await s.threadSetModel(bot.name, thread, change);
    else await s.setModel(change, bot.name);
    if (applySeqRef.current !== seq) return;
    setBusy(null);
    if (change.restore_default) return;
    const after = store.getState();
    const c = after.chats[key];
    const got: Change = { model: c?.model, provider: c?.provider, reasoning: c?.reasoning };
    const applied = (Object.keys(change) as (keyof Change)[]).every((k) => got[k] === change[k]);
    if (!applied && after.lastError !== null) setNote(after.lastError);
  };

  const pick = (r: ModelRow) => {
    if (busy !== "restore" && !isOn(r)) void apply({ model: r.model, provider: r.provider.slug });
  };
  const onSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!shown.length) return;
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i + step + shown.length) % shown.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      // Enter that commits an IME composition (pinyin, kana, hangul) is not a pick
      if (composing(e)) return;
      const r = shown[active];
      if (r) pick(r);
    }
  };
  // Rows grouped back under their provider (with Favorites pinned at top in default All view), keeping each row's index in `shown` for the highlight.
  const groups: { slug: string; name: string; rows: { r: ModelRow; i: number }[] }[] = [];
  shown.forEach((r, i) => {
    const inFavTop = pinFavs && i < favRows.length;
    const slug = inFavTop ? "__favorites__" : r.provider.slug;
    const name = inFavTop ? t("mp.favorites") : r.provider.name;
    const last = groups[groups.length - 1];
    if (last && last.slug === slug) last.rows.push({ r, i });
    else groups.push({ slug, name, rows: [{ r, i }] });
  });

  return (
    <div className="mp-wrap">
      <button
        ref={pillRef}
        type="button"
        className={`mp${open ? " on" : ""}`}
        onClick={() => {
          extAnchorRef.current = null;
          setHasExtAnchor(false);
          setAnchorSide(null);
          setOpen((v) => !v);
        }}
        disabled={pending}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-description={decisionNote ? undefined : threadDefaults}
        title={decisionNote || t("mp.title")}
        data-testid="model-pill"
        data-chat={key}
      >
        <span
          className="mp-mk"
          title={offline ? t("bot.offline") : noAccount ? t("cn.needs", { bot: bot.display_name }) : t("bot.online")}
        >
          <ModelIcon model={model} provider={provider} size={14} />
          <span className={`mp-d${offline || noAccount ? "" : " live"}`} aria-hidden="true" data-testid="model-dot" />
        </span>
        <span className="mp-l" title={model || undefined} data-testid="model-label">
          {pending ? "…" : model ? modelName(model) : t("mp.pick")}
        </span>
        {sent && (
          <>
            <span className="sep" />
            <span className="eff" data-testid="reasoning-label">
              {reasoningLabel(sent)}
            </span>
          </>
        )}
        {decision && (
          <span className="mp-decision" data-status={decision.status} role="status" data-testid="model-decision">
            {t(decisionKeys[decision.status][0])}
          </span>
        )}
        <ChevronDown />
      </button>
      <Popover
        open={open}
        onClose={(why) => {
          const returnEl = hasExtAnchor ? extAnchorRef.current : pillRef.current;
          setOpen(false);
          extAnchorRef.current = null;
          setHasExtAnchor(false);
          setAnchorSide(null);
          // Esc hands focus back to the trigger button instead of dropping it on the page.
          if (why === "escape") returnEl?.focus();
        }}
        label={t("mp.title")}
        width={320}
        align="left"
        side={anchorSide ?? "top"}
        anchor={hasExtAnchor ? extAnchorRef : pillRef}
        maxHeight={540}
        initialFocus={empty ? undefined : searchRef}
        className={thread ? "mp-pop mp-thread" : "mp-pop"}
      >
        <div data-testid="model-pop" aria-busy={!!busy} data-empty={empty || undefined}>
          {!empty && (
            <label className="mp-search">
              <SearchIcon />
              <input
                ref={searchRef}
                type="search"
                placeholder={t("mp.search")}
                aria-label={t("mp.search")}
                autoFocus
                autoComplete="off"
                spellCheck={false}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={onSearchKey}
                data-testid="model-search"
              />
            </label>
          )}
          {!empty && (vendors.length > 1 || hasFavs) && (
            <div
              ref={chipsRef}
              className="mp-chips"
              role="group"
              aria-label={t("mp.makers")}
              data-more={more || undefined}
              onScroll={measureChips}
              // a mouse wheel turns the row: only a trackpad scrolls sideways on its own
              onWheel={(e) => {
                const el = e.currentTarget;
                if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && el.scrollWidth > el.clientWidth) el.scrollLeft += e.deltaY;
              }}
              data-testid="model-chips"
            >
              {[
                { id: "all", label: t("mp.all") },
                ...(hasFavs ? [{ id: "favorites", label: t("mp.favorites") }] : []),
                ...vendors,
              ].map((v) => {
                const on = v.id === vendor;
                return (
                  <button
                    key={v.id}
                    type="button"
                    className={`mp-chip${on ? " on" : ""}`}
                    aria-pressed={on}
                    onClick={() => setVendor(v.id)}
                    data-testid={`model-chip-${v.id}`}
                  >
                    {v.id === "favorites" ? (
                      <span className="mp-chip-star" aria-hidden="true">
                        <StarIcon filled />
                      </span>
                    ) : (
                      v.id !== "all" && <ModelIcon model={v.id === "other" ? undefined : v.label} size={12} />
                    )}
                    {v.id === "other" ? t("mp.other") : v.label}
                  </button>
                );
              })}
            </div>
          )}
          <div className="mp-list" ref={listRef} data-more={listMore || undefined} onScroll={measureList}>
            {!opts ? (
              <div className="mp-empty">{offline ? t("mp.offline", { bot: bot.display_name }) : t("mp.loading")}</div>
            ) : !shown.length ? (
              <div className="mp-empty" data-testid="model-empty">
                {!empty ? t("mp.none") : t(noAccount ? "mp.noAccount" : "mp.noModels", { bot: bot.display_name })}
              </div>
            ) : (
              groups.map((g) => (
                <div key={g.slug} role="group" aria-label={g.name}>
                  <div className="mp-g">{g.name}</div>
                  {g.rows.map(({ r, i }) => {
                    const on = isOn(r);
                    const favKey = modelFavKey(r.provider.slug, r.model);
                    const fav = favs.has(favKey);
                    const starLabel = t(fav ? "mp.unstar" : "mp.star", { model: r.label });
                    return (
                      <div
                        key={`${g.slug}:${r.provider.slug}:${r.model}`}
                        className={`mp-row${on ? " on" : ""}${i === active ? " kb" : ""}${fav ? " fav" : ""}`}
                        onMouseMove={() => i !== active && setActive(i)}
                      >
                        <button
                          type="button"
                          className={`mp-opt${on ? " on" : ""}${i === active ? " kb" : ""}`}
                          aria-pressed={on}
                          data-active={i === active}
                          disabled={busy === "restore"}
                          onClick={() => pick(r)}
                          data-testid="model-opt"
                        >
                          <ModelIcon model={r.model} provider={`${r.provider.slug} ${r.provider.name}`} size={13} />
                          <span className="mp-n" title={r.label === r.model ? undefined : r.model}>
                            {r.label}
                          </span>
                          <span className="mp-ck">
                            <CheckIcon />
                          </span>
                        </button>
                        <button
                          type="button"
                          className={`mp-fav${fav ? " on" : ""}`}
                          aria-pressed={fav}
                          aria-label={starLabel}
                          title={starLabel}
                          data-testid="model-fav"
                          data-model={r.model}
                          onClick={() => toggleModelFavorite(favKey)}
                        >
                          <StarIcon filled={fav} />
                        </button>
                      </div>
                    );
                  })}
                </div>
              ))
            )}
          </div>
          {!empty && (
            <>
              <div className="mp-h mp-h2">{t("mp.reasoning")}</div>
              <Seg
                label={t("mp.reasoning")}
                value={sent}
                options={levelOptions(levels)}
                onChange={(r) => void apply({ reasoning: r })}
                repick={sent !== reasoning}
                disabled={offline || busy === "restore"}
                testId="reasoning-seg"
              />
              {threadDefaults && <div className="mp-note">{threadDefaults}</div>}
            </>
          )}
          {open && !phonePage() && !offline && !busy && s.conn === "open" && chat?.loaded && chat.sessionId && !chat.openError &&
            !!model && !!provider && !chat.turn && !chat.pendingTurn && decision?.status !== "deferred" && (
              <SessionSpeed
                key={JSON.stringify([s.connectionId, key, chat.sessionId, chat.resetSeq ?? 0, provider, model])}
                bot={bot.name} session={thread} expected={chat.sessionId} model={model} provider={provider}
              />
            )}
          <div className="mp-note">
            <button
              type="button"
              className="mp-link"
              data-testid="model-restore-default"
              disabled={offline || pending || !!busy || !chat?.loaded || !!chat.turn || !!chat.pendingTurn || decision?.status === "deferred"}
              onClick={() => void apply({ restore_default: true })}
            >
              {t("mp.restore")}
            </button>
            {busy !== "restore" && chat?.modelRestore && (
              <div role="status">{t(`mp.restore.${chat.modelRestore}`)}</div>
            )}
          </div>
          {decisionNote && (
            <div className="mp-note mp-decision-note" role="status" data-testid="model-decision-note">
              {decisionNote}
            </div>
          )}
          {note !== null && (
            <div className="mp-note" role="status" title={note || undefined} data-testid="model-note">
              {t("mp.inHermes")}
            </div>
          )}
          <div className="mp-f">
            {tx(empty ? "mp.setUp" : thread ? (chat?.turn ? "mp.appliesThreadNext" : "mp.appliesThread") : chat?.turn ? "mp.appliesNext" : "mp.appliesChat", {
              link: (
                <button
                  type="button"
                  className="mp-link"
                  onClick={() => {
                    setOpen(false);
                    s.openSettings(`bot:${bot.name}`);
                  }}
                >
                  {t("mp.botSettings")}
                </button>
              ),
            })}
          </div>
        </div>
      </Popover>
    </div>
  );
}
