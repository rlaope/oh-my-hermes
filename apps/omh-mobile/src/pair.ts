// The line the setup screen copies: the computer's side of the link in one command (docs/OMH-MOBILE.md, Pairing).

/** One POSIX shell word: single quotes, with each `'` closed, escaped and reopened. */
export function shellQuote(text: string): string {
  return `'${text.replace(/'/g, `'\\''`)}'`;
}

/** `omh mobile pair --allow-interactive '<public key line>'`, ready to paste into a terminal on the computer. */
export function pairCommand(publicKey: string): string {
  return `omh mobile pair --allow-interactive ${shellQuote(publicKey.trim())}`;
}
