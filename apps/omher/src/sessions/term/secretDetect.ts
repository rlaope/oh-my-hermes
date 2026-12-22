// Pure multilingual password / passphrase / OTP / PIN / sudo prompt detector (BOUNDARY rule 96).
// Recognizes English, Korean, Japanese, and Chinese secret prompts on the active terminal prompt line
// without persisting or logging any secret value.

export type SecretPromptKind = "password" | "passphrase" | "otp" | "pin" | "token";

export interface SecretPromptMatch {
  kind: SecretPromptKind;
  prompt: string;
}

const MAX_PROMPT_LEN = 220;

// Strip ANSI CSI/OSC escape sequences if raw text is passed directly in tests.
// eslint-disable-next-line no-control-regex
const ANSI_RE = /\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~])/g;

const PROMPT_SUFFIX = /[:：]$/;
const SHORT_QUESTION = /^(?:password|passphrase|pin|otp|암호|비밀번호|パスワード|密码)[?？]$/i;
// An English label, instruction, or SSH account prefix. An arbitrary sentence ending in "password:" isn't a prompt.
const EN_START = /^(?:\[sudo\]\s+|[\w.@-]+['’]s\s+|(?:please\s+)?(?:enter|paste|input|provide|type|retype|confirm)\s+|(?:your|new|current|unix|login|ssh|root|user|sudo|vault|keyring|one[- ]?time|verification|auth(?:entication)?|2fa|mfa|yubikey|fido2?|smartcard|api|access)\s+|(?:password|pass\s*phrase|pin|otp|totp|token)\b)/i;

const PATTERNS: { kind: SecretPromptKind; re: RegExp }[] = [
  // OTP / 2FA / verification code (EN / KO / JA / ZH)
  {
    kind: "otp",
    re: /(?:(?:^|[\s([\]'"`])(?:one[- ]?time\s+(?:password|passcode|code)|verification\s+code|auth(?:entication)?\s+code|2fa\s+code|mfa\s+code|totp|otp)\b|보안\s*코드|인증\s*코드|일회용\s*(?:암호|비밀번호|코드)|ワンタイムパスワード|認証コード|確認コード|验证码|动态口令|一次性密码)[^:\n]{0,40}[:：？?]\s*$/i,
  },
  // PIN (EN / KO / JA / ZH)
  {
    kind: "pin",
    re: /(?:(?:^|[\s([\]'"`])(?:enter\s+(?:your\s+)?pin|pin(?:\s+code)?|yubikey\s+pin|fido2?\s+pin|smartcard\s+pin)\b|pin\s*번호|핀\s*번호|暗証番号|ピンコード|PIN码)[^:\n]{0,30}[:：？?]\s*$/i,
  },
  // Passphrase / SSH / GPG key (EN / KO / JA / ZH)
  {
    kind: "passphrase",
    re: /(?:pass\s*phrase|패스\s*프레이즈|비밀\s*문구|암호\s*문구|パスフレーズ|密钥短语|口令短语)[^:\n]{0,60}[:：？?]\s*$/i,
  },
  // API token / secret key prompt (EN / KO / JA / ZH)
  {
    kind: "token",
    re: /(?:(?:^|[\s([\]'"`])(?:(?:enter|paste|input|provide)\s+(?:your\s+)?(?:api\s+|access\s+|auth\s+|personal\s+|secret\s+)?(?:token|secret|key)|(?:api|access|auth)\s*token)\b|액세스\s*토큰|인증\s*토큰|비밀\s*키|トークンを入力|シークレットキー|访问令牌|密钥)[^:\n]{0,40}[:：？?]\s*$/i,
  },
  // sudo / password prompts (EN / KO / JA / ZH)
  {
    kind: "password",
    re: /(?:^\[sudo\]\s+[^:\n]{0,80}|(?:enter\s+)?(?:current\s+|new\s+|retype\s+|confirm\s+|unix\s+|login\s+|ssh\s+|root\s+|user\s+|sudo\s+|vault\s+|keyring\s+)?password(?:\s+for\s+[^:\n]{1,60})?|(?:현재\s+|새\s+|루트\s+|사용자\s+|관리자\s+)?(?:비밀\s*번호|암호)(?:\s*\([^)\n]{1,40}\))?|パスワード(?:を入力)?|请输入密码|用户密码|登录密码|密码)[^:\n]{0,60}[:：？?]\s*$/i,
  },
];

// Exclude lines that clearly look like code assignments, JSON, YAML, or prose rather than an interactive prompt.
const NON_PROMPT_PREFIX = /^\s*(?:const|let|var|export|import|return|function|def|class|if|for|while|\/\/|\/\*|\*|#|--|\{.*"|"[a-zA-Z0-9_-]+"\s*:)/;

export function detectSecretPromptLine(rawLine: string): SecretPromptMatch | null {
  if (!rawLine) return null;
  const line = rawLine.replace(ANSI_RE, "").trimEnd();
  if (!line || line.length > MAX_PROMPT_LEN) return null;
  if (!PROMPT_SUFFIX.test(line) && !SHORT_QUESTION.test(line.trim())) return null;
  if (NON_PROMPT_PREFIX.test(line)) return null;
  const trimmed = line.trim();
  if (/[?？]/.test(trimmed) && !SHORT_QUESTION.test(trimmed)) return null;
  if (/^[\x20-\x7e]+$/.test(trimmed) && !EN_START.test(trimmed)) return null;
  for (const { kind, re } of PATTERNS) {
    if (re.test(trimmed)) {
      return { kind, prompt: trimmed };
    }
  }
  return null;
}

/** Checks the last non-empty active prompt line in the terminal viewport (skipping trailing blank rows). */
export function detectSecretPrompt(lines: readonly string[]): SecretPromptMatch | null {
  for (let i = lines.length - 1; i >= 0; i--) {
    const text = lines[i]?.trim();
    if (!text) continue;
    return detectSecretPromptLine(lines[i]);
  }
  return null;
}
