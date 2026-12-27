// The words of the app's own two screens, in omher's four languages: [en, ko, ja, zh]. The language and the theme are the
// ones picked in the chat's Settings (`omher.lang`, `omher.theme`, same origin), or the phone's before that. Text between
// backticks is drawn as code (ui.tsx `Words`). `help.*` are omher's own sentences (`phone.app.*`), held to them by
// texts.test.ts.
export const LANGS = ["en", "ko", "ja", "zh"] as const;
export type Lang = (typeof LANGS)[number];

export const TEXTS = {
  back: ["Back", "뒤로", "戻る", "返回"],
  "lock.title": ["The app is locked", "앱이 잠겨 있어요", "アプリはロックされています", "应用已锁定"],
  "lock.ask": ["Unlock your bot chat", "봇 채팅 잠금 해제", "ボットのチャットのロックを解除", "解锁机器人聊天"],
  "lock.open": ["Unlock", "잠금 해제", "ロックを解除", "解锁"],
  "setup.title": ["Connect to your computer", "컴퓨터에 연결하기", "コンピューターに接続", "连接电脑"],
  "setup.lede": [
    "The phone signs in over SSH with its own key. It never asks for or keeps a password.",
    "폰은 자기 키를 써서 SSH로 로그인해요. 비밀번호를 묻거나 저장하지 않아요.",
    "スマホは専用の鍵を使って SSH でログインします。パスワードを尋ねたり保存したりしません。",
    "手机使用自己的密钥通过 SSH 登录，不会询问或保存密码。",
  ],
  "setup.pair": ["Pair this phone", "이 폰 페어링하기", "このスマホをペアリング", "配对这部手机"],
  "setup.trust": [
    "Pair only a phone you trust. It can chat with your bots and allow what they ask for, so through them it can read files and run commands on the computer. It gets no terminal of its own.",
    "믿을 수 있는 폰만 페어링하세요. 폰에서 봇과 대화하고 봇의 요청을 허용할 수 있어서, 봇을 통해 컴퓨터의 파일을 읽고 명령을 실행할 수 있어요. 폰에서 터미널은 쓸 수 없어요.",
    "信頼できるスマホだけをペアリングしてください。スマホからボットと会話し、ボットの要求を許可できるので、ボットを通じてコンピューターのファイルを読んだりコマンドを実行したりできます。スマホでターミナルは使えません。",
    "只配对你信任的手机。手机可以和机器人聊天并允许它们的请求，因此能通过机器人读取电脑上的文件并运行命令。手机上不能使用终端。",
  ],
  "setup.run": [
    "Run this in a terminal on your computer. It adds the phone's key to `~/.ssh/authorized_keys` and shows the host, user and fingerprint.",
    "컴퓨터의 터미널에서 이 명령을 실행하세요. 폰의 키가 `~/.ssh/authorized_keys`에 추가되고 호스트, 사용자, 지문이 표시돼요.",
    "コンピューターのターミナルでこのコマンドを実行してください。スマホの鍵が `~/.ssh/authorized_keys` に追加され、ホスト、ユーザー、フィンガープリントが表示されます。",
    "在电脑的终端里运行这条命令。它会把手机的密钥加入 `~/.ssh/authorized_keys`，并显示主机、用户和指纹。",
  ],
  "setup.copyCommand": ["Copy command", "명령 복사", "コマンドをコピー", "复制命令"],
  "setup.newKey": ["Make a new key", "새 키 만들기", "新しい鍵を作る", "创建新密钥"],
  "setup.copyKey": ["Copy key", "키 복사", "鍵をコピー", "复制密钥"],
  copied: ["Copied", "복사했어요", "コピーしました", "已复制"],
  "setup.computer": ["The computer", "컴퓨터", "コンピューター", "电脑"],
  "field.name": ["Name", "이름", "名前", "名称"],
  "field.host": ["Host", "호스트", "ホスト", "主机"],
  "field.user": ["User", "사용자", "ユーザー", "用户"],
  "field.port": ["Port", "포트", "ポート", "端口"],
  "field.hostHint": ["studio.local or 100.64.0.2", "studio.local 또는 100.64.0.2", "studio.local または 100.64.0.2", "studio.local 或 100.64.0.2"],
  "field.userHint": ["Your user name there", "컴퓨터의 사용자 이름", "そこでのユーザー名", "电脑上的用户名"],
  "setup.network": [
    "When you check, Android asks about nearby devices. Allow it, so that the app can reach your computer on this Wi-Fi.",
    "확인을 누르면 Android가 근처 기기 권한을 물어요. 허용해야 이 Wi-Fi에 있는 컴퓨터에 연결할 수 있어요.",
    "確認を押すと、Android が付近のデバイスについて尋ねます。この Wi-Fi のコンピューターに接続するには許可してください。",
    "点击检查时，Android 会询问附近的设备权限。请允许，这样应用才能连接此 Wi-Fi 中的电脑。",
  ],
  check: ["Check the computer", "컴퓨터 확인하기", "コンピューターを確認", "检查电脑"],
  checking: ["Checking the computer…", "컴퓨터 확인 중…", "コンピューターを確認中…", "正在检查电脑…"],
  "code.hint": [
    "Or scan the code in omher: Settings > General > Phone app. You can also paste its link into Host.",
    "omher의 설정 > 일반 > 폰 앱에 있는 코드를 스캔해도 돼요. 코드의 링크를 호스트 칸에 붙여 넣어도 돼요.",
    "omher の「設定 > 一般 > スマホアプリ」にあるコードをスキャンすることもできます。コードのリンクを「ホスト」に貼り付けてもかまいません。",
    "也可以扫描 omher 中“设置 > 通用 > 手机应用”里的二维码，或把其中的链接粘贴到“主机”。",
  ],
  "code.title": ["Connect to {name}?", "{name} 컴퓨터에 연결할까요?", "{name} に接続しますか？", "连接到 {name}？"],
  "code.help": [
    "Go on only if you scanned this code on your own computer. The app connects only to a computer that shows this fingerprint.",
    "내 컴퓨터 화면에서 직접 스캔한 코드일 때만 계속하세요. 앱은 이 지문을 보여 주는 컴퓨터에만 연결해요.",
    "自分のコンピューターの画面でスキャンしたコードの場合だけ続けてください。アプリは、このフィンガープリントを示すコンピューターにだけ接続します。",
    "只有当这个二维码是从你自己的电脑上扫描的时才继续。应用只会连接显示此指纹的电脑。",
  ],
  "code.connect": ["Connect", "연결하기", "接続", "连接"],
  "key.new": ["Check the computer's fingerprint", "컴퓨터의 지문을 확인하세요", "フィンガープリントを確認", "核对电脑的指纹"],
  "key.shown": ["This computer shows", "이 컴퓨터의 지문", "このコンピューターの表示", "这台电脑显示"],
  "key.compare": [
    "Compare it with the fingerprint `omh mobile pair` showed, or with what this prints on the computer. Pin it only if they match: later connections must show this same key.",
    "`omh mobile pair`가 보여 준 지문이나, 컴퓨터에서 아래 명령을 실행해 나온 지문과 비교하세요. 같을 때만 고정하세요. 다음부터는 이 키를 보여 주는 컴퓨터에만 연결해요.",
    "`omh mobile pair` が表示したフィンガープリント、またはコンピューターで下のコマンドを実行した結果と比べてください。一致した場合だけ固定してください。以後は同じ鍵のコンピューターにだけ接続します。",
    "请与 `omh mobile pair` 显示的指纹比较，或与在电脑上运行下面命令得到的指纹比较。只有一致时才固定。以后只会连接显示同一密钥的电脑。",
  ],
  "key.pin": ["Pin and continue", "고정하고 계속", "固定して続ける", "固定并继续"],
  "key.same": ["The key matches the pinned one", "고정한 키와 같아요", "固定した鍵と一致しています", "与已固定的密钥一致"],
  continue: ["Continue", "계속", "続ける", "继续"],
  "key.changed": ["The computer's key changed", "컴퓨터의 키가 바뀌었어요", "コンピューターの鍵が変わりました", "电脑的密钥已更改"],
  "key.pinned": ["Pinned", "고정한 지문", "固定済み", "已固定"],
  "key.now": ["The computer now shows", "지금 컴퓨터의 지문", "現在の表示", "电脑现在显示"],
  "key.changedHelp": [
    "The app won't connect with this key. If the computer was reinstalled or its SSH keys were made again, check the new fingerprint on the computer and trust it. If not, something may be between the phone and the computer.",
    "이 키로는 연결하지 않아요. 컴퓨터를 다시 설치했거나 SSH 키를 새로 만들었다면, 컴퓨터에서 새 지문을 확인한 뒤 신뢰하세요. 그런 적이 없다면 누군가 폰과 컴퓨터 사이에 끼어든 것일 수 있어요.",
    "この鍵では接続しません。コンピューターを再インストールしたか SSH の鍵を作り直した場合は、コンピューターで新しいフィンガープリントを確認してから信頼してください。心当たりがなければ、スマホとコンピューターの間に何かが入り込んでいる可能性があります。",
    "应用不会用这个密钥连接。如果电脑重装过系统或重新生成了 SSH 密钥，请在电脑上核对新指纹后再信任。如果没有，手机和电脑之间可能有人介入。",
  ],
  "key.trust": ["Trust the new key", "새 키 신뢰하기", "新しい鍵を信頼", "信任新密钥"],
  forget: ["Forget this computer", "이 컴퓨터 지우기", "このコンピューターを削除", "移除这台电脑"],
  "forget.ask": ["Forget {name}?", "{name} 컴퓨터를 지울까요?", "{name} を削除しますか？", "移除 {name}？"],
  "forget.help": [
    "This deletes the computer's address, this phone's key, the widgets' data and your unsent drafts from the phone. Your bots and chats stay on the computer. There, `omh mobile pair --list` shows this phone until you remove it with `omh mobile unpair`.",
    "컴퓨터 주소, 이 폰의 키, 위젯 데이터, 보내지 않은 글이 폰에서 지워져요. 봇과 대화는 컴퓨터에 그대로 있어요. 컴퓨터의 `omh mobile pair --list`에는 `omh mobile unpair`로 지울 때까지 이 폰이 남아 있어요.",
    "コンピューターのアドレス、このスマホの鍵、ウィジェットのデータ、未送信の下書きがスマホから削除されます。ボットと会話はコンピューターに残ります。コンピューターの `omh mobile pair --list` には、`omh mobile unpair` で削除するまでこのスマホが表示されます。",
    "手机上的电脑地址、这部手机的密钥、小组件数据和未发送的草稿都会被删除。机器人和聊天仍保留在电脑上。在电脑上，`omh mobile pair --list` 会一直显示这部手机，直到你用 `omh mobile unpair` 移除它。",
  ],
  "forget.yes": ["Forget", "지우기", "削除", "移除"],
  "forget.no": ["Keep", "그대로 두기", "残す", "保留"],

  "home.title": ["Computer status", "컴퓨터 상태", "コンピューターの状態", "电脑状态"],
  "home.setup": ["Change", "바꾸기", "変更", "更换"],
  "home.chat": ["Open the chat", "대화 열기", "チャットを開く", "打开聊天"],
  "home.up": ["on for {time}", "켜진 지 {time}", "稼働 {time}", "已运行 {time}"],
  "home.updated": ["Updated {ago}", "{ago} 업데이트", "{ago}に更新", "{ago}更新"],
  "home.last": ["Last update {ago}", "마지막 업데이트: {ago}", "最終更新: {ago}", "上次更新：{ago}"],
  "home.notConnected": ["Not connected", "연결되지 않음", "未接続", "未连接"],
  "home.connecting": ["Connecting…", "연결 중…", "接続中…", "正在连接…"],
  "home.system": ["System", "시스템", "システム", "系统"],
  cpu: ["CPU", "CPU", "CPU", "CPU"],
  mem: ["Memory", "메모리", "メモリ", "内存"],
  disk: ["Disk", "디스크", "ディスク", "磁盘"],
  battery: ["Battery", "배터리", "電池", "电池"],
  todo: ["To-do", "할 일", "ToDo", "待办"],
  cores: ["{n} cores", "코어 {n}개", "{n} コア", "{n} 核"],
  load: ["{m} min {v}", "{m}분 {v}", "{m}分 {v}", "{m} 分钟 {v}"],
  usage: ["{used} of {total}", "{total} 중 {used}", "{total} 中 {used}", "{total} 中的 {used}"],
  "power.charging": ["Charging", "충전 중", "充電中", "充电中"],
  "power.ac": ["On power", "전원 연결됨", "電源に接続", "已接电源"],
  "power.battery": ["On battery", "배터리 사용 중", "バッテリー駆動", "使用电池"],
  "power.ups": ["On UPS", "UPS 사용 중", "UPS 駆動", "使用 UPS"],
  "omh.plugin": ["Plugin: {state}", "플러그인: {state}", "プラグイン: {state}", "插件：{state}"],
  "omh.ready": ["ready", "준비됨", "準備完了", "就绪"],
  "omh.live": ["Working", "작업 중", "作業中", "工作中"],
  "omh.idle": ["Idle", "쉬는 중", "待機中", "空闲"],
  "omh.calls": ["Open calls: {n}", "진행 중인 호출: {n}", "実行中の呼び出し: {n}", "进行中的调用：{n}"],
  retry: ["Try again", "다시 시도", "再試行", "重试"],
  "home.phoneSettings": ["Open phone settings", "폰 설정 열기", "スマホの設定を開く", "打开手机设置"],
  retrying: ["Trying…", "시도 중…", "再試行中…", "正在重试…"],
  "ago.now": ["just now", "방금", "たった今", "刚刚"],
  "ago.s": ["{n} s ago", "{n}초 전", "{n}秒前", "{n} 秒前"],
  "ago.m": ["{n} min ago", "{n}분 전", "{n}分前", "{n} 分钟前"],
  "ago.h": ["{n} h ago", "{n}시간 전", "{n}時間前", "{n} 小时前"],
  "ago.d": ["{n} d ago", "{n}일 전", "{n}日前", "{n} 天前"],
  "time.dh": ["{a}d {b}h", "{a}일 {b}시간", "{a}日{b}時間", "{a} 天 {b} 小时"],
  "time.hm": ["{a}h {b}m", "{a}시간 {b}분", "{a}時間{b}分", "{a} 小时 {b} 分钟"],
  "time.m": ["{b}m", "{b}분", "{b}分", "{b} 分钟"],

  "err.title": ["Not connected", "연결되지 않음", "未接続", "未连接"],
  "err.port": ["The port is a number from 1 to 65535.", "포트는 1부터 65535 사이의 숫자예요.", "ポートは 1 から 65535 までの数字です。", "端口是 1 到 65535 之间的数字。"],
  "err.host": [
    "Enter only a name or an address as the host, without a user or a path.",
    "호스트에는 이름이나 주소만 적으세요. 사용자나 경로는 빼세요.",
    "ホストには名前かアドレスだけを入力してください。ユーザーやパスは含めません。",
    "主机只填写名称或地址，不要包含用户或路径。",
  ],
  "err.user": ["The user name can't contain spaces.", "사용자 이름에는 공백을 쓸 수 없어요.", "ユーザー名に空白は使えません。", "用户名不能包含空格。"],
  "err.checkAgain": ["The computer changed since the check. Check it again.", "확인한 뒤에 컴퓨터가 바뀌었어요. 다시 확인하세요.", "確認した後にコンピューターが変わりました。もう一度確認してください。", "检查后电脑发生了变化。请重新检查。"],
  "err.badCode": ["This is not a connection code from omher.", "omher의 연결 코드가 아니에요.", "omher の接続コードではありません。", "这不是 omher 的连接码。"],
  "err.codeMismatch": [
    "This computer doesn't show the fingerprint from the code, so the app didn't connect. Open the code on your computer again and scan it.",
    "이 컴퓨터의 지문이 코드의 지문과 달라서 연결하지 않았어요. 컴퓨터에서 코드를 다시 열고 스캔하세요.",
    "このコンピューターのフィンガープリントがコードと異なるため、接続しませんでした。コンピューターでコードを開き直してスキャンしてください。",
    "这台电脑的指纹与连接码中的不一致，因此应用没有连接。请在电脑上重新打开二维码并扫描。",
  ],
  "err.otherComputer": [
    "This phone is already connected to a computer. To use the code, forget that computer first.",
    "이 폰은 이미 다른 컴퓨터에 연결돼 있어요. 코드를 쓰려면 먼저 그 컴퓨터를 지우세요.",
    "このスマホはすでに別のコンピューターに接続されています。コードを使うには、先にそのコンピューターを削除してください。",
    "这部手机已连接到另一台电脑。要使用此连接码，请先移除那台电脑。",
  ],
  "err.storage": ["The app couldn't save or read its files on this phone.", "앱이 폰에 파일을 저장하거나 읽지 못했어요.", "アプリがスマホのファイルを保存または読み取れませんでした。", "应用无法在手机上保存或读取文件。"],
  "err.status": ["The computer answered, but its status couldn't be read.", "컴퓨터가 답했지만 상태를 읽지 못했어요.", "コンピューターは応答しましたが、状態を読み取れませんでした。", "电脑有响应，但无法读取其状态。"],
  "help.unreachable": [
    "The phone can't reach your computer. Check that it is on and allows SSH sign-in (Remote Login), and that both are on the same Wi-Fi or on Tailscale.",
    "폰에서 컴퓨터에 연결할 수 없어요. 컴퓨터가 켜져 있고 SSH 로그인(원격 로그인)이 허용돼 있는지, 폰과 컴퓨터가 같은 Wi-Fi나 Tailscale에 있는지 확인하세요.",
    "スマホからコンピューターに接続できません。コンピューターの電源が入り、SSH ログイン（リモートログイン）が許可されていること、両方が同じ Wi-Fi か Tailscale にあることを確認してください。",
    "手机无法连接到电脑。请确认电脑已开机并允许 SSH 登录（远程登录），且两者在同一 Wi-Fi 或 Tailscale 中。",
  ],
  "help.noNetwork": [
    "The phone doesn't let this app reach your computer on this Wi-Fi. In the app's permissions, allow Nearby devices.",
    "폰이 이 앱을 Wi-Fi에 있는 컴퓨터에 연결하지 못하게 막고 있어요. 앱 권한에서 근처 기기를 허용하세요.",
    "スマホの設定により、このアプリは同じ Wi-Fi のコンピューターに接続できません。アプリの権限で「付近のデバイス」を許可してください。",
    "手机不允许此应用连接同一 Wi-Fi 中的电脑。请在应用权限中允许“附近的设备”。",
  ],
  "help.noComputer": ["No computer is set up yet.", "아직 연결할 컴퓨터를 정하지 않았어요.", "コンピューターがまだ設定されていません。", "还没有设置电脑。"],
  "help.keyChanged": [
    "The computer's key changed. The app won't connect until you check it.",
    "컴퓨터의 키가 바뀌었어요. 확인하기 전에는 연결하지 않아요.",
    "コンピューターの鍵が変わりました。確認するまで接続しません。",
    "电脑的密钥已更改。在你确认之前，应用不会连接。",
  ],
  "help.keyLost": [
    "This phone can no longer open its key, so it can't connect. Make a new key and pair again.",
    "이 폰이 자기 키를 더는 열 수 없어서 연결할 수 없어요. 새 키를 만들고 다시 페어링하세요.",
    "このスマホは自分の鍵を開けなくなったため、接続できません。新しい鍵を作って、もう一度ペアリングしてください。",
    "这部手机已无法打开自己的密钥，因此无法连接。请创建新密钥并重新配对。",
  ],
  "help.notPaired": [
    "The computer doesn't accept this phone. Pair it again.",
    "컴퓨터가 이 폰을 받아들이지 않아요. 다시 페어링하세요.",
    "コンピューターがこのスマホを受け付けません。もう一度ペアリングしてください。",
    "电脑不接受这部手机。请重新配对。",
  ],
  "help.omhMissing": [
    "omh was not found on the computer. Install oh-my-hermes there.",
    "컴퓨터에서 omh를 찾지 못했어요. 컴퓨터에 oh-my-hermes를 설치하세요.",
    "コンピューターに omh が見つかりません。oh-my-hermes をインストールしてください。",
    "在电脑上找不到 omh。请在电脑上安装 oh-my-hermes。",
  ],
  "help.appOld": ["This app is too old for the omher on your computer. Update the app.", "이 앱이 컴퓨터의 omher보다 오래됐어요. 앱을 업데이트하세요.", "このアプリは、コンピューターの omher に対して古すぎます。アプリを更新してください。", "此应用对电脑上的 omher 来说太旧。请更新应用。"],
  "help.failed": ["The computer answered with an error: {error}", "컴퓨터에서 오류가 났어요: {error}", "コンピューターでエラーが発生しました: {error}", "电脑返回错误：{error}"],
} as const satisfies Record<string, readonly [string, string, string, string]>;
export type TextKey = keyof typeof TEXTS;

/** The chat's language when one was picked or saved, else the first of the phone's that the app speaks, else English. */
export function pickLang(saved: string | null, prefs: readonly string[]): Lang {
  for (const p of [saved ?? "", ...prefs]) {
    const base = p.toLowerCase().split(/[-_]/)[0];
    const at = LANGS.find((l) => l === base);
    if (at) return at;
  }
  return "en";
}

let at = 0;
/** For the words read from now on. */
export function setLang(lang: Lang): void {
  at = LANGS.indexOf(lang);
}

export function t(key: TextKey, vars: Record<string, string | number> = {}): string {
  return TEXTS[key][at]!.replace(/\{(\w+)\}/g, (slot, name: string) => String(vars[name] ?? slot));
}
