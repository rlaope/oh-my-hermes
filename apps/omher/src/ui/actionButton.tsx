import type { MouseEventHandler } from "react";

type Click = MouseEventHandler<HTMLButtonElement>;

// Return the native button directly so the caller still owns its events and position in the tree.
export function actionButton(className: string, onClick: Click, testId: string, label: string) {
  return (
    <button type="button" className={className} onClick={onClick} data-testid={testId}>
      {label}
    </button>
  );
}

export function guardedButton(className: string, disabled: boolean | undefined, onClick: Click, testId: string, label: string) {
  return (
    <button type="button" className={className} disabled={disabled} onClick={onClick} data-testid={testId}>
      {label}
    </button>
  );
}
