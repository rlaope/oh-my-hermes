// Bundled "What's new" notes for omher releases, shown once on the first launch after an update
// (matching src/tui/whats_new.py for the OMH TUI).
//
// Each omher release adds 3-5 one-line user-visible items from its `CHANGELOG.md` section here;
// `whatsNew.test.ts` fails if the bundled app version has no valid entry, so a release cannot ship without notes.
// Only a single version string is persisted locally (`omher.whatsNew.shown`); no network call is made.
import { useSyncExternalStore } from "react";
import pkg from "../../package.json";
import type { Lang } from "../i18n";

/** Version embedded in this copy of omher (matches package.json, tauri.conf.json, Cargo.toml). */
export const BUNDLED_VERSION: string = pkg.version;

/** Last version whose What's new dialog this install recorded (local storage only, single version string). */
export const WHATS_NEW_SHOWN_KEY = "omher.whatsNew.shown";

/** Hand-written user-visible changes per omher release, taken from `CHANGELOG.md`. */
export const WHATS_NEW: Readonly<Record<string, readonly string[]>> = {
  "1.4.0": [
    "Terminals can have a gradient, your own picture or one of eight new themes behind the text",
    "Bots ask for logins, codes, keys and passwords on a secure card on your computer",
    "Settings › Connections shows every connection and manages a bot's site logins and password managers",
    "Your answers to a bot's questions are kept as you pick them, and you choose how long a bot waits",
    "The phone page is for bots only: chats, what needs your answer, Rooms and settings",
  ],
  "1.3.10": [
    "Approval cards show the full command and warn when hidden parts are masked",
    "Scheduled job approvals let you pick individual jobs with checkboxes",
    "Unread counts and typing dots show directly on each bot's avatar",
    "Rooms, New bot, and the sidebar fit phones and short windows cleanly",
    "Attached images and files follow messages into threads and stay after reload",
  ],
  "1.3.9": [
    "The Agents sidebar tab restores structured rows grouped by state",
    "Chats reattach after reconnect and refresh Elsewhere lists",
    "Usage meters update right away after /login to a different account",
    "Multi-bot rooms follow your latest messages and keep readable chat width",
  ],
};


/** Hand-written translations of the release notes for each supported desktop language. */
export const WHATS_NEW_LOCALIZED: Readonly<
  Record<string, Partial<Record<Exclude<Lang, "en">, readonly string[]>>>
> = {
  "1.4.0": {
    zh: [
      "终端文字背景现在可使用渐变、自己的图片或八款新主题",
      "机器人会通过电脑上的安全卡片请求登录信息、验证码、密钥和密码",
      "“设置 › 连接”会显示所有连接，并可管理机器人的网站登录和密码管理器",
      "你可以边选择边保存对机器人问题的回答，也可以设置机器人等待多久",
      "手机页面专为机器人设计：聊天、待你处理的事项、房间和设置",
    ],
    ja: [
      "ターミナルの文字の背景に、グラデーションや自分の画像、8種類の新しいテーマを設定できます",
      "ログイン情報、コード、キー、パスワードは、パソコン上の安全なカードでボットに渡せます",
      "「設定 › 接続」からすべての接続を確認し、ボットのサイトログインやパスワードマネージャーを管理できます",
      "ボットへの回答は選びながら保存され、ボットの待ち時間も設定できます",
      "スマートフォンのページはボット専用です。チャット、対応が必要な項目、ルーム、設定を利用できます",
    ],
    ko: [
      "터미널 글자 뒤에 그라데이션, 내 사진 또는 새 테마 8개를 배경으로 설정할 수 있어요",
      "봇이 로그인 정보, 코드, 키, 비밀번호를 요청하면 컴퓨터의 보안 카드에 입력해요",
      "설정 › 연결에서 모든 연결을 확인하고 봇의 사이트 로그인과 비밀번호 관리자를 관리해요",
      "봇의 질문에 답을 고르는 즉시 저장되고, 봇이 기다릴 시간도 정할 수 있어요",
      "모바일 페이지는 봇 전용이에요. 채팅, 답변이 필요한 항목, 룸과 설정을 볼 수 있어요",
    ],
  },
  "1.3.10": {
    zh: [
      "审批卡片会显示完整命令，并提示隐藏部分已被遮挡",
      "审批定时任务时，可以通过复选框逐项选择任务",
      "未读数量和输入状态提示会直接显示在每个机器人的头像上",
      "房间、新建机器人和侧边栏在手机及较矮的窗口中显示更合适",
      "附加的图片和文件会随消息进入线程，并在重新加载后保留",
    ],
    ja: [
      "承認カードにコマンド全体が表示され、隠された部分がマスクされている場合は警告します",
      "スケジュール済みジョブの承認では、チェックボックスで個別に選べます",
      "未読数と入力中の表示が各ボットのアバターに直接表示されます",
      "ルーム、新しいボット、サイドバーがスマートフォンや高さの低いウィンドウに収まります",
      "添付した画像やファイルはメッセージと一緒にスレッドへ引き継がれ、再読み込み後も残ります",
    ],
    ko: [
      "승인 카드에 전체 명령이 표시되고 가려진 부분이 있으면 알려 줘요",
      "예약 작업 승인 시 체크박스로 작업을 하나씩 선택할 수 있어요",
      "읽지 않은 메시지 수와 입력 중 표시가 각 봇 아바타에 바로 나타나요",
      "룸, 새 봇, 사이드바가 휴대폰과 높이가 낮은 창에서도 보기 좋게 맞춰져요",
      "첨부한 이미지와 파일이 스레드의 메시지에 따라가고 새로고침 후에도 남아요",
    ],
  },
  "1.3.9": {
    zh: [
      "“代理”侧边栏标签恢复了按状态分组的结构化列表",
      "重新连接后聊天会重新接入，并刷新“其他位置”列表",
      "使用 /login 切换账号后，用量仪表会立即更新",
      "多机器人房间会跟随你最新发送的消息，并保持舒适的聊天宽度",
    ],
    ja: [
      "サイドバーの「エージェント」タブに、状態ごとにまとまった一覧が戻りました",
      "再接続後にチャットが再び接続され、「ほかの場所」の一覧も更新されます",
      "/login で別のアカウントに切り替えると、使用量メーターがすぐ更新されます",
      "複数ボットのルームは最新のメッセージに追従し、読みやすいチャット幅を保ちます",
    ],
    ko: [
      "에이전트 사이드바 탭에 상태별로 묶인 구조화된 목록이 다시 표시돼요",
      "다시 연결하면 채팅이 재연결되고 다른 위치 목록도 새로고침돼요",
      "/login으로 다른 계정에 로그인하면 사용량 표시가 바로 업데이트돼요",
      "여러 봇이 있는 룸은 최신 메시지를 따라가고 읽기 편한 채팅 폭을 유지해요",
    ],
  },
};

export function whatsNewItems(version: string, language: Lang = "en"): readonly string[] {
  const clean = version.trim();
  return (language === "en" ? undefined : WHATS_NEW_LOCALIZED[clean]?.[language]) ?? WHATS_NEW[clean] ?? [];
}

export function readShownVersion(storage: Pick<Storage, "getItem"> | null): string | null {
  try {
    const raw = storage?.getItem(WHATS_NEW_SHOWN_KEY);
    if (typeof raw !== "string") return null;
    const clean = raw.trim();
    return clean || null;
  } catch {
    return null;
  }
}

export function writeShownVersion(storage: Pick<Storage, "setItem"> | null, version: string): boolean {
  const clean = version.trim();
  if (!clean || !storage) return false;
  try {
    storage.setItem(WHATS_NEW_SHOWN_KEY, clean);
    return true;
  } catch {
    return false;
  }
}

export type LaunchDecision = {
  /** Queue the dialog to appear once startup settles. */
  show: boolean;
  /** Record `version` silently now (fresh install or a version with no bundled notes). */
  recordNow: boolean;
};

/**
 * Pure launch policy:
 * - Same version as recorded: quiet.
 * - Version has no bundled notes (e.g., dev/e2e stub): record quietly, never show an empty dialog.
 * - Fresh install (nothing recorded and no pending update completed): record quietly, show nothing.
 * - Version changed from a previously recorded one, or a pending update (restart or quit/Later) just completed:
 *   show once for this version; dismissing records it so it does not reappear.
 */
export function evaluateWhatsNewLaunch(
  version: string,
  opts: { updated: boolean; storage: Pick<Storage, "getItem"> | null },
): LaunchDecision {
  const clean = version.trim();
  if (!clean) return { show: false, recordNow: false };
  const shown = readShownVersion(opts.storage);
  if (shown === clean) return { show: false, recordNow: false };
  if (whatsNewItems(clean).length === 0) return { show: false, recordNow: true };
  if (shown === null && !opts.updated) return { show: false, recordNow: true };
  return { show: true, recordNow: false };
}

export type WhatsNewState = {
  /** Queued automatically after an update; displayed once startup and RestorePicker are out of the way. */
  pendingAuto: string | null;
  /** Opened explicitly by the person (Settings › General). */
  manual: string | null;
};

const EMPTY: WhatsNewState = { pendingAuto: null, manual: null };
let state: WhatsNewState = EMPTY;
let dismissedThisRun: string | null = null;
let boundStorage: Storage | null = null;
const subs = new Set<() => void>();

function setState(next: WhatsNewState): void {
  if (next.pendingAuto === state.pendingAuto && next.manual === state.manual) return;
  state = next;
  for (const fn of subs) fn();
}

function defaultStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function getWhatsNew(): WhatsNewState {
  return state;
}

export function subscribeWhatsNew(fn: () => void): () => void {
  subs.add(fn);
  return () => void subs.delete(fn);
}

export function useWhatsNew(): WhatsNewState {
  return useSyncExternalStore(subscribeWhatsNew, getWhatsNew, getWhatsNew);
}

/**
 * Called at updater boot once the running version is known. Idempotent across BridgeGate -> App remounts:
 * if `version` is already queued or dismissed in this page run, a second boot call does nothing.
 */
export function noteLaunchVersion(
  version: string,
  opts: { updated: boolean; storage: Storage | null },
): void {
  const clean = version.trim();
  if (!clean) return;
  boundStorage = opts.storage;
  if (state.pendingAuto === clean || dismissedThisRun === clean) return;
  const decision = evaluateWhatsNewLaunch(clean, opts);
  if (decision.recordNow) {
    writeShownVersion(opts.storage, clean);
    return;
  }
  if (decision.show) {
    setState({ ...state, pendingAuto: clean });
  }
}

/** Re-open the What's new dialog on demand (Settings › General). */
export function openWhatsNew(version?: string | null): void {
  const clean = (version ?? "").trim() || BUNDLED_VERSION;
  setState({ ...state, manual: clean });
}

/**
 * Dismiss the currently visible What's new dialog.
 * - Closing a manual view leaves stored state untouched unless it also covers the same queued auto version.
 * - Closing an automatic post-update view records the version so it does not appear again.
 */
export function dismissWhatsNew(storage?: Storage | null): void {
  if (state.manual !== null) {
    const closingManual = state.manual;
    if (state.pendingAuto === closingManual) {
      const st = storage !== undefined ? storage : boundStorage ?? defaultStorage();
      writeShownVersion(st, closingManual);
      dismissedThisRun = closingManual;
      setState({ pendingAuto: null, manual: null });
    } else {
      setState({ ...state, manual: null });
    }
    return;
  }
  if (state.pendingAuto !== null) {
    const version = state.pendingAuto;
    const st = storage !== undefined ? storage : boundStorage ?? defaultStorage();
    writeShownVersion(st, version);
    dismissedThisRun = version;
    setState({ ...state, pendingAuto: null });
  }
}

/** Reset module state between unit tests. */
export function resetWhatsNewForTests(): void {
  state = EMPTY;
  dismissedThisRun = null;
  boundStorage = null;
  for (const fn of subs) fn();
}
