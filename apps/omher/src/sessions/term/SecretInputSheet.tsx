// Multilingual password / secret input shield sheet (BOUNDARY rule 96).
// Keep the value in the input element only. The dock rechecks the prompt before Submit or Cancel.
import { useId, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { t } from "../../i18n";
import { useTermSheet } from "./useTermSheet";
import { holdImeEnter } from "../../lib/ime";

export function SecretInputSheet({
  prompt,
  onSubmit,
  onCancel,
}: {
  prompt: string;
  onSubmit: (secret: string) => void;
  onCancel: () => void;
}) {
  const privacy = useId();
  const [revealed, setRevealed] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => {
    const input = inputRef.current;
    return () => {
      if (input) input.value = "";
    };
  }, []);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const input = inputRef.current;
    if (!input) return;
    const secret = input.value;
    input.value = "";
    onSubmit(secret);
  };

  const handleCancel = () => {
    if (inputRef.current) inputRef.current.value = "";
    onCancel();
  };

  const sheet = useTermSheet(handleCancel, "input");
  return (
    <div
      ref={sheet}
      className="term-sheet-scrim"
      role="dialog"
      aria-modal="true"
      aria-label={t("tkeys.secretTitle")}
      onClick={(e) => {
        if (e.target === e.currentTarget) handleCancel();
      }}
      data-testid="secret-input-sheet"
    >
      <form className="term-sheet term-secret-sheet" onSubmit={handleSubmit} onKeyDown={holdImeEnter}>
        <div className="kbe-head">
          <span className="kbe-title">{t("tkeys.secretTitle")}</span>
          <button type="button" className="kbe-btn" onClick={() => setRevealed((v) => !v)} data-testid="secret-toggle-vis">
            {t(revealed ? "tkeys.secretHide" : "tkeys.secretShow")}
          </button>
        </div>
        {prompt && (
          <div className="term-secret-prompt" data-testid="secret-prompt-text">
            {prompt}
          </div>
        )}
        <p className="kbe-hint" id={privacy}>{t("tkeys.secretPrivacy")}</p>
        <input
          ref={inputRef}
          type={revealed ? "text" : "password"}
          className="field term-secret-in"
          placeholder={t("tkeys.secretPlaceholder")}
          aria-label={t("tkeys.secretPlaceholder")}
          aria-describedby={privacy}
          autoComplete="off"
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
          data-testid="secret-input-field"
        />
        <div className="term-select-acts">
          <button type="button" className="kbe-btn" onClick={handleCancel} data-testid="secret-cancel">
            {t("tkeys.secretCancel")}
          </button>
          <button type="submit" className="kbe-btn kbe-primary" data-testid="secret-submit">
            {t("tkeys.secretSubmit")}
          </button>
        </div>
      </form>
    </div>
  );
}
