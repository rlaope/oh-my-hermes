/*!
 * Oh My Hermes - Start Guide copy in en / ko / ja / zh.
 * Loaded after i18n.js and before app.js; adds the guide.* keys to window.OMH_I18N.strings.
 */
(function (strings) {
  var target = (window.OMH_I18N = window.OMH_I18N || { meta: {}, strings: {} }).strings;
  Object.keys(strings).forEach(function (key) { target[key] = strings[key]; });
})({
  "guide.toc.what": {
    en: "What it does",
    ko: "하는 일",
    ja: "できること",
    zh: "能做什么"
  },
  "guide.toc.install": {
    en: "Install",
    ko: "설치",
    ja: "インストール",
    zh: "安装"
  },
  "guide.toc.routing": {
    en: "Categories",
    ko: "카테고리",
    ja: "カテゴリ",
    zh: "类别"
  },
  "guide.toc.dag": {
    en: "Agents · DAG",
    ko: "Agents · DAG",
    ja: "Agents · DAG",
    zh: "Agents · DAG"
  },
  "guide.toc.fresh": {
    en: "Always current",
    ko: "늘 최신",
    ja: "いつも最新",
    zh: "始终最新"
  },
  "guide.toc.tui": {
    en: "omh TUI",
    ko: "omh TUI",
    ja: "omh TUI",
    zh: "omh TUI"
  },
  "guide.toc.omher": {
    en: "omher desktop",
    ko: "omher desktop",
    ja: "omher desktop",
    zh: "omher desktop"
  },
  "guide.toc.mobile": {
    en: "omh-mobile",
    ko: "omh-mobile",
    ja: "omh-mobile",
    zh: "omh-mobile"
  },
  "guide.toc.more": {
    en: "More",
    ko: "더 보기",
    ja: "もっと",
    zh: "更多"
  },
  "guide.title": {
    en: "<span class=\"nw\">Oh My Hermes</span> Start Guide",
    ko: "<span class=\"nw\">Oh My Hermes</span> 시작 가이드",
    ja: "<span class=\"nw\">Oh My Hermes</span> スタートガイド",
    zh: "<span class=\"nw\">Oh My Hermes</span> 入门指南"
  },
  "guide.lede": {
    en: "OMH is a layer on top of <a href=\"https://github.com/NousResearch/hermes-agent\">Hermes Agent</a>. You keep talking to Hermes; OMH splits the work into lanes and runs each one on the model that suits it, at the same time.",
    ko: "OMH는 <a href=\"https://github.com/NousResearch/hermes-agent\">Hermes Agent</a> 위에 얹는 운영층입니다. 대화는 그대로 Hermes와 하고, OMH가 일을 여러 줄(lane)로 나눠 줄마다 맞는 모델로 동시에 돌립니다.",
    ja: "OMH は <a href=\"https://github.com/NousResearch/hermes-agent\">Hermes Agent</a> の上に載る運用レイヤーです。会話はこれまでどおり Hermes と。OMH が仕事をいくつかのレーンに分け、それぞれに合ったモデルで同時に走らせます。",
    zh: "OMH 是架在 <a href=\"https://github.com/NousResearch/hermes-agent\">Hermes Agent</a> 之上的运行层。你照常和 Hermes 对话；OMH 把工作拆成几条 lane，让每条用最合适的模型同时运行。"
  },
  "guide.lede.note": {
    en: "It never patches Hermes, and it never calls planned work done.",
    ko: "Hermes를 고치지 않고, 계획만 된 일을 완료라고 하지 않습니다.",
    ja: "Hermes を書き換えることはなく、計画しただけの仕事を完了とは言いません。",
    zh: "它从不修改 Hermes，也从不把只是计划好的工作称为完成。"
  },
  "guide.hero.start": {
    en: "Install",
    ko: "설치하기",
    ja: "インストール",
    zh: "安装"
  },
  "guide.what.title": {
    en: "What OMH does",
    ko: "OMH가 하는 일",
    ja: "OMH でできること",
    zh: "OMH 能做什么"
  },
  "guide.what.c1.t": {
    en: "Models by category",
    ko: "카테고리별 모델",
    ja: "カテゴリ別のモデル",
    zh: "按类别选模型"
  },
  "guide.what.c1.d": {
    en: "Every lane gets a category, like <code>quick</code> or <code>deep</code>. The category picks the model and how hard it thinks.",
    ko: "lane마다 <code>quick</code>, <code>deep</code> 같은 카테고리가 붙고, 카테고리가 모델과 생각의 깊이(effort)를 정합니다.",
    ja: "レーンごとに <code>quick</code> や <code>deep</code> などのカテゴリが付き、カテゴリがモデルと考える深さ（effort）を決めます。",
    zh: "每条 lane 都带一个类别，比如 <code>quick</code> 或 <code>deep</code>；类别决定用哪个模型、想得多深（effort）。"
  },
  "guide.what.c2.t": {
    en: "Parallel runs with DAG",
    ko: "DAG 병렬 실행",
    ja: "DAG の並列実行",
    zh: "DAG 并行运行"
  },
  "guide.what.c2.d": {
    en: "Type <code>/dag</code> and a goal. It becomes small steps, the ready ones run in parallel, and a separate step checks the result.",
    ko: "<code>/dag</code>에 목표를 적으면 작은 단계로 쪼개지고, 준비된 단계부터 동시에 돌며, 마지막에 별도 단계가 결과를 확인합니다.",
    ja: "<code>/dag</code> と目標を書くと小さなステップに分かれ、準備できたものから並行して動き、最後に別のステップが結果を確かめます。",
    zh: "输入 <code>/dag</code> 加上目标，它会拆成小步骤，就绪的并行运行，最后由单独一步检查结果。"
  },
  "guide.what.c3.t": {
    en: "Expert skills",
    ko: "전문 스킬",
    ja: "専門スキル",
    zh: "专家技能"
  },
  "guide.what.c3.d": {
    en: "A hundred-plus specialists: frontend, backend, Rust, security review. You never call them; the router brings the right ones in.",
    ko: "프론트엔드, 백엔드, Rust, 보안 리뷰 등 100개가 넘는 전문 스킬. 부를 필요 없이 라우터가 맞는 스킬을 붙입니다.",
    ja: "フロントエンド、バックエンド、Rust、セキュリティレビューなど 100 を超える専門スキル。呼ばなくても、ルーターが合うものを取り込みます。",
    zh: "前端、后端、Rust、安全审查等 100 多个专家技能。不用你点名，路由器会把合适的带进来。"
  },
  "guide.what.c4.t": {
    en: "Long-term memory",
    ko: "장기 메모리",
    ja: "長期記憶",
    zh: "长期记忆"
  },
  "guide.what.c4.d": {
    en: "Nothing is remembered silently: each candidate is kept, refused or deferred with a written reason. The next session gets the memories that fit its task, cut to a token budget.",
    ko: "조용히 기억하지 않습니다. 기억할 후보마다 남기기·거절·보류를 이유와 함께 적습니다. 다음 세션은 그 작업에 맞는 기억만 토큰 예산 안에서 받습니다.",
    ja: "黙って覚えることはありません。候補ごとに記憶・拒否・保留を理由とともに残します。次のセッションには、その作業に合う記憶だけがトークン予算の範囲で渡ります。",
    zh: "不会悄悄记住任何东西：每个候选都会写明理由，记住、拒绝或暂缓。下一个会话只拿到与任务相关的记忆，并控制在 token 预算内。"
  },
  "guide.install.title": {
    en: "Install",
    ko: "설치",
    ja: "インストール",
    zh: "安装"
  },
  "guide.install.s1.t": {
    en: "Install omh",
    ko: "omh 설치",
    ja: "omh をインストール",
    zh: "安装 omh"
  },
  "guide.install.s1.d": {
    en: "macOS and Linux. It finds Python 3.11+ on its own.",
    ko: "macOS·Linux용입니다. Python 3.11+는 알아서 찾습니다.",
    ja: "macOS と Linux 向け。Python 3.11+ は自分で探します。",
    zh: "适用于 macOS 和 Linux，会自己找到 Python 3.11+。"
  },
  "guide.install.s2.t": {
    en: "Connect it to Hermes",
    ko: "Hermes에 연결",
    ja: "Hermes につなぐ",
    zh: "接入 Hermes"
  },
  "guide.install.s2.d": {
    en: "Installs the skills and registers OMH with Hermes. Then it sends one test message and tells you whether your agent answers.",
    ko: "스킬을 설치하고 OMH를 Hermes에 등록합니다. 그다음 테스트 메시지를 한 번 보내 에이전트가 응답하는지 알려 줍니다.",
    ja: "スキルを入れて、OMH を Hermes に登録します。続けてテストメッセージを 1 通送り、エージェントが応答するかを知らせます。",
    zh: "安装技能，并把 OMH 注册到 Hermes。随后发送一条测试消息，告诉你代理是否会回答。"
  },
  "guide.install.s3.t": {
    en: "Pick your models",
    ko: "모델 고르기",
    ja: "モデルを選ぶ",
    zh: "选择模型"
  },
  "guide.install.s3.d": {
    en: "Opens the picker, one row per category. The arrow keys change the model and the effort.",
    ko: "카테고리마다 한 줄씩 나오는 피커가 열립니다. 화살표 키로 모델과 effort를 바꿉니다.",
    ja: "カテゴリごとに一行のピッカーが開きます。矢印キーでモデルと effort を変えます。",
    zh: "打开选择器，每个类别一行，用方向键切换模型和 effort。"
  },
  "guide.install.more": {
    en: "Windows, or Hermes + OMH + the desktop app in one go",
    ko: "Windows, 또는 Hermes·OMH·데스크톱 앱 한 번에",
    ja: "Windows、または Hermes・OMH・デスクトップアプリを一度に",
    zh: "Windows，或一次装好 Hermes、OMH 和桌面应用"
  },
  "guide.install.win": {
    en: "Windows (PowerShell)",
    ko: "Windows (PowerShell)",
    ja: "Windows（PowerShell）",
    zh: "Windows（PowerShell）"
  },
  "guide.install.all": {
    en: "Hermes if it is missing, then OMH, then the omher app (beta)",
    ko: "Hermes(없을 때), OMH, omher 앱까지 한 번에 (beta)",
    ja: "Hermes（なければ）、OMH、omher アプリまで一度に（beta）",
    zh: "一次装好 Hermes（若没有）、OMH 和 omher 应用（beta）"
  },
  "guide.install.docs": {
    en: "Every install option",
    ko: "모든 설치 방법",
    ja: "すべてのインストール方法",
    zh: "全部安装方式"
  },
  "guide.route.title": {
    en: "Categories and model routing",
    ko: "카테고리와 모델 라우팅",
    ja: "カテゴリとモデルルーティング",
    zh: "类别与模型路由"
  },
  "guide.route.body": {
    en: "A category is a kind of work. Each one keeps its models in order: first choice, then the next.",
    ko: "카테고리는 일의 종류입니다. 카테고리마다 모델 순서가 정해져 있습니다. 1순위, 그다음 2순위.",
    ja: "カテゴリは仕事の種類です。カテゴリごとにモデルの順番があります。第一候補、その次。",
    zh: "类别就是工作的种类。每个类别都排好了模型顺序：首选，然后是下一个。"
  },
  "guide.route.cat.quick": {
    en: "Short tasks",
    ko: "짧은 일",
    ja: "短い仕事",
    zh: "短任务"
  },
  "guide.route.cat.deep": {
    en: "Strong default",
    ko: "기본 주력",
    ja: "主力の標準",
    zh: "主力默认"
  },
  "guide.route.cat.visual": {
    en: "Screens and frontend",
    ko: "화면·프론트엔드",
    ja: "画面とフロントエンド",
    zh: "界面与前端"
  },
  "guide.route.no": {
    en: "Provider said no",
    ko: "provider가 거절",
    ja: "プロバイダーが拒否",
    zh: "提供方拒绝"
  },
  "guide.route.runs": {
    en: "Next in line runs",
    ko: "다음 순위가 실행",
    ja: "次の候補が実行",
    zh: "顺位下一个运行"
  },
  "guide.route.rule": {
    en: "If a provider refuses a model, the next one in the list takes over. OMH never quietly swaps in something weaker.",
    ko: "provider가 모델을 거절하면 목록의 다음 모델이 이어받습니다. 몰래 더 약한 모델로 바꾸지 않습니다.",
    ja: "プロバイダーがモデルを断ると、リストの次のモデルが引き継ぎます。こっそり弱いモデルに替えることはしません。",
    zh: "如果提供方拒绝某个模型，列表里的下一个接手。OMH 不会悄悄换成更弱的模型。"
  },
  "guide.route.note": {
    en: "The models shown are today's defaults. Run <code>omh model</code> to see yours; every list is yours to edit.",
    ko: "보이는 모델은 지금 기본값입니다. 내 설정은 <code>omh model</code>에서 확인하고, 목록은 모두 직접 바꿀 수 있습니다.",
    ja: "表示しているのは今の既定値です。自分の設定は <code>omh model</code> で確認でき、どのリストも自由に編集できます。",
    zh: "这里显示的是当前默认值。运行 <code>omh model</code> 查看你的设置，每份列表都可以自己改。"
  },
  "guide.route.docs": {
    en: "Model routing in detail",
    ko: "모델 라우팅 자세히",
    ja: "モデルルーティングの詳細",
    zh: "模型路由详解"
  },
  "guide.dag.title": {
    en: "Agents, DAG and Persistent",
    ko: "Agents, DAG, Persistent",
    ja: "Agents、DAG、Persistent",
    zh: "Agents、DAG 和 Persistent"
  },
  "guide.dag.plan.t": {
    en: "Agents",
    ko: "Agents",
    ja: "Agents",
    zh: "Agents"
  },
  "guide.dag.plan.d": {
    en: "Agree on a plan with <code>ulw-plan</code>. Use <code>/agents</code> with the task to share it across agents. You can check each agent’s progress and give it new instructions.",
    ko: "<code>ulw-plan</code>으로 계획을 정합니다. <code>/agents</code> 뒤에 할 일을 적으면 에이전트들이 나눠 맡습니다. 진행 상황을 보며 개별적으로 지시할 수 있습니다.",
    ja: "<code>ulw-plan</code> で計画を決め、<code>/agents</code> の後に作業を入力して分担します。各エージェントの進捗を見て指示を追加できます。",
    zh: "先用 <code>ulw-plan</code> 确定计划，然后在 <code>/agents</code> 后写上任务来分工。可以分别查看进度并追加指示。"
  },
  "guide.dag.dag.t": {
    en: "DAG",
    ko: "DAG",
    ja: "DAG",
    zh: "DAG"
  },
  "guide.dag.dag.d": {
    en: "Type <code>/dag</code> followed by a task. Independent steps run together. Other steps wait for the results they need. A final check can send a failed step back for repair. Use <code>/dag</code> alone to see the graph.",
    ko: "<code>/dag</code> 뒤에 할 일을 적으세요. 독립적인 단계는 동시에 실행하고, 앞선 결과가 필요하면 기다립니다. 마지막 검증에서 실패한 단계는 다시 고칠 수 있습니다. <code>/dag</code>만 입력하면 그래프를 봅니다.",
    ja: "<code>/dag</code> の後に作業を入力します。独立した作業は同時に進み、依存する手順は先に必要な結果を待ちます。最後の検証で失敗した手順は修正できます。<code>/dag</code> だけならグラフを表示します。",
    zh: "在 <code>/dag</code> 后写上任务。独立的步骤可以同时进行，有依赖的步骤会等待所需的结果。最后的验证可以让失败的步骤回到修复环节。单独输入 <code>/dag</code> 即可查看任务图。"
  },
  "guide.dag.n.read": {
    en: "Read the code",
    ko: "코드 읽기",
    ja: "コードを読む",
    zh: "阅读代码"
  },
  "guide.dag.n.repro": {
    en: "Reproduce",
    ko: "재현하기",
    ja: "再現する",
    zh: "复现问题"
  },
  "guide.dag.n.fix": {
    en: "Fix",
    ko: "고치기",
    ja: "直す",
    zh: "修复"
  },
  "guide.dag.n.test": {
    en: "Write a test",
    ko: "테스트 쓰기",
    ja: "テストを書く",
    zh: "写测试"
  },
  "guide.dag.n.verify": {
    en: "Check the goal",
    ko: "목표 확인",
    ja: "目標を確かめる",
    zh: "核对目标"
  },
  "guide.dag.prompt": {
    en: "fix the login bug",
    ko: "로그인 버그 고쳐줘",
    ja: "ログインのバグを直して",
    zh: "修复登录 bug"
  },
  "guide.dag.same": {
    en: "same time",
    ko: "동시에",
    ja: "同時に",
    zh: "同时"
  },
  "guide.dag.back": {
    en: "if the check fails, fix again",
    ko: "확인이 실패하면 다시 고침",
    ja: "確認に失敗したら直し直す",
    zh: "检查失败就再修一次"
  },
  "guide.dag.wait": {
    en: "waiting",
    ko: "대기",
    ja: "待機",
    zh: "等待"
  },
  "guide.dag.run": {
    en: "running",
    ko: "실행 중",
    ja: "実行中",
    zh: "运行中"
  },
  "guide.dag.done": {
    en: "done",
    ko: "완료",
    ja: "完了",
    zh: "完成"
  },
  "guide.dag.tip": {
    en: "If one plan might not be enough, use <code>/persistent start</code> with your goal to carry progress across attempts. In the OMH terminal, choose <code>/persistent background</code> with your goal if you need to close the window. Wait for the task ID and keep the Hermes gateway running.",
    ko: "계획을 바꿔도 계속할 일은 <code>/persistent start</code> 뒤에 목표를 적으세요. 터미널 창을 닫을 예정이면 <code>/persistent background</code> 뒤에 목표를 적고 작업 ID가 나올 때까지 기다리세요. Hermes 게이트웨이는 켜 두세요.",
    ja: "計画を変えても同じ目標を続けるには、<code>/persistent start</code> の後に目標を入力します。ターミナルを閉じたい場合は <code>/persistent background</code> の後に目標を入力し、タスク ID が届くまで待ちます。Hermes ゲートウェイは起動したままにします。",
    zh: "如果可能需要更换计划，请在 <code>/persistent start</code> 后写上目标，保留每次尝试的进度。如果要关闭终端窗口，改用 <code>/persistent background</code> 加上目标，等任务 ID 出现后再关闭。保持 Hermes 网关运行。"
  },
  "guide.fresh.title": {
    en: "Updates and compatibility checks",
    ko: "업데이트와 호환성 검사",
    ja: "アップデートと互換性チェック",
    zh: "更新与兼容性检查"
  },
  "guide.fresh.body": {
    en: "When a new model or a new Hermes ships, OMH does not just follow. It checks that things still work, then updates.",
    ko: "새 모델이나 새 Hermes가 나오면 그냥 따라가지 않습니다. 돌아가는지 확인한 다음에 바꿉니다.",
    ja: "新しいモデルや新しい Hermes が出ても、ただ追いかけはしません。動くことを確かめてから更新します。",
    zh: "新模型或新版 Hermes 发布时，OMH 不会直接跟上，而是先确认一切照常工作，再更新。"
  },
  "guide.fresh.c1.t": {
    en: "New model",
    ko: "새 모델",
    ja: "新しいモデル",
    zh: "新模型"
  },
  "guide.fresh.c1.d": {
    en: "OMH first checks that its router recognizes the model and which effort levels the provider accepts. Only then does it take a place in the category lists.",
    ko: "먼저 라우터가 그 모델을 알아보는지, provider가 어떤 effort 단계를 받아 주는지 확인합니다. 그다음에야 카테고리 목록에 들어갑니다.",
    ja: "まずルーターがそのモデルを認識できるか、プロバイダーがどの effort 段階を受け付けるかを確かめます。そのあとで初めてカテゴリのリストに入ります。",
    zh: "先确认路由器能识别这个模型、提供方接受哪些 effort 档位，然后它才进入类别列表。"
  },
  "guide.fresh.c2.t": {
    en: "New Hermes",
    ko: "새 Hermes",
    ja: "新しい Hermes",
    zh: "新版 Hermes"
  },
  "guide.fresh.c2.d": {
    en: "Every night the OMH plugin is loaded into a real Hermes, both the stable release and main. If any check is missing, the run fails.",
    ko: "매일 밤 OMH 플러그인을 실제 Hermes(stable 릴리스와 main 둘 다)에 올려 봅니다. 확인이 하나라도 빠지면 실패로 처리합니다.",
    ja: "毎晩、OMH プラグインを本物の Hermes（安定版と main の両方）に読み込ませます。確認が一つでも欠ければ失敗です。",
    zh: "每晚把 OMH 插件加载进真实的 Hermes（稳定版和 main 都测），缺任何一项检查就算失败。"
  },
  "guide.fresh.c3.t": {
    en: "Skill sources",
    ko: "스킬 출처",
    ja: "スキルの出典",
    zh: "技能来源"
  },
  "guide.fresh.c3.d": {
    en: "A skill shaped by outside work records the upstream commit it was reviewed against. When upstream changes, the change is folded in or turned down, and the decision is written down; CI blocks a record without it.",
    ko: "외부 작업을 참고한 스킬은 어느 커밋을 보고 검토했는지 기록합니다. 원본이 바뀌면 반영하거나 거절하고 그 결정을 남기며, 결정 기록이 빠지면 CI가 막습니다.",
    ja: "外部の成果を参考にしたスキルは、どのコミットを見て検討したかを記録します。元が変わったら取り込むか見送るかを決めて記録に残し、記録が欠けていれば CI が止めます。",
    zh: "参考外部成果的技能会记下它审阅时对照的上游提交。上游变动时，决定采纳还是不采纳并写下来；缺少记录，CI 会拦下。"
  },
  "guide.fresh.how": {
    en: "How it is done",
    ko: "절차 보기",
    ja: "手順を見る",
    zh: "查看流程"
  },
  "guide.fresh.how2": {
    en: "The nightly check",
    ko: "매일 밤 검사 보기",
    ja: "毎晩のチェック",
    zh: "每晚的检查"
  },
  "guide.fresh.how3": {
    en: "The source registry",
    ko: "출처 기록 보기",
    ja: "出典の記録",
    zh: "来源登记"
  },
  "guide.fresh.you": {
    en: "All you run is <code>omh update</code>.",
    ko: "사용자는 <code>omh update</code>만 실행하면 됩니다.",
    ja: "あなたは <code>omh update</code> を実行するだけ。",
    zh: "你只需要运行 <code>omh update</code>。"
  },
  "guide.tui.title": {
    en: "The <code>omh</code> TUI",
    ko: "<code>omh</code> TUI",
    ja: "<code>omh</code> TUI",
    zh: "<code>omh</code> TUI"
  },
  "guide.tui.body": {
    en: "Bare <code>omh</code> opens OMH's own terminal on your Hermes. Every model call and approval is still Hermes'; the screen is OMH's. <code>/dag</code> draws the graph, then a live tree with each lane's model, effort and tokens.",
    ko: "<code>omh</code>만 치면 내 Hermes 위에서 OMH 전용 터미널이 열립니다. 모델 호출과 승인은 그대로 Hermes가 하고, 화면만 OMH 것입니다. <code>/dag</code>는 그래프를 그린 뒤 lane마다 모델·effort·토큰이 보이는 실시간 트리를 띄웁니다.",
    ja: "<code>omh</code> だけで、手元の Hermes の上に OMH 専用のターミナルが開きます。モデル呼び出しと承認はこれまでどおり Hermes が行い、画面だけが OMH のものです。<code>/dag</code> はグラフを描いたあと、レーンごとのモデル・effort・トークンが見えるライブツリーを表示します。",
    zh: "只输入 <code>omh</code>，就会在你的 Hermes 上打开 OMH 自己的终端。模型调用和审批仍由 Hermes 负责，只有界面是 OMH 的。<code>/dag</code> 先画出图，再显示一棵实时树，每条 lane 的模型、effort 和 token 一目了然。"
  },
  "guide.tui.k.theme": {
    en: "Change the launch look",
    ko: "시작 화면 스타일 바꾸기",
    ja: "起動画面の見た目を変える",
    zh: "切换启动界面风格"
  },
  "guide.tui.k.shell": {
    en: "Run one shell line",
    ko: "셸 명령 한 줄 실행",
    ja: "シェルを一行実行",
    zh: "运行一行 shell 命令"
  },
  "guide.tui.k.rewind": {
    en: "Rewind",
    ko: "되감기",
    ja: "巻き戻す",
    zh: "回退"
  },
  "guide.tui.k.resume": {
    en: "Come back to a session",
    ko: "이전 세션으로 돌아오기",
    ja: "前のセッションに戻る",
    zh: "回到之前的会话"
  },
  "guide.omher.title": {
    en: "omher desktop (beta)",
    ko: "omher desktop (beta)",
    ja: "omher desktop (beta)",
    zh: "omher desktop (beta)"
  },
  "guide.omher.body": {
    en: "ADE means agent development environment. Your Hermes bots sit on the left, each with its work threads; the chat is in the middle; terminals open in a panel at the bottom with <kbd>Ctrl</kbd> <kbd>`</kbd>, as in VS Code.",
    ko: "ADE는 에이전트 개발 환경입니다. 왼쪽엔 Hermes 봇과 봇별 작업 스레드, 가운데엔 채팅이 있고, 터미널은 VS Code처럼 <kbd>Ctrl</kbd> <kbd>`</kbd>로 아래 패널에 엽니다.",
    ja: "ADE はエージェント開発環境のこと。左に Hermes のボットとボットごとの作業スレッド、中央にチャット。ターミナルは VS Code のように <kbd>Ctrl</kbd> <kbd>`</kbd> で下のパネルに開きます。",
    zh: "ADE 就是智能体开发环境。左边是 Hermes 机器人和各自的工作线程，中间是聊天；终端像 VS Code 一样，用 <kbd>Ctrl</kbd> <kbd>`</kbd> 在底部面板打开。"
  },
  "guide.omher.one": {
    en: "One command installs Hermes if it is missing, OMH, and the app.",
    ko: "명령 한 줄로 Hermes(없을 때), OMH, 앱까지 설치합니다.",
    ja: "コマンド一つで Hermes（なければ）、OMH、アプリまで入ります。",
    zh: "一条命令装好 Hermes（若没有）、OMH 和应用。"
  },
  "guide.mobile.title": {
    en: "omh-mobile on your phone",
    ko: "폰에서 쓰는 omh-mobile",
    ja: "スマホで使う omh-mobile",
    zh: "手机上的 omh-mobile"
  },
  "guide.mobile.dev": {
    en: "This is the developer build for Android, and you build it yourself. The mobile app for everyone is coming soon.",
    ko: "직접 빌드해서 쓰는 Android 개발자용 빌드입니다. 누구나 쓸 수 있는 모바일 앱은 곧 나옵니다.",
    ja: "これは自分でビルドして使う Android の開発者向けビルドです。だれでも使えるモバイルアプリは近日公開です。",
    zh: "这是需要你自己构建的 Android 开发者版本。面向所有人的手机应用即将推出。"
  },
  "guide.mobile.body": {
    en: "An Android app that links to one computer you own over SSH. It shows the computer's state and OMH's state, opens the OMH TUI in a terminal on the phone, and shows the state on home-screen widgets. It makes no model or API call.",
    ko: "내 컴퓨터 한 대와 SSH로 연결하는 Android 앱입니다. 컴퓨터와 OMH의 상태를 보여 주고, 폰의 터미널에서 OMH TUI를 열며, 상태는 홈 화면 위젯에도 띄웁니다. 모델이나 API는 호출하지 않습니다.",
    ja: "自分のコンピューター 1 台と SSH でつながる Android アプリです。コンピューターと OMH の状態を表示し、スマホのターミナルで OMH TUI を開き、状態はホーム画面のウィジェットにも出します。モデルや API は呼び出しません。",
    zh: "一款通过 SSH 连接你自己一台电脑的 Android 应用。它显示电脑和 OMH 的状态，在手机终端里打开 OMH TUI，状态也会显示在主屏幕小部件上。它不调用任何模型或 API。"
  },
  "guide.mobile.s1.t": {
    en: "Build and install the app",
    ko: "앱 빌드와 설치",
    ja: "アプリをビルドして入れる",
    zh: "构建并安装应用"
  },
  "guide.mobile.s1.d": {
    en: "There is no store listing or prebuilt APK yet. In <code>apps/omh-mobile</code>, run <code>pnpm install</code> and this build (Android SDK, NDK and JDK 17), then install the APK with <code>adb install</code>.",
    ko: "아직 스토어 등록이나 미리 빌드된 APK는 없습니다. <code>apps/omh-mobile</code>에서 <code>pnpm install</code>과 이 빌드를 실행하고(Android SDK, NDK, JDK 17 필요), APK는 <code>adb install</code>로 설치합니다.",
    ja: "ストア配信やビルド済みの APK はまだありません。<code>apps/omh-mobile</code> で <code>pnpm install</code> とこのビルドを実行し（Android SDK、NDK、JDK 17 が必要）、APK は <code>adb install</code> で入れます。",
    zh: "目前还没有应用商店版本，也没有预构建的 APK。在 <code>apps/omh-mobile</code> 里运行 <code>pnpm install</code> 和下面的构建（需要 Android SDK、NDK 和 JDK 17），再用 <code>adb install</code> 安装 APK。"
  },
  "guide.mobile.s2.t": {
    en: "Pair it with your computer",
    ko: "컴퓨터와 페어링",
    ja: "コンピューターとペアリング",
    zh: "与电脑配对"
  },
  "guide.mobile.s2.d": {
    en: "Pair only a phone you trust. The phone can run commands as your account. To allow this, copy the command with the phone’s public key from setup and run it on your computer.",
    ko: "페어링한 휴대폰에서는 내 컴퓨터 계정으로 명령을 실행할 수 있습니다. 신뢰하는 휴대폰인 경우에만 앱 설정 화면에서 공개 키가 포함된 명령을 복사해 컴퓨터에서 실행하세요.",
    ja: "ペアリングしたスマートフォンから自分のアカウントでコマンドを実行できます。信頼できる端末の場合のみ、設定画面から公開鍵を含むコマンドをコピーし、パソコンで実行してください。",
    zh: "配对后，手机可以用你的电脑账户执行命令。请仅在信任这部手机时，从应用设置页复制包含手机公钥的命令并在电脑上运行。"
  },
  "guide.mobile.s3.t": {
    en: "Pin the host key and open",
    ko: "호스트 키 고정 후 열기",
    ja: "ホスト鍵を固定して開く",
    zh: "固定主机密钥并打开"
  },
  "guide.mobile.s3.d": {
    en: "Enter the host, port and user it printed, compare the fingerprint, and pin it. The terminal attaches to the tmux session <code>omh-mobile</code>, which keeps running while the phone is away.",
    ko: "명령이 출력한 호스트, 포트, 사용자를 입력하고 지문을 비교한 뒤 고정합니다. 터미널은 tmux 세션 <code>omh-mobile</code>에 붙고, 폰이 떠나 있어도 세션은 계속 돕니다.",
    ja: "コマンドが出力したホスト、ポート、ユーザーを入力し、フィンガープリントを照合して固定します。ターミナルは tmux セッション <code>omh-mobile</code> につながり、スマホが離れていてもセッションは動き続けます。",
    zh: "输入命令打印出的主机、端口和用户，核对指纹后固定。终端会接入 tmux 会话 <code>omh-mobile</code>，手机离开时它也会继续运行。"
  },
  "guide.mobile.widgets.t": {
    en: "Home-screen widgets",
    ko: "홈 화면 위젯",
    ja: "ホーム画面ウィジェット",
    zh: "主屏幕小部件"
  },
  "guide.mobile.widgets": {
    en: "18 Android widgets: status, todo, DAG runs, sessions, gauges and ASCII arts. The four gold Hermes widgets open the Hermes Agent TUI in <code>hermes-mobile</code>.",
    ko: "Android 위젯 18개: 상태, todo, DAG 실행, 세션, 게이지, ASCII 아트. 금색 Hermes 위젯 네 개는 <code>hermes-mobile</code>에서 Hermes Agent TUI를 엽니다.",
    ja: "Android ウィジェット 18 個：ステータス、todo、DAG の実行、セッション、ゲージ、ASCII アート。金色の Hermes ウィジェット 4 個は <code>hermes-mobile</code> で Hermes Agent TUI を開きます。",
    zh: "18 个 Android 小部件：状态、todo、DAG 运行、会话、仪表和 ASCII 艺术。四个金色 Hermes 小部件会在 <code>hermes-mobile</code> 里打开 Hermes Agent TUI。"
  },
  "guide.mobile.away.t": {
    en: "Away from home",
    ko: "집 밖에서",
    ja: "外出先から",
    zh: "不在家时"
  },
  "guide.mobile.away": {
    en: "Bring your own route to the computer, such as Tailscale. The app opens no port and runs no relay.",
    ko: "컴퓨터까지 가는 경로는 Tailscale처럼 직접 준비합니다. 앱은 포트를 열지 않고 중계 서버도 두지 않습니다.",
    ja: "コンピューターまでの経路は Tailscale などで自分で用意します。アプリはポートを開かず、中継サーバーも置きません。",
    zh: "通往电脑的线路需要你自己准备，比如 Tailscale。应用不开放端口，也不运行中继。"
  },
  "guide.mobile.not.t": {
    en: "Not yet",
    ko: "아직 안 되는 것",
    ja: "まだできないこと",
    zh: "暂不支持"
  },
  "guide.mobile.not": {
    en: "iOS is not available yet, and the app does not reach Windows computers. The computer needs macOS or Linux, OMH, an SSH server and tmux.",
    ko: "iOS는 아직 없고, Windows 컴퓨터에는 연결하지 못합니다. 컴퓨터에는 macOS나 Linux, OMH, SSH 서버, tmux가 필요합니다.",
    ja: "iOS 版はまだなく、Windows のコンピューターにはつながりません。コンピューターには macOS か Linux、OMH、SSH サーバー、tmux が必要です。",
    zh: "iOS 版暂未提供，应用也连不上 Windows 电脑。电脑需要 macOS 或 Linux、OMH、SSH 服务器和 tmux。"
  },
  "guide.mobile.docs": {
    en: "Install guide and troubleshooting",
    ko: "설치 가이드와 문제 해결",
    ja: "インストールガイドとトラブルシューティング",
    zh: "安装指南与故障排查"
  },
  "guide.more.title": {
    en: "More features",
    ko: "그 밖의 기능",
    ja: "その他の機能",
    zh: "其他功能"
  },
  "guide.more.maestro.t": {
    en: "ulw-maestro",
    ko: "ulw-maestro",
    ja: "ulw-maestro",
    zh: "ulw-maestro"
  },
  "guide.more.maestro": {
    en: "Hands a coding task to Claude Code or Codex, and lets you steer it while it runs.",
    ko: "코딩 작업을 Claude Code나 Codex에 넘기고, 도는 동안 방향을 바꿀 수 있습니다.",
    ja: "コーディング作業を Claude Code や Codex に渡し、動いている間も舵を切れます。",
    zh: "把编码任务交给 Claude Code 或 Codex，运行中也能随时调整方向。"
  },
  "guide.more.evidence.t": {
    en: "Verification status",
    ko: "검증 상태 표시",
    ja: "検証ステータス",
    zh: "验证状态"
  },
  "guide.more.evidence": {
    en: "A run counts as verified only when a test, a review or CI actually passed.",
    ko: "테스트·리뷰·CI가 실제로 통과해야 verified가 됩니다.",
    ja: "テスト、レビュー、CI が実際に通ったときだけ verified になります。",
    zh: "只有测试、评审或 CI 真正通过，才算 verified。"
  },
  "guide.more.lsp.t": {
    en: "LSP integration",
    ko: "LSP 연동",
    ja: "LSP 連携",
    zh: "LSP 集成"
  },
  "guide.more.lsp": {
    en: "Definitions, references and renames come from the language server, not text search. Off by default.",
    ko: "정의·참조·이름 바꾸기를 텍스트 검색이 아니라 language server로 합니다. 기본은 꺼져 있습니다.",
    ja: "定義・参照・リネームをテキスト検索ではなく language server で行います。既定ではオフです。",
    zh: "定义、引用和重命名都来自 language server，而不是文本搜索。默认关闭。"
  },
  "guide.more.docs": {
    en: "All the docs",
    ko: "전체 문서",
    ja: "ドキュメント一覧",
    zh: "全部文档"
  },
  "guide.more.discord": {
    en: "Ask the community",
    ko: "커뮤니티에 묻기",
    ja: "コミュニティに聞く",
    zh: "向社区提问"
  },
  "guide.more.github": {
    en: "Source and releases",
    ko: "소스와 릴리스",
    ja: "ソースとリリース",
    zh: "源码与发布"
  }
});
