import { useEffect, useRef, useState, type ReactNode, type MouseEvent, type WheelEvent } from "react";
import { createPortal } from "react-dom";
import type { MediaFile } from "../../lib/protocol";
import { canOpenFiles, openMedia, revealLabel } from "../../lib/openMedia";
import { getStore, useStore } from "../../state/store";
import { PanelIcon, IconButton } from "../../ui";
import { CopyButton } from "./Copy";
import { fileName, fileSize, mediaKind, type MediaKind } from "./mediaLines";
import "./media.css";
import { t } from "../../i18n";
import { remoteOnly } from "../../app/remote";
import { showChatPreview, type FileTarget } from "../../preview/chatPreview";
import { isTopDialog } from "../../lib/topDialog";

type Loaded =
  | { state: "loading" }
  | { state: "error" }
  | { state: "ready"; file: MediaFile; url: string | null };

type Read = (bot: string, path: string, info?: boolean) => Promise<MediaFile>;
type Got = { file: MediaFile; url: string | null };

/** Files already read, by bot + path + info: a tile that mounts again (the chat re-opened, a thread switched, a long
 *  history scrolled) shows its picture at once instead of asking the bridge for the bytes again. The newest
 *  MEDIA_KEEP stay; an older one's blob URL is dropped. A failed read is not kept, so Retry reads again. */
const MEDIA_KEEP = 48;
const pending = new Map<string, Promise<Got>>();
const done = new Map<string, Got>();
const shown = new Map<string, number>(); // tiles on screen per key: their blob URL is never dropped under them
const keyOf = (bot: string, path: string, info: boolean) => `${bot}\u0000${path}\u0000${info ? 1 : 0}`;

export function loadMedia(read: Read, bot: string, path: string, info: boolean): Promise<Got> {
  const key = keyOf(bot, path, info);
  const hit = done.get(key);
  if (hit) {
    done.delete(key); // newest last
    done.set(key, hit);
    return Promise.resolve(hit);
  }
  const inflight = pending.get(key);
  if (inflight) return inflight; // two tiles of the same file (a grid, the chat and a thread) share one read
  const p = read(bot, path, info)
    .then(async (file): Promise<Got> => {
      let url: string | null = null;
      if (file.data_base64 && !file.too_big) {
        const blob = await (await fetch(`data:${file.mime};base64,${file.data_base64}`)).blob();
        url = URL.createObjectURL(blob);
      }
      const got = { file: { ...file, data_base64: undefined }, url };
      done.set(key, got);
      trimMedia();
      return got;
    })
    .finally(() => pending.delete(key));
  pending.set(key, p);
  return p;
}

function trimMedia(): void {
  for (const [old, v] of done) {
    if (done.size <= MEDIA_KEEP) break;
    if (shown.get(old)) continue;
    done.delete(old);
    if (v.url) URL.revokeObjectURL(v.url);
  }
}

/** A tile showing the file (`on`) or gone: a file nobody shows can be dropped once more than MEDIA_KEEP are kept. */
export function showMedia(bot: string, path: string, info: boolean, on: boolean): void {
  const key = keyOf(bot, path, info);
  const n = (shown.get(key) ?? 0) + (on ? 1 : -1);
  if (n > 0) shown.set(key, n);
  else shown.delete(key);
  if (!on) trimMedia();
}

/** A file already read, or nothing (the first frame of a tile that mounts again). */
export const loadedMedia = (bot: string, path: string, info: boolean): Got | undefined => done.get(keyOf(bot, path, info));

/** For tests: forget every file read. */
export function forgetMedia(): void {
  for (const v of done.values()) if (v.url) URL.revokeObjectURL(v.url);
  done.clear();
  pending.clear();
  shown.clear();
}

/** Reads one file through `media.read` (once: see loadMedia): bytes as a blob URL for images, video and audio; name
 *  and size only for a file card. A new `nonce` (the error row's Retry) reads it again. */
export function useMedia(bot: string, path: string, kind: MediaKind, nonce = 0, full = false): Loaded {
  const { readMedia } = useStore();
  const info = !full && kind === "file";
  const [loaded, setLoaded] = useState<Loaded>(() => {
    const got = loadedMedia(bot, path, info);
    return got ? { state: "ready", ...got } : { state: "loading" };
  });
  useEffect(() => {
    showMedia(bot, path, info, true);
    return () => showMedia(bot, path, info, false);
  }, [bot, path, info]);
  useEffect(() => {
    let alive = true;
    const got = loadedMedia(bot, path, info);
    if (got) {
      setLoaded((l) => (l.state === "ready" && l.url === got.url && l.file === got.file ? l : { state: "ready", ...got }));
      return;
    }
    setLoaded({ state: "loading" });
    loadMedia(readMedia, bot, path, info)
      .then((g) => alive && setLoaded({ state: "ready", ...g }))
      .catch(() => alive && setLoaded({ state: "error" }));
    return () => {
      alive = false;
    };
  }, [bot, path, info, readMedia, nonce]);
  return loaded;
}

/** How a set of files lays out: one picture keeps its own shape (up to 420px); two or more pictures go in a
 *  grid of at most 2 per row. A video, an audio player and a file row always take a whole row. */
export const gridOf = (kinds: MediaKind[]) => (kinds.filter((k) => k === "image").length > 1 ? 2 : 1);

/** Files the bot sent (`MEDIA:` lines), shown under its answer in order, in the bubble's column. */
export function MediaList({ bot, paths }: { bot: string; paths: string[] }) {
  return (
    <div className="media" data-testid="media" data-grid={gridOf(paths.map(mediaKind))}>
      {paths.map((p, i) => (
        <MediaItem key={`${i}:${p}`} bot={bot} path={p} />
      ))}
    </div>
  );
}

function MediaItem({ bot, path }: { bot: string; path: string }) {
  const kind = mediaKind(path);
  const [nonce, setNonce] = useState(0);
  const m = useMedia(bot, path, kind, nonce);
  if (m.state === "loading") return <div className={`media-skel media-skel-${kind}`} data-testid="media-loading" aria-label={t("md.loading")} />;
  if (m.state === "error")
    return (
      <div className="media-err" data-testid="media-error" title={path}>
        {t("md.failed")} <span>· {fileName(path)}</span>
        <button type="button" className="media-retry" data-testid="media-retry" onClick={() => setNonce((n) => n + 1)}>
          {t("md.retry")}
        </button>
      </div>
    );
  const { file, url } = m;
  const target: FileTarget | undefined = file.remote || remoteOnly() ? undefined :
    { kind: "file", bot, source: path, path: file.path, name: file.name, size: file.size, tooBig: !!file.too_big };
  if (url && kind === "image") return <WithActions target={target} file={file} kind="image"><ImageTile url={url} name={file.name} /></WithActions>;
  if (url && kind === "video")
    return (
      <WithActions target={target} file={file} kind="video">
        <video className="media-video" data-testid="media-video" src={url} controls preload="metadata" />
      </WithActions>
    );
  if (url && kind === "audio") return <audio className="media-audio" data-testid="media-audio" src={url} controls />;
  return <FileCard file={file} target={target} />;
}

/** A picture the person sent, read back from Hermes' copy (a chat read again, a reload): its bytes come through
 *  `media.read` as a bot's picture's do (useMedia). One the bridge does not serve (gone, moved, refused) is a quiet
 *  chip with its name: never an error line or a toast. */
export function SavedPicture({ bot, path, name }: { bot: string; path: string; name: string }) {
  const m = useMedia(bot, path, "image");
  if (m.state === "loading") return <div className="media-skel media-skel-image" data-testid="media-loading" aria-label={t("md.loading")} />;
  if (m.state === "ready" && m.url) return <ImageTile url={m.url} name={name} />;
  return <MissingPicture name={name} />;
}

/** A picture this page cannot show any more: its name only, quiet. */
export function MissingPicture({ name }: { name: string }) {
  return (
    <div className="media-file" data-testid="sent-missing" title={t("md.failed")}>
      <FileIcon />
      <span className="media-name" data-testid="media-file-name">
        {name}
      </span>
    </div>
  );
}

/** Open a file the bot sent (or show it in Finder / Explorer); a refusal shows on the app's error line. */
export async function openFile(path: string, reveal: boolean): Promise<void> {
  try {
    await openMedia(path, reveal);
  } catch (e) {
    getStore().dispatch({ type: "error", message: t("md.openFailed", { error: (e as { message?: string })?.message || String(e) }) });
  }
}

/** Whether a picture or video the bot sent gets its actions row: in the desktop app, for a file on this computer. */
export const showsActions = (file: MediaFile, desktop: boolean = canOpenFiles()): boolean => desktop && !file.remote && !remoteOnly();

/** A plain click stays in the current chat. A modified click uses the original desktop action. */
export function viewFile(e: MouseEvent, path: string, target?: FileTarget) {
  if (!e.metaKey && !e.ctrlKey && target && getStore().getState().ui.view === "chat") {
    showChatPreview(target);
    return;
  }
  void openFile(path, false);
}

function FileActs({ path, reveal, copy, target }: { path: string; reveal: boolean; copy?: boolean; target?: FileTarget }) {
  return (
    <span className="media-acts">
      <IconButton label={t("md.open")} data-testid="media-open" onClick={(e) => viewFile(e, path, target)}>
        <PanelIcon size={16} />
      </IconButton>
      {reveal && (
        <IconButton label={revealLabel()} data-testid="media-reveal" onClick={() => void openFile(path, true)}>
          <svg width="16" height="16" viewBox="0 0 24 24" stroke="currentColor" fill="none" strokeWidth="1.7" aria-hidden="true">
            <path d="M3 7V5a1 1 0 0 1 1-1h6l2 3h8a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Zm0 3h18" />
          </svg>
        </IconButton>
      )}
      {copy && <CopyButton className="media-copy" testId="media-copy" text={() => path} />}
    </span>
  );
}

/** The row under a picture or a video the bot sent: its name and size. Open, Show in Finder and Copy path show over
 *  the picture's top right corner while the pointer is on it (or a button has keyboard focus), so a few pictures in a
 *  row read as pictures, not as rows of buttons. */
export function MediaActions({ file, target }: { file: MediaFile; target?: FileTarget }) {
  return (
    <div className="media-meta" data-testid="media-actions" title={file.path}>
      <button type="button" className="media-name media-view" data-testid="media-file-name" onClick={(e) => viewFile(e, file.path, target)}>
        {file.name}
      </button>
      <span className="media-size" data-testid="media-file-size">
        {fileSize(file.size)}
      </span>
      <FileActs target={target} path={file.path} reveal copy />
    </div>
  );
}

/** A tile with its actions row under it, one grid cell wide (the tile alone where there are no actions). */
export function WithActions({ file, kind, children, target, desktop = canOpenFiles() }: { file: MediaFile; target?: FileTarget; kind: "image" | "video"; children: ReactNode; desktop?: boolean }) {
  if (!showsActions(file, desktop)) {
    if (kind !== "video" || !target) return <>{children}</>;
    return (
      <div className="media-box media-box-video">
        {children}
        <button type="button" className="media-view media-meta" data-testid="media-video-view" onClick={(e) => viewFile(e, file.path, target)}>
          <PanelIcon /><span className="media-name">{file.name}</span>
        </button>
      </div>
    );
  }
  return (
    <div className={`media-box media-box-${kind}`} data-testid="media-box">
      {children}
      <MediaActions file={file} target={target} />
    </div>
  );
}

export function ImageTile({ url, name }: { url: string; name: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="media-img" data-testid="media-image" onClick={() => setOpen(true)} aria-label={t("md.openOf", { name })}>
        <img src={url} alt={name} draggable={false} />
      </button>
      {open && <Lightbox url={url} name={name} onClose={() => setOpen(false)} />}
    </>
  );
}

/** The full-size image over the page: a click or Escape closes it, the wheel zooms. A step screenshot (rule 53) opens
 *  it too. */
export function Lightbox({ url, name, onClose }: { url: string; name: string; onClose: () => void }) {
  const [zoom, setZoom] = useState(1);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // a dialog opened over the image (Report a problem from the menu) takes its own Esc
      if (e.key === "Escape" && isTopDialog(box.current)) {
        e.stopImmediatePropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  const onWheel = (e: WheelEvent) => setZoom((z) => Math.min(4, Math.max(1, z * (e.deltaY < 0 ? 1.1 : 1 / 1.1))));
  // On <body>: the thread is masked and scrolls, which would clip a fixed overlay inside it.
  return createPortal(
    <div ref={box} className="media-lightbox" data-testid="lightbox" role="dialog" aria-modal="true" aria-label={name} onClick={onClose} onWheel={onWheel}>
      <img src={url} alt={name} style={{ transform: `scale(${zoom})` }} draggable={false} />
    </div>,
    document.body,
  );
}

const FileIcon = () => (
  <svg className="media-ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
    <path d="M14 3v5h5" />
  </svg>
);

/** One compact row for a file that is not a picture: icon, name, size, then its actions (`children`). */
export function FileRow({ name, size, title, testId, children, target }: { target?: FileTarget; name: string; size: number; title: string; testId: string; children?: ReactNode }) {
  return (
    <div className="media-file" data-testid={testId} title={title}>
      {target ? (
        <button type="button" className="media-view media-main" onClick={(e) => viewFile(e, target.path, target)}>
          <FileIcon />
          <span className="media-name" data-testid="media-file-name">{name}</span>
          <span className="media-size" data-testid="media-file-size">{fileSize(size)}</span>
        </button>
      ) : (
        <>
          <FileIcon />
          <span className="media-name" data-testid="media-file-name">{name}</span>
          <span className="media-size" data-testid="media-file-size">{fileSize(size)}</span>
        </>
      )}
      {children}
    </div>
  );
}

function FileCard({ file, target }: { file: MediaFile; target?: FileTarget }) {
  // a file on another computer (a bot over SSH) has no path here to open: only its name and size show
  // (on a server, rule 47, every bot's file is there)
  if (file.remote || remoteOnly()) return <FileRow name={file.name} size={file.size} title={t("peer.fileThere")} testId="media-file" />;
  return (
    <FileRow target={target} name={file.name} size={file.size} title={file.path} testId="media-file">
      <FileActs target={target} path={file.path} reveal={canOpenFiles()} />
    </FileRow>
  );
}
