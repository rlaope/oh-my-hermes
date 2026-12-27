// Settings > Terminal: how the SESSIONS terminals look. A theme for each app theme (dark, light) picked from the
// catalog with a live preview, then text, cursor and the rest. Every change is saved on this computer and reaches
// the open terminals at once (term/settings.ts hands it to them).
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import "./terminal.css";
import { useStore } from "../../state/store";
import { useResolvedTheme } from "../../app/theme";
import { Seg } from "../../chat/model/Seg";
import { CheckIcon } from "../../chat/model/CheckIcon";
import { locale, t, type Key } from "../../i18n";
import { rendererInUse } from "../../sessions/term/engine";
import {
  cleanTermFont,
  onTermSettings,
  readTermSettings,
  TERM_CONTRASTS,
  TERM_CURSORS,
  TERM_DIM,
  TERM_FONT_SIZE,
  TERM_GPUS,
  TERM_LINE_HEIGHT,
  TERM_PADDING,
  TERM_SCROLLBACKS,
  TERM_UNDO_CLOSE,
  writeTermSettings,
  type TermContrast,
  type TermCursor,
  type TermGpu,
  type TermSettings,
} from "../../sessions/term/settings";
import { useShells } from "../../sessions/newMenu";
import { onThemeFiles, themeFiles, type FileLook, type ThemeFile } from "../../sessions/term/theme-files";
import { ANSI_NORMAL, CUSTOM_THEME_ID, customTermTheme, EDITED_THEME_ID, editedTermTheme, fileTermTheme, pickedFile, TERM_THEMES, termLook, termThemeAsDrawn, termThemePick, writeTermLook, type TermTheme } from "../../sessions/term/themes";
import { themeHost } from "../../sessions/theme-host";
import { Row, Stepper } from "./rows";
import { TermAppliedOutside, TermBackgroundRows, ThemeFileProblems } from "./TermBackground";
import { TermColors } from "./TermColors";
import { TermPreview } from "./TermPreview";
import { TermImport, type ImportCandidate } from "./TermImport";

type Mode = "dark" | "light";

const SLOT: Record<Mode, Key> = { dark: "term.forDark", light: "term.forLight" };
const KIND: Record<Mode, Key> = { dark: "look.dark", light: "look.light" };
const CURSOR: Record<TermCursor, Key> = { block: "term.block", bar: "term.bar", underline: "term.underline" };
const CONTRAST: Record<TermContrast, Key> = { auto: "term.auto", high: "term.contrastHigh", theme: "term.contrastTheme" };
const CONTRAST_HINT: Record<TermContrast, Key> = { auto: "term.contrastAutoHint", high: "term.contrastHighHint", theme: "term.contrastThemeHint" };
const GPU: Record<TermGpu, Key> = { auto: "term.auto", on: "set.on", off: "set.off" };
const IN_USE: Record<"gpu" | "standard", Key> = { gpu: "term.usingGpu", standard: "term.usingStandard" };
const ON_OFF = (): { value: string; label: string }[] => [
  { value: "on", label: t("set.on") },
  { value: "off", label: t("set.off") },
];

const isMac = () => typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
/** "tokyonight" finds "Tokyo Night": letters and digits only, lower case. */
const compact = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");

export function useTermSettings(): TermSettings {
  return useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings);
}

/** The part of each picture that its row shows (src-tauri/themes/make.py). */
const STRIPS = import.meta.glob<string>("../../../src-tauri/themes/*/strip.jpg", { eager: true, import: "default", query: "?url" });

/** What is behind the text under a theme that comes with omher, as its row shows it: as much of it as in a terminal. */
function strip(f: ThemeFile, own: string | undefined): string | undefined {
  const b = f.theme?.background;
  if (!b || b.type === "none") return undefined;
  const cover = `color-mix(in srgb, ${own} ${b.veil * 100}%, transparent)`;
  const under = b.type === "gradient" ? `linear-gradient(${b.angle}deg, ${b.from}, ${b.to})` : `url("${STRIPS[`../../../src-tauri/themes/${f.id}/strip.jpg`]}") center / cover`;
  return `linear-gradient(${cover}, ${cover}), ${under}`;
}

function ThemeRow({ theme, on, onPick, name, behind }: { theme: TermTheme; on: boolean; onPick: () => void; name?: string; behind?: string }) {
  const c = theme.theme;
  return (
    <button type="button" role="radio" aria-checked={on} className={`tm-row${on ? " on" : ""}`} onClick={onPick} title={name ?? theme.name} data-testid={`term-theme-${theme.id}`}>
      <span className={`tm-sw${behind ? " tm-sw-wide" : ""}`} aria-hidden="true" style={{ background: behind ?? c.background, color: c.foreground }}>
        {ANSI_NORMAL.map((k) => (
          <i key={k} style={{ background: c[k] }} />
        ))}
      </span>
      <span className="tm-name">{name ?? theme.name}</span>
      {on && <CheckIcon />}
    </button>
  );
}

export function TerminalPage() {
  const s = useStore();
  const term = useTermSettings();
  const appMode = useResolvedTheme(s.ui.theme);
  // the pick being made: for the app theme in force until the person looks at the other one
  const [slot, setSlot] = useState<Mode>(appMode);
  useEffect(() => setSlot(appMode), [appMode]);
  const [q, setQ] = useState("");
  // a profile being looked at in Import from…: the preview shows it until Use or Cancel
  const [candidate, setCandidate] = useState<ImportCandidate>(null);
  const mine = term.custom ? customTermTheme(term.custom) : null;
  const [importAt, setImportAt] = useState<HTMLDivElement | null>(null);
  // Customize colours: the editor under the theme picker, for the slot being picked for
  const [editing, setEditing] = useState(false);

  // the themes kept as files, and the look the picked one gives the terminals
  const files = useSyncExternalStore(onThemeFiles, themeFiles, themeFiles);
  const picked = termThemePick(slot, term);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const look = useMemo(() => termLook(slot, term), [slot, term, files]);
  const [font, setFont] = useState(look.fontFamily);
  useEffect(() => setFont(look.fontFamily), [look.fontFamily]);
  const file = pickedFile(slot, term);
  /** Said beside a look setting that the picked theme's file decides; changing it here changes the file. */
  const fromTheme = (k: keyof FileLook) => (file?.theme[k] !== undefined ? t("term.fromTheme", { name: file.theme.name }) : null);
  // the colours edited by hand for this slot, if any: picked again from Yours after another theme was picked
  const edited = editedTermTheme(slot, term);
  const editedName = edited ? t("term.cEdited", { name: edited.name }) : "";
  const needle = compact(q);
  const fits = (name: string) => !needle || compact(name).includes(needle);
  const mineFiles = files.filter((f) => !f.bundled).map(fileTermTheme).filter((th): th is TermTheme => !!th && fits(th.name));
  const broken = files.filter((f) => f.problems.length > 0 && fits(f.theme?.name ?? f.id));
  const shown = needle ? TERM_THEMES.filter((th) => compact(th.name).includes(needle)) : TERM_THEMES;
  // the kind that suits the app theme being picked for comes first
  const kinds: Mode[] = slot === "light" ? ["light", "dark"] : ["dark", "light"];
  const withBackground = kinds.flatMap((kind) => files.filter((f) => f.bundled && f.theme?.kind === kind && fits(f.theme.name)));
  const pick = (id: string) => writeTermSettings(slot === "light" ? { themeLight: id } : { themeDark: id });
  const set = (patch: Partial<TermSettings>) => void writeTermSettings(patch);
  const setLook = (patch: FileLook) => writeTermLook(patch, slot);
  const setAgentCli = (enabled: boolean) => {
    const prev = readTermSettings().agentCli;
    set({ agentCli: enabled });
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      void import("@tauri-apps/api/core")
        .then(({ invoke }) => invoke<boolean>("set_agent_cli_enabled", { enabled }))
        .then((saved) => {
          if (typeof saved === "boolean" && saved !== readTermSettings().agentCli) {
            writeTermSettings({ agentCli: saved });
          }
        })
        .catch(() => {
          writeTermSettings({ agentCli: prev });
        });
    }
  };
  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    let live = true;
    void import("@tauri-apps/api/core")
      .then(({ invoke }) => invoke<boolean>("get_agent_cli_enabled"))
      .then((enabled) => {
        if (live && typeof enabled === "boolean" && enabled !== readTermSettings().agentCli) {
          writeTermSettings({ agentCli: enabled });
        }
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);
  // Default shell: this computer's shells; the default one is stored as "" (the login shell, as before)
  const shells = useShells();
  const shellDefault = shells?.find((s) => s.default) ?? shells?.[0];
  const shellValue = shells?.some((s) => s.id === term.defaultShell) ? term.defaultShell : (shellDefault?.id ?? "");
  const using = rendererInUse();
  const rows = (n: number) => n.toLocaleString(locale());

  return (
    <div className="st-page st-wide tm" data-testid="term-settings">
      <div className="st-gh st-gh0">{t("term.theme")}</div>
      <TermAppliedOutside />
      <TermPreview theme={candidate?.theme ?? picked} settings={candidate?.settings ?? look} />
      <div className="tm-bar">
        <div className="tm-slot">
          <Seg
            small
            label={t("term.themeFor")}
            value={slot}
            options={(["dark", "light"] as Mode[]).map((m) => ({ value: m, label: t(SLOT[m]) }))}
            onChange={(v) => setSlot(v as Mode)}
            testId="term-slot"
          />
        </div>
        <div className="tm-bar-r">
          <input type="search" className="bots-q tm-q" placeholder={t("term.find")} aria-label={t("term.find")} value={q} onChange={(e) => setQ(e.target.value)} data-testid="term-search" />
          {isMac() && <TermImport settings={term} slot={slot} onCandidate={setCandidate} panelAt={importAt} />}
        </div>
      </div>
      <div ref={setImportAt} />
      <div className="tm-list" role="radiogroup" aria-label={t(SLOT[slot])} data-testid="term-themes">
        {((mine && fits(mine.name)) || (edited && fits(editedName)) || mineFiles.length > 0 || broken.length > 0) && (
          <div data-testid="term-themes-custom">
            <div className="tm-gh">{t("term.yours")}</div>
            <div className="tm-grid">
              {mineFiles.map((th) => (
                <ThemeRow key={th.id} theme={th} on={th.id === picked.id} onPick={() => pick(th.id)} />
              ))}
              {edited && fits(editedName) && (
                <ThemeRow theme={edited} name={editedName} on={picked.id === EDITED_THEME_ID} onPick={() => pick(EDITED_THEME_ID)} />
              )}
              {mine && fits(mine.name) && <ThemeRow theme={mine} on={picked.id === CUSTOM_THEME_ID} onPick={() => pick(CUSTOM_THEME_ID)} />}
            </div>
            {broken.map((f) => (
              <ThemeFileProblems key={f.id} file={f} />
            ))}
          </div>
        )}
        {withBackground.length > 0 && (
          <div data-testid="term-themes-bundled">
            <div className="tm-gh">{t("term.withBg")}</div>
            <div className="tm-grid">
              {withBackground.map((f) => {
                const th = fileTermTheme(f)!;
                return <ThemeRow key={th.id} theme={th} on={th.id === picked.id} onPick={() => pick(th.id)} behind={strip(f, th.theme.background)} />;
              })}
            </div>
          </div>
        )}
        {kinds.map((kind) => {
          const list = shown.filter((th) => th.kind === kind);
          if (!list.length) return null;
          return (
            <div key={kind} data-testid={`term-themes-${kind}`}>
              <div className="tm-gh">{t(KIND[kind])}</div>
              <div className="tm-grid">
                {list.map((th) => (
                  <ThemeRow key={th.id} theme={termThemeAsDrawn(th)} on={th.id === picked.id} onPick={() => pick(th.id)} />
                ))}
              </div>
            </div>
          );
        })}
        {shown.length === 0 && !(mine && fits(mine.name)) && !(edited && fits(editedName)) && mineFiles.length === 0 && broken.length === 0 && withBackground.length === 0 && (
          <div className="tm-none" data-testid="term-themes-none">
            {t("term.noMatch", { q: q.trim() })}
          </div>
        )}
      </div>
      <div className="tc-bar">
        <button type="button" className="st-btn tc-open" aria-expanded={editing} onClick={() => setEditing((v) => !v)} data-testid="term-colors-open">
          {t(editing ? "term.cHide" : "term.cCustomize")}
        </button>
      </div>
      {editing && <TermColors mode={slot} picked={picked} settings={term} />}

      {themeHost() && (
        <>
          <div className="st-gh">{t("term.bg")}</div>
          <TermBackgroundRows mode={slot} picked={picked} settings={term} />
        </>
      )}

      <div className="st-gh">{t("term.text")}</div>
      <div className="st-grp">
        <Row title={t("term.font")} hints={[t("term.fontHint"), fromTheme("fontFamily")]}>
          <input
            type="text"
            className="tm-font"
            spellCheck={false}
            autoCapitalize="off"
            autoCorrect="off"
            placeholder={t("term.fontDefault")}
            aria-label={t("term.font")}
            value={font}
            onChange={(e) => {
              const v = cleanTermFont(e.target.value);
              setFont(v);
              setLook({ fontFamily: v });
            }}
            data-testid="term-font"
          />
        </Row>
        <Row title={t("term.fontSize")} hints={[fromTheme("fontSize")]} testId="term-font-size-row">
          <Stepper value={look.fontSize} min={TERM_FONT_SIZE.min} max={TERM_FONT_SIZE.max} step={0.5} label={t("term.fontSize")} onChange={(n) => setLook({ fontSize: n })} testId="term-font-size" />
        </Row>
        <Row title={t("term.lineHeight")} hints={[fromTheme("lineHeight")]}>
          <Stepper value={look.lineHeight} min={TERM_LINE_HEIGHT.min} max={TERM_LINE_HEIGHT.max} step={0.1} label={t("term.lineHeight")} onChange={(n) => setLook({ lineHeight: n })} testId="term-line-height" />
        </Row>
        <Row title={t("term.contrast")} hints={[t(CONTRAST_HINT[term.contrast])]} testId="term-contrast-row">
          <Seg
            small
            label={t("term.contrast")}
            value={term.contrast}
            options={TERM_CONTRASTS.map((c) => ({ value: c, label: t(CONTRAST[c]) }))}
            onChange={(v) => set({ contrast: v as TermContrast })}
            testId="term-contrast"
          />
        </Row>
        <Row title={t("term.padding")} hints={[t("term.paddingHint"), fromTheme("padding")]}>
          <Stepper value={look.padding} min={TERM_PADDING.min} max={TERM_PADDING.max} step={2} label={t("term.padding")} onChange={(n) => setLook({ padding: Math.round(n) })} testId="term-padding" />
        </Row>
        <Row title={t("term.dim")} hints={[t("term.dimHint")]} testId="term-dim-row">
          <Stepper value={term.dimUnfocused} min={TERM_DIM.min} max={TERM_DIM.max} step={0.04} label={t("term.dim")} onChange={(n) => set({ dimUnfocused: n })} testId="term-dim" />
        </Row>
      </div>

      <div className="st-gh">{t("term.cursor")}</div>
      <div className="st-grp">
        <Row title={t("term.cursorStyle")} hints={[fromTheme("cursorStyle")]}>
          <Seg
            small
            label={t("term.cursorStyle")}
            value={look.cursorStyle}
            options={TERM_CURSORS.map((c) => ({ value: c, label: t(CURSOR[c]) }))}
            onChange={(v) => setLook({ cursorStyle: v as TermCursor })}
            testId="term-cursor"
          />
        </Row>
        <Row title={t("term.blink")} hints={[fromTheme("cursorBlink")]}>
          <Seg small label={t("term.blink")} value={look.cursorBlink ? "on" : "off"} options={ON_OFF()} onChange={(v) => setLook({ cursorBlink: v === "on" })} testId="term-blink" />
        </Row>
      </div>

      <div className="st-gh">{t("term.more")}</div>
      <div className="st-grp">
        {shells && shells.length > 0 && (
          <Row title={t("term.defaultShell")} hints={[t("term.defaultShellHint")]} testId="term-default-shell-row">
            <select
              className="tm-font tm-shell"
              aria-label={t("term.defaultShell")}
              value={shellValue}
              onChange={(e) => set({ defaultShell: e.target.value === shellDefault?.id ? "" : e.target.value })}
              data-testid="term-default-shell"
            >
              {shells.map((s) => (
                <option key={s.id} value={s.id} title={s.path}>
                  {s.default ? t("term.shellDefaultOf", { shell: s.label }) : s.label}
                </option>
              ))}
            </select>
          </Row>
        )}
        <Row title={t("term.scrollback")} hints={[t("term.scrollbackHint")]} testId="term-scrollback-row">
          <Seg
            small
            label={t("term.scrollback")}
            value={String(term.scrollback)}
            options={TERM_SCROLLBACKS.map((n) => ({ value: String(n), label: rows(n) }))}
            onChange={(v) => set({ scrollback: Number(v) })}
            testId="term-scrollback"
          />
        </Row>
        {isMac() && (
          <Row title={t("term.optionMeta")} hints={[t("term.optionMetaHint")]} testId="term-option-meta-row">
            <Seg small label={t("term.optionMeta")} value={term.optionIsMeta ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ optionIsMeta: v === "on" })} testId="term-option-meta" />
          </Row>
        )}
        <Row title={t("term.gpu")} hints={[t("term.gpuHint"), using ? t(IN_USE[using]) : null]} testId="term-gpu-row">
          <Seg small label={t("term.gpu")} value={term.gpu} options={TERM_GPUS.map((g) => ({ value: g, label: t(GPU[g]) }))} onChange={(v) => set({ gpu: v as TermGpu })} testId="term-gpu" />
        </Row>
        <Row title={t("term.kittyKeys")} hints={[t("term.kittyKeysHint")]} testId="term-kitty-row">
          <Seg small label={t("term.kittyKeys")} value={term.kittyKeys ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ kittyKeys: v === "on" })} testId="term-kitty" />
        </Row>
        <Row title={t("term.images")} hints={[t("term.imagesHint")]} testId="term-images-row">
          <Seg small label={t("term.images")} value={term.images ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ images: v === "on" })} testId="term-images" />
        </Row>
        <Row title={t("term.agentAsks")} hints={[t("term.agentAsksHint")]} testId="term-agent-asks-row">
          <Seg small label={t("term.agentAsks")} value={term.agentAsks ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ agentAsks: v === "on" })} testId="term-agent-asks" />
        </Row>
        <Row title={t("term.ports")} hints={[t("term.portsHint")]} testId="term-ports-row">
          <Seg small label={t("term.ports")} value={term.ports ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ ports: v === "on" })} testId="term-ports" />
        </Row>
        <Row title={t("term.portPreview")} hints={[t("term.portPreviewHint")]} testId="term-port-preview-row">
          <Seg small label={t("term.portPreview")} value={term.preview ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ preview: v === "on" })} testId="term-port-preview" />
        </Row>
        <Row title={t("term.folderGit")} hints={[t("term.folderGitHint")]} testId="term-folder-git-row">
          <Seg small label={t("term.folderGit")} value={term.folderGit ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ folderGit: v === "on" })} testId="term-folder-git" />
        </Row>
        <Row title={t("term.overlapWarn")} hints={[t("term.overlapWarnHint")]} testId="term-overlap-row">
          <Seg small label={t("term.overlapWarn")} value={term.overlapWarn ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ overlapWarn: v === "on" })} testId="term-overlap" />
        </Row>
        <Row title={t("term.claudeHooks")} hints={[t("term.claudeHooksHint")]} testId="term-claude-hooks-row">
          <Seg small label={t("term.claudeHooks")} value={term.claudeHooks ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ claudeHooks: v === "on" })} testId="term-claude-hooks" />
        </Row>
        <Row title={t("term.fileLinks")} hints={[t("term.fileLinksHint")]} testId="term-file-links-row">
          <Seg small label={t("term.fileLinks")} value={term.fileLinks ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ fileLinks: v === "on" })} testId="term-file-links" />
        </Row>
        <Row title={t("term.remoteTerms")} hints={[t("term.remoteTermsHint")]} testId="term-remote-terms-row">
          <Seg small label={t("term.remoteTerms")} value={term.remoteTerms ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ remoteTerms: v === "on" })} testId="term-remote-terms" />
        </Row>
        <Row title={t("term.moveConv")} hints={[t("term.moveConvHint")]} testId="term-move-conv-row">
          <Seg small label={t("term.moveConv")} value={term.moveConv ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ moveConv: v === "on" })} testId="term-move-conv" />
        </Row>
        <Row title={t("term.agentCli")} hints={[t("term.agentCliHint")]} testId="term-agent-cli-row">
          <Seg small label={t("term.agentCli")} value={term.agentCli ? "on" : "off"} options={ON_OFF()} onChange={(v) => setAgentCli(v === "on")} testId="term-agent-cli" />
        </Row>
        <Row title={t("term.autoTileSplit")} hints={[t("term.autoTileSplitDesc")]} testId="term-auto-tile-row">
          <Seg small label={t("term.autoTileSplit")} value={term.autoTileSplit ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ autoTileSplit: v === "on" })} testId="term-auto-tile" />
        </Row>
        <Row title={t("term.vimPaneKeys")} hints={[t("term.vimPaneKeysDesc")]} testId="term-vim-keys-row">
          <Seg small label={t("term.vimPaneKeys")} value={term.vimPaneKeys ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ vimPaneKeys: v === "on" })} testId="term-vim-keys" />
        </Row>
        <Row title={t("term.focusBorder")} hints={[t("term.focusBorderDesc")]} testId="term-focus-border-row">
          <Seg small label={t("term.focusBorder")} value={term.focusBorder ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ focusBorder: v === "on" })} testId="term-focus-border" />
        </Row>
      </div>

      <div className="st-gh">{t("term.clipboard")}</div>
      <div className="st-grp">
        <Row title={t("term.copyOnSelect")} hints={[t("term.copyOnSelectHint")]} testId="term-copy-select-row">
          <Seg small label={t("term.copyOnSelect")} value={term.copyOnSelect ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ copyOnSelect: v === "on" })} testId="term-copy-select" />
        </Row>
        <Row title={t("term.rightClickPaste")} hints={[t("term.rightClickPasteHint")]} testId="term-right-paste-row">
          <Seg small label={t("term.rightClickPaste")} value={term.rightClickPaste ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ rightClickPaste: v === "on" })} testId="term-right-paste" />
        </Row>
        <Row title={t("term.confirmPaste")} hints={[t("term.confirmPasteHint")]} testId="term-confirm-paste-row">
          <Seg small label={t("term.confirmPaste")} value={term.confirmPaste ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ confirmPaste: v === "on" })} testId="term-confirm-paste" />
        </Row>
        <Row title={t("term.osc52")} hints={[t("term.osc52Hint")]} testId="term-osc52-row">
          <Seg small label={t("term.osc52")} value={term.osc52 ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ osc52: v === "on" })} testId="term-osc52" />
        </Row>
        <Row title={t("term.programResume")} hints={[t("term.programResumeHint")]} testId="term-program-resume-row">
          <Seg small label={t("term.programResume")} value={term.programResume ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ programResume: v === "on" })} testId="term-program-resume" />
        </Row>
        <Row title={t("term.shellIntegration")} hints={[t("term.shellIntegrationHint")]} testId="term-shell-integration-row">
          <Seg small label={t("term.shellIntegration")} value={term.shellIntegration ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ shellIntegration: v === "on" })} testId="term-shell-integration" />
        </Row>
      </div>

      <div className="st-gh">{t("term.history")}</div>
      <div className="st-grp">
        <Row title={t("term.keepHistory")} hints={[t("term.keepHistoryHint")]} testId="term-keep-history-row">
          <Seg small label={t("term.keepHistory")} value={term.keepHistory ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ keepHistory: v === "on" })} testId="term-keep-history" />
        </Row>
        {isMac() && (
          <Row title={t("term.keepOnUpdate")} hints={[t("term.keepOnUpdateHint")]} testId="term-keep-update-row">
            <Seg small label={t("term.keepOnUpdate")} value={term.keepOnUpdate ? "on" : "off"} options={ON_OFF()} onChange={(v) => set({ keepOnUpdate: v === "on" })} testId="term-keep-update" />
          </Row>
        )}
        <Row title={t("term.undoClose")} hints={[t("term.undoCloseHint")]} testId="term-undo-close-row">
          <Seg
            small
            label={t("term.undoClose")}
            value={String(term.undoClose)}
            options={TERM_UNDO_CLOSE.map((n) => ({ value: String(n), label: n ? t("term.undoCloseSec", { n }) : t("set.off") }))}
            onChange={(v) => set({ undoClose: Number(v) })}
            testId="term-undo-close"
          />
        </Row>
      </div>
    </div>
  );
}
