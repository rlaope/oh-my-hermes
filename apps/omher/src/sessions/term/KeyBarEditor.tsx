// Customizable mobile terminal key bar editor (BOUNDARY rule 96).
// Allows reordering, removing, adding agent chord presets, creating up to 64 custom user keys/macros,
// Undo, and Reset defaults. Mounted both inside Settings > Terminal and as a quick sheet from TermKeys.
import "./term-keys.css";
import { useState, useSyncExternalStore } from "react";
import { t } from "../../i18n";
import { holdImeEnter } from "../../lib/ime";
import { useTermSheet } from "./useTermSheet";
import {
  addCustomKey,
  addPresetKey,
  AGENT_KEY_PRESETS,
  canUndoKeyBar,
  countCustomKeys,
  MAX_CUSTOM_KEYS,
  moveKeyItem,
  readKeyBarConfig,
  removeKeyItem,
  resetKeyBarConfig,
  subscribeKeyBarConfig,
  undoKeyBarConfig,
  writeKeyBarConfig,
  type KeyBarItem,
} from "./keyBarConfig";

function itemLabel(item: KeyBarItem): string {
  if (item.kind === "action") {
    switch (item.action) {
      case "paste":
        return t("tkeys.paste");
      case "upload":
        return t("tkeys.uploadFile");
      case "camera":
        return t("tkeys.camera");
      case "pasteImage":
        return t("tkeys.pasteImage");
      case "select":
        return t("tkeys.select");
      case "secret":
        return t("tkeys.secret");
      case "find":
        return t("nav.search");
      case "edit":
        return t("tkeys.editBar");
    }
  }
  return item.label;
}

export function KeyBarEditor({ onClose, modal }: { onClose?: () => void; modal?: boolean }) {
  const cfg = useSyncExternalStore(subscribeKeyBarConfig, readKeyBarConfig, readKeyBarConfig);
  const [label, setLabel] = useState("");
  const [text, setText] = useState("");
  const [withCtrl, setWithCtrl] = useState(false);
  const [withAlt, setWithAlt] = useState(false);
  const [withShift, setWithShift] = useState(false);
  const customCount = countCustomKeys(cfg.items);
  const atLimit = customCount >= MAX_CUSTOM_KEYS;

  const handleAdd = (e: React.FormEvent) => {
    e.preventDefault();
    const next = addCustomKey(cfg, { label, text, ctrl: withCtrl, alt: withAlt, shift: withShift });
    if (!next) return;
    writeKeyBarConfig(next);
    setLabel("");
    setText("");
    setWithCtrl(false);
    setWithAlt(false);
    setWithShift(false);
  };

  const body = (
    <div className="kbe-body" data-testid="keybar-editor">
      <div className="kbe-head">
        <span className="kbe-title">{t("tkeys.keybarTitle")}</span>
        <div className="kbe-head-acts">
          <button
            type="button"
            className="kbe-btn"
            disabled={!canUndoKeyBar()}
            onClick={() => undoKeyBarConfig()}
            data-testid="keybar-undo"
          >
            {t("tkeys.undo")}
          </button>
          <button
            type="button"
            className="kbe-btn"
            onClick={() => resetKeyBarConfig()}
            data-testid="keybar-reset"
          >
            {t("tkeys.reset")}
          </button>
          {onClose && (
            <button type="button" className="kbe-btn kbe-close" onClick={onClose} data-testid="keybar-close">
              {t("page.close")}
            </button>
          )}
        </div>
      </div>
      <p className="kbe-hint">{t("tkeys.keybarHint")}</p>

      <div className="kbe-list" data-testid="keybar-items">
        {cfg.items.map((item, idx) => (
          <div key={item.id} className="kbe-row" data-testid={`keybar-item-${item.id}`}>
            <span className="kbe-chip">{itemLabel(item)}</span>
            <div className="kbe-row-acts">
              <button
                type="button"
                className="kbe-mini"
                aria-label={`${itemLabel(item)} · ${t("tkeys.moveLeft")}`}
                disabled={idx === 0}
                onClick={() => writeKeyBarConfig(moveKeyItem(cfg, idx, -1))}
                data-testid={`keybar-left-${item.id}`}
              >
                ←
              </button>
              <button
                type="button"
                className="kbe-mini"
                aria-label={`${itemLabel(item)} · ${t("tkeys.moveRight")}`}
                disabled={idx === cfg.items.length - 1}
                onClick={() => writeKeyBarConfig(moveKeyItem(cfg, idx, 1))}
                data-testid={`keybar-right-${item.id}`}
              >
                →
              </button>
              <button
                type="button"
                className="kbe-mini"
                aria-label={`${itemLabel(item)} · ${t("tkeys.removeKey")}`}
                disabled={cfg.items.length <= 1 || (item.kind === "action" && item.action === "edit")}
                onClick={() => writeKeyBarConfig(removeKeyItem(cfg, item.id))}
                data-testid={`keybar-remove-${item.id}`}
              >
                ×
              </button>
            </div>
          </div>
        ))}
      </div>

      <div className="kbe-sec">{t("tkeys.presets")}</div>
      <div className="kbe-presets" data-testid="keybar-presets">
        {AGENT_KEY_PRESETS.map((preset) => {
          const added = cfg.items.some((x) => x.id === preset.id);
          return (
            <button
              key={preset.id}
              type="button"
              className={`kbe-preset${added ? " on" : ""}`}
              disabled={added}
              onClick={() => writeKeyBarConfig(addPresetKey(cfg, preset))}
              data-testid={`keybar-preset-${preset.id}`}
            >
              {preset.kind !== "action" ? preset.label : preset.id}
            </button>
          );
        })}
      </div>

      <div className="kbe-sec">
        {t("tkeys.customAdd")} ({customCount}/{MAX_CUSTOM_KEYS})
      </div>
      {atLimit ? (
        <div className="kbe-limit" role="status">
          {t("tkeys.customLimit", { max: MAX_CUSTOM_KEYS })}
        </div>
      ) : (
        <form className="kbe-form" onSubmit={handleAdd} onKeyDown={holdImeEnter} data-testid="keybar-custom-form">
          <input
            type="text"
            className="field kbe-in"
            placeholder={t("tkeys.customLabel")}
            aria-label={t("tkeys.customLabel")}
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            maxLength={16}
            autoComplete="off"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            data-testid="keybar-custom-label"
          />
          <input
            type="text"
            className="field kbe-in"
            placeholder={t("tkeys.customText")}
            aria-label={t("tkeys.customText")}
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={256}
            autoComplete="off"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            data-testid="keybar-custom-text"
          />
          <div className="kbe-mods">
            {(
              [
                ["Ctrl", withCtrl, setWithCtrl],
                ["Alt", withAlt, setWithAlt],
                ["Shift", withShift, setWithShift],
              ] as const
            ).map(([name, val, setVal]) => (
              <label key={name} className="kbe-mod">
                <input type="checkbox" checked={val} onChange={(e) => setVal(e.target.checked)} /> {name}
              </label>
            ))}
            <button
              type="submit"
              className="kbe-btn kbe-primary"
              disabled={!label.trim() || !text}
              data-testid="keybar-custom-submit"
            >
              {t("tkeys.add")}
            </button>
          </div>
        </form>
      )}
    </div>
  );

  const sheet = useTermSheet(onClose);
  if (!modal) return body;
  return (
    <div
      ref={sheet}
      className="term-sheet-scrim"
      role="dialog"
      aria-modal="true"
      aria-label={t("tkeys.keybarTitle")}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose?.();
      }}
      data-testid="keybar-editor-modal"
    >
      <div className="term-sheet">{body}</div>
    </div>
  );
}
