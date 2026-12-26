// Settings > Terminal > Background: nothing, a gradient or a picture behind the terminals, how much of it
// shows (never more than the text can be read on, backdrop.ts) and, for a picture, its fit and blur.
// It is part of a theme kept as a file (theme-files.ts), so this writes that file; under a theme that is not one yet, the
// first choice makes the person's own copy of it and picks that. Every change shows at once in the preview above and in
// the open terminals. Where there are no theme folders (a phone's page, a plain browser) there is no Background.
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Seg } from "../../chat/model/Seg";
import { t, type Key } from "../../i18n";
import { themeHost } from "../../sessions/theme-host";
import { backdropFor, backdropVersion, onBackdrop, pictureFailed } from "../../sessions/term/backdrop";
import { MAX_SIDE, redraw } from "../../sessions/term/picture";
import { addThemeFile, editThemeFile, TERM_FITS, TERM_SOFTENS, TERM_VEIL, themeFile, type FileBackground, type FileProblem, type TermFit, type TermSoften, type ThemeFile, type ThemePatch } from "../../sessions/term/theme-files";
import { writeTermSettings, type TermSettings } from "../../sessions/term/settings";
import { keepTheme, onThemeChoice, themeChoice, undoTheme } from "../../sessions/term/theme-choice";
import { CUSTOM_THEME_ID, FILE_PREFIX, fileThemeId, pickedFile, termLook, themeForFile, type TermTheme } from "../../sessions/term/themes";
import { Row, Stepper } from "./rows";

type Mode = "dark" | "light";
type Kind = FileBackground["type"];
type Gradient = Extract<FileBackground, { type: "gradient" }>;
type Image = Extract<FileBackground, { type: "image" }>;

const KIND: Record<Kind, Key> = { none: "term.bgNone", gradient: "term.bgGradient", image: "term.bgPicture" };
const FIT: Record<TermFit, Key> = { cover: "term.bgCover", contain: "term.bgContain", tile: "term.bgTile" };
const SOFTEN: Record<TermSoften, Key> = { none: "set.off", light: "term.bgLight", strong: "term.bgStrong" };
const VISIBLE: Record<"gradient" | "image", Key> = { gradient: "term.bgGradientVisible", image: "term.bgPictureVisible" };
const WRONG: Record<FileProblem["wrong"], Key> = { missing: "term.fileMissing", unknown: "term.fileUnknown", refused: "term.fileRefused" };
const GRADIENT: Gradient = { type: "gradient", from: "#6c48b5", to: "#a84e73", angle: 135, veil: TERM_VEIL.start };
const IMAGE: Omit<Image, "file"> = { type: "image", fit: "cover", soften: "none", veil: TERM_VEIL.start };

function Colour({ label, value, onPick, testId }: { label: string; value: string; onPick: (hex: string) => void; testId: string }) {
  return <input type="color" className="tc-pick" aria-label={label} title={label} value={value} onChange={(e) => onPick(e.target.value.toLowerCase())} data-testid={testId} />;
}

/** A name term_themes.rs takes: at most 80 characters (a number may follow), none of them invisible. */
const fileName = (name: string) => [...t("term.fileName", { name: name.replace(/\p{C}/gu, "") })].slice(0, 70).join("").trim();

/** A theme folder whose file is not valid now: what is wrong, and whether its last valid version is still drawn. */
export function ThemeFileProblems({ file }: { file: ThemeFile }) {
  return (
    <div className="tm-bad" role="status" data-testid={`term-file-bad-${file.id}`}>
      <b>{t(file.theme ? "term.fileKept" : "term.fileBad", { id: file.id })}</b>
      {file.problems.slice(0, 5).map((p) => (
        <span key={p.field}>{t(WRONG[p.wrong], { field: p.field, accepted: p.accepted })}</span>
      ))}
    </div>
  );
}

/** A theme applied from outside (`omher theme apply`) that the person has not answered yet. */
export function TermAppliedOutside() {
  const step = useSyncExternalStore(onThemeChoice, themeChoice, themeChoice)?.undo.at(-1);
  if (!step) return null;
  const id = step.id.slice(FILE_PREFIX.length);
  return (
    <div className="tm-outside" role="status" data-testid="term-outside">
      <span>{t("term.outside", { name: themeFile(id)?.theme?.name ?? id })}</span>
      <span className="st-pair">
        <button type="button" className="st-btn" onClick={undoTheme} data-testid="term-outside-undo">
          {t("term.outsideUndo")}
        </button>
        <button type="button" className="st-btn" onClick={keepTheme} data-testid="term-outside-keep">
          {t("term.outsideKeep")}
        </button>
      </span>
    </div>
  );
}

export function TermBackgroundRows({ mode, picked, settings }: { mode: Mode; picked: TermTheme; settings: TermSettings }) {
  // a picture that arrives, or turns out not to be one, changes what is said here
  useSyncExternalStore(onBackdrop, backdropVersion, backdropVersion);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  // Picture chosen, and no picture in the folder yet: a file cannot say that
  const [wanted, setWanted] = useState(false);
  // what each kind was before the person went to another one
  const before = useRef<{ gradient?: Gradient; image?: Image }>({});
  useEffect(() => {
    setWanted(false);
    setFailed(false);
    before.current = {};
  }, [picked.id]);

  const file = pickedFile(mode, settings);
  const b: FileBackground = file?.theme.background ?? { type: "none" };
  const look = termLook(mode, settings);
  const drawn = backdropFor(picked.theme, look);
  // the file says how much covers it (`veil`); a person reads how much shows, up to what keeps the text readable
  const percent = (veil: number) => Math.round((1 - veil) * 100);
  const shows = percent(drawn?.veil ?? 1);
  const most = percent(drawn?.floor ?? 1);
  const least = Math.min(most, percent(TERM_VEIL.max));
  const kind: Kind = wanted ? "image" : b.type;
  if (b.type === "gradient") before.current.gradient = b;
  if (b.type === "image") before.current.image = b;

  const run = async (work: () => Promise<boolean>) => {
    setBusy(true);
    setFailed(false);
    const ok = await work().catch(() => false);
    setFailed(!ok);
    setBusy(false);
  };
  /** The picked theme's folder; made now, from the theme as it is, when it has none. */
  const own = async (): Promise<string> => {
    if (file) return file.id;
    const made = themeForFile(mode, picked, settings);
    const from = picked.base?.id ?? picked.id;
    const id = await addThemeFile(from === CUSTOM_THEME_ID ? "my-theme" : `my-${from}`, { ...made, name: fileName(made.name), background: { type: "none" } });
    writeTermSettings(mode === "light" ? { themeLight: fileThemeId(id) } : { themeDark: fileThemeId(id) });
    return id;
  };
  const set = async (background: ThemePatch["background"], drop?: string) => editThemeFile(await own(), { background }, drop);
  const change = (patch: Partial<Gradient> | Partial<Image>) => void set({ ...patch, type: b.type } as ThemePatch["background"]);

  const pickKind = (to: Kind) => {
    setFailed(false);
    if (to === "gradient") setWanted(false), void run(() => set(before.current.gradient ?? GRADIENT));
    else if (to === "none") {
      setWanted(false);
      if (b.type !== "none") void run(() => set({ type: "none" }));
    } else if (file?.spare)
      void run(async () => {
        const ok = await set({ ...IMAGE, ...before.current.image, file: file.spare! });
        if (!ok) setWanted(true); // it broke since it was offered: another one can be chosen
        return ok;
      });
    else setWanted(true);
  };
  const choose = () =>
    run(async () => {
      const host = themeHost()!;
      const bytes = await host.pickPicture(t("term.bgChoose"));
      if (!bytes) return true;
      const copy = await redraw(bytes, MAX_SIDE, "none", picked.theme.background ?? "#000000");
      const id = await own();
      const name = await host.putPicture(id, copy);
      // the file as it is by now: the dialog may have been open for long
      const was = themeFile(id)?.theme?.background;
      const ok = await editThemeFile(id, { background: { ...(was?.type === "image" ? { type: "image" } : { ...IMAGE, ...before.current.image }), file: name } }, was?.type === "image" ? was.file : null);
      if (ok) setWanted(false);
      return ok;
    });

  if (file?.problems.length) return <ThemeFileProblems file={file} />;
  return (
    <div className="st-grp">
      <Row title={t("term.bg")} hints={[t("term.bgHint"), file ? t("term.fileAt", { id: file.id }) : t("term.bgMakes")]} testId="term-bg-row">
        {file?.unsaved && (
          <span className="tm-bg-bad" role="alert" data-testid="term-file-unsaved">
            {t("term.fileUnsaved")}
          </span>
        )}
        <Seg
          small
          label={t("term.bg")}
          value={kind}
          disabled={busy}
          options={(Object.keys(KIND) as Kind[]).map((k) => ({ value: k, label: t(KIND[k]) }))}
          onChange={(v) => pickKind(v as Kind)}
          testId="term-bg"
        />
      </Row>
      {kind === "gradient" && b.type === "gradient" && (
        <>
          <Row title={t("term.bgColours")} testId="term-bg-colours-row">
            <span className="st-pair">
              <Colour label={t("term.bgFrom")} value={b.from} onPick={(from) => change({ from })} testId="term-bg-from" />
              <Colour label={t("term.bgTo")} value={b.to} onPick={(to) => change({ to })} testId="term-bg-to" />
            </span>
          </Row>
          <Row title={t("term.bgAngle")} hints={[t("term.bgAngleHint")]} testId="term-bg-angle-row">
            <Stepper value={b.angle} min={0} max={360} step={15} label={t("term.bgAngle")} onChange={(n) => change({ angle: Math.round(n) })} testId="term-bg-angle" />
          </Row>
        </>
      )}
      {kind === "image" && (
        <Row title={t("term.bgPicture")} hints={[t("term.bgPictureHint")]} testId="term-bg-picture-row">
          {(failed || pictureFailed(look.background)) && (
            <span className="tm-bg-bad" role="alert" data-testid="term-bg-problem">
              {t("term.bgFailed")}
            </span>
          )}
          <span className="st-pair">
            <button type="button" className="st-btn" disabled={busy} onClick={() => void choose()} data-testid="term-bg-choose">
              {t(b.type === "image" ? "term.bgReplace" : "term.bgChoose")}
            </button>
            {b.type === "image" && (
              <button type="button" className="st-btn" disabled={busy} onClick={() => void run(() => set({ type: "none" }, b.file))} data-testid="term-bg-remove">
                {t("term.bgRemove")}
              </button>
            )}
          </span>
        </Row>
      )}
      {kind === "image" && b.type === "image" && (
        <>
          <Row title={t("term.bgFit")} testId="term-bg-fit-row">
            <Seg small label={t("term.bgFit")} value={b.fit} options={TERM_FITS.map((f) => ({ value: f, label: t(FIT[f]) }))} onChange={(v) => change({ fit: v as TermFit })} testId="term-bg-fit" />
          </Row>
          <Row title={t("term.bgSoften")} hints={[t("term.bgSoftenHint")]} testId="term-bg-soften-row">
            <Seg small label={t("term.bgSoften")} value={b.soften} options={TERM_SOFTENS.map((v) => ({ value: v, label: t(SOFTEN[v]) }))} onChange={(v) => change({ soften: v as TermSoften })} testId="term-bg-soften" />
          </Row>
        </>
      )}
      {drawn && kind === b.type && (
        <Row title={t(VISIBLE[b.type === "image" ? "image" : "gradient"])} hints={[t("term.bgVisibleHint", { n: most })]} testId="term-bg-visible-row">
          <span className="st-pair">
            <input
              type="range"
              className="st-range"
              min={least}
              max={most}
              step={1}
              value={shows}
              disabled={least === most}
              aria-label={t(VISIBLE[b.type === "image" ? "image" : "gradient"])}
              aria-valuetext={`${shows}%`}
              onChange={(e) => change({ veil: Math.min(TERM_VEIL.max, (100 - Number(e.currentTarget.value)) / 100) })}
              data-testid="term-bg-visible"
            />
            <span className="st-range-n" aria-hidden="true" data-testid="term-bg-visible-n">
              {shows}%
            </span>
          </span>
        </Row>
      )}
    </div>
  );
}
