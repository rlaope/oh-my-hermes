// Read-only workspace file viewer: syntax-highlighted code, Markdown preview, image zoom/pan,
// audio/video playback, native PDF preview, line range quoting, and chunked download.
import { isValidElement, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { FilesReadResult } from "../lib/protocol";
import { holdImeEnter } from "../lib/ime";
import { getStore, useBridgeOpen } from "../state/store";
import { HighlightedCode, hlLang } from "../chat/parts/highlight";
import { t, type Key } from "../i18n";
import { panelTarget, type PanelSelection } from "./panelTarget";
import { useCopy } from "./useCopy";
import {
  appendQuoteToDraft,
  detectViewerKind,
  fileSelection,
  formatBytes,
  formatFileQuote,
  langForFile,
  parseCallout,
  parseLineJump,
  readChunkedFile,
  tableToCsv,
  tableToMarkdown,
  type CalloutKind,
  type LineRange,
} from "./utils";

export interface FileTarget {
  bot?: string;
  cwd?: string;
}

export interface FileViewerProps {
  owner: string;
  selection: PanelSelection;
  target: FileTarget;
  path: string;
  initialRange?: LineRange | null;
  onBack: () => void;
}

export function fileError(error: unknown): string {
  if (error && typeof error === "object" && "code" in error) {
    const code = (error as { code?: string }).code;
    if (code === "too_big") return t("files.tooBig");
    if (code === "changed") return t("files.conflict");
    if (code === "disconnected") return t("files.disconnected");
  }
  return error instanceof Error && error.message ? error.message : t("files.unavailable");
}

const CALLOUT_KEY: Record<CalloutKind, Key> = {
  note: "files.callout.note",
  tip: "files.callout.tip",
  important: "files.callout.important",
  warning: "files.callout.warning",
  caution: "files.callout.caution",
};

function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement(node)) {
    const props = node.props as { children?: ReactNode };
    return textOf(props.children);
  }
  return "";
}

function extractTableRows(tableChildren: ReactNode): string[][] {
  const rows: string[][] = [];
  const walk = (node: ReactNode) => {
    if (!node) return;
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    if (!isValidElement(node)) return;
    const props = node.props as { children?: ReactNode };
    if (node.type === "tr") {
      const cells: string[] = [];
      const collectCells = (c: ReactNode) => {
        if (!c) return;
        if (Array.isArray(c)) {
          c.forEach(collectCells);
          return;
        }
        if (isValidElement(c) && (c.type === "th" || c.type === "td")) {
          cells.push(textOf((c.props as { children?: ReactNode }).children));
        }
      };
      collectCells(props.children);
      if (cells.length > 0) rows.push(cells);
      return;
    }
    walk(props.children);
  };
  walk(tableChildren);
  return rows;
}

function MarkdownCodeBlock({ raw, lang }: { raw: string; lang?: string }) {
  const [wrap, setWrap] = useState(false);
  const { copy, result } = useCopy();
  const clean = raw.replace(/\n$/, "");
  const norm = (lang ?? "").toLowerCase();
  const isMermaid = norm === "mermaid";
  const isMath = norm === "math" || norm === "latex" || norm === "katex" || norm === "tex";
  const hl = lang ? hlLang(lang) : null;

  return (
    <div
      className={`wf-md-code${wrap ? " wrap" : ""}`}
      data-testid={isMermaid ? "md-mermaid-block" : isMath ? "md-math-block" : "md-code-block"}
    >
      <div className="wf-md-bar">
        <span>{isMermaid ? t("files.mermaidTitle") : isMath ? t("files.mathTitle") : lang ?? ""}</span>
        <div className="wf-md-bar-acts">
          <button type="button" className="wf-mini-btn" onClick={() => setWrap((v) => !v)} data-testid="md-code-wrap">
            {wrap ? t("files.wrapOff") : t("files.wrapOn")}
          </button>
          <button type="button" className="wf-mini-btn" onClick={() => void copy(clean)} data-testid="md-code-copy">
            {result?.ok && result.text === clean ? t("files.copied") : t("files.copy")}
          </button>
        </div>
      </div>
      {result?.ok === false && <div role="alert" className="wf-err">{t("files.copyFailed")}</div>}
      <pre>
        {hl && !isMermaid && !isMath ? (
          <code data-hl={hl}>
            <HighlightedCode code={clean} lang={hl} />
          </code>
        ) : (
          <code>{clean}</code>
        )}
      </pre>
    </div>
  );
}

function MarkdownTableBlock({ children }: { children: ReactNode }) {
  const { copy, result } = useCopy();
  const rows = useMemo(() => extractTableRows(children), [children]);
  const copied = (kind: "csv" | "md") =>
    result?.ok && result.text === (kind === "csv" ? tableToCsv(rows) : tableToMarkdown(rows));

  return (
    <div className="wf-md-table-wrap" data-testid="md-table-wrap">
      <div className="wf-md-bar">
        <span />
        <div className="wf-md-bar-acts">
          <button type="button" className="wf-mini-btn" onClick={() => void copy(tableToCsv(rows))} data-testid="md-copy-csv">
            {copied("csv") ? t("files.copied") : t("files.copyCsv")}
          </button>
          <button type="button" className="wf-mini-btn" onClick={() => void copy(tableToMarkdown(rows))} data-testid="md-copy-md">
            {copied("md") ? t("files.copied") : t("files.copyMd")}
          </button>
        </div>
      </div>
      {result?.ok === false && <div role="alert" className="wf-err">{t("files.copyFailed")}</div>}
      <div className="wf-md-table-scroll">
        <table>{children}</table>
      </div>
    </div>
  );
}

function ImageLightbox({ src, alt }: { src: string; alt: string }) {
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const pinchRef = useRef<{ dist: number; scale: number } | null>(null);
  const panRef = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null);
  const lastTapRef = useRef(0);

  const clampScale = (v: number) => Math.max(1, Math.min(5, v));

  const onTouchStart = (e: React.TouchEvent<HTMLDivElement>) => {
    if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      pinchRef.current = { dist: Math.hypot(dx, dy) || 1, scale };
      panRef.current = null;
    } else if (e.touches.length === 1) {
      const now = Date.now();
      if (now - lastTapRef.current < 280) {
        setScale((cur) => (cur > 1.2 ? 1 : 2.2));
        setOffset({ x: 0, y: 0 });
      }
      lastTapRef.current = now;
      if (scale > 1) {
        panRef.current = {
          x: e.touches[0].clientX,
          y: e.touches[0].clientY,
          ox: offset.x,
          oy: offset.y,
        };
      }
    }
  };

  const onTouchMove = (e: React.TouchEvent<HTMLDivElement>) => {
    if (e.touches.length === 2 && pinchRef.current) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      const dist = Math.hypot(dx, dy) || 1;
      setScale(clampScale(pinchRef.current.scale * (dist / pinchRef.current.dist)));
    } else if (e.touches.length === 1 && panRef.current && scale > 1) {
      setOffset({
        x: panRef.current.ox + (e.touches[0].clientX - panRef.current.x),
        y: panRef.current.oy + (e.touches[0].clientY - panRef.current.y),
      });
    }
  };

  const onTouchEnd = () => {
    pinchRef.current = null;
    panRef.current = null;
  };

  return (
    <div data-testid="file-image-viewer">
      <div className="wf-toolbar">
        <button type="button" className="wf-icon-btn" onClick={() => setScale((v) => clampScale(v + 0.5))} data-testid="img-zoom-in">
          {t("files.zoomIn")}
        </button>
        <button type="button" className="wf-icon-btn" onClick={() => setScale((v) => clampScale(v - 0.5))} data-testid="img-zoom-out">
          {t("files.zoomOut")}
        </button>
        <button
          type="button"
          className="wf-icon-btn"
          onClick={() => {
            setScale(1);
            setOffset({ x: 0, y: 0 });
          }}
          data-testid="img-zoom-reset"
        >
          {t("files.zoomReset")}
        </button>
      </div>
      <div className="wf-media-stage" onTouchStart={onTouchStart} onTouchMove={onTouchMove} onTouchEnd={onTouchEnd}>
        <img
          src={src}
          alt={alt}
          className="wf-media-img"
          style={{ transform: `translate(${offset.x}px, ${offset.y}px) scale(${scale})` }}
          draggable={false}
        />
      </div>
    </div>
  );
}

export function FileViewer({ owner, selection, target, path, initialRange = null, onBack }: FileViewerProps) {
  const online = useBridgeOpen();
  const [data, setData] = useState<FilesReadResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const [wrap, setWrap] = useState(false);
  const [mdMode, setMdMode] = useState<"preview" | "source">("preview");
  const [quotedNotice, setQuotedNotice] = useState<"ok" | "full" | null>(null);
  const [range, setRange] = useState<LineRange | null>(initialRange);
  const [jumpText, setJumpText] = useState("");
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [binaryBytes, setBinaryBytes] = useState<Uint8Array | null>(null);
  const [dlPct, setDlPct] = useState<number | null>(null);
  const lineRefs = useRef<Map<number, HTMLDivElement>>(new Map());

  const fileName = path.split("/").pop() ?? path;
  const location = fileSelection(owner);
  const stillOpen = () => location?.path === path && fileSelection(owner) === location;
  const reload = () => setRefresh((n) => n + 1);

  const generation = useRef(0);
  useEffect(() => {
    if (!online) {
      setLoading(false);
      return;
    }
    const token = ++generation.current;
    const current = () => token === generation.current;
    let url: string | null = null;
    setLoading(true);
    setErr(null);
    setData(null);
    setBlobUrl(null);
    setBinaryBytes(null);
    setDlPct(null);
    const { filesRead } = getStore().actions;
    const request = { ...target, path };
    const load = async () => {
      try {
        const res = await filesRead(request);
        if (!current()) return;
        if (res.path !== path) throw new Error(t("files.conflict"));
        if (res.kind === "binary" && detectViewerKind(path, res.mime, "binary") !== "binary") {
          const full = await readChunkedFile(
            (offset, length) => {
              if (!current()) throw new Error(t("files.unavailable"));
              return filesRead({ ...request, offset, length });
            },
            res,
            (pct) => {
              if (current()) setDlPct(pct);
            },
          );
          if (!current()) return;
          setBinaryBytes(full.bytes);
          url = URL.createObjectURL(new Blob([new Uint8Array(full.bytes)], { type: full.mime }));
          setBlobUrl(url);
        }
        setData(res);
      } catch (e) {
        if (current()) setErr(fileError(e));
      } finally {
        if (current()) setLoading(false);
      }
    };
    void load();
    return () => {
      ++generation.current;
      if (url) URL.revokeObjectURL(url);
    };
  }, [online, path, target.bot, target.cwd, refresh]);

  useEffect(() => {
    if (!quotedNotice) return;
    const timer = setTimeout(() => setQuotedNotice(null), 2400);
    return () => clearTimeout(timer);
  }, [quotedNotice]);

  useEffect(() => {
    if (!range || loading) return;
    lineRefs.current.get(range.start)?.scrollIntoView?.({ block: "center" });
  }, [range, loading, mdMode]);

  const viewerKind = useMemo(() => (data ? detectViewerKind(path, data.mime, data.kind) : "code"), [data, path]);
  const lines = useMemo(() => (data?.kind === "text" ? data.text.split("\n") : []), [data]);
  const hl = useMemo(() => langForFile(path), [path]);

  const handleLineClick = (ln: number) => {
    setRange((prev) => {
      if (!prev) return { start: ln, end: ln };
      if (prev.start === ln && prev.end === ln) return null;
      return ln < prev.start ? { start: ln, end: prev.end } : { start: prev.start, end: ln };
    });
  };

  const handleJump = (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = parseLineJump(jumpText, lines.length);
    if (parsed) setRange(parsed);
  };

  const handleQuote = () => {
    if (data?.kind !== "text") return;
    const active = panelTarget(selection);
    if (active?.key !== owner || !active.draftKey || !stillOpen()) return;
    const excerpt = formatFileQuote(path, data.text, range);
    setQuotedNotice(appendQuoteToDraft(active.draftKey, excerpt) ? "ok" : "full");
  };

  const handleDownload = async () => {
    if (!data) return;
    const token = generation.current;
    try {
      let bytes: Uint8Array;
      let mime = data.mime;
      if (data.kind === "text") {
        bytes = new TextEncoder().encode(data.text);
      } else if (binaryBytes) {
        bytes = binaryBytes;
      } else {
        const full = await readChunkedFile(
          (offset, length) => {
            if (token !== generation.current) throw new Error(t("files.unavailable"));
            return getStore().actions.filesRead({ ...target, path, offset, length });
          },
          data,
          (pct) => {
            if (token === generation.current) setDlPct(pct);
          },
        );
        if (token !== generation.current) return;
        bytes = full.bytes;
        mime = full.mime;
      }
      const copy = new Uint8Array(bytes.byteLength);
      copy.set(bytes);
      const url = URL.createObjectURL(new Blob([copy], { type: mime }));
      const a = document.createElement("a");
      a.href = url;
      a.download = fileName;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      if (token === generation.current) setErr(fileError(e));
    }
  };

  return (
    <div className="wf-root" data-testid="file-viewer" data-kind={viewerKind}>
      <div className="wf-view-head">
        <button type="button" className="wf-icon-btn" onClick={onBack} data-testid="file-viewer-back">
          {t("files.back")}
        </button>
        <div className="wf-view-title">
          <div className="wf-view-name">{fileName}</div>
          <div className="wf-view-path">{target.cwd ? `${target.cwd.replace(/\/$/, "")}/${path}` : path}</div>
        </div>
        {viewerKind === "pdf" && online && !loading && !err && blobUrl && (
          <a href={blobUrl} download={fileName} className="wf-icon-btn" data-testid="pdf-download">
            {t("files.download")}
          </a>
        )}
      </div>

      {!online ? (
        <div className="wf-note" role="status">{t("files.disconnected")}</div>
      ) : loading ? (
        <div className="wf-note" role="status">{t("files.loadingFile")}</div>
      ) : err ? (
        <div className="wf-err" role="alert">
          {err}
          <button type="button" className="wf-icon-btn" onClick={reload}>{t("files.retry")}</button>
        </div>
      ) : data && (
        <>
          {data.kind === "text" ? (
            <>
              <div className="wf-toolbar">
                {viewerKind === "markdown" && (
                  <>
                    <button
                      type="button"
                      className={`wf-icon-btn${mdMode === "preview" ? " on" : ""}`}
                      onClick={() => setMdMode("preview")}
                      data-testid="file-md-preview-btn"
                    >
                      {t("files.preview")}
                    </button>
                    <button
                      type="button"
                      className={`wf-icon-btn${mdMode === "source" ? " on" : ""}`}
                      onClick={() => setMdMode("source")}
                      data-testid="file-md-source-btn"
                    >
                      {t("files.source")}
                    </button>
                  </>
                )}
                {(viewerKind === "code" || mdMode === "source") && (
                  <>
                    <button
                      type="button"
                      className={`wf-icon-btn${wrap ? " on" : ""}`}
                      onClick={() => setWrap((v) => !v)}
                      data-testid="file-code-wrap"
                    >
                      {wrap ? t("files.wrapOff") : t("files.wrapOn")}
                    </button>
                    <form onSubmit={handleJump} onKeyDown={holdImeEnter} className="wf-toolbar">
                      <input
                        type="text"
                        className="wf-jump-input"
                        value={jumpText}
                        onChange={(e) => setJumpText(e.target.value)}
                        placeholder={t("files.jumpPh")}
                        aria-label={t("files.jumpLine")}
                        data-testid="file-line-jump"
                      />
                    </form>
                  </>
                )}
                {panelTarget(selection)?.draftKey && (
                  <button type="button" className="wf-icon-btn" onClick={handleQuote} data-testid="file-quote-btn">
                    {quotedNotice === "ok" ? t("files.quoted") : t("files.quote")}
                  </button>
                )}
                <button type="button" className="wf-icon-btn" onClick={() => void handleDownload()} data-testid="file-download-btn">
                  {t("files.download")}
                </button>
                {range && (
                  <span className="wf-recent-label" data-testid="file-selected-range">
                    {t("files.lineRange", { start: range.start, end: range.end })}
                  </span>
                )}
              </div>

              {quotedNotice === "full" && <div role="alert" className="wf-err">{t("files.quoteTooLong")}</div>}
              {viewerKind === "markdown" && mdMode === "preview" ? (
                <div className="wf-md" data-testid="file-markdown-preview">
                  <ReactMarkdown
                    remarkPlugins={[[remarkGfm, { singleTilde: false }]]}
                    skipHtml
                    components={{
                      pre: ({ children }) => {
                        if (isValidElement(children)) {
                          const p = children.props as { className?: string; children?: unknown };
                          const lang = typeof p.className === "string" ? /language-(\S+)/.exec(p.className)?.[1] : undefined;
                          return <MarkdownCodeBlock raw={String(p.children ?? "")} lang={lang} />;
                        }
                        return <pre>{children}</pre>;
                      },
                      blockquote: ({ children }) => {
                        const plain = textOf(children);
                        const callout = parseCallout(plain);
                        if (callout) {
                          return (
                            <div className="wf-callout" data-kind={callout.kind} data-testid="md-callout">
                              <div className="wf-callout-title">{t(CALLOUT_KEY[callout.kind])}</div>
                              <div>{callout.rest}</div>
                            </div>
                          );
                        }
                        return <blockquote>{children}</blockquote>;
                      },
                      table: ({ children }) => <MarkdownTableBlock>{children}</MarkdownTableBlock>,
                      a: ({ href, children }) => {
                        const safe = href && /^(https?:|mailto:|#)/i.test(href) ? href : undefined;
                        return (
                          <a href={safe} target="_blank" rel="noreferrer noopener">
                            {children}
                          </a>
                        );
                      },
                    }}
                  >
                    {data.text}
                  </ReactMarkdown>
                </div>
              ) : (
                <div className={`wf-code-wrap${wrap ? " wrap" : ""}`} data-testid="file-code-viewer">
                  {lines.map((line, i) => {
                    const ln = i + 1;
                    const selected = !!range && ln >= range.start && ln <= range.end;
                    return (
                      <div
                        key={ln}
                        ref={(el) => {
                          if (el) lineRefs.current.set(ln, el);
                          else lineRefs.current.delete(ln);
                        }}
                        className={`wf-code-line${selected ? " sel" : ""}`}
                        data-line={ln}
                      >
                        <button
                          type="button"
                          className="wf-ln"
                          aria-pressed={selected}
                          onClick={() => handleLineClick(ln)}
                          data-testid={`file-ln-${ln}`}
                        >
                          {ln}
                        </button>
                        <span className="wf-code-text">
                          {hl && line.length > 0 ? <HighlightedCode code={line} lang={hl} /> : line || " "}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </>
          ) : (
            <>
              {viewerKind === "image" && blobUrl && <ImageLightbox src={blobUrl} alt={fileName} />}
              {viewerKind === "pdf" && blobUrl && (
                <div className="wf-pdf-stage" data-testid="file-pdf-viewer">
                  <object data={blobUrl} type="application/pdf" className="wf-pdf-embed" aria-label={fileName}>
                    <div className="wf-note">{t("files.binaryNote", { size: formatBytes(data.size) })}</div>
                  </object>
                </div>
              )}
              {viewerKind === "audio" && blobUrl && (
                <audio controls src={blobUrl} className="wf-audio" data-testid="file-audio-viewer" />
              )}
              {viewerKind === "video" && blobUrl && (
                <video controls playsInline src={blobUrl} className="wf-video" data-testid="file-video-viewer" />
              )}
              {viewerKind === "binary" && (
                <div className="wf-note" data-testid="file-binary-note">
                  {t("files.binaryNote", { size: formatBytes(data.size) })}
                </div>
              )}
              {viewerKind !== "pdf" && (
                <div className="wf-toolbar">
                  <button type="button" className="wf-icon-btn" onClick={() => void handleDownload()} data-testid="file-download-btn">
                    {dlPct !== null && dlPct < 100 ? t("files.downloading", { pct: dlPct }) : t("files.download")}
                  </button>
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
