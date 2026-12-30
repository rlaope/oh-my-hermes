import { useEffect, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { t } from "../../i18n";
import { MAX_REPLY_EXCERPT } from "../../lib/protocol";
import { getStore } from "../../state/store";
import "./selectionQuote.css";

function answerText(node: Node): Element | null {
  const element = node instanceof Element ? node : node.parentElement;
  return element?.closest("button, [role=button]") ? null : element?.closest("[data-quotable-answer]") ?? null;
}

function readQuote(timeline: HTMLDivElement) {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || selection.rangeCount !== 1) return;
  const range = selection.getRangeAt(0);
  const answer = answerText(range.startContainer);
  if (!answer || !timeline.contains(answer) || answer !== answerText(range.endContainer)) return;
  const text = selection.toString().trim();
  const stamp = answer.getAttribute("data-quotable-answer");
  const id = answer.closest("[data-answer]")?.getAttribute("data-answer");
  if (!text || text.length > MAX_REPLY_EXCERPT || !stamp || !id) return;
  const box = range.getBoundingClientRect();
  const view = timeline.getBoundingClientRect();
  if (!box.width || box.bottom <= view.top || box.top >= view.bottom || box.right <= view.left || box.left >= view.right) return;
  const above = box.top - 40 >= Math.max(0, view.top);
  const lower = Math.min(box.bottom + 6, view.bottom - 34);
  return { text, id, stamp, above, x: (Math.max(box.left, view.left) + Math.min(box.right, view.right)) / 2, y: above ? box.top - 6 : Math.max(view.top, lower) };
}

/** One selection listener per eligible timeline, not one per answer. Staging an excerpt never sends. */
export function SelectionQuote({ bot, timeline }: { bot: string; timeline: RefObject<HTMLDivElement | null> }) {
  const [quote, setQuote] = useState<ReturnType<typeof readQuote>>();
  useEffect(() => {
    const el = timeline.current;
    if (!el) return;
    const update = () => setQuote(readQuote(el));
    update();
    document.addEventListener("selectionchange", update);
    el.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    return () => {
      document.removeEventListener("selectionchange", update);
      el.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
    };
  }, [timeline]);
  if (!quote) return null;
  return createPortal(
    <button
      type="button"
      className="selection-quote"
      style={{ left: `clamp(min(5rem, 50vw), ${quote.x}px, max(50vw, calc(100vw - 5rem)))`, top: quote.y, translate: quote.above ? "-50% -100%" : "-50% 0" }}
      onPointerDown={e => { if (e.button === 0) e.preventDefault(); }}
      onKeyDown={e => {
        if (e.key !== "Escape") return;
        e.stopPropagation();
        window.getSelection()?.removeAllRanges();
        timeline.current?.focus({ preventScroll: true });
        setQuote(undefined);
      }}
      onClick={() => {
        const el = timeline.current;
        const current = el && readQuote(el);
        if (!current || current.id !== quote.id || current.stamp !== quote.stamp || current.text !== quote.text) return;
        window.getSelection()?.removeAllRanges();
        setQuote(undefined);
        getStore().dispatch({ type: "target.set", bot, target: { id: current.id, stamp: current.stamp, request: crypto.randomUUID(), excerpt: current.text } });
      }}
    >{t("mr.quoteSelection")}</button>,
    document.body,
  );
}
