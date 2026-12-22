import { useCallback, useEffect, useRef, useState } from "react";
import { t } from "../i18n";
import { PanelMaxButton } from "../elsewhere/PanelTabs";
import { ArrowLeft, CloseIcon, IconButton } from "../ui";
import { getStore } from "../state/store";
import { canOpenFiles } from "../lib/openMedia";
import { Markdown } from "../chat/parts/Markdown";
import { openLink } from "../chat/parts/LinkChip";
import { ImageTile, openFile, useMedia } from "../chat/parts/Media";
import { extOf, fileSize, mediaKind } from "../chat/parts/mediaLines";
import { FileChanges } from "./FileChanges";
import { type ChatPreview, type FileTarget, showChatPreview } from "./chatPreview";
import { mountNativeWeb } from "./nativeWeb";
import "./chatPreview.css";

const TEXT_LIMIT = 1024 * 1024;

function Attachment({ target }: { target: FileTarget }) {
  const [content, setContent] = useState<{ url: string; text: string } | null>(null);
  const [failed, setFailed] = useState(false);
  const kind = mediaKind(target.source);
  // Reuse the in-chat media cache. Its original path (including ~/ spelling) authorizes the read.
  const media = useMedia(target.bot, target.source, kind, 0, true);
  const url = media.state === "ready" ? media.url : null;
  useEffect(() => {
    if (!url || kind !== "file") return;
    const controller = new AbortController();
    void fetch(url, { signal: controller.signal }).then((r) => r.arrayBuffer()).then((bytes) => {
      if (controller.signal.aborted) return;
      if (bytes.byteLength > TEXT_LIMIT) throw new Error();
      const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      if (text.includes("\0")) throw new Error();
      setContent({ url, text });
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [url, kind]);
  if (media.state === "loading") return <p role="status">{t("md.loading")}</p>;
  if (media.state === "error" || (media.file.path !== target.path)) return <p role="alert">{t("md.failed")}</p>;
  if (media.file.too_big) return <p>{t("md.large")}</p>;
  if (failed) return <p>{t("md.unsupported")}</p>;
  if (!url) return media.file.size === 0 ? <pre /> : <p role="alert">{t("md.failed")}</p>;
  if (kind === "image") return <ImageTile name={target.name} url={url} />;
  if (kind === "video") return <video controls src={url} preload="metadata" onError={() => setFailed(true)} />;
  if (kind === "audio") return <audio controls src={url} onError={() => setFailed(true)} />;
  if (!content || content.url !== url) return <p role="status">{t("md.loading")}</p>;
  return /^(md|markdown|mdown|mkd)$/.test(extOf(target.name))
    ? <article className="md" data-testid="preview-markdown"><Markdown text={content.text} allowImages={false} /></article>
    : <pre className="cp-source">{content.text}</pre>;
}

function Website({ url, onNavigate }: { url: string; onNavigate: (url: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  const native = canOpenFiles();
  useEffect(() => {
    if (native && host.current) return mountNativeWeb(host.current, url, () => setFailed(true), onNavigate);
  }, [native, url, onNavigate]);
  if (failed) return <p className="cp-note" role="alert">{t("md.webFailed")}</p>;
  return native ? <div className="cp-site" ref={host} /> : (
    <>
      <iframe className="cp-site" title={url} src={url} sandbox="allow-scripts" referrerPolicy="no-referrer" />
      <small className="cp-note">{t("md.blockedFrame")}</small>
    </>
  );
}

export default function ChatPreviewPane({ target, onClose }: { target: ChatPreview; onClose: () => void }) {
  const [changesFor, setChangesFor] = useState<FileTarget | null>(null);
  const [navigation, setNavigation] = useState<{ target: ChatPreview; url: string }>();
  const [reload, setReload] = useState<{ target: ChatPreview; url: string; revision: number }>();
  const onNavigate = useCallback((url: string) => setNavigation({ target, url }), [target]);
  const current = navigation?.target === target ? navigation.url : target.kind === "web" ? target.url : "";
  const source = reload?.target === target ? reload.url : target.kind === "web" ? target.url : "";
  const changes = changesFor === target;
  const name = target.kind === "file" ? target.name : new URL(current).host;
  const label = target.kind === "file" ? t("md.external") : t("preview.openExternal");
  const back = target.kind === "web" && target.back;
  const external = () => target.kind === "file" ? openFile(target.path, false) : openLink(current);
  const paneRef = useRef<HTMLDivElement>(null);
  const closePreview = useCallback(() => {
    onClose();
    // Closing removes the current focus target, including when the guest was editing text.
    requestAnimationFrame(() => {
      if (document.activeElement === document.body && !document.querySelector('[aria-modal="true"]')) {
        document.querySelector<HTMLElement>('[data-testid="composer"]')?.focus({ preventScroll: true });
      }
    });
  }, [onClose]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector('[aria-modal="true"]') &&
        paneRef.current?.contains(document.activeElement)) closePreview();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [closePreview]);
  return (
    <div ref={paneRef} className="details-in pn-wide cp-pane" data-mode="sidebar" data-testid="chat-preview" aria-label={name}>
      <div className="details-h pn-tabs">
        <IconButton label={t("ab.back")} onClick={() => back ? showChatPreview(back) : getStore().actions.setPanelTab(getStore().getState().ui.panelTab)}>
          <ArrowLeft />
        </IconButton>
        <strong className="cp-name" title={target.kind === "file" ? target.path : current}>{name}</strong>
        {target.kind === "web" && <IconButton label={t("preview.reload")} onClick={() => setReload({ target, url: current, revision: (reload?.revision ?? 0) + 1 })}>
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M20 5v6h-6M20 11a8 8 0 1 0-2 7"/></svg>
        </IconButton>}
        <IconButton label={label} onClick={() => void external()}>
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M14 4h6v6m0-6L10 14m0-9H5v14h14v-5"/></svg>
        </IconButton>
        <PanelMaxButton />
        <IconButton label={t("pn.close")} onClick={closePreview}><CloseIcon /></IconButton>
      </div>
      {target.kind === "web" ? <Website key={(reload?.revision ?? 0) + source} url={source} onNavigate={onNavigate} /> : (
        <>
          <div className="cp-tools">
            <button type="button" aria-pressed={!changes} onClick={() => setChangesFor(null)}>{t("md.preview")}</button>
            <button type="button" data-testid="preview-changes" aria-pressed={changes} onClick={() => setChangesFor(target)}>{t("md.changes")}</button>
            <span>{fileSize(target.size)}</span>
          </div>
          <div className="pn-scroll cp-body" key={target.source + changes}>
            {changes ? <FileChanges bot={target.bot} path={target.path} />
              : target.tooBig || (mediaKind(target.source) === "file" && target.size > TEXT_LIMIT) ? <p>{t("md.large")}</p>
              : <Attachment target={target} />}
          </div>
        </>
      )}
    </div>
  );
}
