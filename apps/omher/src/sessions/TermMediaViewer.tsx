// In-app terminal media hover preview and lightbox/video viewer (portal mounted once in App.tsx).
// Keeps normal terminals completely chrome-free until the person hovers or Cmd/Ctrl+clicks a media path
// or expands an inline media widget.
import { useEffect, useRef, useState, useSyncExternalStore, type WheelEvent } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { isTopDialog } from "../lib/topDialog";
import {
  closeTermMediaViewer,
  getTermMediaState,
  hideTermMediaHover,
  openTermMediaExternally,
  readTermMedia,
  subscribeTermMedia,
  type HoverMediaState,
  type LoadedTermMedia,
  type ViewerMediaState,
} from "../lib/termMedia";
import { fileSize } from "../chat/parts/mediaLines";
import "./term-media.css";

function HoverCard({ hover }: { hover: HoverMediaState }) {
  const [loaded, setLoaded] = useState<LoadedTermMedia | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    let current: LoadedTermMedia | null = null;
    setLoaded(null);
    setFailed(false);
    void readTermMedia(hover.place.pty, hover.path, hover.place.cwd).then((res) => {
      if (!alive) {
        res?.revoke();
        return;
      }
      if (!res) {
        setFailed(true);
        return;
      }
      current = res;
      setLoaded(res);
    });
    return () => {
      alive = false;
      current?.revoke();
    };
  }, [hover.place.pty, hover.place.cwd, hover.path]);

  if (failed || !loaded) return null;

  const vw = typeof window !== "undefined" ? window.innerWidth : 1200;
  const vh = typeof window !== "undefined" ? window.innerHeight : 800;
  const w = 264;
  const estH = 204;
  const left = Math.max(10, Math.min(vw - w - 10, hover.x + 12));
  const top = hover.y - estH - 12 >= 10 ? hover.y - estH - 12 : Math.min(vh - estH - 10, hover.y + 18);

  return createPortal(
    <div
      className="tm-hover"
      role="tooltip"
      data-testid="term-media-hover"
      data-kind={loaded.kind}
      style={{ left: `${left}px`, top: `${top}px` }}
    >
      <div className="tm-hover-stage">
        {loaded.kind === "video" ? (
          <video src={loaded.url} autoPlay muted loop playsInline preload="metadata" />
        ) : (
          <img src={loaded.url} alt={loaded.name} draggable={false} />
        )}
        <span className="tm-kind">{loaded.kind.toUpperCase()}</span>
      </div>
      <div className="tm-hover-meta">
        <span className="tm-hover-name">{loaded.name}</span>
        <span className="tm-hover-size">{fileSize(loaded.size)}</span>
      </div>
      <div className="tm-hover-hint">{hover.hint}</div>
    </div>,
    document.body,
  );
}

function ViewerModal({ viewer }: { viewer: ViewerMediaState }) {
  const [loaded, setLoaded] = useState<LoadedTermMedia | null>(null);
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(1);
  const box = useRef<HTMLDivElement>(null);
  const prevFocus = useRef<HTMLElement | null>(null);

  useEffect(() => {
    prevFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    box.current?.focus({ preventScroll: true });
    return () => {
      if (prevFocus.current?.isConnected) prevFocus.current.focus({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    setZoom(1);
    if (viewer.directBlob && viewer.directName && viewer.directKind) {
      setFailed(false);
      const url = URL.createObjectURL(viewer.directBlob);
      setLoaded({
        url,
        name: viewer.directName,
        kind: viewer.directKind,
        mime: viewer.directBlob.type,
        size: viewer.directSize ?? viewer.directBlob.size,
        mtimeMs: 0,
        revoke: () => URL.revokeObjectURL(url),
      });
      return () => URL.revokeObjectURL(url);
    }
    if (!viewer.place || !viewer.path) return;
    let alive = true;
    let current: LoadedTermMedia | null = null;
    setLoaded(null);
    setFailed(false);
    void readTermMedia(viewer.place.pty, viewer.path, viewer.place.cwd).then((res) => {
      if (!alive) {
        res?.revoke();
        return;
      }
      if (!res) {
        setFailed(true);
        return;
      }
      current = res;
      setLoaded(res);
    });
    return () => {
      alive = false;
      current?.revoke();
    };
  }, [viewer]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!isTopDialog(box.current)) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        closeTermMediaViewer();
        return;
      }
      if (e.key === "Tab" && box.current) {
        const focusables = [...box.current.querySelectorAll<HTMLElement>("button, video, [tabindex]:not([tabindex='-1'])")].filter((el) => !el.hasAttribute("disabled"));
        if (focusables.length) {
          const idx = focusables.indexOf(document.activeElement as HTMLElement);
          const next = e.shiftKey ? (idx <= 0 ? focusables.length - 1 : idx - 1) : (idx + 1) % focusables.length;
          e.preventDefault();
          focusables[next]?.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);

  const onWheel = (e: WheelEvent) => {
    if (!loaded || loaded.kind === "video") return;
    setZoom((z) => Math.min(4, Math.max(1, z * (e.deltaY < 0 ? 1.12 : 1 / 1.12))));
  };

  const title = loaded?.name ?? viewer.directName ?? viewer.path?.split(/[/\\]/).pop() ?? "";

  return createPortal(
    <div
      ref={box}
      className="tm-viewer-bg"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      tabIndex={-1}
      data-testid="term-media-viewer"
      onClick={(e) => {
        if (e.target === e.currentTarget) closeTermMediaViewer();
      }}
      onWheel={onWheel}
    >
      <div className="tm-viewer">
        <div className="tm-viewer-bar">
          <span className="tm-viewer-name" title={viewer.path ?? title}>
            {title}
          </span>
          {loaded && <span className="tm-viewer-badge">{loaded.kind.toUpperCase()}</span>}
          {loaded && loaded.size > 0 && <span className="tm-viewer-size">{fileSize(loaded.size)}</span>}
          {loaded && loaded.kind !== "video" && zoom > 1.01 && (
            <button type="button" className="tm-viewer-btn" onClick={() => setZoom(1)}>
              {Math.round(zoom * 100)}%
            </button>
          )}
          <span className="tm-viewer-sp" />
          {viewer.place && viewer.path && (
            <button
              type="button"
              className="tm-viewer-btn"
              data-testid="term-media-open-ext"
              onClick={() => {
                if (viewer.place && viewer.path) void openTermMediaExternally(viewer.place, viewer.path).catch(() => undefined);
              }}
            >
              {t("tmedia.openExt")}
            </button>
          )}
          <button type="button" className="tm-viewer-btn" data-testid="term-media-close" onClick={closeTermMediaViewer}>
            {t("tmedia.close")}
          </button>
        </div>
        <div className="tm-viewer-stage">
          {failed ? (
            <div className="tm-viewer-msg" data-testid="term-media-error">
              {t("tmedia.failed")}
            </div>
          ) : !loaded ? (
            <div className="tm-viewer-msg">{t("md.loading")}</div>
          ) : loaded.kind === "video" ? (
            <video className="tm-viewer-video" data-testid="term-media-video" src={loaded.url} controls autoPlay loop playsInline />
          ) : (
            <img
              className="tm-viewer-img"
              data-testid="term-media-image"
              src={loaded.url}
              alt={loaded.name}
              style={{ transform: `scale(${zoom})` }}
              onDoubleClick={() => setZoom((z) => (z > 1.05 ? 1 : 2))}
              draggable={false}
            />
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}

/** Mounted once in App.tsx: shows hover media previews and the in-app terminal media viewer. */
export function TermMediaHost() {
  const { hover, viewer } = useSyncExternalStore(subscribeTermMedia, getTermMediaState, getTermMediaState);
  useEffect(() => {
    const clear = () => hideTermMediaHover();
    const onVis = () => {
      if (document.hidden) hideTermMediaHover();
    };
    window.addEventListener("blur", clear);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.removeEventListener("blur", clear);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, []);
  return (
    <>
      {hover && !viewer && <HoverCard hover={hover} />}
      {viewer && <ViewerModal viewer={viewer} />}
    </>
  );
}
