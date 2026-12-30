import { useEffect, useRef, useState } from "react";
import { t } from "../../i18n";
import type { GenuiTaskCard } from "../../lib/protocol";
import { getStore, useBridgeConnection } from "../../state/store";
import "./genui.css";

const directive = /^::genui\{id="([a-f0-9]{16})"\}$/;
type ParagraphNode = {
  type: string;
  children?: Array<{ type: string }>;
  position?: { start: { offset?: number }; end: { offset?: number } };
  data?: { hProperties?: Record<string, unknown> };
};

/** Only standalone, top-level directives. Code, quotes and explanatory prose stay Markdown. */
export function remarkGenui() {
  return (tree: { children: ParagraphNode[] }, file: { value: unknown }) => {
    const source = String(file.value);
    for (const node of tree.children) {
      if (node.type !== "paragraph" || node.children?.length !== 1 || node.children[0].type !== "text") continue;
      const start = node.position?.start.offset;
      const end = node.position?.end.offset;
      const key = start !== undefined && end !== undefined ? directive.exec(source.slice(start, end))?.[1] : undefined;
      if (key) node.data = { ...node.data, hProperties: { "data-genui-key": key } };
    }
  };
}

export function GenuiCard({ bot, componentKey }: { bot: string; componentKey: string }) {
  const [card, setCard] = useState<GenuiTaskCard | null>();
  const container = useRef<HTMLDivElement>(null);
  const connection = useBridgeConnection();
  useEffect(() => {
    const el = container.current;
    // Only the first read shows a loading message. Later misses keep the last good revision.
    const unavailable = () => setCard((prior) => prior ?? null);
    if (!el || connection === null || typeof IntersectionObserver === "undefined") {
      unavailable();
      return;
    }
    let disposed = false;
    let visible = false;
    let pending = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const active = () => !disposed && visible && !document.hidden;
    const refresh = async () => {
      clearTimeout(timer);
      if (pending || !active()) return;
      pending = true;
      let delay = 5000;
      try {
        const { card: newest } = await getStore().actions.genuiComponent(bot, componentKey);
        if (disposed) return;
        if (newest) {
          setCard((prior) => !prior || newest.rev > prior.rev ? newest : prior);
          delay = 1500;
        } else {
          unavailable();
        }
      } catch {
        if (!disposed) unavailable();
      } finally {
        pending = false;
        if (active()) timer = setTimeout(refresh, delay);
      }
    };
    const observer = new IntersectionObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (!entry) return;
      visible = entry.isIntersecting;
      void refresh();
    });
    observer.observe(el);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      disposed = true;
      clearTimeout(timer);
      observer.disconnect();
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [bot, componentKey, connection]);

  return (
    <div ref={container}>
      {card ? (
        <section className="genui-task-card" data-testid="genui-task-card" data-status={card.status}>
          <div className="genui-task-heading"><strong>{card.title}</strong><span>{card.status_text || card.status}</span></div>
          {card.explanation && <p>{card.explanation}</p>}
          {card.steps.length > 0 && <ol>{card.steps.map((step, i) => (
            <li key={i}>
              {step.label}{step.state && <span> · {step.state}</span>}
              {step.detail && <div>{step.detail}</div>}
            </li>
          ))}</ol>}
        </section>
      ) : <p aria-busy={card === undefined}>{card === undefined ? t("tl.loading") : t("chat.genuiUnavailable")}</p>}
    </div>
  );
}
