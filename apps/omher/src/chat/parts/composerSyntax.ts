import type { AgentCommand } from "./commands";
import { codeRanges, type SkillToken } from "./skillTokens";

export type ComposerToken = {
  start: number;
  end: number;
  kind: "skill" | "mention" | "command" | "thread" | "link" | "code";
  label?: string;
};

const leadCommand = /^\s*\/([\w:.-]+)(?=\s|$)/;
const prose = /(?<![^\s([{<="'])(?:@(?:(?:"(?:[^"\\\n]|\\.)+"|'(?:[^'\\\n]|\\.)+')|[^\s@"'`<>,;!?]+)|([a-z][a-z\d+.-]*):\/\/[^\s<>"'`]*)/gi;

/** Only decoration offsets. The composer retains its existing skill and command submission path. */
export function composerSyntax(text: string, skills: readonly SkillToken[], commands: readonly AgentCommand[] | undefined, thread: { start: number; end: number } | null): ComposerToken[] {
  const tokens: ComposerToken[] = skills.map(({ start, end, name }) => ({ start, end, kind: "skill", label: name }));
  if (thread) tokens.push({ ...thread, kind: "thread" });
  const command = leadCommand.exec(text);
  if (command && commands) {
    const start = command[0].indexOf("/");
    const row = commands.find((c) => c.prefix === "/" && c.name.toLowerCase() === command[1].toLowerCase());
    if (row) tokens.push({ start, end: command[0].length, kind: row.kind, ...(row.kind === "skill" ? { label: text.slice(start + 1, command[0].length) } : {}) });
  }

  const code = /[`~]/.test(text) ? codeRanges(text) : [];
  for (const [start, end] of code) tokens.push({ start, end, kind: "code" });
  for (const match of text.matchAll(prose)) {
    const start = match.index;
    if (code.some(([left, right]) => start >= left && start < right)) continue;
    const literal = match[0];
    const scheme = match[1];
    const quoted = literal.startsWith('@"') || literal.startsWith("@'");
    const bodyStart = scheme ? scheme.length + 3 : 1;
    let end = literal.length;
    let balance: { ")": number; "]": number; "}": number } | undefined;
    while (!quoted && end > bodyStart && /[.,;:!?)}\]]/.test(literal[end - 1])) {
      const last = literal[end - 1];
      if (last === ")" || last === "]" || last === "}") {
        if (!balance) {
          balance = { ")": 0, "]": 0, "}": 0 };
          for (let i = bodyStart; i < end; i++) {
            const char = literal[i];
            if (char === "(") balance[")"]++;
            else if (char === "[") balance["]"]++;
            else if (char === "{") balance["}"]++;
            else if (char === ")" || char === "]" || char === "}") balance[char]--;
          }
        }
        if (balance[last] >= 0) break;
        balance[last]++;
      }
      end--;
    }
    if (end <= bodyStart || (scheme && !/^https?$/i.test(scheme))) continue;
    tokens.push({ start, end: start + end, kind: scheme ? "link" : "mention" });
  }
  tokens.sort((a, b) => a.start - b.start);
  let end = 0;
  return tokens.filter((token) => {
    if (token.start < end) return false;
    end = token.end;
    return true;
  });
}
