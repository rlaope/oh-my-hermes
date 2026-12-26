/** Words that ask for something no chat message should carry: the question gets a line that says where it belongs. */
const SECRET = new RegExp([
  String.raw`\b(?:passwords?|passcodes?|passphrases?|(?:one[- ]time|verification|security|recovery|backup) codes?|2fa|otps?)\b`,
  String.raw`(?:\b|_)(?:api|access|secret|private)[- _]?keys?\b|\bcv[vc]2?\b|\b(?:api|access|auth|bearer|refresh)[- _]?tokens?\b|\bpin (?:codes?|numbers?)\b`,
  String.raw`\bwhat(?:['’]s| is) (?:your|the)(?: [\w-]+){0,2} token\b(?! (?:budgets?|limits?|counts?|usage|sizes?))`,
  "비밀 ?번호|비번|패스워드|암호(?!화)|인증 ?(?:번호|코드)|보안 ?코드|일회용 ?(?:번호|코드)|핀 ?번호|(?:API|액세스|접근|비밀|시크릿) ?(?:키|토큰)",
  "パスワード|パスコード|パスフレーズ|(?:認証|確認|セキュリティ|ワンタイム) ?コード|暗証番号|(?:API|アクセス|シークレット|秘密) ?(?:キー|鍵|トークン)",
  "密码|密碼|口令|验证码|驗證碼|[密金][钥鑰]|私[钥鑰]|(?:访问|訪問|存取) ?(?:令牌|权杖|權杖)|API ?令牌",
  // a bare "token" is also what a model counts: only one that is to be handed over
  String.raw`\b(?:paste|enter|send|give|provide|type|share)(?: me| us| in)?(?: the| your| a| this)?(?: [\w-]+)? tokens?\b(?! (?:budgets?|limits?|counts?|usage|costs?|sizes?|prices?)\b)`,
  "토큰(?:을|를)? ?(?:붙여|입력|보내|알려)|トークンを(?:貼|入力|送|教え)|(?:粘贴|貼上|输入|輸入|发送|發送|提供) ?(?:你的|您的)? ?(?:令牌|token)",
].join("|"), "i");
/** Only in capitals: "PIN" ("pin this" is about something else) and names like GITHUB_TOKEN. */
export const asksSecret = (question: string) =>
  SECRET.test(question) || /\bPINs?\b|\b[A-Z][A-Z0-9_]*_(?:TOKEN|SECRET|PASSWORD|PASSWD)\b/.test(question);
