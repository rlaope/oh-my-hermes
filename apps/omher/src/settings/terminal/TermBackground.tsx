// Settings > Terminal > Background: nothing, a gradient or a picture behind the terminals, how much of the theme's
// background covers it (never less than the text needs to be read, backdrop.ts) and, for a picture, its fit and blur.
// Every change shows at once in the preview above and in the open terminals. Where omher cannot keep a picture (a
// phone's page, a plain browser) there is no Picture choice.
import { useState, useSyncExternalStore } from "react";
import type { ITheme } from "@xterm/xterm";
import { Seg } from "../../chat/model/Seg";
import { t, type Key } from "../../i18n";
import { backdropFor, backdropVersion, onBackdrop, pictureMissing } from "../../sessions/term/backdrop";
import { choosePicture, removePicture, setBackground, softenPicture } from "../../sessions/term/picture";
import { pictureHost } from "../../sessions/picture-host";
import { TERM_BACKGROUND_KINDS, TERM_FITS, TERM_SOFTENS, TERM_VEIL, type TermBackgroundKind, type TermFit, type TermSettings, type TermSoften } from "../../sessions/term/settings";
import { Row, Stepper } from "./rows";

const KIND: Record<TermBackgroundKind, Key> = { none: "term.bgNone", gradient: "term.bgGradient", image: "term.bgPicture" };
const FIT: Record<TermFit, Key> = { cover: "term.bgCover", contain: "term.bgContain", tile: "term.bgTile" };
const SOFTEN: Record<TermSoften, Key> = { none: "set.off", light: "term.bgLight", strong: "term.bgStrong" };

function Colour({ label, value, onPick, testId }: { label: string; value: string; onPick: (hex: string) => void; testId: string }) {
  return <input type="color" className="tc-pick" aria-label={label} title={label} value={value} onChange={(e) => onPick(e.target.value.toLowerCase())} data-testid={testId} />;
}

export function TermBackgroundRows({ theme, settings }: { theme: ITheme; settings: TermSettings }) {
  // a picture that arrives, or turns out to be missing, changes what is said here
  useSyncExternalStore(onBackdrop, backdropVersion, backdropVersion);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const pictures = pictureHost() !== null;
  const b = settings.background;
  const kind = b.kind === "image" && !pictures ? "none" : b.kind;
  const drawn = backdropFor(theme, settings);
  const run = async (work: Promise<unknown>) => {
    setBusy(true);
    setFailed(false);
    try {
      await work;
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="st-grp">
      <Row title={t("term.bg")} hints={[t("term.bgHint")]} testId="term-bg-row">
        <Seg
          small
          label={t("term.bg")}
          value={kind}
          options={TERM_BACKGROUND_KINDS.filter((k) => k !== "image" || pictures).map((k) => ({ value: k, label: t(KIND[k]) }))}
          onChange={(v) => setBackground({ kind: v as TermBackgroundKind })}
          testId="term-bg"
        />
      </Row>
      {kind === "gradient" && (
        <>
          <Row title={t("term.bgColours")} testId="term-bg-colours-row">
            <span className="st-pair">
              <Colour label={t("term.bgFrom")} value={b.from} onPick={(from) => setBackground({ from })} testId="term-bg-from" />
              <Colour label={t("term.bgTo")} value={b.to} onPick={(to) => setBackground({ to })} testId="term-bg-to" />
            </span>
          </Row>
          <Row title={t("term.bgAngle")} hints={[t("term.bgAngleHint")]} testId="term-bg-angle-row">
            <Stepper value={b.angle} min={0} max={360} step={15} label={t("term.bgAngle")} onChange={(n) => setBackground({ angle: Math.round(n) })} testId="term-bg-angle" />
          </Row>
        </>
      )}
      {kind === "image" && (
        <>
          <Row title={t("term.bgPicture")} hints={[t("term.bgPictureHint")]} testId="term-bg-picture-row">
            {(failed || pictureMissing(b)) && (
              <span className="tm-bg-bad" role="alert" data-testid="term-bg-problem">
                {t(failed ? "term.bgFailed" : "term.bgMissing")}
              </span>
            )}
            <span className="st-pair">
              <button type="button" className="st-btn" disabled={busy} onClick={() => void run(choosePicture(t("term.bgChoose"), theme.background ?? "#000000"))} data-testid="term-bg-choose">
                {t(b.image ? "term.bgReplace" : "term.bgChoose")}
              </button>
              {b.image && (
                <button type="button" className="st-btn" disabled={busy} onClick={() => void run(removePicture())} data-testid="term-bg-remove">
                  {t("term.bgRemove")}
                </button>
              )}
            </span>
          </Row>
          <Row title={t("term.bgFit")} testId="term-bg-fit-row">
            <Seg small label={t("term.bgFit")} value={b.fit} options={TERM_FITS.map((f) => ({ value: f, label: t(FIT[f]) }))} onChange={(v) => setBackground({ fit: v as TermFit })} testId="term-bg-fit" />
          </Row>
          <Row title={t("term.bgSoften")} hints={[t("term.bgSoftenHint")]} testId="term-bg-soften-row">
            <Seg
              small
              label={t("term.bgSoften")}
              value={b.soften}
              disabled={busy}
              options={TERM_SOFTENS.map((v) => ({ value: v, label: t(SOFTEN[v]) }))}
              onChange={(v) => void run(softenPicture(v as TermSoften))}
              testId="term-bg-soften"
            />
          </Row>
        </>
      )}
      {drawn && (
        <Row title={t("term.bgStrength")} hints={[t("term.bgStrengthHint", { n: drawn.floor })]} testId="term-bg-strength-row">
          <Stepper
            value={drawn.veil}
            min={drawn.floor}
            max={Math.max(drawn.floor, TERM_VEIL.max)}
            step={0.05}
            label={t("term.bgStrength")}
            onChange={(veil) => setBackground({ veil })}
            testId="term-bg-strength"
          />
        </Row>
      )}
    </div>
  );
}
