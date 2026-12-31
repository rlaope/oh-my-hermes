import { useCallback, useEffect, useLayoutEffect, useId, useRef, useState } from "react";
import { phonePage } from "../../app/remote";
import { t } from "../../i18n";
import type { OpMap } from "../../lib/protocol";
import type { Actions } from "../../state/store";

type Op = OpMap["chat.approval_mode"];
type Change = Pick<Op["result"], "yolo" | "conversation">;
type Props = Omit<Op["params"], keyof Change> & {
  running: boolean;
  scope: string;
  request: Actions["approvalMode"];
};

// A Lead sheet keeps the pinned chat mounted. Its session can still be current
// even though the control is no longer available to the person confirming.
function canActivate(button: HTMLButtonElement) {
  if (document.hidden || button.ownerDocument !== document || button.isConnected === false) return false;
  for (let el: Node | null = button; el instanceof window.HTMLElement; el = el.parentNode) {
    if (el.getAttribute("inert") !== null || el.getAttribute("hidden") !== null || el.getAttribute("aria-hidden") === "true") return false;
  }
  return button.checkVisibility?.({ checkVisibilityCSS: true, checkOpacity: true }) !== false;
}

// Each window's store owns its request function. Keep only the latest verified
// scope and marker per chat, not a profile setting or permission to write.
const skips = new WeakMap<Props["request"], Map<string, string>>();

// Keyed by the open conversation. A failed write is uncertain: retry only reads.
export function ApprovalMode({ bot, session, thread, running, scope, request }: Props) {
  const [state, setState] = useState<Op["result"]>();
  const [pending, setPending] = useState(true);
  const control = useRef<HTMLButtonElement>(null);
  const retry = useRef<HTMLButtonElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const skip = useRef<HTMLInputElement>(null);
  const owner = JSON.stringify([bot, thread ? session : null]);
  const [remembered, setRemembered] = useState(false);
  const title = useId();
  const description = useId();
  const busy = useRef(false);
  const reread = useRef(false);
  const local = !phonePage() && !bot.includes(":");
  const refresh = useCallback(async function refresh(change?: Change, remember = false): Promise<void> {
    dialog.current?.close();
    if (!local) return;
    if (busy.current) {
      if (!change) reread.current = true;
      return;
    }
    busy.current = true;
    if (retry.current === document.activeElement) control.current?.focus();
    setPending(true);
    setState(undefined);
    // A write that outlives its composer cannot confirm a preference.
    const prior = skips.get(request)?.get(owner);
    if (change) skips.get(request)?.delete(owner);
    const forget = () => {
      if (!control.current) return;
      skips.get(request)?.delete(owner);
      setRemembered(false);
    };
    try {
      const reply = await request({ bot, session, ...(thread && { thread }), ...change }, scope);
      if (!("error" in reply) && typeof reply.yolo === "boolean" &&
          typeof reply.conversation === "string" && reply.conversation.trim() &&
          (!change || (reply.yolo === change.yolo && reply.conversation === change.conversation)) &&
          ["manual", "smart", "off"].includes(reply.profile)) {
        if (!control.current) return;
        const identity = JSON.stringify([scope, reply.conversation]);
        if (reread.current) {
          if (prior !== identity) forget();
          return;
        }
        if (change && ((remember && change.yolo) || prior === identity)) {
          const entries = skips.get(request) ?? new Map<string, string>();
          entries.set(owner, identity);
          skips.set(request, entries);
        }
        if (skips.get(request)?.get(owner) === identity) setRemembered(true);
        else forget();
        setState(reply);
      } else forget();
    } catch {
      forget();
      setState(undefined);
    } finally {
      busy.current = false;
      // A focus change invalidates the snapshot, never replay the write.
      if (reread.current) {
        reread.current = false;
        void refresh();
      } else setPending(false);
    }
  }, [bot, session, thread, scope, request, local, owner]);
  useLayoutEffect(() => {
    const modal = dialog.current;
    return () => modal?.close();
  }, [refresh, running]);
  useEffect(() => {
    const read = () => void refresh();
    const onVisibility = () => { if (document.hidden) dialog.current?.close(); else read(); };
    read();
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", read);
    return () => {
      reread.current = false;
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", read);
    };
  }, [refresh, running]);
  if (!local) return null;
  const detail = `${t("sessionYolo.policy")} ${t("sessionYolo.worker")}`;
  return <>
  <span className="session-yolo" role="status" aria-atomic="true" title={detail}>
    <button type="button" data-testid="approval-mode" aria-pressed={state?.yolo} ref={control} aria-disabled={!state || pending}
      aria-description={detail}
      onClick={() => {
        const button = control.current;
        if (!state || !button || !canActivate(button)) return;
        const saved = skips.get(request)?.get(owner);
        if (state.yolo || (remembered && saved === JSON.stringify([scope, state.conversation]))) {
          void refresh({ yolo: !state.yolo, conversation: state.conversation });
          return;
        }
        const modal = dialog.current;
        if (!modal || modal.open || pending || busy.current) return;
        try {
          if (skip.current) skip.current.checked = false;
          modal.showModal();
        } catch {
          button.focus();
          return;
        }
        // Lead can hide a still-mounted composer when switching panes.
        const check = () => { if (!canActivate(button)) modal.close(); };
        const observer = new MutationObserver(check);
        for (let el: HTMLElement | null = button; el; el = el.parentElement) {
          observer.observe(el, { attributes: true });
        }
        window.addEventListener("resize", check);
        modal.addEventListener("close", () => {
          observer.disconnect();
          window.removeEventListener("resize", check);
        }, { once: true });
      }}>
      {t("sessionYolo.name")} {pending ? "…" : !state ? t("sessionYolo.unknown") : t(state.yolo ? "sessionYolo.on" : "sessionYolo.off")}
    </button>
    {state && <span data-testid="approval-profile">
      {t("sessionYolo.profile", { mode: t(`sessionYolo.profile.${state.profile}`) })}
    </span>}
    {state && remembered && <button type="button" onClick={() => {
      skips.get(request)?.delete(owner);
      setRemembered(false);
      control.current?.focus();
    }}>{t("sessionYolo.ask")}</button>}
    {!state && !pending && <button ref={retry} type="button" aria-label={t("sessionYolo.retry")} onClick={() => {
      control.current?.focus();
      void refresh();
    }}>↻</button>}
  </span>
  <dialog ref={dialog} className="upd-dlg session-yolo-dialog" aria-labelledby={title} aria-describedby={description}
    // Keep Escape's native dialog dismissal without invoking composer or window shortcuts.
    onKeyDown={e => e.stopPropagation()}
    onClick={e => {
      if (e.target !== e.currentTarget) return;
      const box = e.currentTarget.getBoundingClientRect();
      if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) {
        e.currentTarget.close();
      }
    }}>
    <h2 className="upd-dlg-t" id={title}>{t("sessionYolo.title")}</h2>
    <div className="upd-dlg-b" id={description}>
      <p>{bot} · {t(thread ? "origin.thread" : "origin.main")}</p>
      <p>{t("sessionYolo.confirm")}</p>
      <p>{t("sessionYolo.worker")}</p>
    </div>
    <label><input ref={skip} type="checkbox" />{t("sessionYolo.skip")}</label>
    <div className="upd-dlg-f">
      <button type="button" className="upd-dlg-btn" ref={button => { if (button) button.autofocus = true; }}
        onClick={() => dialog.current?.close()}>{t("update.cancel")}</button>
      <button type="button" className="upd-dlg-btn primary" onClick={() => {
        const modal = dialog.current;
        if (!modal?.open) return;
        modal.close();
        const button = control.current;
        if (!button || !canActivate(button) || !state || state.yolo || pending || busy.current) return;
        void refresh({ yolo: true, conversation: state.conversation }, skip.current?.checked);
      }}>{t("sessionYolo.enable")}</button>
    </div>
  </dialog>
  </>;
}