/** A command with each character that draws nothing or reorders the line as its escape. Hermes sends it so already; an
 *  agent of a terminal session does not. */
export const written = (command: string) =>
  command.replace(/(?![\n\t])[\p{C}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}\u2800]/gu, (ch) => {
    const hex = ch.codePointAt(0)!.toString(16);
    return hex.length > 4 ? `\\u{${hex}}` : hex.length > 2 ? `\\u${hex.padStart(4, "0")}` : `\\x${hex.padStart(2, "0")}`;
  });
