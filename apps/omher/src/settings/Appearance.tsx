// Settings > General > Appearance: theme, colour set, bubble style, text size and the Plans panel's blobs, with a live
// preview.
// The choices only change how omher looks on this computer (saved in localStorage); nothing goes to Hermes.
import { useState } from "react";
import { useStore, PALETTES, BUBBLE_STYLES, type BubbleStyle, type Palette, type TextSize, type Theme } from "../state/store";
import { Seg } from "../chat/model/Seg";
import { Toggle } from "../pages/kit";
import { t, tx, type Key } from "../i18n";
import { setHerPrefs, useHerPrefs } from "../her/prefs";
import { DEFAULT_LEAD, useLayoutConfig, type LayoutView } from "../layout/layoutConfig";
import { applyUserZoom, useUiZoom, ZOOM_PRESETS } from "../app/zoom";

// OMH is the brand's own set and Hermes is a product's name: both keep it in every language
const BRAND_NAME = { omh: "OMH", hermes: "Hermes" } as const;
const PALETTE_NAME: Record<Exclude<Palette, keyof typeof BRAND_NAME>, Key> = {
  graphite: "look.graphite",
  ocean: "look.ocean",
  forest: "look.forest",
  sunset: "look.sunset",
  rose: "look.rose",
  amethyst: "look.amethyst",
};
const paletteName = (p: Palette) => (p === "omh" || p === "hermes" ? BRAND_NAME[p] : t(PALETTE_NAME[p]));
// Surface-redefining sets say so in the line under "Colour" while picked
const paletteHint = (p: Palette): Key =>
  p === "hermes" ? "look.colourHintHermes" : p === "amethyst" ? "look.colourHintAmethyst" : "look.colourHint";
const BUBBLE_NAME: Record<BubbleStyle, Key> = { soft: "look.soft", solid: "look.solid", open: "look.open" };
const BUBBLE_HINT: Record<BubbleStyle, Key> = { soft: "look.softHint", solid: "look.solidHint", open: "look.openHint" };
const THEMES: { value: Theme; label: Key }[] = [
  { value: "system", label: "look.system" },
  { value: "dark", label: "look.dark" },
  { value: "light", label: "look.light" },
];
const SIZES: { value: TextSize; label: Key }[] = [
  { value: "small", label: "look.small" },
  { value: "medium", label: "look.medium" },
  { value: "large", label: "look.large" },
];
const LAYOUT_VIEWS: { value: LayoutView; label: Key }[] = [
  { value: "default", label: "layout.viewDefault" },
  { value: "lead", label: "lead.title" },
  { value: "kanban", label: "layout.viewKanban" },
  { value: "focus-terminals", label: "layout.viewFocus" },
];
const opts = <V extends string>(list: { value: V; label: Key }[]) => list.map((o) => ({ value: o.value, label: t(o.label) }));

export function Appearance() {
  const s = useStore();
  const look = s.ui.look;
  const her = useHerPrefs();
  const layout = useLayoutConfig();
  const lead = layout.config.lead ?? DEFAULT_LEAD;
  const uiZoom = useUiZoom();
  const effectiveZoom = layout.config.zoom ?? uiZoom;
  const zoomCustom = !(ZOOM_PRESETS as readonly number[]).includes(effectiveZoom);
  const [guideSavedPath, setGuideSavedPath] = useState<string | null>(null);
  const [layoutActionError, setLayoutActionError] = useState<string | null>(null);
  const [layoutBusy, setLayoutBusy] = useState(false);

  const errMsg = (err: unknown) => (err instanceof Error ? err.message : String(err));

  const layoutLocked = layoutBusy || !!layout.error;
  const saveLayout = async (next: typeof layout.config) => {
    if (layoutLocked) return;
    setLayoutBusy(true);
    setLayoutActionError(null);
    try {
      await layout.writeLayout(next);
    } catch (err) {
      setLayoutActionError(t("layout.saveError", { error: errMsg(err) }));
    } finally {
      setLayoutBusy(false);
    }
  };

  const onResetLayout = async () => {
    setLayoutBusy(true);
    setLayoutActionError(null);
    try {
      await layout.resetLayout();
      setGuideSavedPath(null);
    } catch (err) {
      setLayoutActionError(t("layout.resetError", { error: errMsg(err) }));
    } finally {
      setLayoutBusy(false);
    }
  };

  const onWriteGuide = async () => {
    setLayoutBusy(true);
    setLayoutActionError(null);
    try {
      const saved = await layout.writeGuide();
      setGuideSavedPath(saved);
    } catch (err) {
      setLayoutActionError(t("layout.guideError", { error: errMsg(err) }));
    } finally {
      setLayoutBusy(false);
    }
  };
  return (
    <div className="ap" data-testid="appearance">
      <div className="ap-preview" aria-hidden="true" data-testid="appearance-preview">
        <div className="msg u">
          <div className="b">{t("look.pvAsk")}</div>
        </div>
        <div className="msg a">
          <div className="b md">
            <p>{tx("look.pvAnswer", { path: <code>/v1/responses</code>, link: <a href="#preview">{t("look.pvLink")}</a> })}</p>
          </div>
        </div>
        <div className="ap-pv-foot">
          <span className="ap-pv-chip">/plan</span>
          <span className="ap-pv-dot" />
          <span className="ap-pv-send">↑</span>
        </div>
      </div>

      <div className="st-grp">
        <div className="st-row">
          <div className="st-k">
            <b>{t("look.theme")}</b>
            <span>{t("look.themeHint")}</span>
          </div>
          <div className="st-v">
            <Seg small label={t("look.theme")} value={s.ui.theme} options={opts(THEMES)} onChange={(v) => s.setTheme(v as Theme)} testId="theme-seg" />
          </div>
        </div>
        <div className="st-row ap-row-col">
          <div className="st-k">
            <b>{t("look.colour")}</b>
            <span data-testid="palette-hint">{t(paletteHint(look.palette))}</span>
          </div>
          <div className="ap-sw" role="radiogroup" aria-label={t("look.colour")} data-testid="palette">
            {PALETTES.map((p) => {
              const on = look.palette === p;
              return (
                <button
                  key={p}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  className={`ap-swb${on ? " on" : ""}`}
                  onClick={() => s.setLook({ palette: p })}
                  data-testid={`palette-${p}`}
                >
                  <span className="ap-swc" data-palette={p} />
                  {paletteName(p)}
                </button>
              );
            })}
          </div>
        </div>
        <div className="st-row">
          <div className="st-k">
            <b>{t("look.bubbles")}</b>
            <span data-testid="bubbles-hint">{t(BUBBLE_HINT[look.bubbles])}</span>
          </div>
          <div className="st-v">
            <Seg
              small
              label={t("look.bubbles")}
              value={look.bubbles}
              options={BUBBLE_STYLES.map((b) => ({ value: b, label: t(BUBBLE_NAME[b]) }))}
              onChange={(b) => s.setLook({ bubbles: b as BubbleStyle })}
              testId="bubbles-seg"
            />
          </div>
        </div>
        <div className="st-row">
          <div className="st-k">
            <b>{t("look.size")}</b>
            <span>{t("look.sizeHint")}</span>
          </div>
          <div className="st-v">
            <Seg
              small
              label={t("look.size")}
              value={look.text}
              options={opts(SIZES)}
              onChange={(v) => s.setLook({ text: v as TextSize })}
              testId="text-seg"
            />
          </div>
        </div>
        <div className="st-row">
          <div className="st-k">
            <b>{t("look.zoom")}</b>
            <span>{t("look.zoomHint")}</span>
          </div>
          <div className="st-v">
            <span className="st-pair">
              {zoomCustom && (
                <span className="st-val mono" data-testid="zoom-custom">
                  {Math.round(effectiveZoom * 100)}%
                </span>
              )}
              <Seg
                small
                label={t("look.zoom")}
                value={String(effectiveZoom)}
                options={ZOOM_PRESETS.map((z) => ({ value: String(z), label: `${Math.round(z * 100)}%` }))}
                onChange={(v) => applyUserZoom(Number(v))}
                testId="zoom-seg"
              />
            </span>
          </div>
        </div>
      </div>

      <div className="st-gh">{t("look.extras")}</div>
      <div className="st-grp" data-testid="appearance-extras">
        <div className="st-row">
          <div className="st-k">
            <b>{t("look.aura")}</b>
            <span>{t("look.auraHint")}</span>
          </div>
          <div className="st-v">
            <Toggle on={look.aura} label={t("look.aura")} onChange={(on) => s.setLook({ aura: on })} testId="look-aura" />
          </div>
        </div>
        <div className="st-row">
          <div className="st-k">
            <b>{t("look.blobs")}</b>
            <span>{t("look.blobsHint")}</span>
          </div>
          <div className="st-v">
            <Toggle on={look.blobs} label={t("look.blobs")} onChange={(on) => s.setLook({ blobs: on })} testId="look-blobs" />
          </div>
        </div>
        <div className="st-row">
          <div className="st-k">
            <b>{t("look.her")}</b>
            <span>{t("look.herHint")}</span>
          </div>
          <div className="st-v">
            <Toggle
              on={!her.hidden}
              label={t("look.her")}
              onChange={(on) => {
                setHerPrefs({ hidden: !on });
                if (!on && s.ui.panelTab === "her") s.setPanelTab("details");
              }}
              testId="look-her"
            />
          </div>
        </div>
      </div>

      <div className="st-gh">{t("layout.section")}</div>
      <div className="st-grp" data-testid="layout-settings">
        <div className="st-row">
          <div className="st-k">
            <b>{t("layout.view")}</b>
            <span>{t("layout.viewHint")}</span>
          </div>
          <div className="st-v">
            <Seg
              small
              label={t("layout.view")}
              value={layout.config.view}
              options={opts(LAYOUT_VIEWS)}
              onChange={(v) => void saveLayout({ ...layout.config, view: v as LayoutView })}
              disabled={layoutLocked}
              testId="layout-view-seg"
            />
          </div>
        </div>
        {layout.config.view === "lead" && ([
          ["lead.replace", lead.openTarget === "replace", (on: boolean) => ({ openTarget: on ? "replace" as const : "peek" as const })],
          ["lead.focus", lead.quietThreadToasts, (on: boolean) => ({ quietThreadToasts: on })],
          ["lead.scope", lead.multiBotScope === "all-tracked-local", (on: boolean) => ({ multiBotScope: on ? "all-tracked-local" as const : "lead-only" as const })],
        ] as const).map(([key, value, change]) => key === "lead.scope" && s.bots.filter(b => !b.host).length < 2 ? null : (
          <div className="st-row" key={key}>
            <div className="st-k"><b>{t(key)}</b></div>
            <div className="st-v"><Toggle on={value} label={t(key)} disabled={layoutLocked}
              onChange={on => void saveLayout({ ...layout.config, lead: { ...lead, ...change(on) } })} /></div>
          </div>
        ))}
        <div className="st-row">
          <div className="st-k">
            <b>{t("layout.opsBar")}</b>
            <span>{t("layout.opsBarHint")}</span>
          </div>
          <div className="st-v">
            <Toggle
              on={layout.config.topBar.enabled}
              label={t("layout.opsBar")}
              onChange={(on) =>
                void saveLayout({
                  ...layout.config,
                  topBar: { ...layout.config.topBar, enabled: on },
                })
              }
              disabled={layoutLocked}
              testId="layout-ops-bar"
            />
          </div>
        </div>
        <div className="st-row">
          <div className="st-k">
            <b>{t("layout.sidebarCompact")}</b>
            <span>{t("layout.sidebarCompactHint")}</span>
          </div>
          <div className="st-v">
            <Toggle
              on={layout.config.sidebar.compact}
              label={t("layout.sidebarCompact")}
              onChange={(on) =>
                void saveLayout({
                  ...layout.config,
                  sidebar: { ...layout.config.sidebar, compact: on },
                })
              }
              disabled={layoutLocked}
              testId="layout-sidebar-compact"
            />
          </div>
        </div>
        <div className="st-row">
          <div className="st-k">
            <b>{t("layout.guide")}</b>
            <span>{t("layout.guideHint")}</span>
            {guideSavedPath && (
              <div className="ap-layout-note" data-testid="layout-guide-saved">
                {t("layout.guideSaved", { path: guideSavedPath })}
              </div>
            )}
            {(layoutActionError || layout.error) && (
              <div className="ap-layout-err" role="alert" data-testid="layout-settings-err">
                {layoutActionError || layout.error}
              </div>
            )}
          </div>
          <div className="st-v">
            <div className="ap-layout-acts">
              <button
                type="button"
                className="st-btn"
                disabled={layoutBusy}
                onClick={() => void onWriteGuide()}
                data-testid="layout-write-guide"
              >
                {t("layout.writeGuide")}
              </button>
              <button
                type="button"
                className="st-btn"
                disabled={layoutBusy || (!layout.custom && !layout.error)}
                onClick={() => void onResetLayout()}
                data-testid="layout-reset"
              >
                {t("layout.reset")}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
