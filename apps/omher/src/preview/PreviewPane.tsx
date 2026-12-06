// Opt-in split Built-in Preview Browser + Design Mode element picker.
// Rendered only when `Settings > Terminal > Built-in preview & Design Mode` (`term.preview`) is enabled and the user
// clicked a local dev-server port chip.
import { useCallback, useEffect, useRef, useState, type FormEvent, type PointerEvent } from "react";
import "./preview.css";
import { t } from "../i18n";
import { openExternal } from "../lib/openExternal";
import { CloseIcon } from "../ui";
import { attachDesignElement } from "./attachedElements";
import { formatDesignPickContext, parseDesignPick, summarizeElement, validatePreviewUrl, type DesignPickPayload } from "./designPick";
import { buildPreviewFrameUrl, startPreviewProxy, stopPreviewProxy } from "./proxy";
import { closePreview, navigatePreview, type PreviewTarget } from "./state";

const MIN_WIDTH = 320;
const DEFAULT_WIDTH = 480;

const ReloadIcon = () => (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M21 12a9 9 0 1 1-2.64-6.36" />
    <path d="M21 3v6h-6" />
  </svg>
);

const DesignIcon = () => (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="m4 4 7.07 17 2.51-7.39L21 11.07z" />
    <path d="M13 13 20 20" />
  </svg>
);

const ExternalIcon = () => (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M15 3h6v6" />
    <path d="M10 14 21 3" />
    <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
  </svg>
);

export function PreviewPane({ target }: { target: PreviewTarget }) {
  const paneRef = useRef<HTMLElement>(null);
  const frameRef = useRef<HTMLIFrameElement>(null);

  const [proxyUrl, setProxyUrl] = useState<string | null>(null);
  const [proxyErr, setProxyErr] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [urlInput, setUrlInput] = useState(`http://localhost:${target.port}${target.path}`);
  const [urlErr, setUrlErr] = useState(false);

  const [designMode, setDesignMode] = useState(false);
  const designRef = useRef(designMode);
  designRef.current = designMode;

  const [picked, setPicked] = useState<DesignPickPayload | null>(null);
  const [feedback, setFeedback] = useState<"sent" | "copied" | "noChat" | null>(null);
  const [width, setWidth] = useState(DEFAULT_WIDTH);
  const [dragging, setDragging] = useState(false);
  const resizeCleanupRef = useRef<(() => void) | null>(null);

  const displayUrl = `http://localhost:${target.port}${target.path}`;
  const frame = proxyUrl ? buildPreviewFrameUrl(proxyUrl, target.path) : null;
  const frameSrc = frame?.src ?? null;
  const proxyOrigin = frame?.origin ?? null;

  useEffect(() => {
    setUrlInput(`http://localhost:${target.port}${target.path}`);
    setUrlErr(false);
  }, [target.port, target.path]);

  // Clean up any in-progress pointer resize listeners on unmount.
  useEffect(() => {
    return () => {
      resizeCleanupRef.current?.();
    };
  }, []);

  // Start (or reuse) the localhost-only reverse proxy whenever the target port changes.
  useEffect(() => {
    let alive = true;
    setProxyUrl(null);
    setProxyErr(null);
    setPicked(null);
    void startPreviewProxy(target.port).then(
      (url) => {
        if (alive) {
          setProxyUrl(url);
        } else {
          void stopPreviewProxy(target.port).catch(() => {});
        }
      },
      (err) => {
        if (alive) setProxyErr(err instanceof Error ? err.message : String(err));
      },
    );
    return () => {
      alive = false;
    };
  }, [target.port]);

  const postDesignMode = useCallback(
    (enabled: boolean) => {
      if (!proxyOrigin) return;
      try {
        frameRef.current?.contentWindow?.postMessage({ type: "omher-design-mode", enabled }, proxyOrigin);
      } catch {
        /* cross-origin fallback ignored */
      }
    },
    [proxyOrigin],
  );

  useEffect(() => {
    postDesignMode(designMode);
  }, [designMode, postDesignMode]);

  // Listen for Design Mode bridge messages originating strictly from our preview iframe and its exact proxy origin.
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      const win = frameRef.current?.contentWindow;
      if (!win || e.source !== win) return;
      if (!proxyOrigin || e.origin !== proxyOrigin) return;
      const data = e.data as { type?: unknown; payload?: unknown } | null;
      if (!data || typeof data !== "object") return;
      if (data.type === "omher-design-ready") {
        postDesignMode(designRef.current);
        return;
      }
      if (data.type === "omher-design-pick") {
        const parsed = parseDesignPick(data.payload);
        if (parsed) {
          setPicked(parsed);
          const ok = attachDesignElement(parsed);
          setFeedback(ok ? "sent" : "noChat");
        }
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [postDesignMode, proxyOrigin]);

  // Clear temporary feedback label.
  useEffect(() => {
    if (!feedback) return;
    const timer = setTimeout(() => setFeedback(null), 1800);
    return () => clearTimeout(timer);
  }, [feedback]);

  const onSubmitUrl = (e: FormEvent) => {
    e.preventDefault();
    const parsed = validatePreviewUrl(urlInput, target.port);
    if (!parsed) {
      setUrlErr(true);
      return;
    }
    setUrlErr(false);
    setUrlInput(parsed.displayUrl);
    if (parsed.port === target.port && parsed.path === target.path) {
      setReloadNonce((n) => n + 1);
    } else {
      navigatePreview(parsed.port, parsed.path);
    }
  };

  const onSendToChat = () => {
    if (!picked) return;
    const ok = attachDesignElement(picked);
    setFeedback(ok ? "sent" : "noChat");
  };

  const onCopyContext = async () => {
    if (!picked) return;
    try {
      await navigator.clipboard.writeText(formatDesignPickContext(picked));
      setFeedback("copied");
    } catch {
      /* clipboard unavailable */
    }
  };

  const onResizeDown = (e: PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    resizeCleanupRef.current?.();
    const startX = e.clientX;
    const startW = paneRef.current?.getBoundingClientRect().width ?? width;
    const parentW = paneRef.current?.parentElement?.getBoundingClientRect().width ?? 1200;
    const maxW = Math.max(MIN_WIDTH, Math.round(parentW * 0.72));
    setDragging(true);
    const onMove = (ev: globalThis.PointerEvent) => {
      const next = Math.max(MIN_WIDTH, Math.min(maxW, Math.round(startW + (startX - ev.clientX))));
      setWidth(next);
    };
    const cleanup = () => {
      setDragging(false);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", cleanup);
      window.removeEventListener("pointercancel", cleanup);
      if (resizeCleanupRef.current === cleanup) {
        resizeCleanupRef.current = null;
      }
    };
    resizeCleanupRef.current = cleanup;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", cleanup);
    window.addEventListener("pointercancel", cleanup);
  };

  return (
    <section
      ref={paneRef}
      className={`pv-pane${dragging ? " dragging" : ""}`}
      style={{ width }}
      aria-label={t("preview.title")}
      data-testid="preview-pane"
      data-port={target.port}
    >
      <div className={`pv-resizer${dragging ? " on" : ""}`} onPointerDown={onResizeDown} aria-hidden="true" />
      <header className="pv-head">
        <button
          type="button"
          className="pv-btn"
          title={t("preview.reload")}
          aria-label={t("preview.reload")}
          onClick={() => setReloadNonce((n) => n + 1)}
          data-testid="preview-reload"
        >
          <ReloadIcon />
        </button>
        <form className="pv-url-form" onSubmit={onSubmitUrl}>
          <input
            type="text"
            className="pv-url"
            value={urlInput}
            onChange={(e) => {
              setUrlInput(e.target.value);
              if (urlErr) setUrlErr(false);
            }}
            aria-label={t("preview.urlLabel")}
            spellCheck={false}
            autoCapitalize="off"
            autoCorrect="off"
            data-testid="preview-url"
          />
        </form>
        <button
          type="button"
          className={`pv-btn design${designMode ? " on" : ""}`}
          aria-pressed={designMode}
          title={t("preview.designModeTip")}
          onClick={() => setDesignMode((v) => !v)}
          data-testid="preview-design-toggle"
        >
          <DesignIcon />
          <span>{t("preview.designMode")}</span>
        </button>
        <button
          type="button"
          className="pv-btn"
          title={t("preview.openExternal")}
          aria-label={t("preview.openExternal")}
          onClick={() => void openExternal(displayUrl)}
          data-testid="preview-open-external"
        >
          <ExternalIcon />
        </button>
        <button
          type="button"
          className="pv-btn"
          title={t("preview.close")}
          aria-label={t("preview.close")}
          onClick={closePreview}
          data-testid="preview-close"
        >
          <CloseIcon />
        </button>
      </header>

      {urlErr && (
        <div className="pv-warn" role="alert" data-testid="preview-url-error">
          {t("preview.invalidUrl")}
        </div>
      )}

      {designMode && !picked && (
        <div className="pv-hint" role="status" data-testid="preview-design-hint">
          <span className="pv-dot" aria-hidden="true" />
          <span>{t("preview.designActive")}</span>
        </div>
      )}

      {picked && (
        <div className="pv-pick" role="region" aria-label={t("preview.pickedLabel")} data-testid="preview-pick-bar">
          <div className="pv-pick-top">
            <span className="pv-pick-tag" title={picked.selector} data-testid="preview-pick-tag">
              &lt;{summarizeElement(picked)}&gt;
            </span>
            <span className="pv-pick-meta" title={picked.selector}>
              {picked.rect ? `${picked.rect.width}×${picked.rect.height}` : picked.selector}
            </span>
            <button
              type="button"
              className="pv-btn"
              title={t("preview.dismissPick")}
              aria-label={t("preview.dismissPick")}
              onClick={() => setPicked(null)}
              data-testid="preview-pick-clear"
            >
              <CloseIcon />
            </button>
          </div>
          {(picked.sourceHint || picked.selector) && (
            <div className="pv-pick-src" title={picked.sourceHint || picked.selector} data-testid="preview-pick-source">
              {picked.sourceHint ? `${picked.sourceHint} · ${picked.selector}` : picked.selector}
            </div>
          )}
          <div className="pv-pick-actions">
            <button type="button" className="pv-act primary" onClick={onSendToChat} data-testid="preview-send-chat">
              {t("preview.sendToChat")}
            </button>
            <button type="button" className="pv-act" onClick={() => void onCopyContext()} data-testid="preview-copy-context">
              {t("preview.copyContext")}
            </button>
            {feedback && (
              <span className={`pv-pick-note${feedback === "noChat" ? " err" : ""}`} role="status" data-testid="preview-feedback">
                {t(feedback === "sent" ? "preview.sentToChat" : feedback === "copied" ? "preview.copied" : "preview.noActiveChat")}
              </span>
            )}
          </div>
        </div>
      )}

      <div className={`pv-frame-wrap${!frameSrc || proxyErr ? " empty" : ""}`}>
        {proxyErr ? (
          <div className="pv-status err" role="alert" data-testid="preview-error">
            {t("preview.error", { error: proxyErr })}
          </div>
        ) : !frameSrc ? (
          <div className="pv-status" role="status" data-testid="preview-loading">
            {t("preview.starting")}
          </div>
        ) : (
          <iframe
            key={`${target.port}:${reloadNonce}`}
            ref={frameRef}
            className="pv-frame"
            src={frameSrc}
            title={t("preview.frameTitle", { port: target.port })}
            onLoad={() => postDesignMode(designRef.current)}
            data-testid="preview-iframe"
          />
        )}
      </div>
    </section>
  );
}
