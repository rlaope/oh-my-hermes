// omher mock bridge: the same protocol as the real Python bridge (01-protocol.md), with seeded data and
// scripted turns, so every e2e test runs without Hermes. Node only, no dependencies: it carries its own
// minimal RFC 6455 WebSocket server (text frames, ping/pong, close, fragmentation).
//
//   node e2e/mock-bridge.mjs --port 5308 [--token T]
//
// Without --token it accepts `e2e` (playwright.config.ts) and `dev` (the UI's built-in default URL).
// Test-control ops (not part of the protocol): mock.calls, mock.submits, mock.emit {events}, mock.reset,
// mock.cliTitle {agent, session, title, model?, started?} (the title, Claude Code's model and first line's time a CLI
// wrote in its own session files), mock.shellRun {session, cwd, title, running?} (a Claude Code conversation typed in a
// Shell row wrote its record with two subagents),
// mock.ask {bot, kind: approval|clarify|interview, timeout_ms?, context?} (raise an ask on any bot, e.g. one not open;
// `context`: what the bot writes just before a clarify, streamed and then cut by the clarify tool call as Hermes does),
// mock.runSet {bot, run} (a whole run of a bot, first in its list, as the next runs.list / runs.get read it),
// mock.demo (Kami's live "Docs dark mode" plan on top of his list, its nodes' PRs in mixed states; `--demo` seeds it
// at start and on every reset), mock.botMade {bot, kind: routine|plugin} (the bot made an automation or installed a
// plugin from its chat: the bridge's poll would emit routines.update + routine.added, or plugin.added + plugins.update),
// mock.offline {bot, on} (a bot's gateway down for the Automations / Plugins writes),
// mock.threadCreate {delay_ms?, line?} (thread.create takes delay_ms to answer and/or is refused with `line`, as the
// gateway's error or the 48-open-thread cap; no params = back to normal),
// mock.threadOpen {delay_ms?} (thread.open takes delay_ms to answer, as a slow session.resume; no params = at once),
// mock.threadList {delay_ms?, fails?, bot?} (every thread.list takes delay_ms to answer, as Hermes' slow session.list, and
// the next `fails` ones fail with a gateway error; fails: -1 = every one; `bot`: only that bot's; no params = normal),
// mock.restart {bot, outcome: "ok"|"refused"|"failed"|"slow", work?, line?} (what Hermes' restart answers next),
// mock.pluginLoad {load: "live"|"reload"|"restart"|"failed"} (what the next plugin install / reload says),
// mock.pluginsList {ms?, code?, line?} (every plugins.list from now on takes `ms` to answer and, with `code`, fails with
// that bridge code and `line`, as a gateway that is slow to attach or Hermes that refuses; no params = back to normal),
// mock.apps {bot, name, state} (one Apps entry's state for a bot), mock.appsNext {verb, line} (the next apps.<verb> run
// fails with Hermes' text), mock.appsDelay {verb, ms} (how long an apps.<verb> run takes),
// mock.computer {status?, bots?, next?, ms?, busy?} (Settings › Computer, rule 52: `status` merges into what
// computer.status answers, `bots` sets bots' computer_use switches ({name: "on"|"off"|"unknown"|"disabled"}), `next`
// {verb, line, unknown?} makes the next computer.<verb> run (install, grant, toggle) fail with Hermes' text, the switch
// left as it was (with `unknown`, left unreadable); `ms` is how long a run takes; `busy` n: the next n computer.status
// asks answer `busy`; status fields `codeFocus` [names] (bots whose config sets agent.coding_context: focus) and
// `noHermes` (a toggle finds no Hermes to run) shape computer.bot and computer.toggle),
// mock.machines {machines?, old?, next?} (rule 105: Hermes' saved machines, a Hermes before 1.0.5, `next` {line} makes
// the next machines.set fail with Hermes' text),
// mock.voice {info?, transcript?, provider?, next?, ms?, parts?} (voice, rule 54: `info` merges into what voice.info
// answers, `transcript` and `provider` are what the next voice.transcribe gives, `next` {op, code, message} makes the
// next voice.<op> fail with the bridge's code and Hermes' words, `ms` is how long a request takes, `parts` how many
// parts voice.speak says an answer has, `transcripts` [..] what the next transcribes give one by one (a live recording's
// slices) before `transcript` again; it answers `busyMax`, the most voice.transcribe requests that ran at once),
// mock.botStatus {bot, status} (a bot goes offline or online),
// mock.manual {bot, on} (a message to that bot, or to its folder chats, starts a turn that runs no script: the test
// drives it with mock.emit),
// mock.peerBots {bots} (the bots the mock "other computer" lists to peers.probe / peers.attach),
// mock.watchRun {bot, name, kind: hit|silent, text?} (a bot-chat automation of `bot` ran, as the real bridge reports it:
// a hit = `routine.ran {delivered}` then the Bot Chat turn whose `message` carries `watch`; silent = routines.update
// only), mock.watchQueued {bot, name, n} (n automation answers landed in the bot's Bot Chat while omher was closed:
// only its history grows, no event),
// mock.brief {bot} (omher set up its Slack briefing for `bot`, as the bridge's setup does after the first bots.list:
// the `omher-brief` collector job joins the automations, then `routines.update` and `brief.ready {owner_name}`),
// mock.watches {} (adds three channel watches to the automations, as `read_automations` reports collector jobs: friren's
// "og-outage" ok on Slack, kami's "deploy-talk" paused on Discord, kami's "support-escalations" not readable),
// SSH peers: peers.probe / peers.attach / peers.detach as the bridge's multiplexer answers them; an attached peer's
// bots join bots.list as `<peer>:<name>` with a `host` field, and folder.open / bots.restart refuse them.
// Threads under a bot: thread.create / thread.list / thread.open / thread.remove as the bridge answers them (a thread
// is a folder entry with `thread: true`, so chat.send / interrupt / approval take `session=<thread>` as for a folder
// chat); mock.threads {bot, threads: [{title, ago?}]} seeds a bot's threads (listed newest first).
// A thread's pull requests (rule 40): thread.prs reads the full PR links in the thread's assistant rows (newest first,
// three at most) and answers each one's state from mock.prs {prs: {"<owner>/<repo>#<n>": {state, checks, head?}}}
// (a PR it has not been told about reads `unknown` with no checks, as without gh); a peer bot is refused, as the real
// bridge refuses every thread op for one. mock.threadAnswer {bot, thread, text} is a bot answer in that thread: saved
// in its history, then turn.start, message and turn.end as a real turn sends them.
// The bot opens threads itself (bridge `split`): once the app read a bot's threads, its main-chat turns carry the
// threads note (recorded as `hint: true` on mock.submits, the text left as typed; a thread's submit carries `session`); mock.answer {bot, text} queues a
// recorded answer for the bot's next main-chat turn. Its top-level ```omher-thread``` blocks open a thread each (task
// sent there, `thread.split` event), an ```omher-thread-route``` block to an open thread sends `thread.route`; the
// `message` comes without the blocks, as the bridge sends it.
// mock.steerMode {bot, mode: "accept"|"reject"} (what chat.steer answers while a turn runs, in the main chat or with
// `session` a folder chat / thread; with no turn it is
// always rejected, as Hermes' session.steer), mock.endTurn {bot, outcome?} (a manual turn ends, as Hermes ends it),
// mock.steers (every steer the mock took), mock.commands (every mid-turn /usage or /status),
// mock.ready {bot, ok, signIn?} (what `bots.ready` answers for a bot: ok false = Hermes says it cannot answer; with
// signIn: the strict check for that provider passes, as after `hermes auth add <id>`, and its models show in
// models.options),
// mock.botPageFail {bot, on} (the bot page's bots.page read fails for that bot until turned off),
// mock.platforms {available?, bots?} (what bots.platforms answers: OMH's `omh hermes platforms`, rule 43; by default
// every listed platform is connected),
// mock.peerPlatforms {available?, why?, bots?} (what every attached computer's own bridge answered, under `peers`, as
// the bridge's rule 45 read gives it already checked; by default each lists its bots with no platform),
// Add bot › New bot (rule 44): bots.templates answers OMH's catalog (TEMPLATE_SEED) or `missing`/`unavailable`
// (mock.templates {omh}); bots.create {name, description?, isolated_auth?} checks Hermes' name rule and the bots here,
// and the role line and login choice, as the bridge does, then makes
// the bot as `hermes profile create` would (no oh-my-hermes skills yet: mock.skills adds `omh-bot-template`), or fails
// with Hermes' text once (mock.createNext {line}), or answers that the create could not be confirmed
// (mock.createNext {line, unconfirmed: true}), or finishes with a failed setup step (mock.createNext {line, incomplete:
// true}: `ok` with that `⚠` line and `incomplete`), or is made without oh-my-hermes turned on (mock.createNext {line,
// omh_off: true}).
// A bot's message to another bot (BOUNDARY rule 59), in the events and history rows the bridge makes of it:
// mock.botAsk {bot, to, message, expecting?, refused?, noWake?} (`bot`'s turn calls message_agent: tool.start with
// `bot_ask`, tool.end and `bot.sent` with the delivery, its answer; answers {delivery_id}; `refused` is Hermes' reason
// for a send that sent nothing: `bot.sent` {status: "failed", reason}, no delivery; `noWake`: sent, and no completion
// will wake the sender: `wake: false`), mock.botDeliver {delivery_id} (the message reaches `to`'s Bot Chat:
// `bot.incoming`, then `to`'s turn starts and runs until mock.botAnswer), mock.botAnswer {delivery_id, reply?, status?,
// reason?} (`to` answers and its turn ends; `from` wakes: `bot.reply`, then its follow-up turn), mock.processDone {bot,
// state?, exit?, count?, failed?, quiet?} (background processes of `bot` finished, one or a batch: `process.done` with the
// line's id, then the turn it wakes; `quiet`: that turn answers only `[SILENT]` and ends `quiet`). Each also writes the rows chat.open reads back (`kind` bot_ask / bot_reply /
// bot_in / process_done), as the bridge's chat_messages makes them.
// Kanban items (BOUNDARY rule 74): kanban.list / kanban.show answer the shapes the bridge makes of Hermes v0.23.5's
// `kanban list|show --json` (bridge/tests/fixtures/kanban-v0235, through kanban_task / kanban_show), for `kami`; the
// task id is checked as the bridge checks it; kanban.comment appends a comment and kanban.unblock turns a blocked task
// ready. mock.kanban {hermes?: version} answers `old_hermes` for a version before 0.21.4.
// mock.board {board?, omh?, items?} sets what the next `bots.kanban_board` answers (rule 77: a whole board, or omh
// `missing` / `unavailable`) and adds kami item pages (`items`: {id: detail}) for `kanban.show`; reset with the rest.
// mock.move {on} (the bridge died and came back on a new port: answers `{port}` once a second listener is up, then drops
// every connection to the first port, which refuses WebSockets until `mock.move {on: false}` or mock.reset).
import http from "node:http";
import crypto from "node:crypto";
import { readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const argv = process.argv.slice(2);
const arg = (name, dflt) => {
  const i = argv.indexOf(`--${name}`);
  return i >= 0 && argv[i + 1] !== undefined ? argv[i + 1] : dflt;
};
const PORT = Number(arg("port", process.env.OMHER_MOCK_PORT || 5308));
const TOKENS = new Set(arg("token", "") ? [arg("token", "")] : ["e2e", "dev"]);
const GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
const DEMO = argv.includes("--demo");
const CODEGRAPH_FIXTURE = JSON.parse(
  readFileSync(join(dirname(fileURLToPath(import.meta.url)), "fixtures", "codegraph-sample.json"), "utf8"),
);

const now = () => Date.now() / 1000;
const BOOT = now();
const MIN = 60;

// ---- seed data -------------------------------------------------------------------------------

const BOT_SEED = [
  { name: "kami", display_name: "Kami", is_default: false, model: "Opus 5.5", provider: "claude-proxy", description: "demo's everyday assistant", status: "online", running: true, reasoning: "high" },
  { name: "friren", display_name: "Friren", is_default: false, model: "Sonnet 5.5", provider: "claude-proxy", description: "research and reading", status: "online", running: false, reasoning: "medium" },
  { name: "default", display_name: "Hermes", is_default: true, model: "Haiku 5", provider: "claude-proxy", description: "the default profile", status: "online", running: false, reasoning: "low" },
  { name: "omh-tui", display_name: "OMH TUI", is_default: false, model: "Sonnet 5.5", provider: "claude-proxy", description: "", status: "online", running: false, reasoning: "medium" },
];

// Link chips (e2e/fixtures/links.json): a real answer listing six Slack threads as bare URLs, one answer with a
// link of every service, and a user message with two links.
const LINKS = JSON.parse(readFileSync(new URL("./fixtures/links.json", import.meta.url), "utf-8"));
// The official ACP registry (rule 94) as the real bridge projects it (bridge/tests/fixtures/acp_registry.json through
// parse_acp_registry) and its sanitized icons. mock.registry {mode: "ok"|"stale"|"fail", noIcon?: [ids]} shapes the
// next acp.registry / acp.icon answers; mock.reset puts it back to "ok".
const ACP_REGISTRY = JSON.parse(readFileSync(new URL("./fixtures/acp-registry.json", import.meta.url), "utf-8"));
const ACP_ICONS = JSON.parse(readFileSync(new URL("./fixtures/acp-registry-icons.json", import.meta.url), "utf-8"));
let registryMock = { mode: "ok", noIcon: [] };
// links.places: the channel names the bridge reads from the bot's own Slack / Discord sessions. One of the
// six channels is left out on purpose, so its chip shows the fallback.
const LINK_PLACES = {
  kami: {
    slack: { C0000000001: "#docs-agent", C0000000004: "#product-docs", C0000000003: "#lab" },
    discord: { "1100000000000000010": "#cron" },
  },
};

const HISTORY_SEED = {
  kami: [
    ["user", "gateway 502 로그 좀 봐줄래?", 3 * 3600],
    ["assistant", "확인했어요. `/v1/responses`에서 upstream timeout이 간헐적으로 나고 있어요. 재시도 정책부터 볼게요.", 3 * 3600 - 40],
    // other bots by @name: each one opens that bot's chat (mention.spec.ts); @kami is this chat itself
    ["assistant", "keep-alive 문서는 @friren에게 찾아달라고 했어요. 배포 확인은 @hermes, TUI 화면은 @omh-tui가 보고, 정리는 제가(@kami) 할게요.", 3 * 3600 - 80],
    ["user", LINKS.user, 3 * 3600 - 60],
    ["assistant", LINKS.owner, 3 * 3600 - 80],
    ["assistant", LINKS.services, 3 * 3600 - 90],
    ["user", "Thanks. Ping me when the retry fix is up.", 2 * 3600],
  ],
  "omh-tui": [],
  friren: [
    ["user", "Summarise the Tauri 2 updater docs.", 5 * 3600],
    ["assistant", "The updater checks a signed manifest, downloads the bundle and swaps it on restart.", 5 * 3600 - 30],
  ],
  default: [
    ["assistant", "Hi, I'm Hermes. Ask me anything.", 24 * 3600],
    ["user", "Send me the chart, the clip and the report.", 2 * 3600],
    ["assistant", "Here they are.\n\nMEDIA:/w/media/chart.png\nMEDIA:/w/media/clip.mp4\nMEDIA:/w/media/report.zip", 2 * 3600 - 20],
    ["user", "Now the new chart, and both side by side.", 2 * 3600 - 60],
    // files only, no caption: still gets the face, on the bubble column
    ["assistant", "MEDIA:/w/media/chart-after.png", 2 * 3600 - 80],
    ["assistant", "Before and after:\nMEDIA:/w/media/chart.png\nMEDIA:/w/media/chart-after.png", 2 * 3600 - 81],
  ],
};

// media.read serves these tiny real files (e2e/fixtures/media) for the paths the seeded answers name.
const MEDIA_DIR = join(dirname(fileURLToPath(import.meta.url)), "fixtures", "media");
// rule 77's board, as the bridge's kanban_board_rows keeps it (the K4 parity fixture the vitest pins byte for byte)
const KANBAN_BOARD = JSON.parse(
  readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "src", "lib", "__fixtures__", "kanban-board.json"), "utf8"),
).read.board;
const MEDIA_TYPES = { png: "image/png", mp4: "video/mp4", zip: "application/zip" };
const mediaLines = (text) =>
  text
    .split(/\r?\n/)
    .map((l) => /^[ \t]*MEDIA:[ \t]*(.+?)[ \t]*$/.exec(l)?.[1])
    .filter(Boolean);

// Away sessions are stored as offsets from "now" so the timeline always looks fresh.
const AWAY_SEED = {
  kami: [
    { id: "slack-og-dev-502", source: "slack", title: "gateway 502 on /v1/responses", place: "#og-dev", url: "slack://channel?team=T1&id=C1&thread_ts=1794186944.520669", target: "slack:C0123ABCD:1794186944.520669", reply: "Reading gateway logs from 14:31. Upstream resets look like keep-alive expiry.", started: 4 * MIN, last: 20, count: 14, running: true },
    { id: "discord-cron-openmaus", source: "discord", title: "OpenMausBot 조사후 브리핑", place: "#cron", url: "https://discord.com/channels/1/2", target: "discord:1100000000000000040:1100000000000000040", reply: "OpenMausBot은 Claude·Codex·Grok CLI를 채팅 앱으로 묶는 Electron 앱입니다. ⭐17,657, Apache-2.0입니다.", started: 3 * 3600, last: 2 * 3600, count: 6, running: false },
    { id: "discord-omh-2657", source: "discord", title: "PR #2657 review", place: "#oh-my-hermes", url: "https://discord.com/channels/1/3", target: "discord:1100000000000000011", started: 27 * 3600, last: 26 * 3600, count: 9, running: false },
  ],
  friren: [{ id: "telegram-reading-list", source: "telegram", title: "Reading list", started: 6 * 3600, last: 4 * 3600, count: 5, running: false }],
  default: [],
};
const ROUTINE_SEED = {
  kami: [
    { id: "cron-repo-watch", name: "Repo watch", schedule: "Daily 09:00", next: 15 * 3600, last: -9 * 3600, status: "ok", enabled: true },
    { id: "cron-og-digest", name: "OG digest", schedule: "Weekly (Mon 09:00)", next: 6 * 24 * 3600, last: -24 * 3600, status: "ok", enabled: true },
  ],
  friren: [],
  default: [],
};


// Automations (automations.*): every bot's cron jobs as `read_automations` returns them. Times are offsets from
// BOOT (seconds), worked out from each schedule on this computer's clock so a row's last and next runs match its
// cron line; one failed, one paused, one that never ran; delivered to the bot's own chat, to Discord and Slack via
// origin, and kept local.
const DAY = 24 * 3600;
/** Offset from BOOT of the local time `h:m` on the day `days` from today. */
const clockAt = (days, h, m = 0) => {
  const d = new Date(BOOT * 1000);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + days, h, m).getTime() / 1000 - BOOT;
};
/** {last, next} offsets of a job that runs at `h:00` on the days `ok(weekday)` allows. */
function runTimes(h, ok = () => true) {
  let last = null, next = null;
  for (let i = 0; i <= 8 && last === null; i++) if (ok(new Date((BOOT + clockAt(-i, h)) * 1000).getDay()) && clockAt(-i, h) <= 0) last = clockAt(-i, h);
  for (let i = 0; i <= 8 && next === null; i++) if (ok(new Date((BOOT + clockAt(i, h)) * 1000).getDay()) && clockAt(i, h) > 0) next = clockAt(i, h);
  return { last, next };
}
const WEEKDAY = (d) => d >= 1 && d <= 5;
const r9 = runTimes(9, WEEKDAY), r0 = runTimes(0), r10 = runTimes(10, (d) => d === 1);
const firstOfMonth = (() => {
  const d = new Date(BOOT * 1000);
  return new Date(d.getFullYear(), d.getMonth(), 1, 18).getTime() / 1000 - BOOT;
})();
const gemini = Math.max(new Date(2026, 11, 1, 9).getTime() / 1000 - BOOT, 20 * DAY);
const AUTOMATION_SEED = [
  { bot: "kami", id: "a1f0c2d9e801", name: "PR morning digest", schedule: "0 9 * * 1-5", next: r9.next, last: r9.last, status: "ok",
    prompt: "Go through the open PRs in rlaope/oh-my-hermes and sort them into: needs review, CI broken, ready to merge.\nFive lines at most, newest first.",
    deliver: "bot-chat:kami", created: -8 * 24 * 3600, repeat: { times: null, completed: 6 } },
  // a script job: Hermes runs the file itself, so there is no prompt to show
  { bot: "kami", id: "b7e41d0c22aa", name: "SSO token refresh", schedule: "every 30m", next: 14 * MIN, last: -16 * MIN, status: "ok",
    prompt: "", script: "sso_refresh.sh", deliver: "local", created: -20 * 24 * 3600,
    repeat: { times: null, completed: 912 } },
  { bot: "kami", id: "c93a7f1e0b55", name: "Nightly disk cleanup", schedule: "0 0 * * *", next: r0.next, last: r0.last, status: "error",
    error: "rm: /w/cache/build: Permission denied", prompt: "Clear caches and old build output in /w, then report only what was freed.",
    deliver: "origin", origin: { platform: "discord", place: "#cron" }, created: -15 * 24 * 3600, repeat: { times: null, completed: 15 } },
  { bot: "kami", id: "d01be6a4c7f3", name: "Gemini price tier check", schedule: "once at 2026-12-01 09:00", next: gemini, last: null, status: null,
    prompt: "On December 1 check whether Gemini Argon moved to its paid tier and open a PR updating the price table if it did.",
    deliver: "bot-chat:kami", created: -2 * 24 * 3600, repeat: { times: 1, completed: 0 } },
  { bot: "friren", id: "e5c2a9b81d40", name: "Weekly product-ab report", schedule: "0 10 * * 1", next: r10.next, last: r10.last, status: "ok",
    prompt: "Summarise last week's product-ab experiments: winner, effect size, anything to stop.", deliver: "origin",
    origin: { platform: "slack", place: "#product" }, created: -30 * 24 * 3600, repeat: { times: null, completed: 4 } },
  { bot: "default", id: "f8d3e0a27c61", name: "Monthly cost close", schedule: "0 18 1 * *", next: null, last: firstOfMonth, status: "ok",
    prompt: "On the 1st of each month, total last month's model and cloud spend by provider.", deliver: "bot-chat:default",
    created: -60 * 24 * 3600, repeat: { times: null, completed: 2 }, paused: true },
];
// What `mock.watches` adds: channel watches (cron jobs whose script is `channel_watch_<watch>.py`).
const WATCH_PROMPT = (cond) => `You judge new posts from a watched channel for one condition:\n${cond}.\n\nThe Script Output block holds the posts.`;
const WATCH_SEED = [
  { bot: "friren", id: "w0a1b2c3d4e5", name: "og-outage", schedule: "every 5m", next: 3 * MIN, last: -2 * MIN, status: "ok",
    prompt: WATCH_PROMPT("posts about an outage or an error"), script: "channel_watch_og-outage.py", deliver: "bot-chat:friren",
    created: -3 * DAY, repeat: { times: null, completed: 860 },
    watch: { name: "og-outage", platform: "slack", channels: ["#og", "#og-alerts"], what: "posts about an outage or an error",
      interval: "every 5m", last_alert: -40 * MIN, state: "ok", reason: null } },
  { bot: "kami", id: "w1b2c3d4e5f6", name: "deploy-talk", schedule: "every 15m", next: null, last: -DAY, status: "ok",
    prompt: WATCH_PROMPT("someone asks for a deploy"), script: "channel_watch_deploy-talk.py", deliver: "bot-chat:kami",
    created: -9 * DAY, repeat: { times: null, completed: 410 }, paused: true,
    watch: { name: "deploy-talk", platform: "discord", channels: ["#deploys"], what: "someone asks for a deploy",
      interval: "every 15m", last_alert: null, state: "paused", reason: null } },
  { bot: "kami", id: "w2c3d4e5f6a7", name: "support-escalations", schedule: "every 5m", next: 4 * MIN, last: -MIN, status: "ok",
    prompt: WATCH_PROMPT("a customer asks to escalate"), script: "channel_watch_support-escalations.py", deliver: "bot-chat:kami",
    created: -DAY, repeat: { times: null, completed: 12 },
    watch: { name: "support-escalations", platform: "slack", channels: ["#support-vip"], what: "a customer asks to escalate",
      interval: "every 5m", last_alert: null, state: "not_readable", reason: { code: "not_in_channel", channel: "#support-vip" } } },
];
// What `mock.brief` adds: omher's own Slack briefing job (the collector in brief mode, every 15m to the Bot Chat).
const BRIEF_JOB = (bot) => ({ bot, id: `brief${bot}0001`.slice(0, 16), name: "omher-brief", schedule: "every 15m", next: 15 * MIN,
  last: null, status: null, prompt: "You brief the person this bot works for.", script: "channel_watch_omher-brief.py",
  deliver: `bot-chat:${bot}`, created: 0, repeat: { times: null, completed: 0 },
  watch: { name: "omher-brief", kind: "brief", platform: "slack", channels: [], what: "", interval: "every 15m", last_alert: null,
    state: "ok", reason: null } });
// What `mock.botMade {kind: "routine"}` adds: a job the bot made from its chat.
const BOT_MADE_JOB = { id: "a9c1e7f30d12", name: "CI watch on my PRs", schedule: "every 15m", next: 15 * MIN, last: null, status: null,
  prompt: "Check my open PRs in rlaope/oh-my-hermes. If a CI run failed since the last check, tell me which and why.",
  deliver: "bot-chat:kami", created: 0, repeat: { times: null, completed: 0 } };
const CRON_ID = /^[A-Za-z0-9_-]{1,64}$/;
const automationRow = (j) => ({
  id: j.id, name: j.name, schedule: j.schedule, bot: j.bot,
  next_run_at: j.paused || j.next === null ? null : BOOT + j.next,
  last_run_at: j.last === null ? null : BOOT + j.last,
  last_status: j.status, enabled: !j.paused, paused: Boolean(j.paused), prompt: j.prompt, script: j.script ?? null, deliver: j.deliver,
  origin: j.origin ?? null, created_at: BOOT + j.created, last_error: j.error ?? null, repeat: j.repeat,
  watch: j.watch ? { ...j.watch, state: j.paused ? "paused" : j.watch.state === "paused" ? "ok" : j.watch.state,
    last_check: j.last === null ? null : BOOT + j.last, last_alert: j.watch.last_alert === null ? null : BOOT + j.watch.last_alert } : null,
});

// Plugins (plugins.*): Kami's installs as `plugin_row` returns them (4 of his own, one that needs a key it does not
// have yet, plus Hermes' bundled ones), and the curated catalog cache (`read_catalog`'s compact entries).
const PLUGIN_SEED = [
  { name: "homeassistant", key: "homeassistant", title: "Home Assistant", version: "2.0.1", source: "user", enabled: true, tier: "official",
    category: "platform", catalog_name: "homeassistant", tools: 4, hooks: 0, update_available: true, needs_env: [],
    description: "Home Assistant as a gateway platform: state changes come in as events, and the bot can switch devices and send notifications." },
  { name: "omh", key: "omh", title: "", version: "0.9.4", source: "user", enabled: true, tier: "user", category: "tools", catalog_name: null,
    tools: 23, hooks: 6, live_tools: 23, update_available: false, needs_env: [], description: "oh-my-hermes for Hermes: dag runs, status and evidence gathering." },
  { name: "elevenlabs-music", key: "elevenlabs-music", title: "ElevenLabs Music", version: "1.0.0", source: "user", enabled: false, tier: "official",
    category: "voice", catalog_name: "elevenlabs-music", tools: 8, hooks: 0, update_available: false, needs_env: ["ELEVENLABS_API_KEY"],
    description: "Describe a song or paste lyrics and the bot writes, generates and saves the track." },
  { name: "herdr", key: "herdr", title: "Herdr status", version: "0.3.0", source: "user", enabled: false, tier: "community", category: "desktop",
    catalog_name: "herdr", tools: 0, hooks: 2, update_available: false, needs_env: [], description: "Shows what the bot is doing in the Herdr panel." },
  { name: "browserbase", key: "browser/browserbase", title: "", version: "", source: "bundled", enabled: false, tier: "bundled", category: "web",
    catalog_name: null, tools: 0, hooks: 0, update_available: false, needs_env: ["BROWSERBASE_API_KEY"], description: "Cloud browser backend for the browser tools." },
  { name: "fal", key: "image_gen/fal", title: "", version: "", source: "bundled", enabled: true, tier: "bundled", category: "tools", catalog_name: null,
    tools: 1, hooks: 0, update_available: false, needs_env: [], description: "Image generation through fal.ai." },
  { name: "holographic", key: "memory/holographic", title: "", version: "", source: "bundled", enabled: true, tier: "bundled", category: "memory",
    catalog_name: null, tools: 2, hooks: 1, update_available: false, needs_env: [], description: "Local memory provider: facts kept in a SQLite store on this computer." },
];
const cat = (name, title, category, tier, version, tools, hooks, env, description, platforms = []) => ({
  name, title, description, tier, category, version, repo: `https://github.com/${tier === "official" ? "NousResearch" : name + "-dev"}/${name}`,
  maintainer: tier === "official" ? "Nous Research" : `${name}-dev`, platforms, tools, hooks, requires_env: env,
});
const CATALOG_SEED = [
  cat("babysit", "babysit", "automation", "community", "0.2.0", ["watch_log", "stop_watch", "list_watches"], ["on_session_end"], [],
    "Watches the log of a long job (training, a build, a migration) and tells the bot when it ends or breaks."),
  cat("brownout", "brownout", "automation", "community", "0.1.4", [], ["on_shutdown"], [], "When the power drops, saves the work in progress and stops cleanly."),
  cat("atlas", "Atlas", "tools", "verified", "1.3.0", ["atlas_goal", "atlas_sync", "atlas_status"], ["pre_llm_call", "on_session_end"], [],
    "Keeps one goal current across Claude Code, Codex and other agents."),
  cat("afterimage", "afterimage", "desktop", "community", "0.5.2", ["record_flow", "replay_flow", "list_flows", "edit_flow", "delete_flow", "export_flow"],
    ["on_tool_call", "on_session_end"], [], "Show the bot a click-through on screen once and it repeats it after that.", ["macos"]),
  cat("homeassistant", "Home Assistant", "platform", "official", "2.0.1", ["ha_state", "ha_call", "ha_notify", "ha_history"], [], ["HASS_TOKEN"],
    "Home Assistant as a gateway platform: state changes come in as events, and the bot can switch devices and send notifications."),
  cat("elevenlabs-music", "ElevenLabs Music", "voice", "official", "1.0.0", ["music_compose", "music_plan", "music_status", "music_save", "music_list", "music_lyrics", "music_stems", "music_remix"],
    [], ["ELEVENLABS_API_KEY"], "Describe a song or paste lyrics and the bot writes, generates and saves the track."),
  cat("spotify", "Spotify", "tools", "official", "2.1.0", ["spotify_play", "spotify_devices", "spotify_queue", "spotify_search", "spotify_playlists", "spotify_albums", "spotify_library"],
    [], [], "Playback, devices, queue, search, playlists, albums and your library."),
  cat("camofox", "Camofox", "web", "official", "1.1.0", ["browse", "click", "type", "scroll", "screenshot"], [], ["CAMOFOX_URL"],
    "Browse with a self-hosted anti-detection Firefox as the browser backend."),
  cat("langfuse", "Langfuse", "general", "official", "2.0.0", [], ["post_llm_call", "on_session_end"], ["HERMES_LANGFUSE_PUBLIC_KEY", "HERMES_LANGFUSE_SECRET_KEY"],
    "One trace per turn and one generation per model call, sent to your Langfuse."),
  cat("xchat", "X Chat", "platform", "official", "0.1.0", [], [], ["XCHAT_ACCESS_TOKEN"], "Talk to the bot in X's end-to-end encrypted DMs."),
  cat("honcho-memory", "Honcho memory", "memory", "verified", "0.8.1", ["honcho_recall", "honcho_note"], ["pre_llm_call"], ["HONCHO_API_KEY"],
    "Long-term memory of people and preferences through Honcho."),
  cat("whisper-local", "Whisper (local)", "voice", "community", "0.4.0", ["transcribe"], [], [], "Transcribes voice notes on this computer with whisper.cpp.", ["macos", "linux"]),
  cat("openrouter-picker", "OpenRouter picker", "models", "community", "1.2.0", ["pick_model"], ["pre_llm_call"], [], "Picks an OpenRouter model per turn by cost and task."),
];
const CATALOG_CATEGORIES = ["automation", "tools", "memory", "voice", "web", "desktop", "models", "platform", "general"];
const CATALOG_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const PLUGIN_NAME = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$/;
const TIER_RANK = { official: 0, verified: 1, community: 2 };

const PANEL_RUNS = {
  kami: [
    { id: "r3", command: "pytest tests/test_upstream.py -q", output: "............\n12 passed in 1.84s", exit_code: 0, cwd: "/w/gateway-keepalive", source: "tui", ago: 120 },
    { id: "r2", command: 'rg -n "keepalive|idle_timeout" gateway/', output: "gateway/upstream.py:41:    idle_timeout = 75\ngateway/upstream.py:88:    keepalive=True,", exit_code: 0, cwd: "/w/gateway-keepalive", source: "tui", ago: 300 },
    { id: "r1", command: "kubectl logs deploy/gateway --since=1h | grep -c 502", output: "37", exit_code: 0, cwd: "/w/gateway", source: "slack", ago: 900 },
    { id: "r0", command: "git push origin fix/keepalive", output: "error: failed to push some refs", exit_code: 1, cwd: "/w/gateway-keepalive", source: "tui", ago: 1800 },
  ],
  friren: [],
  default: [],
};
const PANEL_TREES = {
  kami: [
    { path: "/w/gateway-keepalive", branch: "fix/keepalive", head: "3f2c1a9e0", repo: "gateway", dirty: 2, ago: 120 },
    { path: "/w/gateway", branch: "main", head: "a91b0c2d4", repo: "gateway", dirty: 0, ago: 900 },
  ],
  friren: [],
  default: [],
  // a bot over SSH lists folders on its own computer
  "mac-mini:mini": [{ path: "/home/demo/build", branch: "main", head: "b1c2d3e4f", repo: "build", dirty: 1, ago: 60 }],
};
// worktrees removed on disk since the list was read: still listed, but panel.diff fails for them with the code
// mock.treeGone names (`not_found` once the bridge's scan no longer lists it, `unavailable` inside that scan's 10 s)
const goneTrees = new Map();
// rule 93's ship row: per worktree, what a press changed (committed: the diff is the last commit; pushed: an upstream)
const shipped = new Map();
let shipFail = null; // mock.shipFail: the next write of that step fails with git's own words
const SHIP_REMOTE = { "/w/gateway-keepalive": "acme/gateway", "/w/gateway": "acme/gateway" };
function shipTree(p) {
  const w = (PANEL_TREES[needBot(p).name] ?? []).find((t) => t.path === p.path);
  if (!w) throw new OpError("not_found", "not a worktree this bot worked in");
  return w;
}
function shipState(w) {
  const s = shipped.get(w.path) ?? {};
  const block = !w.branch ? "detached" : ["main", "master"].includes(w.branch) ? "protected" : null;
  return {
    branch: w.branch || null, commit: (s.sha ?? w.head).slice(0, 7), upstream: s.sent ? `origin/${w.branch}` : null,
    ahead: s.sent ? 0 : null, behind: s.sent ? 0 : null, changed: s.committed ? 0 : w.dirty ?? 0,
    remote: "origin", default: "main", github: SHIP_REMOTE[w.path] ?? null, block,
  };
}
const PANEL_DIFF = {
  "/w/gateway-keepalive": {
    scope: "uncommitted",
    files: [
      { path: "gateway/upstream.py", add: 1, del: 1 },
      { path: "tests/test_upstream.py", add: 3, del: 0 },
      { path: "notes/재시도.md", add: 0, del: 0, untracked: true },
    ],
    patch: [
      "diff --git a/gateway/upstream.py b/gateway/upstream.py",
      "--- a/gateway/upstream.py",
      "+++ b/gateway/upstream.py",
      "@@ -38,7 +38,7 @@ class Upstream:",
      "     pool_size = 32",
      "-    idle_timeout = 75",
      "+    idle_timeout = 55  # under upstream's 60s",
      "     retries = 2",
      "diff --git a/tests/test_upstream.py b/tests/test_upstream.py",
      "--- a/tests/test_upstream.py",
      "+++ b/tests/test_upstream.py",
      "@@ -1,3 +1,6 @@",
      "+def test_idle_timeout_is_below_upstream():",
      "+    assert Upstream().idle_timeout < 60",
      "+",
    ].join("\n"),
  },
  "/w/gateway": { scope: "last commit", files: [{ path: "README.md", add: 1, del: 0 }], patch: "a91b0c2 docs: note the 60s upstream limit\n\ndiff --git a/README.md b/README.md\n@@ -1 +1,2 @@\n # gateway\n+Upstream closes idle connections after 60s." },
  "/home/demo/build": { scope: "uncommitted", files: [{ path: "Makefile", add: 1, del: 0 }], patch: "diff --git a/Makefile b/Makefile\n@@ -1 +1,2 @@\n build:\n+\techo ok" },
};
const PANEL_BRANCH_DIFF = {
  "/w/gateway-keepalive": {
    scope: "branch",
    base: "a91b0c2d3e4f5678901234567890abcdef123456",
    head: "f1234567890abcdef1234567890abcdef9876543",
    baseRef: "origin/main",
    baseSource: "remote_head",
    files: [
      { path: "gateway/upstream.py", add: 2, del: 1 },
      { path: "tests/test_upstream.py", add: 3, del: 0 },
      { path: "gateway/config.py", add: 1, del: 0 },
    ],
    patch: [
      "diff --git a/gateway/upstream.py b/gateway/upstream.py",
      "--- a/gateway/upstream.py",
      "+++ b/gateway/upstream.py",
      "@@ -38,7 +38,8 @@ class Upstream:",
      "     pool_size = 32",
      "-    idle_timeout = 75",
      "+    idle_timeout = 55  # under upstream's 60s",
      "+    keepalive = True",
      "     retries = 2",
      "diff --git a/tests/test_upstream.py b/tests/test_upstream.py",
      "--- a/tests/test_upstream.py",
      "+++ b/tests/test_upstream.py",
      "@@ -1,3 +1,6 @@",
      "+def test_idle_timeout_is_below_upstream():",
      "+    assert Upstream().idle_timeout < 60",
      "+",
      "diff --git a/gateway/config.py b/gateway/config.py",
      "--- a/gateway/config.py",
      "+++ b/gateway/config.py",
      "@@ -1,2 +1,3 @@",
      " DEFAULTS = {}",
      "+DEFAULTS['keepalive'] = True",
    ].join("\n"),
  },
  "/w/gateway": {
    scope: "branch",
    head: "a91b0c2d3e4f5678901234567890abcdef123456",
    baseRef: "origin/main",
    baseSource: "fallback",
    files: [],
    patch: "",
    uncommittedCount: 0,
    unavailable: "on_base",
  },
  "/home/demo/build": {
    scope: "branch",
    base: "1111111222222233333334444444555555566666",
    head: "aaaaaaa111111122222223333333444444455555",
    baseRef: "origin/main",
    baseSource: "fallback",
    files: [{ path: "Makefile", add: 1, del: 0 }],
    patch: "diff --git a/Makefile b/Makefile\n@@ -1 +1,2 @@\n build:\n+\techo branch",
    uncommittedCount: 1,
  },
};

// Runs tab: what the real bridge's dag_to_run returns for three real (redacted) dag runs plus a live variant
// (src/lib/__fixtures__/runs-bridge.json). The live one is moved to "now" so its times read like a running run.
const RUNS_FIXTURE = JSON.parse(readFileSync(new URL("../src/lib/__fixtures__/runs-bridge.json", import.meta.url), "utf-8"));
// T4/T5: the same runs with their helpers' models and routes joined (runs-routed.json, real bridge output), the
// omher-v02 run and two plain delegate fan-outs for "default", and a synthetic 40-node run for the layout.
const ROUTED = JSON.parse(readFileSync(new URL("../src/lib/__fixtures__/runs-routed.json", import.meta.url), "utf-8"));
const BIG = JSON.parse(readFileSync(new URL("../src/lib/__fixtures__/big-run.json", import.meta.url), "utf-8"));
const HANDOFFS = structuredClone({ ...RUNS_FIXTURE.handoffs, ...ROUTED.handoffs });
// One handoff names a link of every service, for the node drawer's Links block.
HANDOFFS["dag:20261102_235818_fcfb1bdd/codex-coexist"]["t2-status-update"] += "\n\n## Links\n\n" + LINKS.services;
function runsSeed() {
  const runs = structuredClone(ROUTED.kami);
  for (const r of runs) {
    if (r.state !== "running") continue;
    const shift = now() - 90 - r.updated;
    const move = (o) => {
      for (const k of ["started", "ended", "updated"]) if (typeof o[k] === "number") o[k] += shift;
    };
    move(r);
    for (const n of r.nodes) {
      move(n);
      n.attempts.forEach(move);
    }
  }
  // "default" keeps its runs at their real times, except the live ones, moved to "now" like kami's. It also has
  // one run nobody has started (the live fan-out's plan with no attempts; `startsAt` is a mock-only field, OMH
  // records no start timer), for the plan card's "Starts in" / Start now / Edit.
  const planned = structuredClone(ROUTED.kami.find((r) => r.id.endsWith("/codex-coexist-live")));
  planned.id = "dag:20261102_235818_fcfb1bdd/codex-coexist-next";
  planned.title = "Codex coexistence (next)";
  planned.owner = { type: "bot", id: "default" };
  planned.state = "running";
  for (const n of planned.nodes) {
    n.state = "waiting";
    n.attempts = [];
    for (const k of ["started", "ended", "handoff", "model", "summary"]) delete n[k];
  }
  planned.started = planned.updated = now() - 5;
  planned.startsAt = now() + 10;
  delete planned.ended;
  const other = structuredClone([...ROUTED.default, BIG, planned]);
  for (const r of other) {
    if (r.state !== "running") continue;
    const shift = now() - 120 - r.updated;
    const move = (o) => {
      for (const k of ["started", "ended", "updated"]) if (typeof o[k] === "number") o[k] += shift;
    };
    move(r);
    for (const n of r.nodes) {
      move(n);
      n.attempts.forEach(move);
    }
  }
  return { kami: runs, friren: [], default: other };
}
// The demo plan (the site preview's and the promo's): Kami's docs dark mode, 9 minutes in. Three Hermes subagents on
// GLM, Kimi and DeepSeek, and Claude Code, Codex and omp lanes. Each part that opened a pull request names it the
// way a real helper does (a reason line or its handoff), and GitHub's state for it comes from `runs.prs`: two
// merged, one open, one draft; the two parts still to come have none.
const DEMO_RUN = "dag:20261110_091904_d4a1c7e2/docs-dark-mode";
const DEMO_REPO = "rlaope/oh-my-hermes";
const DEMO_PRS = { 2353: { state: "merged" }, 2352: { state: "merged" }, 2359: { state: "open" }, 2360: { state: "draft" } };
function demoPlan() {
  const t = now();
  const url = (n) => `https://github.com/${DEMO_REPO}/pull/${n}`;
  // [id, label, deps, model, provider, effort, category, executor, state, started (s ago), ended (s ago), pr]
  const spec = [
    ["color-tokens", "Color tokens", [], "z-ai/glm-5.3-ultrafast", "z-ai", "medium", "quick", null, "done", 520, 300, 2353],
    ["theme-toggle", "Theme toggle", [], "kimi-k3", "moonshot", "high", "visual-engineering", null, "done", 520, 250, 2352],
    ["contrast", "Contrast check", ["color-tokens"], "deepseek/deepseek-v4.1-flash", "deepseek", "high", "review", null, "running", 290, null, null],
    ["page-styles", "Page styles", ["color-tokens", "theme-toggle"], "claude-opus-5-5", "claude-proxy", "high", "visual-engineering", "claude", "running", 240, null, 2359],
    ["code-colors", "Code block colors", ["color-tokens", "theme-toggle"], "gpt-6.1-sol", "openai", "medium", "visual-engineering", "codex", "running", 235, null, 2360],
    ["verify-pr", "Verify and open PR", ["page-styles", "code-colors", "contrast"], "claude-sonnet-5-5", "claude-proxy", "high", "review", "omp", "waiting", null, null, null],
  ];
  const handoffs = {};
  const nodes = spec.map(([id, label, deps, model, provider, effort, route, executor, state, s0, s1, pr], i) => {
    const started = s0 === null ? undefined : t - s0;
    const ended = s1 === null ? undefined : t - s1;
    const n = { id, label, deps, layer: 0, state, model, provider, effort, route, category: route, role: id === "verify-pr" ? "verify" : "build", attempts: [] };
    if (executor) n.executor = executor;
    if (started !== undefined) {
      n.started = started;
      n.attempts = [{ n: 1, outcome: state === "done" ? "accepted" : "open", started, ...(ended !== undefined ? { ended } : {}) }];
    }
    if (ended !== undefined) n.ended = ended;
    if (pr) {
      n.pr = { number: pr, repo: DEMO_REPO, url: url(pr) };
      n.handoff = `${id}.md`;
      // what the helper wrote: the merged ones in their accepting reason, the others at the end of their handoff
      if (state === "done") n.attempts[0].reason = `merged ${url(pr)} (${["4e68fd8b4", "9471e35a8"][i]})`;
      handoffs[id] = `- ${label}: done on its branch\n- Opened PR #${pr}: ${url(pr)}`;
    }
    return n;
  });
  nodes.find((n) => n.id === "contrast").layer = 1;
  for (const id of ["page-styles", "code-colors"]) nodes.find((n) => n.id === id).layer = 1;
  nodes.find((n) => n.id === "verify-pr").layer = 2;
  const run = { id: DEMO_RUN, kind: "dag", owner: { type: "bot", id: "kami" }, title: "Docs dark mode", goal: "Add dark mode to the docs site and open a PR.", state: "running", started: t - 540, updated: t - 5, nodes };
  return { run, handoffs };
}
function seedDemo() {
  const { run, handoffs } = demoPlan();
  runs.kami = [run, ...runs.kami.filter((r) => r.id !== DEMO_RUN)];
  HANDOFFS[DEMO_RUN] = handoffs;
}

// T6: CLI agents' runs (runs.cli) - the real bridge's CliRuns output over the redacted Claude Code and Codex
// fixtures (src/lib/__fixtures__/runs-cli.json, bridge/tests/fixtures/cli). Plus one live copy of the Claude
// session moved to "now" with its last subagent still working (mock-only, so the running look can be checked).
const CLI_FIXTURE = JSON.parse(readFileSync(new URL("../src/lib/__fixtures__/runs-cli.json", import.meta.url), "utf-8"));
function cliSeed() {
  const runs = structuredClone(CLI_FIXTURE.runs);
  const live = structuredClone(runs.find((r) => r.agent === "claude"));
  live.id = "claude:live-session";
  live.owner = { type: "session", id: "live-session" };
  live.title = "Fix the flaky login test";
  live.state = "running";
  // the session opened 4 minutes ago; its three calls went out 3m30s, 3m and 1m30s ago
  live.started = now() - 240;
  live.updated = now() - 20;
  delete live.ended;
  live.nodes.forEach((n, i) => {
    const at = now() - [210, 180, 90][i];
    const dur = (n.ended ?? n.started) - n.started;
    n.started = at;
    if (typeof n.ended === "number") n.ended = at + Math.min(dur, 150);
    for (const a of n.attempts) {
      a.started = at;
      if (typeof a.ended === "number") a.ended = n.ended;
    }
    if (i === 0) {
      // the failed call, retried with the right agent type: done
      n.state = "done";
      n.attempts = [{ n: 1, outcome: "completed", started: n.started, ended: n.started + 40 }];
      n.ended = n.started + 40;
      n.summary = "Reviewed the login flow: the test waited on a stale selector; fixed.";
    }
    if (i === live.nodes.length - 1) {
      n.state = "running";
      n.attempts = [{ n: 1, outcome: "open", started: n.started }];
      delete n.ended;
      delete n.summary;
    }
  });
  return [live, ...runs];
}

// The mock SESSIONS Claude chat's own run (the MockHost's Claude session id, in the e2e folder): the agent's record
// of the two subagents of "/subagents", as CliRuns reads it from the session's transcript. Its title is the agent's
// ("Claude Code session"): the session panel shows the session row's name instead.
// The session's own record as the bridge reads it from the transcript of the run the chat shows ("/subagents"),
// the message sent `ago` seconds back: each subagent starts at its call and the first ends when its hand-back
// reached the chat, after the time the chat's row says (3.7s, by Claude Code's own count, as the transcript's
// stamps do); the second starts when its call reached the chat and takes 9.4s. With `hold` it is still out, as in
// "/subagents hold". The same moments as host.ts's MockChat "/subagents" (0.6s and 0.17s after the send).
/** The record OmO 5.1.56 wrote for the MockHost OmO session's two subagents, as CliRuns.omo reads it from
 *  `senpi-task/tasks/st_*.json` (one run per session, lane `explore`, executor omo): the same run the chat shows for
 *  "/subagents", each subagent ending when its result reached the chat (0.6 s and 1.4 s after the send) after the
 *  time its row says (3.7 s and 9.4 s, OmO's `duration_ms`). The run is first start to last end, as the card's. */
function omoSessionRun({ ago = 30 } = {}) {
  const sent = now() - ago;
  const sid = "01a1ce7b-1c30-7e45-8913-aa00b3b32296";
  const node = (id, label, summary, ended, secs) => ({
    id, label, deps: [], layer: 0, state: "done", model: "claude-haiku-5-5", provider: "anthropic", executor: "omo", lane: "explore",
    started: ended - secs, ended, summary, attempts: [{ n: 1, outcome: "completed", started: ended - secs, ended }],
  });
  const nodes = [node("st_01a1ce7b", "Read a.txt first line", "alpha line", sent + 0.6, 3.7), node("st_01a1ce7c", "Count lines of b.txt", "3", sent + 1.4, 9.4)];
  const started = Math.min(...nodes.map((n) => n.started));
  const ended = Math.max(...nodes.map((n) => n.ended));
  return {
    id: `omo:${sid}`, kind: "session", agent: "omo", owner: { type: "session", id: sid }, title: "OmO session",
    cwd: "/home/you/code/omher", state: "done", started, updated: ended, ended, nodes,
  };
}

/** The records OmO 5.1.56 wrote for a foreground batch (omo-13-batch, tests/fixtures/omo-home), as CliRuns.omo reads
 *  them: the MockHost OmO session's "/batch" run, ended `ago` seconds back. */
function omoBatchRun({ ago = 2 } = {}) {
  const end = now() - ago;
  const sid = "01a1ce7b-1c30-7e45-8913-aa00b3b32296";
  const node = (id, label, summary, started, ended) => ({
    id, label, deps: [], layer: 0, state: "done", model: "claude-haiku-5-5", provider: "anthropic", executor: "omo",
    started, ended, summary, attempts: [{ n: 1, outcome: "completed", started, ended }],
  });
  const nodes = [
    node("st_01a1d076", "helper-a-first-line: read a.txt and reply FIRST_LINE: <first line>", "FIRST_LINE: alpha line", end - 28.851, end - 8.926),
    node("st_01a1d077", "helper-b-line-count: count lines of a.txt and reply LINE_COUNT: <number>", "LINE_COUNT: 3", end - 28.594, end),
  ];
  return {
    id: `omo:${sid}`, kind: "session", agent: "omo", owner: { type: "session", id: sid }, title: "OmO session",
    cwd: "/home/you/code/omher", state: "done", started: end - 28.851, updated: end, ended: end, nodes,
  };
}

function sessionRun({ ago = 30, hold = false } = {}) {
  const sent = now() - ago;
  const node = (id, label, summary, started, ended) => ({
    id, label, deps: [], layer: 0, state: ended === undefined ? "running" : "done", model: "claude-fable-5-2", executor: "claude",
    lane: "general-purpose", started, attempts: [{ n: 1, outcome: ended === undefined ? "open" : "completed", started, ...(ended === undefined ? {} : { ended }) }],
    ...(ended === undefined ? {} : { summary, ended }),
  });
  const back = sent + 0.6;
  const second = sent + 0.17;
  const nodes = [node("sa-1", "Read a.txt first line", "alpha line", back - 3.7, back), node("sa-2", "Count lines of b.txt", "3", second, hold ? undefined : second + 9.4)];
  const t = back - 3.7;
  const end = second + 9.4;
  return {
    id: "claude:11111111-2222-4333-8444-555555555555", kind: "claude-task", agent: "claude",
    owner: { type: "session", id: "11111111-2222-4333-8444-555555555555" }, title: "Claude Code session",
    cwd: "/home/you/code/omher", state: hold ? "running" : "done", started: t, updated: hold ? now() : end,
    ...(hold ? {} : { ended: end }), nodes,
  };
}

// the bridge's run_summary: `failed` = open failures; a failure its repairs all fixed counts as `repaired`
const runCounts = (r) => {
  const fixed = r.nodes.filter(
    (n) => (n.state === "failed" || n.state === "blocked") && r.nodes.some((m) => m.repairOf === n.id) && r.nodes.filter((m) => m.repairOf === n.id).every((m) => m.state === "done"),
  ).length;
  return {
    nodes: r.nodes.length,
    done: r.nodes.filter((n) => n.state === "done").length,
    running: r.nodes.filter((n) => n.state === "running").length,
    failed: r.nodes.filter((n) => n.state === "failed" || n.state === "blocked").length - fixed,
    ...(fixed ? { repaired: fixed } : {}),
  };
};

const PROVIDERS = [
  { slug: "claude-proxy", name: "Claude (proxy)", models: ["Opus 5.5", "Sonnet 5.5", "Haiku 5"] },
  { slug: "openai", name: "OpenAI", models: ["gpt-6.1-sol", "gpt-6.1-terra"] },
  // several vendors behind one provider, so the picker's search and vendor chips have something to sort
  {
    slug: "openrouter",
    name: "OpenRouter",
    models: ["anthropic/claude-opus-5-5", "google/gemini-3-pro", "deepseek/deepseek-v4.1", "x-ai/grok-4.7", "qwen/qwen3-coder"],
  },
  { slug: "ollama", name: "Ollama", models: ["llama-4-maverick", "my-local-model"] },
];
// bots.ready: Hermes' sentence for a bot with no AI account, and each sign-in's models as
// models.options lists them once signed in (the first is an Opus tier, so the cost-safe pick is the second).
const NOT_CONNECTED = "Hermes is not connected to any AI provider yet. Run `hermes model` to pick one, type `/login` in chat, or add a key with `hermes auth add <provider>`.";
const SIGN_IN_MODELS = {
  anthropic: { slug: "anthropic", name: "Anthropic", models: ["claude-opus-5-5", "claude-sonnet-5", "claude-haiku-4-5"] },
  "openai-codex": { slug: "openai-codex", name: "ChatGPT or Codex Subscription", models: ["gpt-6-sol", "gpt-6-luna"] },
  nous: { slug: "nous", name: "Nous Portal", models: ["anthropic/claude-fable-5.2", "moonshotai/kimi-k3"] },
};
// mock.providers {fixture: "long"}: the long catalogs of a real profile (Nous Portal ~60, OpenRouter ~60); "empty": none, as a
// Hermes with no account lists.
const PROVIDERS_LONG = JSON.parse(readFileSync(new URL("./fixtures/providers-long.json", import.meta.url), "utf-8"));
let providerFixture = "default";
// Hermes' whole ladder: what chat.set_model accepts (a level the route clamps is still accepted: Hermes clamps it).
const REASONING_LEVELS = ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"];
// mock.codex {bot}: bots whose profile runs openai-codex on the codex app-server runtime (`model.openai_runtime`).
let codexRuntime = new Set();
// The levels a route sends, as Hermes' `route_supported_efforts`: openai-codex per model generation (gpt-6 / 5.6 reach
// max, older stop at xhigh, neither takes minimal) plus `ultra` on the app-server runtime when the set has max; every
// other route the OpenAI-compatible set, which has no ultra. models.options answers "none" plus these.
const COMPAT_LEVELS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
function routeLevels(bot, m) {
  if (m.provider !== "openai-codex") return COMPAT_LEVELS;
  const base = /^gpt-(6|5\.6)/.test(m.model) ? ["none", "low", "medium", "high", "xhigh", "max"] : ["none", "low", "medium", "high", "xhigh"];
  return codexRuntime.has(bot) && base.includes("max") ? [...base, "ultra"] : base;
}
// What the route sends for a level (Hermes' `reasoning_effort_wire`, its `clamp_effort`): the level when the route has
// it, else the nearest weaker one (`ultra` on a Claude route sends max). "" for thinking off, as Hermes stamps none.
function wireOf(bot, m) {
  const level = m.reasoning;
  if (!level || level === "none") return "";
  const set = routeLevels(bot, m);
  if (set.includes(level)) return level;
  const at = REASONING_LEVELS.indexOf(level);
  const below = set.filter((l) => l !== "none" && REASONING_LEVELS.indexOf(l) < at);
  return below.length ? below[below.length - 1] : set.find((l) => l !== "none") ?? level;
}
const current = (bot) => ({ ...models[bot], reasoning_wire: wireOf(bot, models[bot]) });
// A thread's own model: the profile's (config.yaml's) until the person picks another for that thread (chat.set_model
// with its session). A pick in the bot's main chat is that session's alone, as Hermes' session.mutate is: it leaves
// the profile's model, so a thread without its own pick and a thread made afterwards do not follow it. `profiles`
// holds the model a bot had before its main chat's first pick; without one the profile's is `models[bot]`.
// With the model go what its route sends for the level and that route's levels, as the bridge's thread.open answers.
const profileModel = (bot) => profiles[bot] ?? models[bot];
const threadModel = (bot, f) => {
  const m = f.model ?? profileModel(bot);
  return { model: m.model, provider: m.provider, reasoning: m.reasoning, reasoning_wire: wireOf(bot, m), reasoning_levels: routeLevels(bot, m) };
};
const providersOf = (bot) => (codexRuntime.has(bot) ? [...PROVIDERS, SIGN_IN_MODELS["openai-codex"]] : PROVIDERS);

// ---- mutable state ---------------------------------------------------------------------------

let calls = [];
// What the bridge would hand Hermes' prompt.submit (the text after the reply-target block is added).
let submits = [];
let stagedAttachments = new Map(); // attachment_id -> "<bot> <thread or empty>": single-use, only in the chat it was staged in
// Pictures a person sent, as Hermes keeps them in the profile cache: path -> { bot, name, bytes }. A saved user row
// names them (Msg.files, as the bridge's split_user_images reads Hermes' row) and media.read serves them.
let stagedPictures = new Map(); // attachment_id -> { name, bytes }
let userPictures = new Map();
let bots, history, models, profiles, turns, pending, idSeq, queues, avatars, folders, runs, cliRuns, cliTitles, peers, peerBots;
// Automations and plugins: what the pages read and change (reset with everything else).
let automations, automationsProof, plugins, inspected, offlineWrites;
/** bots.restart: what the next restart answers per bot, which bot refused last (for "Restart anyway"). */
let restartNext, restartRefused, pluginLoadNext;
let attachDelay = 0; // mock.attachDelay {ms}: peers.attach takes ms to answer, as a computer that is slow to connect
let threadCreateRule = null; // mock.threadCreate: {delay_ms, line}
let threadOpenDelay = 0; // mock.threadOpen: ms a thread.open takes to answer
let threadListRule = { delay_ms: 0, fails: 0, bot: "" }; // mock.threadList: thread.list's delay and failures still to come
let botProjects = {}; // bot -> { supported, projects, session_projects } (mock.projects)
const STANDALONE = new Set(["omh-tui"]);
const gatewayOf = (name) => (STANDALONE.has(name) ? name : "default");
const gatewayBots = (gw) => Object.values(bots).filter((x) => gatewayOf(x.name) === gw);
const restartTimers = new Set();
// Every ask event sent, by request id: chat.open sends the ones still pending again, as the bridge does.
let asked;
/** The next secure answers fail with this code, as the bridge says it. */
let secureFail = null;
let secureWay = null;
let threadHistory = new Map(); // thread id -> its messages (as thread.open returns them)
let herHistory = new Map(); // oh-my-her separate companion session id -> its KakaoTalk messages
let prStates = new Map(); // "<owner>/<repo>#<n>" -> {state, checks, head?} (what `gh` would say; mock.prs)
let threadsShown = new Set(); // bots whose threads the app read (thread.list): their main-chat turns carry the note
// bot -> the person's input the running main-chat turn answers (the bridge's split_asked): {text, id?, input?}, the
// message that started the turn or a steer Hermes took; quoted on the split tasks that turn opens
let lastAsked = {};
let askedWaiting = {}; // bot -> the person's messages queued behind a running main-chat turn, in order
// The bridge's split task text (split_task_text / split_task_shown): the task reaches its thread marked as the bot's.
const SPLIT_HEAD = "[omher split]";
const SPLIT_ASKED = "[omher] Handed over from the main chat. The user's own words there: ";
const splitText = (task, asked) => `${SPLIT_HEAD}\n${task}` + (asked ? `\n\n${SPLIT_ASKED}"${asked}"` : "");
function splitShown(text) {
  if (typeof text !== "string" || !text.startsWith(`${SPLIT_HEAD}\n`)) return null;
  const body = text.slice(SPLIT_HEAD.length + 1);
  const at = body.lastIndexOf(`\n\n${SPLIT_ASKED}"`);
  const asked = at >= 0 && body.endsWith('"') ? body.slice(at + SPLIT_ASKED.length + 3, -1) : "";
  const task = (at >= 0 && asked ? body.slice(0, at) : body).trim();
  return task ? { task, ...(asked ? { asked } : {}) } : null;
}
/** A thread's saved rows as the bridge reads them back (chat_messages): only in a thread the bot opened (omher's
 *  record, `f.split`) is its first user row the bot's `split_task` card, with the ids that record holds; anywhere
 *  else the same words stay the person's message. */
const threadRows = (rows, f) => {
  const first = f?.split ? rows.find((m) => m.role === "user") : undefined;
  return rows.map((m) => {
    const task = m === first ? splitShown(m.text) : null;
    if (!task) return m;
    const a = f.asked ?? {};
    const extra = { ...(a.id ? { asked_id: a.id } : {}), ...(a.input ? { asked_input: a.input } : {}), ...(f.parent ? { parent: f.parent } : {}) };
    return { id: m.id, role: "user", text: "", ts: m.ts, kind: "split_task", split_task: { ...task, ...extra } };
  });
};
let answers = {}; // bot -> recorded answers for its next main-chat turns (mock.answer)
let botDeliveries = new Map(); // rule 59: delivery id -> { from, to, message, expecting, card (its history row) }
// Bots that have no Bot Chat yet (mock.noBotChat): chat.open with existing_only answers not_found for them.
let noBotChat = new Set();
/** Timers of subagents still reporting after their turn ended (cleared by mock.reset). */
const subTimers = new Set();
// Bots whose turns the test drives by hand (mock.manual).
let manual;
// chat.steer: per bot "accept" (default) or "reject" (mock.steerMode), and every steer taken (mock.steers)
let steerMode = new Map();
let steers = [];
// chat.command: every mid-turn /usage or /status the mock ran (mock.commands)
let commands = [];
// Rule 92: reverse user_device declarations and responses recorded for E2E verification.
let deviceDeclarations = [];
let deviceResponses = [];
// #3123: a turn Hermes lost when its gateway was killed (`mock.lostTurn`), chat key (the bot, or its thread's
// folderTurnKey) -> [{ id, text }], and the messages Hermes keeps queued behind it, chat key -> [{ id, text, ts }].
// Nothing runs until `chat.discard`.
let lostTurns = new Map();
let lostQueue = new Map();
// Bots whose skills.list is empty (mock.noSkills).
let noSkills;
// Bots whose bots.page read fails (mock.botPageFail {bot, on}), as a peer whose link dropped answers.
let botPageFail;
// Each bot's messaging platforms as the bridge's PlatformStates answers (mock.platforms {available?, bots?}).
let platformsRead;
// Where to reply (bots.routes, rule 75; bots.routes_set, rule 78): the host's gateway.profile_routes as the bridge keeps each route; mock.routes
// {routes, state, why, blocked} replaces them. bots.routes_set (assign/remove/replace) acts like the bridge: `base` is a
// digest of the list (here its revision), a change made meanwhile (mock.routesTouch) is refused `changed`, one entry
// changes, and the read-back passes unless mock.routesNext {line} makes the next write fail with Hermes' words.
let routes, routesState, routesWhy, routesBlocked, routesRev, routesNext;
const ROUTE = (o) => ({ name: "", platform: "slack", owner: "default", guild: null, chat: null, thread: null, user: null, enabled: true, ...o });
const ROUTES_SEED = () => [
  // kami answers #lab through its own Slack app and #cron through the main bot's Discord app, which OMH TUI shares;
  // friren's route to #cron is turned off
  ROUTE({ name: "kami-lab", platform: "slack", profile: "kami", owner: "kami", guild: "T0000000001", chat: "C0000000003" }),
  ROUTE({ name: "kami-cron", platform: "discord", profile: "kami", owner: "default", guild: "1100000000000000001", chat: "1100000000000000010" }),
  ROUTE({ name: "omh-cron", platform: "discord", profile: "omh-tui", owner: "default", guild: "1100000000000000001", chat: "1100000000000000010" }),
  ROUTE({ name: "friren-cron", platform: "discord", profile: "friren", owner: "default", guild: "1100000000000000001", chat: "1100000000000000010", enabled: false }),
];
// bots.routes as the bridge answers it for one bot: its routes with `also` and `owned`, the other bots' places (`taken`)
function routesFor(bot) {
  const blocked = routesState === "unreadable" ? "unreadable" : routesBlocked;
  if (routesState === "unreadable") return { state: "unreadable", why: "", routes: [], taken: [], editable: false, blocked, base: null };
  const at = (r) => [r.platform, r.owner, r.guild, r.chat, r.thread, r.user].join("|");
  const withIndex = routes.map((r, index) => ({ ...r, index }));
  const mine = withIndex.filter((r) => r.profile === bot && ["slack", "discord"].includes(r.platform));
  return {
    state: routesState,
    why: routesWhy,
    editable: !blocked,
    blocked,
    base: blocked ? null : `rev-${routesRev}`,
    routes: mine.map((r) => ({
      ...r,
      owned: !!r.chat && r.name === `omher-${bot}-${r.platform}-${r.chat}`,
      also: [...new Set(routes.filter((o) => o.profile !== bot && o.enabled && at(o) === at(r)).map((o) => o.profile))].sort(),
    })),
    taken: withIndex
      .filter((r) => r.profile !== bot && r.enabled && ["slack", "discord"].includes(r.platform))
      .map(({ index, profile, platform, owner, guild, chat, thread, user }) => ({ index, profile, platform, owner, guild, chat, thread, user })),
  };
}
// What each attached computer's bridge answered for its bots (mock.peerPlatforms), the same for every peer.
let peerPlatformsRead;
// As OMH reports them: every profile of the Hermes home, most with no messaging platform.
const PLATFORMS_NONE = () => Object.fromEntries(BOT_SEED.map((b) => [b.name, { log: "read", platforms: [] }]));
const PLATFORMS_SEED = () => ({
  available: true,
  bots: {
    ...PLATFORMS_NONE(),
    default: {
      log: "read",
      platforms: [
        { platform: "discord", status: "connected", attention: false, since: "", logged: "2020-01-02T03:04:05Z", reason_kind: "", unknown_why: "", reason: "", guidance: "", restart: "hermes -p default gateway restart", intents: [] },
      ],
    },
  },
});
// Tasks › Linear: the bots whose config names a Linear MCP server (mock.linear {bot, server|null})
let linearMcp;
// Apps (apps.*, BOUNDARY rule 41): Hermes' MCP catalog (APP_CATALOG) and each bot's state per entry (`<bot>:<name>` ->
// installed | needs_signin | disabled | unknown; absent = available); appsNext {verb: {line}} makes that verb's next run
// fail with Hermes' text (mock.appsNext {verb, line}); mock.apps {bot, name, state} sets one state. Each run answers
// after APPS_RUN_MS (mock.appsDelay {verb, ms} for one verb), so a test sees the page while it runs. mock.appsHold {bot}
// holds that bot's next apps.list answer until mock.appsRelease {bot}, so a test decides when a reload lands.
// A state for a name APP_CATALOG does not have is a server only the bot's config has (the bridge's configured_app), and
// mock.appsNoCatalog {} is a Hermes without a catalog (1.0.6): then every server of the bot is one of those.
// mock.apps {bot, name, state, row} also sets fields of such a server's row; mock.appsHidden {n}: servers with a name
// omher cannot use, which the bridge only counts.
let appState, appRows, appsHidden, appsNext, appsDelay, appsHold, appCatalog;
const catalogApps = () => (appCatalog ? APP_CATALOG : []);
const ownApps = (bot) =>
  [...appState.keys()]
    .filter((k) => k.startsWith(`${bot}:`))
    .map((k) => k.slice(bot.length + 1))
    .filter((n) => !catalogApps().some((e) => e.name === n))
    .map((name) => ({ name, description: "", auth: "oauth", asks: [], terminal: false, device: false, custom: true, ...appRows.get(`${bot}:${name}`) }));
let pluginsListMode; // mock.pluginsList: { ms, code, line }
let catalogFail; // mock.catalogFail: how many plugins.catalog reads fail next (unavailable)
let mediaFail; // mock.mediaFail: how many media.read reads fail next (unavailable)
let mediaNamed; // mock.mediaNamed: `bot\u0000path` a test's mock.emit answer named (emit adds no history row)
const APPS_RUN_MS = 300;
const APP_CATALOG = [
  { name: "asana", description: "Asana tasks, projects and goals.", auth: "oauth", asks: ["ASANA_CLIENT_ID", "ASANA_CLIENT_SECRET"], terminal: true, device: false },
  { name: "atlassian", description: "Jira issues and Confluence pages.", auth: "oauth", asks: [], terminal: false, device: false },
  { name: "datadog", description: "Datadog monitors, logs and incidents.", auth: "oauth", asks: [], terminal: false, device: false },
  { name: "deepwiki", description: "Ask questions about public GitHub repositories.", auth: "none", asks: [], terminal: false, device: false },
  { name: "figma", description: "Figma files, frames and comments.", auth: "oauth", asks: [], terminal: false, device: false },
  { name: "linear", description: "Find, create, and update Linear issues, projects, and comments.", auth: "oauth", asks: [], terminal: false, device: false },
  { name: "notion", description: "Search, read and write Notion pages and databases.", auth: "oauth", asks: [], terminal: false, device: false },
  { name: "wolfram", description: "Wolfram Alpha answers and computations.", auth: "none", asks: [], terminal: false, device: false },
];
const APP_SKILL_SEED = {
  kami: [
    { name: "google-workspace", description: "Gmail, Calendar, Drive, Docs, Sheets via gws CLI or Python.", state: "installed" },
    { name: "obsidian", description: "Read, search, create, and edit notes in the Obsidian vault.", state: "disabled" },
    { name: "himalaya", description: "Himalaya CLI: IMAP/SMTP email from terminal.", state: "available" },
  ],
};
let notReady = new Map();
// Computer use (computer.*, BOUNDARY rule 52): what Hermes' `computer-use permissions status --json` answers (kept as the
// bridge keeps it), each bot's computer_use switch, the next failing run, and how long a run takes.
let computerState, computerBots, computerNext, computerMs, computerBusy;
// rule 105: Hermes' saved machines as `hermes machines list --json` gives them; `machinesOld`: a Hermes before 1.0.5
let hermesMachines = [], machinesOld = false, machinesNext = null;
// A bot's backup models (fallback.*, BOUNDARY rule 71): bot -> { chain, editable, fail } in memory; `fail` is the line
// Hermes refuses the next set with. mock.fallback seeds or changes one.
let fallbacks;
// How long a bot's question waits (clarify.limit*, BOUNDARY rule 123): bot -> { seconds, old, fail }. mock.limit changes one.
let limits;
// Voice (voice.*, BOUNDARY rule 54): what voice.info answers, the next transcript, the next failure, and the delay.
let voiceInfo, voiceTranscript, voiceProvider, voiceNext, voiceMs, voiceParts, voiceQueue, voiceBusy, voiceBusyMax;
const VOICE_INFO = () => ({
  supported: true, line: "", stt: { enabled: true, provider: "", where: "auto" }, tts: { provider: "edge", where: "edge" }, text_max: 20000,
});
// a tenth of a second of silent 8 kHz WAV as each part's audio: the e2e page stubs playback, so no sound is ever made
const VOICE_AUDIO = (() => {
  const n = 800;
  const wav = Buffer.alloc(44 + n, 128);
  wav.write("RIFF", 0, "latin1");
  wav.writeUInt32LE(36 + n, 4);
  wav.write("WAVEfmt ", 8, "latin1");
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20); // PCM
  wav.writeUInt16LE(1, 22); // mono
  wav.writeUInt32LE(8000, 24);
  wav.writeUInt32LE(8000, 28);
  wav.writeUInt16LE(1, 32);
  wav.writeUInt16LE(8, 34);
  wav.write("data", 36, "latin1");
  wav.writeUInt32LE(n, 40);
  return wav.toString("base64");
})();
const COMPUTER_READY = () => ({
  read: true, pinned: false, platform: "darwin", platform_supported: true, installed: true, version: "cua-driver 0.4.2",
  ready: true, can_grant: true, error: null, accessibility: true, screen_recording: true,
  checks: [
    { label: "Driver version", status: "ok", message: "Matches the version Hermes pins" },
    { label: "Bundle identity", status: "ok", message: "com.trycua.driver" },
  ],
});
// Add bot › New bot (rule 44): what `omh --hermes-home <root> profile bot-templates --json` answers, and the next create's failure line.
let templatesOmh = "ok";
let createNext = null;
let deleteNext = null; // bots.delete: Hermes' words for the next run's failure
let deleteGateway = new Set(); // bots whose own gateway runs (bots.delete refuses them)
const TEMPLATE_SEED = [
  { id: "pr-review", title: "PR reviewer", summary: "Reviews pull requests bug first and watches a PR until its checks settle.",
    skills: ["code-review", "github-event-ops"], schedules: [{ name: "pr-review-review-queue", title: "Weekday review queue" }],
    webhooks: ["Pull request and review events"], apps: [] },
  { id: "inbox-triage", title: "Inbox triage", summary: "Sorts new mail into reply, task and ignore, and never sends without your yes.",
    skills: ["connector-operator"], schedules: [{ name: "inbox-triage-new-mail", title: "New mail matching a filter" },
      { name: "inbox-triage-morning-digest", title: "Weekday morning digest" }], webhooks: [], apps: [] },
];
const PROFILE_NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const PROFILE_RESERVED = new Set(["hermes", "default", "test", "tmp", "root", "sudo"]);

// The bot page's persona and memory (bots.page), as the bridge's read_bot_page answers: one bot with everything,
// one with no SOUL.md, a memory file too big to read and a switched-off target, one whose SOUL.md is a link (never
// followed) and whose memory could not be read. A bot on another computer reads like its own profile there.
const DELIM = "\n§\n";
const pageFile = (file, state, text = "", extra = {}) => ({
  file,
  state,
  size: state === "ok" ? new TextEncoder().encode(text).length : null,
  text: state === "ok" ? text : "",
  lossy: false,
  ...extra,
});
const memTarget = (target, file, state, entries, limit, enabled = true, extra = {}) => ({
  ...pageFile(`memories/${file}`, state, entries.join(DELIM), extra),
  target,
  entries: state === "ok" ? entries : [],
  chars: state === "ok" ? entries.join(DELIM).length : 0,
  limit,
  enabled,
});
const BOT_PAGE_SEED = {
  kami: () => ({
    soul: pageFile("SOUL.md", "ok", "# Kami\n\nA calm, direct helper. Short answers first, details when asked.\n<b>not markup</b>\n"),
    memory: [
      memTarget("memory", "MEMORY.md", "ok", ["The web app deploys from main after CI passes.", "Release notes go in CHANGELOG.md."], 2200),
      memTarget("user", "USER.md", "ok", ["Prefers short answers.\nAsks for the command first."], 1375),
    ],
  }),
  friren: () => ({
    soul: pageFile("SOUL.md", "missing"),
    memory: [
      { ...memTarget("memory", "MEMORY.md", "too_big", [], 2200), size: 3 * 1024 * 1024 },
      memTarget("user", "USER.md", "missing", [], 1375, false),
    ],
  }),
  default: () => ({
    soul: pageFile("SOUL.md", "link"),
    memory: [memTarget("memory", "MEMORY.md", "unreadable", [], 2200), memTarget("user", "USER.md", "missing", [], 1375)],
  }),
};
const remotePage = () => ({
  soul: pageFile("SOUL.md", "ok", "The persona kept on the other computer.\n"),
  memory: [memTarget("memory", "MEMORY.md", "ok", ["Builds run on this machine overnight."], 2200), memTarget("user", "USER.md", "missing", [], 1375)],
});

// What each bot has done (bots.info): sessions per place, skills, routines.
const INFO_SEED = {
  kami: { places: { slack: 78, discord: 48, cron: 15 }, first: 14 * 24 * 3600, skills: 134 },
  friren: { places: { telegram: 6 }, first: 3 * 24 * 3600, skills: 12 },
  default: { places: {}, first: null, skills: 41 },
};

// Every bot's skills (skills.list), sorted by name as the bridge sends them: plan and review, one that only
// contains "pl", and one long name with a long description.
const SKILL_SEED = [
  { name: "deep-interview", description: "Ask the questions that settle what to build before any code is written." },
  { name: "explain-code", description: "Walk through a piece of code and say what each part does." },
  {
    name: "long-document-reading-and-summarising",
    description: "Read a document far larger than the context in passes, keep a running outline, and answer with page refe…",
  },
  { name: "plan", description: "Break the work into steps and agree on them before doing it." },
  { name: "research", description: "Find sources, read them and answer with citations." },
  { name: "review", description: "Review a diff for correctness, tests and risk, worst first." },
];
// Hermes' slash commands for a bot chat's `/` menu (commands.list). `compress` names "research" in its description,
// so `/research` (a skill) also matches it: Enter must still send the skill as typed.
const COMMAND_SEED = [
  { name: "compress", description: "Summarise the context so a long research run can go on", hint: "" },
  { name: "help", description: "Show the commands", hint: "" },
  { name: "model", description: "Switch the model for this chat", hint: "[model|reset] [--provider name]" },
  { name: "new", description: "Start a new session", hint: "" },
];
// Skills that arrive later (mock.skills): an install that registers oh-my-hermes' skills, listed from the
// `after`-th skills.list read on (0 = at once). Cleared by mock.reset.
let skillsLater = { add: [], after: 0 };

// Subscription usage (usage.read). "default": Codex 73 % / 60 %, Claude limited (a refused request: no %), Grok on
// PATH only. "stale": the same Codex record after both reset times passed (no numbers). "claude": Claude Code's
// percentages from omher's own record of what it reported (12 % / 6 %), with an omher login at 81 % and one with no
// record yet. "claudeNone": Claude Code on PATH with no record yet. Switch with mock.usage {fixture}.
let usageFixture = "default";
// TERMINALS folder headers' git state (rule 62): folder -> { stamp, state }. A folder not named here is not in a
// repository. Set with mock.git {folders}; its stamp moves on each set so the page reads it again.
let gitFolders = {};
const USAGE = {
  default: () => [
    { id: "codex", plan: "pro", state: "near", source_mtime: now() - 120,
      windows: [
        { label: "5 hours", used_percent: 73, resets_at: now() + 107 * MIN },
        { label: "Weekly", used_percent: 60, resets_at: now() + (4 * 24 + 23) * 3600 },
      ] },
    { id: "claude", state: "limited", source_mtime: now() - 600,
      windows: [{ label: "Weekly", resets_at: now() + 3 * 3600 + 12 * MIN }],
      // five logins (Claude Code's own, also in CLIProxyAPI, and CLIProxyAPI's other four), each with its own record
      accounts: [
        { email: "owner@example.com", label: "", source: "cli", in_cpa: true, state: "limited", resets_at: now() + 3 * 3600 + 12 * MIN },
        ...["ana@example.com", "ben@example.com", "cho@example.com", "team@example.org"].map((email) => (
          { email, label: "", source: "cpa", in_cpa: false, state: "no_record" })),
      ] },
    { id: "grok", state: "connected", source_mtime: null, windows: [] },
  ],
  claude: () => [
    { id: "claude", state: "ok", source_mtime: now() - 30,
      windows: [
        { label: "5 hours", used_percent: 12.4, resets_at: now() + 107 * MIN },
        { label: "Weekly", used_percent: 6, resets_at: now() + (4 * 24 + 23) * 3600 },
      ],
      accounts: [
        { email: "owner@example.com", label: "", source: "cli", in_cpa: false, state: "ok", used_percent: 12.4, resets_at: now() + 107 * MIN },
        { email: "work@example.com", label: "Work", source: "omher", in_cpa: false, state: "near", used_percent: 81, resets_at: now() + 3 * 3600 },
        { email: "new@example.com", label: "", source: "omher", in_cpa: false, state: "no_record" },
      ] },
  ],
  claudeNone: () => [{ id: "claude", state: "connected", source_mtime: null, windows: [] }],
  stale: () => [
    { id: "codex", plan: "pro", state: "stale", source_mtime: now() - 9 * 24 * 3600,
      windows: [
        { label: "5 hours", resets_at: now() - 8 * 24 * 3600, stale: true },
        { label: "Weekly", resets_at: now() - 2 * 24 * 3600, stale: true },
      ] },
  ],
  many: () => ({
    providers: [
      ...USAGE.default(),
      {
        id: "agy",
        state: "ok",
        source_mtime: now() - 45,
        windows: [],
        activity: {
          day: { tokens: 12_400_000, input_tokens: 4_000_000, output_tokens: 400_000, cache_read_tokens: 8_000_000, calls: 24 },
          week: { tokens: 84_000_000, input_tokens: 24_000_000, output_tokens: 2_000_000, cache_read_tokens: 58_000_000, calls: 142 },
          model: "gemini-4-neon-high",
        },
      },
    ],
    api_providers: [
      {
        provider: "og",
        day: { calls: 12, input_tokens: 100_000, output_tokens: 40_000, cache_read_tokens: 0, cost_usd: 1.2 },
        month: { calls: 120, input_tokens: 1_000_000, output_tokens: 400_000, cache_read_tokens: 0, cost_usd: 12.4 },
        models: ["deepseek-v4"],
      },
      {
        provider: "custom",
        day: { calls: 0, input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cost_usd: null },
        month: { calls: 40, input_tokens: 300_000, output_tokens: 50_000, cache_read_tokens: 350_000, cost_usd: null },
        models: ["qwen-max"],
      },
    ],
  }),
};

// Accounts (accounts.*), shaped like the real bridge: every coding CLI, the CLI's own login first ("default").
// Claude: signed in on this computer (owner@example.com), plus a local CLIProxyAPI holding 5 logins, listed from
// its file names: owner@example.com is one of them (that row says so), the other 4 are read-only `cpa:<n>` rows. Codex: this computer + "Work", this computer in use. pi: on this computer, signed in. oh-my-pi, Grok,
// Gemini: not installed. mock.accounts {limit: id, cli?} marks an account limited (as its usage record would).
const ACCT_CLIS = ["claude", "codex", "pi", "omp", "grok", "gemini"];
const CPA_EMAILS = ["ana@example.com", "ben@example.com", "cho@example.com", "team@example.org"];
const ACCT_INSTALLED = { claude: true, codex: true, pi: true, omp: false, grok: false, gemini: false };
let acct, acctActive, acctLimited, acctLabels, acctUsage;
const ACCT_ID = /^[a-z0-9][a-z0-9._-]{0,39}$/;
function accountsList() {
  return {
    groups: ACCT_CLIS.map((cli) => {
      const rows = acct[cli].map((a) => {
        const limited = acctLimited[`${cli}:${a.id}`];
        const state = !a.logged_in ? "login" : limited ? "limited" : a.id === acctActive[cli] ? "active" : "ready";
        return {
          id: a.id,
          label: a.id === "default" ? acctLabels[cli] ?? "" : a.label,
          email: a.email ?? "",
          state,
          dir: a.id === "default" ? null : `/mock/.omher/accounts/${cli}/${a.id}`,
          usage: acctUsage[`${cli}:${a.id}`] ?? (cli === "codex" && a.id === "default" ? USAGE.default()[0] : null),
          ...(limited ? { resets_at: limited } : {}),
          ...(cli === "claude" && a.email === "owner@example.com" ? { in_cpa: true } : {}),
        };
      });
      if (cli === "claude") {
        CPA_EMAILS.forEach((email, i) =>
          rows.push({ id: `cpa:${i + 2}`, label: "", email, state: "ready", dir: null, usage: null, source: "cpa" }),
        );
      }
      return {
        cli,
        installed: ACCT_INSTALLED[cli],
        active: acctActive[cli],
        accounts: rows,
        ...(cli === "claude" ? { also: { name: "CLIProxyAPI", accounts: 5 } } : {}),
      };
    }),
  };
}
const acctUpdate = (auto) => setTimeout(() => broadcast({ event: "accounts.update", bot: "", ...(auto ? { auto: true } : {}) }), 0);
// A bot's Hermes credential pool (accounts.pool, BOUNDARY rule 73), shaped as the real bridge parses
// `hermes -p <bot> auth list`: Kami and Friren reach Claude through a local CLIProxyAPI (claude-proxy), so their pool
// is codex + openrouter (one env row, one manual in use); the default bot ("Hermes") runs on anthropic with one
// exhausted Claude row (its reason names the 5-hour window), one that needs signing in again, and Nous' free tier. mock.pool {bot, ...}
// overrides one bot's answer.
const POOL_ROWS = {
  "openai-codex": () => [
    { n: 1, label: "device_code", auth_type: "oauth", entry_id: "b770dd", priority: 1, source: "device_code", status: "ok", current: true },
    { n: 2, label: "openai-codex-oauth-3", auth_type: "oauth", entry_id: "2bd9d5", priority: 2, source: "device_code", status: "ok", current: false },
  ],
  openrouter: () => [
    { n: 1, label: "OPENROUTER_API_KEY", auth_type: "api_key", entry_id: "c315e7", priority: 0, source: "env:OPENROUTER_API_KEY", status: "ok", current: false },
    { n: 2, label: "openrouter-stealth", auth_type: "api_key", entry_id: "c386fc", priority: 1, source: "manual", status: "ok", current: true },
  ],
  anthropic: () => [
    { n: 1, label: "claude-max-a", auth_type: "oauth", entry_id: "a1b2c3", priority: 0, source: "hermes_pkce", status: "exhausted",
      reason: "rate-limited five_hour (429)", retry_at_text: "2h 14m", retry_at: now() + 2 * 3600 + 14 * 60, current: true },
    { n: 2, label: "claude-max-b", auth_type: "oauth", entry_id: "d4e5f6", priority: 1, source: "claude_code", status: "dead",
      reason: "auth failed invalid_grant (401)", current: false },
  ],
};
let poolOver = {};
function poolRead(p) {
  const b = needBotAny(p);
  if (b.host) throw new OpError("remote_bot", `A bot's subscriptions are read on the computer it runs on; ${b.host.label}'s bots run on another one.`);
  if (poolOver[b.name]) return { bot: b.name, ...poolOver[b.name] };
  // the default bot ("Hermes") plays a bot on Hermes' own anthropic pool
  const own = b.provider === "claude-proxy" && b.name !== "default";
  const ids = own ? ["openai-codex", "openrouter"] : ["anthropic", "openrouter"];
  return {
    bot: b.name, provider: own ? "claude-proxy" : "anthropic", via_cpa: own, version: "0.23.3",
    providers: ids.map((id) => ({ id, credentials: POOL_ROWS[id]() })),
    free: own ? [] : [{ id: "nous", label: "Nous · free tier" }],
  };
}
function acctFind(p) {
  if (!ACCT_CLIS.includes(p.cli)) throw new OpError("bad_request", "unknown cli");
  const id = p.account;
  if (typeof id !== "string" || (id !== "default" && !ACCT_ID.test(id))) throw new OpError("bad_request", "bad account id");
  const a = acct[p.cli].find((x) => x.id === id);
  if (!a) throw new OpError("not_found", "no such account");
  return a;
}

// ---- Kanban items (rule 74) -------------------------------------------------------------------------------------
const KANBAN_ID = /^t_[0-9a-f]{8}$/;
const KANBAN_SEED = () => {
  const at = Math.floor(now());
  const t = (id, title, status, over = {}) => ({ id, title, status, assignee: "kami", body: "", result: "", created_at: at - 3600, started_at: null, completed_at: null, session_id: null, error: null, pr: null, waiting: null, ...over });
  const pr3292 = { url: "https://github.com/rlaope/oh-my-hermes/pull/3292", repo: "rlaope/oh-my-hermes", number: 3292 };
  return {
    t_f278fe85: { ...t("t_f278fe85", "Write the items bridge ops", "running", { body: "Done means: kanban.list and kanban.show return parsed tasks; tests pass.", started_at: at - 1200 }), parents: [], children: ["t_f8606bda"], summary: null,
      comments: [{ author: "kami", body: "Started on the bridge side; fixtures next.", at: at - 1100 }], events: [{ kind: "created", line: "", at: at - 3600 }, { kind: "claimed", line: "", at: at - 1200 }, { kind: "commented", line: "kami", at: at - 1100 }] },
    t_97b871c5: { ...t("t_97b871c5", "Wait for CI on the items PR", "blocked", { body: "Done means: CI on #3292 is green.", started_at: at - 900, waiting: "CI on #3292" }), parents: [], children: ["t_f8606bda"], summary: "CI on #3292",
      comments: [{ author: "kami", body: "BLOCKED: CI on #3292", at: at - 600 }], events: [{ kind: "created", line: "", at: at - 3600 }, { kind: "claimed", line: "", at: at - 900 }, { kind: "blocked", line: "CI on #3292", at: at - 600 }] },
    t_f8606bda: { ...t("t_f8606bda", "Ship the Kanban items view", "todo", { body: "Done means: omher shows a bot's Kanban tasks as item cards and CI is green.", pr: pr3292 }), parents: ["t_97b871c5", "t_f278fe85"], children: [], summary: null, comments: [],
      events: [{ kind: "created", line: "", at: at - 3600 }, { kind: "dependency_wait", line: "", at: at - 3500 }] },
    t_6cd3d41f: { ...t("t_6cd3d41f", "Review the waiting line copy", "review", { started_at: at - 800 }), parents: [], children: [], summary: "Copy drafted in en/ko/ja/zh", comments: [],
      events: [{ kind: "created", line: "", at: at - 3600 }, { kind: "review_requested", line: "Copy drafted in en/ko/ja/zh", at: at - 700 }] },
    t_77513121: { ...t("t_77513121", "Pin BOUNDARY rule 74", "done", { body: "Done means: rule 74 documented and pinned by tests.", result: "Rule 73 added", started_at: at - 500, completed_at: at - 300,
      pr: { url: "https://github.com/rlaope/oh-my-hermes/pull/3290", repo: "rlaope/oh-my-hermes", number: 3290 } }), parents: [], children: [], summary: "Rule 73 added", comments: [],
      events: [{ kind: "created", line: "", at: at - 3600 }, { kind: "completed", line: "Rule 73 added", at: at - 300 }] },
    t_b9942ebd: { ...t("t_b9942ebd", "Retry the nightly build", "scheduled", { waiting: "after the 18:00 quota reset" }), parents: [], children: [], summary: null, comments: [],
      events: [{ kind: "created", line: "", at: at - 3600 }, { kind: "scheduled", line: "after the 18:00 quota reset", at: at - 200 }] },
  };
};
let kanban = {};
let kanbanHermes = "0.23.5";
/** What `bots.kanban_board` answers: the K4 fixture's board until mock.board sets another. */
let boardRead = null;
function kanbanReset() {
  kanban = KANBAN_SEED();
  kanbanHermes = "0.23.5";
  boardRead = null;
}
const kanbanRow = ({ parents: _p, children: _c, summary: _s, comments: _cm, events: _e, ...row }) => row;
function kanbanCheck(p, needTask = true) {
  const [a, b, c] = kanbanHermes.split(".").map(Number);
  if (a === 0 && (b < 21 || (b === 21 && c < 4))) throw new OpError("old_hermes", `Hermes ${kanbanHermes} is older than 0.21.4, the first Hermes omher reads Kanban from`);
  if (typeof p.bot !== "string" || !bots[p.bot]) throw new OpError("unknown_bot", `no bot named ${p.bot}`);
  if (!needTask) return null;
  if (typeof p.task !== "string" || !KANBAN_ID.test(p.task)) throw new OpError("bad_request", `not a Hermes Kanban task id: '${p.task}'`);
  const task = p.bot === "kami" ? kanban[p.task] : undefined;
  if (!task) throw new OpError("hermes", `no such task: ${p.task}`);
  return task;
}

let memoryState = {};
let mockMemoryRecords = [];
let mockMemoryCandidates = [];
let mockMemoryLineage = {};
let mockNamedBoards = {};
let mockDisplays = {};
let cloudState = null;
let vaults = {}; // logins.*, managers.*: bot -> {rows, uses, others, managers, browser, off, fail: {op: code}, wait}
let connections = null; // connections.status: bot -> source -> {why, rows, ago, hang}
let mcpLiveState = null;
let mockRooms = new Map();
let mockRoomsCanEdit = true;
// BOUNDARY rule 98: the ids omher made (rooms/created.json); null = no record, so rooms.list marks no origin
let mockRoomsMade = null;
let mockDelegation = null;
function memoryReset() {
  memoryState = {
    approved_count: 14,
    drawer_count: 6,
    graph_entities: 19,
    graph_edges: 11,
    wing_count: 3,
    recall_glyphs: { default: "◫", console: "◫", discord: "◫", slack: "◫", telegram: "◫" },
    discord_connected: true,
    discord_emoji_synced: false,
  };
  mockMemoryRecords = [];
  mockMemoryCandidates = [];
  mockMemoryLineage = {};
  mockNamedBoards = {};
  mockDisplays = {};
}

function v1AdoptionReset() {
  cloudState = {
    supported: true,
    line: "",
    portal_base_url: "https://cloud.nousresearch.com",
    self_machine_id: null,
    accounts: [],
  };
  mcpLiveState = { supported: false, servers: {}, probes: {} };
  connections = null;
  vaults = {};
  mockRooms = new Map();
  mockRoomsCanEdit = true;
  mockRoomsMade = null;
  mockDelegation = { supported: false, paused: false, max_spawn_depth: 2, max_concurrent_children: 3, active: [], roster: [] };
}

// thread.list as the bridge answers it (mock.threadList wraps it with a delay or failures)
function listThreads(p) {
  const b = needBot(p);
  threadsShown.add(b.name);
  const threads = [...folders.entries()]
    .filter(([, f]) => f.thread && f.bot === b.name && !f.archived)
    .map(([thread, f]) => ({ thread, title: f.title, cwd: f.listedCwd ?? f.cwd, started_at: f.started, running: Boolean(turns[folderTurnKey(b.name, thread)]),
      ...(f.bg_waiting > 0 ? { bg_waiting: f.bg_waiting } : {}),
      needs: [...pending.values()].some((w) => w.bot === folderTurnKey(b.name, thread)), message_count: threadHistory.get(thread)?.length ?? 0,
      // as Hermes' session.list: the session's first user message; the bridge takes the split head off it
      ...(() => {
        const first = threadHistory.get(thread)?.find((m) => m.role === "user")?.text ?? "";
        // omher's record says the bot opened it; the words of the row never do
        return { preview: f.split && first.startsWith(SPLIT_HEAD) ? first.slice(SPLIT_HEAD.length).trim().slice(0, 120) : first, split: !!f.split };
      })() }))
    .sort((x, y) => y.started_at - x.started_at);
  return { threads };
}

const delegatedSpeed = new Map();
let mockNodeSessions = new Map();
function reset() {
  delegatedSpeed.clear();
  mockNodeSessions.clear();
  kanbanReset();
  memoryReset();
  v1AdoptionReset();
  botProjects = {};
  goneTrees.clear();
  shipped.clear();
  shipFail = null;
  usageFixture = "default";
  gitFolders = {};
  skillsLater = { add: [], after: 0 };
  providerFixture = "default";
  codexRuntime = new Set();
  acct = {
    claude: [{ id: "default", label: "", email: "owner@example.com", logged_in: true }],
    codex: [{ id: "default", label: "", logged_in: true }, { id: "work", label: "Work", logged_in: true }],
    pi: [{ id: "default", label: "", logged_in: true }],
    omp: [{ id: "default", label: "", logged_in: false }],
    grok: [{ id: "default", label: "", logged_in: false }],
    gemini: [{ id: "default", label: "", logged_in: false }],
  };
  acctActive = Object.fromEntries(ACCT_CLIS.map((c) => [c, "default"]));
  acctLimited = {};
  acctLabels = {};
  acctUsage = {};
  poolOver = {};
  for (const t of Object.values(turns ?? {})) t?.timers.forEach(clearTimeout);
  for (const h of subTimers) clearTimeout(h);
  subTimers.clear();
  bots = Object.fromEntries(BOT_SEED.map((b) => [b.name, { ...b }]));
  history = Object.fromEntries(
    Object.entries(HISTORY_SEED).map(([bot, rows]) => [
      bot,
      rows.map(([role, text, ago], i) => ({ id: `seed-${bot}-${i}`, role, text, ts: BOOT - ago })),
    ]),
  );
  models = Object.fromEntries(BOT_SEED.map((b) => [b.name, { model: b.model, provider: b.provider, reasoning: b.reasoning }]));
  profiles = {};
  turns = {};
  queues = {};
  avatars = {};
  threadHistory = new Map();
  herHistory = new Map();
  prStates = new Map();
  threadsShown = new Set();
  lastAsked = {};
  askedWaiting = {};
  answers = {};
  botDeliveries = new Map();
  folders = new Map(); // folder chat id -> { bot, cwd, open }; a thread also has thread, title, started, archived
  runs = runsSeed();
  cliRuns = cliSeed();
  cliTitles = new Map(); // `<agent>:<session id>` -> the title in the agent's own files (cli.title)
  if (DEMO) seedDemo();
  automations = structuredClone(AUTOMATION_SEED);
  automationsProof = null;
  plugins = { kami: structuredClone(PLUGIN_SEED), friren: structuredClone(PLUGIN_SEED.filter((x) => x.source === "bundled")),
    default: structuredClone(PLUGIN_SEED.filter((x) => x.source === "bundled")), "omh-tui": structuredClone(PLUGIN_SEED.filter((x) => x.source === "bundled")) };
  inspected = new Map(); // `<bot>:<catalog name>` -> the sha plugins.inspect handed out
  offlineWrites = new Set();
  deleteNext = null;
  deleteGateway = new Set();
  restartNext = new Map();
  threadCreateRule = null;
  threadOpenDelay = 0;
  threadListRule = { delay_ms: 0, fails: 0, bot: "" };
  for (const h of restartTimers) clearTimeout(h);
  restartTimers.clear();
  restartRefused = new Set();
  pluginLoadNext = null;
  pending = new Map();
  asked = new Map();
  secureFail = null;
  secureWay = null;
  noBotChat = new Set();
  manual = new Set();
  steerMode = new Map();
  steers = [];
  commands = [];
  deviceDeclarations = [];
  deviceResponses = [];
  lostTurns = new Map();
  lostQueue = new Map();
  noSkills = new Set();
  templatesOmh = "ok";
  createNext = null;
  botPageFail = new Set();
  platformsRead = PLATFORMS_SEED();
  routes = ROUTES_SEED();
  routesState = "ok";
  routesWhy = "";
  routesBlocked = "";
  routesRev = 1;
  routesNext = null;
  peerPlatformsRead = null; // null: every peer bot with no platform, its logs read
  linearMcp = new Map();
  appState = new Map([["kami:linear", "installed"], ["kami:figma", "needs_signin"], ["kami:datadog", "disabled"]]);
  appRows = new Map();
  appsHidden = 0;
  appCatalog = true;
  appsNext = {};
  appsDelay = {};
  pluginsListMode = { ms: 0, code: "", line: "" };
  catalogFail = 0;
  mediaFail = 0;
  mediaNamed = new Set();
  appsHold = new Map(); // bot -> { arrived, release }: its next apps.list waits for mock.appsRelease
  computerState = COMPUTER_READY();
  hermesMachines = [];
  machinesOld = false;
  machinesNext = null;
  computerBots = new Map(); // bot -> "on" | "off" | "unknown" (absent: off)
  computerNext = {};
  computerMs = 200;
  computerBusy = 0;
  fallbacks = new Map();
  limits = new Map();
  voiceInfo = VOICE_INFO();
  voiceTranscript = "check the deploy logs";
  voiceProvider = "local";
  voiceNext = {};
  voiceMs = 150;
  voiceParts = null;
  voiceQueue = [];
  voiceBusy = 0;
  voiceBusyMax = 0;
  notReady = new Map(); // bot -> the sign-in provider that now passes its strict check ("" = none)
  idSeq = 0;
  calls = [];
  submits = [];
  stagedAttachments = new Map();
  stagedPictures = new Map();
  userPictures = new Map();
  peers = new Map(); // SSH peer id -> { label, host }
  attachDelay = 0;
  peerBots = null; // the mock other computer's bots (null: PEER_BOTS_SEED)
}
reset();

const nextId = (p) => `${p}-${++idSeq}`;

// ---- SSH peers (the bridge's multiplexer, BOUNDARY rule 31) ------------------------------------
const PEER_URL = /^ws:\/\/127\.0\.0\.1:[0-9]{1,5}\/\?token=[0-9a-f]{32}$/;
const PEER_ID = /^[a-z0-9][a-z0-9-]{0,31}$/;
const PEER_HOST = /^(?:[A-Za-z0-9_][A-Za-z0-9._-]{0,31}@)?[A-Za-z0-9][A-Za-z0-9.-]{0,252}$/;
const PEER_BOTS_SEED = [
  { name: "mini", display_name: "mini", is_default: false, model: "Sonnet 5.5", provider: "claude-proxy", description: "builds and nightly checks", status: "online", running: false, reasoning: "medium" },
];
const remoteKeys = () => Object.keys(bots).filter((n) => n.includes(":"));
function dropPeer(id) {
  for (const k of remoteKeys()) if (k.startsWith(`${id}:`)) {
    delete bots[k];
    delete history[k];
    delete models[k];
  }
  peers.delete(id);
}
const remoteRefusal = (b, op) => {
  const label = b.host?.label ?? "that computer";
  if (op === "bots.restart") return new OpError("remote_bot", `omher does not restart Hermes on another computer. Restart it on ${label} itself.`);
  return new OpError("remote_bot", `Folder chats run in a folder on this computer; ${label}'s bots run on another one.`);
};
const PEER_HINT =
  '[omher] To connect a Hermes on another computer to this app over SSH, reply with one fenced block ```omher-peer {"host": "<ssh config alias or user@host>", "label": "<short name>"}``` (optional "port"). omher shows a Connect over SSH card and connects only when the user presses Connect; it uses key login only. If you do not know the host, ask.';
const peerAsk = (text) =>
  !text.includes("omher-peer") && /(?<![A-Za-z])ssh(?![A-Za-z])|맥\s*미니|mac\s*mini|다른\s*컴퓨터|another\s+(computer|machine)/i.test(text) && /hermes|헤르메스|bot|봇|붙|연결|connect|attach|add/i.test(text);
const publicBot = ({ reasoning, ...b }) => ({
  ...b,
  model: models[b.name].model,
  provider: models[b.name].provider,
  avatar_rev: avatars[b.name]?.rev ?? null,
});

// ---- WebSocket server ------------------------------------------------------------------------

const clients = new Set();

function frame(opcode, payload) {
  const len = payload.length;
  let head;
  if (len < 126) head = Buffer.from([0x80 | opcode, len]);
  else if (len < 65536) head = Buffer.from([0x80 | opcode, 126, len >> 8, len & 255]);
  else {
    head = Buffer.alloc(10);
    head[0] = 0x80 | opcode;
    head[1] = 127;
    head.writeBigUInt64BE(BigInt(len), 2);
  }
  return Buffer.concat([head, payload]);
}

function sendJson(sock, obj) {
  if (!sock.destroyed && sock.writable) sock.write(frame(0x1, Buffer.from(JSON.stringify(obj))));
}
function broadcast(ev) {
  for (const c of clients) sendJson(c, ev);
}

function attach(sock, onText) {
  let buf = Buffer.alloc(0);
  let frag = null; // { opcode, parts }
  sock.on("data", (chunk) => {
    buf = Buffer.concat([buf, chunk]);
    for (;;) {
      if (buf.length < 2) return;
      const fin = (buf[0] & 0x80) !== 0;
      const opcode = buf[0] & 0x0f;
      const masked = (buf[1] & 0x80) !== 0;
      let len = buf[1] & 0x7f;
      let off = 2;
      if (len === 126) {
        if (buf.length < 4) return;
        len = buf.readUInt16BE(2);
        off = 4;
      } else if (len === 127) {
        if (buf.length < 10) return;
        len = Number(buf.readBigUInt64BE(2));
        off = 10;
      }
      const need = off + (masked ? 4 : 0) + len;
      if (buf.length < need) return;
      let payload = buf.subarray(off + (masked ? 4 : 0), need);
      if (masked) {
        const mask = buf.subarray(off, off + 4);
        payload = Buffer.from(payload.map((b, i) => b ^ mask[i & 3]));
      }
      buf = buf.subarray(need);
      if (opcode === 0x8) {
        sock.end(frame(0x8, payload.subarray(0, 2)));
        return;
      }
      if (opcode === 0x9) {
        sock.write(frame(0xa, payload));
        continue;
      }
      if (opcode === 0xa) continue;
      if (opcode === 0x1 || opcode === 0x2) frag = { opcode, parts: [payload] };
      else if (opcode === 0x0 && frag) frag.parts.push(payload);
      else continue;
      if (fin) {
        const text = Buffer.concat(frag.parts).toString("utf8");
        frag = null;
        onText(text);
      }
    }
  });
}

const server = http.createServer((req, res) => {
  res.writeHead(426, { "content-type": "text/plain" });
  res.end("omher mock bridge: WebSocket only\n");
});

/** The listener that stands in for the bridge after `mock.move`; `null` while the first port serves. */
let moved = null;
function unmove() {
  if (!moved) return;
  const gone = moved;
  const port = gone.address()?.port;
  moved = null;
  // a beat later, so a control connection on that port (mock.reset asked there) gets its answer first
  setTimeout(() => {
    for (const c of clients) if (c.localPort === port) c.destroy();
    gone.close();
  }, 20);
}

server.on("upgrade", (req, sock) => {
  // moved: the old bridge is gone, so its port takes no connection
  if (moved) sock.destroy();
  else accept(req, sock);
});

function accept(req, sock) {
  const url = new URL(req.url ?? "/", "http://127.0.0.1");
  const key = req.headers["sec-websocket-key"];
  if (!TOKENS.has(url.searchParams.get("token") ?? "")) {
    sock.end("HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
    return;
  }
  if (!key || String(req.headers.upgrade).toLowerCase() !== "websocket") {
    sock.end("HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
    return;
  }
  const accept = crypto.createHash("sha1").update(key + GUID).digest("base64");
  sock.write(
    "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
      `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
  );
  sock.setNoDelay(true);
  clients.add(sock);
  sock.on("close", () => clients.delete(sock));
  sock.on("error", () => clients.delete(sock));
  attach(sock, (text) => handleFrame(sock, text));
}

// ---- ops -------------------------------------------------------------------------------------

class OpError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

function needBot(p) {
  if (typeof p.bot !== "string" || !p.bot) throw new OpError("bad_request", "missing bot");
  const b = bots[p.bot];
  if (!b) throw new OpError("unknown_bot", `no bot named ${p.bot}`);
  if (b.status === "offline") throw new OpError("bot_offline", `${p.bot} is offline`);
  return b;
}
/** A bot by name whatever its status (an offline bot can be started). */
function needBotAny(p) {
  if (typeof p.bot !== "string" || !p.bot) throw new OpError("bad_request", "missing bot");
  const b = bots[p.bot];
  if (!b) throw new OpError("unknown_bot", `no bot named ${p.bot}`);
  return b;
}
function needThread(p, b) {
  if (typeof p.thread !== "string" || !p.thread) throw new OpError("bad_request", "missing thread");
  const f = folders.get(p.thread);
  if (!f || !f.thread || f.archived || f.bot !== b.name) throw new OpError("not_found", "no such thread");
  return f;
}
function needFolder(p, b) {
  const f = typeof p.session === "string" ? folders.get(p.session) : undefined;
  if (!f || !f.open || f.bot !== b.name) throw new OpError("not_found", "no such folder chat");
  return f;
}
// A folder chat's scripted turn runs under its own key; its events go out as the bot's, tagged `session`.
const folderTurnKey = (bot, session) => `${bot}\u0000${session}`;
// the bridge's THREAD_PR_URL: a full github.com PR link, nothing glued before it, no further path segment
const THREAD_PR_URL = /(?<![A-Za-z0-9.@/-])https:\/\/github\.com\/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))\/([A-Za-z0-9_.-]{1,100})\/pull\/([1-9][0-9]{0,6})(?![A-Za-z0-9_/])/g;
function needStr(p, k) {
  if (typeof p[k] !== "string" || !p[k]) throw new OpError("bad_request", `missing ${k}`);
  return p[k];
}

// A write needs the bot's gateway: a bot marked with mock.offline answers the way the bridge does.
// One `hermes -p <bot> mcp install|login|remove <name>` as the bridge runs it: the name from the catalog, refusals
// before anything runs, Hermes' own text when it did not work, and the state read back after.
const APP_NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
// Computer use: a bot on another computer is refused with the bridge's reason; a switch reads `unknown` for an offline
// bot (the bridge asks only a gateway it is attached to); a toggle is refused when that cannot be told or the toolsets
// are pinned; a run that fails leaves the switch as it was (Hermes' readback disagreed) with Hermes' text, or, with
// `unknown`, leaves it unreadable. A switch set to "disabled" reads off (the profile's agent.disabled_toolsets), and
// turning it on clears that, as Hermes' `tools enable` does. `busy` n: the next n computer.status asks find the one run
// slot taken (another window's install).
const computerRefusal = (b) =>
  new OpError("remote_bot", `Computer use would act on ${b.host?.label ?? "that computer"}'s own screen, so omher does not set it up from here.`);
function computerSwitch(b) {
  if (b.status === "offline") return { state: "unknown", why: "offline" };
  const state = computerBots.get(b.name) ?? "off";
  if (state === "disabled") return { state: "off", why: "disabled" };
  return { state, why: state === "unknown" ? "unread" : "" };
}
// rule 71: the bridge's FALLBACK_VALUE and FALLBACK_MAX, and its refusal for a bot on another computer
const FALLBACK_VALUE = /^[A-Za-z0-9](?:[A-Za-z0-9._:/@-]{0,126}[A-Za-z0-9])?$/;
// and its FALLBACK_WORDS / FALLBACK_NOT_TEXT: a value some YAML loader reads as a bool, a null, a number or a date
const FALLBACK_WORDS = new Set(["y", "n", "yes", "no", "on", "off", "true", "false", "null"]);
const FALLBACK_NOT_TEXT =
  /^(?:[-+]?(?:[0-9][0-9_]*(?::[0-9_]+)*(?:\.[0-9_]*)?(?:e[-+]?[0-9_]+)?|\.[0-9][0-9_]*(?:e[-+]?[0-9_]+)?|0x[0-9a-f_]+|0o[0-7_]+|0b[01_]+|\.(?:inf|nan))|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:t[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]*)?(?:z|[-+][0-9]{1,2}(?::[0-9]{2})?)?)?)$/i;
const fallbackText = (v) => !FALLBACK_WORDS.has(v.toLowerCase()) && !FALLBACK_NOT_TEXT.test(v);
const FALLBACK_MAX = 4;
// a provider as the bridge's checks compare it (Hermes' normalize_provider): lowercase, and one alias of Hermes' own
// table, so the picker's alias handling has something to meet
const PROVIDER_ALIAS = { openai: "openrouter" };
const providerId = (slug) => PROVIDER_ALIAS[String(slug).trim().toLowerCase()] ?? String(slug).trim().toLowerCase();
// models.options: each provider with its id, as the bridge adds it for the backup picker (rule 71)
const withIds = (providers) => providers.map((pr) => ({ ...pr, id: providerId(pr.slug) }));
const limitOf = (b) => {
  const { seconds = 90, old = false } = limits.get(b.name) ?? {};
  return { seconds, old };
};
const fallbackOf = (b) => fallbacks.get(b.name) ?? { chain: [], editable: true, fail: "" };
const fallbackRead = (b) => {
  const chain = structuredClone(fallbackOf(b).chain);
  const names = new Set([...chain.map((e) => e.provider), models[b.name].provider]);
  return { chain, editable: fallbackOf(b).editable, ids: Object.fromEntries([...names].map((n) => [n, providerId(n)])) };
};
function fallbackBot(p) {
  const b = needBotAny(p);
  if (b.host) throw new OpError("remote_bot", `A bot's backup model is set on the computer it runs on; ${b.host.label}'s bots run on another one.`);
  return b;
}
// the bots whose config sets agent.coding_context: focus (mock.computer {codeFocus: [names]})
const computerFocus = (b) => (computerState.codeFocus ?? []).includes(b.name);
const computerWait = () => new Promise((r) => setTimeout(r, computerMs));
function mockLiveStatus() {
  const picker = structuredClone(voiceInfo.picker);
  let voice = voiceInfo.voice ?? (picker ? "" : "marin");
  if (picker && voice && !picker.voices.includes(voice) &&
      (picker.route === "subscription" || voiceInfo.catalogs?.subscription.voices.includes(voice))) {
    picker.choose_voice = true;
    voice = "";
  }
  return {
    supported: true, picker, mode: voiceInfo.mode || "chained", available: Boolean(voiceInfo.liveAvailable),
    reason: voiceInfo.liveAvailable ? null : voiceInfo.reason ?? "no OpenAI API key (set OPENAI_API_KEY or voice.gpt_live.api_key)",
    model: voiceInfo.model || "gpt-live-1", voice,
    stt: structuredClone(voiceInfo.stt), tts: structuredClone(voiceInfo.tts),
  };
}

function voiceOp(p, op, answer) {
  const b = needBotAny(p);
  if (b.host) throw new OpError("remote_bot", `Voice works with bots on this computer only; ${b.host.label}'s bots run on another one.`);
  if (b.status === "offline") throw new OpError("bot_offline", `${b.display_name} is offline, so omher cannot reach its Hermes.`);
  // refusals answer at once (the dispatcher keeps an OpError's code only when it is thrown here); a result after `ms`
  const fail = voiceNext[op];
  delete voiceNext[op];
  if (fail) throw new OpError(fail.code, fail.message);
  const result = answer();
  return new Promise((r) => setTimeout(() => r(result), voiceMs));
}
function computerDriver(verb) {
  return computerWait().then(() => {
    const fail = computerNext[verb];
    delete computerNext[verb];
    if (fail) return { outcome: "failed", line: fail.line, status: structuredClone(computerState) };
    if (verb === "install") Object.assign(computerState, { installed: true, version: "cua-driver 0.4.2" });
    // `grantPending`: Hermes' grant command returned while macOS' dialog still waits on the person
    else if (!computerState.grantPending) Object.assign(computerState, { accessibility: true, screen_recording: true });
    if (computerState.can_grant) computerState.ready = computerState.accessibility === true && computerState.screen_recording === true;
    else computerState.ready = computerState.installed;
    return { outcome: "ok", status: structuredClone(computerState) };
  });
}

function appRun(p, verb) {
  const b = needBotAny(p);
  if (typeof p.name !== "string" || !APP_NAME.test(p.name)) throw new OpError("bad_request", "need an app from Hermes' MCP catalog");
  const entry = [...catalogApps(), ...(verb === "install" ? [] : ownApps(b.name))].find((e) => e.name === p.name);
  if (!entry) throw new OpError("not_found", `${p.name} is not in Hermes' MCP catalog`);
  const key = `${b.name}:${p.name}`;
  const was = appState.get(key);
  if (verb !== "install" && !was) throw new OpError("not_found", `${b.display_name} has no ${p.name}`);
  if (verb === "login" && entry.auth !== "oauth") throw new OpError("bad_request", `${p.name} has no sign-in`);
  // as the bridge: Connect only what is not there yet (Hermes' install would replace the whole server block)
  if (verb === "install" && was) throw new OpError("exists", `${b.display_name} already has ${p.name}`);
  // refusals above throw before anything runs (their code reaches the page); the run itself answers later
  return new Promise((r) => setTimeout(r, appsDelay[verb] ?? APPS_RUN_MS)).then(() => {
    const fail = appsNext[verb];
    delete appsNext[verb];
    if (fail) return { outcome: "failed", line: fail.line, state: was ?? "available" };
    if (verb === "install" && entry.asks.length)
      return { outcome: "failed", line: `✗ install failed: ${entry.asks[0]} is required but no value was provided`, state: "available" };
    if (verb === "remove") appState.delete(key);
    else appState.set(key, verb === "install" && entry.auth === "oauth" ? "needs_signin" : "installed");
    return { outcome: "ok", state: appState.get(key) ?? "available" };
  });
}

function needWritable(p) {
  const b = needBot(p);
  if (offlineWrites.has(b.name)) throw new OpError("bot_offline", `${b.name} is offline: gateway not running`);
  return b;
}
function jobAction(p, change) {
  const b = needWritable(p);
  if (typeof p.job !== "string" || !CRON_ID.test(p.job)) throw new OpError("bad_request", "need the automation's id");
  const j = automations.find((x) => x.bot === b.name && x.id === p.job);
  if (!j) throw new OpError("not_found", `${b.name} has no automation ${p.job}`);
  change(j);
  setTimeout(() => broadcast({ event: "routines.update", bot: b.name }), 0);
  return { job: p.job };
}
function catalogEntry(p) {
  if (typeof p.catalog_name !== "string" || !CATALOG_NAME.test(p.catalog_name)) throw new OpError("bad_request", "plugins install from the catalog by name only");
  const entry = CATALOG_SEED.find((e) => e.name === p.catalog_name);
  if (!entry) throw new OpError("not_found", `${p.catalog_name} is not in the plugin catalog`);
  return entry;
}
function pluginOf(p, key) {
  const b = needWritable(p);
  if (typeof p[key] !== "string" || !PLUGIN_NAME.test(p[key])) throw new OpError("bad_request", `need a plugin ${key}`);
  const row = (plugins[b.name] ?? []).find((x) => x.key === p[key] || x.name === p[key]);
  if (!row) throw new OpError("gateway_error", `plugin '${p[key]}' not found`);
  return row;
}

const awayFor = (bot) =>
  (AWAY_SEED[bot] ?? [])
    .map((a) => ({
      id: a.id,
      source: a.source,
      label: a.title || `${a.source[0].toUpperCase()}${a.source.slice(1)} session`,
      title: a.title,
      started_at: now() - a.started,
      last_active: now() - a.last,
      message_count: a.count,
      running: a.running,
      url: a.url ?? null,
      place: a.place ?? null,
      last_reply: a.reply ?? null,
      last_reply_at: a.reply ? now() - a.last : null,
      reply_target: a.target ?? null,
    }))
    .sort((x, y) => y.last_active - x.last_active)
    .slice(0, 20);

// runs.node_session (harness lane): one node's session as a chat. The demo plan's `contrast` node is a Hermes child
// (DeepSeek) with a later steer and its own grandchild; `code-colors` is a Codex fanout session; `page-styles` a
// Claude Code one. A subagent card's `[dag:codex-coexist-live/…]` goal reads the same Hermes child shape. Thinking
// never appears; a planted token shows masked the way the bridge masks it.
let nsClock = 0;
function nsStep(tool, args, result, ok = true) {
  nsClock += 3 + (nsClock % 7);
  return { type: "step", tool, input: JSON.stringify(args, null, 2), result, ok, ts: now() - 300 + nsClock };
}
const NS_SESSIONS = {
  "hermes:contrast": () => ({
    kind: "hermes", ref: "hermes:20261110_092410_c0ffee", model: "deepseek/deepseek-v4.1-flash", provider: "deepseek",
    parent: "Kami", title: "Contrast check", state: "running", started: now() - 290,
    items: [
      { type: "user", text: "Contrast check\n\nCheck every text colour in docs/theme.css against its background in dark and light; WCAG AA. Report the failing pairs." },
      { type: "assistant", text: "Reading the tokens first, then I will measure each pair." },
      nsStep("read_file", { path: "docs/theme.css" }, "1|:root {\n2|  --fg: #1b1b1f;\n3|  --muted: #8a8a93;"),
      nsStep("terminal", { command: "node scripts/contrast.mjs docs/theme.css" }, '{"output": "muted on bg (dark): 3.9:1  FAIL\\nfg on bg (dark): 14.2:1 ok", "exit_code": 0}'),
      { type: "user", text: "Also check the code block colours." },
      nsStep("delegate_task", { goal: "Code block palette contrast" }, '{"status": "completed"}'),
      { type: "child", ref: "hermes:20261110_092530_beef01", kind: "hermes", goal: "Code block palette contrast", state: "done",
        summary: "All 9 code colours pass AA on both themes.", model: "z-ai/glm-5.3-ultrafast", provider: "z-ai", started: now() - 160, ended: now() - 120 },
      nsStep("terminal", { command: "export TOKEN=sk-•••; node scripts/contrast.mjs --code" }, '{"output": "9/9 ok", "exit_code": 0}'),
      { type: "assistant", text: "**One pair fails AA:** `--muted` on the dark background is 3.9:1.\n\n- Raise `--muted` to `#a0a0aa` (4.6:1).\n- Code block colours: all 9 pass." },
    ],
  }),
  "hermes:20261110_092530_beef01": () => ({
    kind: "hermes", ref: "hermes:20261110_092530_beef01", model: "z-ai/glm-5.3-ultrafast", provider: "z-ai", parent: "Kami",
    title: "Code block palette contrast", state: "done", started: now() - 160, ended: now() - 120,
    items: [
      { type: "user", text: "Code block palette contrast" },
      nsStep("search_files", { pattern: "--code-" }, "docs/theme.css:40: --code-keyword: #c678dd"),
      { type: "assistant", text: "All 9 code colours pass AA on both themes." },
    ],
  }),
  "codex:code-colors": () => ({
    kind: "codex", ref: "codex:01a1dd00-0000-7000-8000-00000000c0de", model: "gpt-6.1-sol", provider: "openai", parent: "Kami",
    title: "Code block colors", state: "running", started: now() - 235, cwd: "/w/web-app-code-colors",
    items: [
      { type: "user", text: "Code block colors: give code blocks a dark palette that matches the new tokens. Open a draft PR." },
      nsStep("exec_command", { cmd: "rg -n \"pre code\" docs/" }, "docs/theme.css:88: pre code {"),
      // current Codex: an `exec` step whose input is JavaScript around the command (shown as the command)
      { ...nsStep("exec", {}, "M docs/theme.css"), input: 'const r = await tools.exec_command({cmd:"git status --short",workdir:"/w/web-app-code-colors"})' },
      nsStep("apply_patch", { patch: "*** Update File: docs/theme.css\n@@\n-pre code { color: #333 }\n+pre code { color: var(--code-fg) }" }, "Success. Updated 1 file."),
      nsStep("exec_command", { cmd: "pnpm test --run" }, "Process exited with code 0\n12 passed"),
      nsStep("exec_command", { cmd: "gh pr create --draft --title \"docs: code block palette\"" }, "https://github.com/rlaope/oh-my-hermes/pull/2360"),
      { type: "assistant", text: "Code blocks now use the dark palette. Tests pass. Draft PR #2360 is open." },
    ],
  }),
  "claude:page-styles": () => ({
    kind: "claude", ref: "claude:-w-web-app/aa11bb22-0000-4000-8000-0000000000aa", model: "claude-opus-5-5", parent: "Kami",
    title: "Page styles", state: "running", started: now() - 240,
    items: [
      { type: "user", text: "Page styles: apply the tokens to every docs page." },
      nsStep("Bash", { command: "ls docs/pages" }, "index.md\ninstall.md"),
      // what happened to the session, as the bridge's `_claude_items` sends it: quiet status lines, nobody's words
      { type: "status", code: "interrupted", ts: now() - 200 },
      { type: "user", text: "Go on, but skip the changelog page." },
      { type: "status", code: "api_error", text: "Overloaded", status: 529, retry: 3, retries: 10, ts: now() - 190 },
      { type: "status", code: "compacted", ts: now() - 180 },
      { type: "assistant", text: "Both pages use the tokens now." },
      // the turn ended with a command it started with run_in_background still out (bridge `_claude_items`)
      { type: "status", code: "background", n: 1, ts: now() - 170 },
    ],
  }),
};
function nodeSessionOp(p) {
  nsClock = 0;
  const pick = (k) =>
    mockNodeSessions.has(k)
      ? { session: structuredClone(mockNodeSessions.get(k)) }
      : NS_SESSIONS[k]
        ? { session: NS_SESSIONS[k]() }
        : { session: null };
  if (typeof p.ref === "string") {
    if (p.bot !== undefined) needBot(p);
    if (!/^(hermes|claude|claude-sub|codex|omh|agy|omo|opencode|pi|omp|gemini|qwen|grok|kimi|copilot|cline|dsh):[A-Za-z0-9_.:/@-]{1,300}$/.test(p.ref) || p.ref.includes(".."))
      throw new OpError("bad_request", "bad session ref");
    return pick(p.ref);
  }
  const b = needBot(p);
  if (typeof p.goal === "string") {
    const m = /^\[dag:([a-z0-9-]+)\/([a-z0-9-]+)\]$/.exec(p.goal.trim());
    if (m && m[1] === "codex-coexist-live") return pick("hermes:contrast");
    return { session: null };
  }
  const run = needStr(p, "run");
  const node = needStr(p, "node");
  const r = (runs[b.name] ?? []).find((x) => x.id === run);
  if (!r) throw new OpError("not_found", `no run ${run} for ${b.name}`);
  const n = r.nodes.find((x) => x.id === node);
  if (!n) throw new OpError("not_found", `no node ${node} in ${run}`);
  if (n.executor === "codex") return pick(`codex:${node}`);
  if (n.executor === "claude") return pick(`claude:${node}`);
  if (n.executor) return { session: null, why: "no_cli_session", executor: n.executor };
  return pick(`hermes:${node}`);
}

/** A bot's saved logins, as the bridge would answer: made-up values, and no password is kept. */
const vaultOf = (bot) =>
  (vaults[bot] ??= {
    rows: [],
    others: 0,
    managers: [
      { id: "onepassword", name: "1Password", installed: true, enabled: true, unlocked: false, word: "made-up-master", count: 12 },
      { id: "bitwarden", name: "Bitwarden", installed: false, enabled: false, unlocked: false },
    ],
    apps: [
      { name: "linear", saved: false, why: "", seen: "h1", site: { origin: "https://mcp.linear.app", host: "mcp.linear.app" } },
      { name: "files", saved: false, why: "program", seen: "", site: null },
    ],
    keys: [
      { id: "deepseek", name: "DeepSeek", saved: true, locked: false, shared: [], address: "default", sites: [{ origin: "https://api.deepseek.com", host: "api.deepseek.com" }] },
      { id: "alibaba", name: "Alibaba Cloud", saved: false, locked: false, shared: ["Alibaba Coding Plan"], address: "default", sites: [{ origin: "https://dashscope.example", host: "dashscope.example" }] },
      { id: "zai", name: "Z.AI", saved: false, locked: false, shared: [], address: "unknown", sites: [{ origin: "https://api.z.ai", host: "api.z.ai" }] },
    ],
  });
const vault = (p, op) => {
  const v = vaultOf(needBotAny(p).name);
  for (const r of v.apps) r.old ??= [];
  for (const r of v.keys) Object.assign(r, { store: false, others: [], pointed: [], also: [], unclear: "", ...r });
  if (v.off) throw new OpError("bot_offline", "the bot is off");
  if (v.fail?.[op]) throw new OpError(v.fail[op], "It failed.");
  return v;
};
/** `after: {op: code}`: the change is made, then its answer is this failure. */
const vaultLater = () => {
  for (const op of ["logins.add", "logins.update", "logins.remove", "managers.set", "managers.unlock", "managers.lock", "keys.model_set", "keys.model_remove", "apps.add", "apps.key_set"]) {
    const run = OPS[op];
    OPS[op] = async (p) => {
      const v = vaults[p.bot];
      if (v?.slow) await new Promise((r) => setTimeout(r, v.slow));
      const out = await run(p);
      if (v?.after?.[op]) throw new OpError(v.after[op], "It failed.");
      return out;
    };
  }
};
const vaultRow = (p, row) => {
  const u = p.address === undefined ? new URL(row.origin) : new URL(p.address.includes("://") ? p.address : `https://${p.address}`);
  return { ...row, origin: u.origin, host: u.host, label: u.host, identifier: (p.identifier ?? row.identifier).trim() };
};

const OPS = {
  "updates.component": ({ component, mode }) => ({
    installed: component === "omh" ? "5.0.0" : "0.20.0",
    available: mode === "inspect" ? null : component === "omh" ? "5.0.1" : "0.21.0",
    source: component === "omh" ? "npm" : "source",
    status: mode === "inspect" ? "unchecked" : "available",
  }),
  hello: () => ({ bridge: "mock", version: "0.1.0", hermes: { home: "/mock/.hermes", version: "mock" } }),
  "bots.list": () => ({ bots: Object.values(bots).map(publicBot) }),
  "peers.probe": (p) => {
    if (typeof p.url !== "string" || !PEER_URL.test(p.url)) throw new OpError("bad_request", "url must be the forwarded loopback address");
    return {
      version: "0.2.8",
      hermes: { home: "/home/demo/.hermes", version: "0.23.1" },
      bots: (peerBots ?? PEER_BOTS_SEED).map(({ name, display_name, model, provider, status }) => ({ name, display_name, model, provider, status })),
    };
  },
  "mock.attachDelay": (p) => {
    attachDelay = p.ms;
    return {};
  },
  "peers.attach": (p) => {
    if (!attachDelay) return OPS["peers.attach.now"](p);
    return new Promise((resolve, reject) => setTimeout(() => {
      try { resolve(OPS["peers.attach.now"](p)); } catch (e) { reject(e); }
    }, attachDelay));
  },
  "peers.attach.now": (p) => {
    if (typeof p.peer !== "string" || !PEER_ID.test(p.peer)) throw new OpError("bad_request", "peer must be a peer id");
    if (typeof p.label !== "string" || !p.label.trim() || p.label.length > 40) throw new OpError("bad_request", "label must be 1 to 40 characters");
    if (typeof p.host !== "string" || !PEER_HOST.test(p.host)) throw new OpError("bad_request", "host must be an ssh alias or user@host");
    if (typeof p.url !== "string" || !PEER_URL.test(p.url)) throw new OpError("bad_request", "url must be the forwarded loopback address");
    dropPeer(p.peer);
    peers.set(p.peer, { label: p.label.trim(), host: p.host });
    const host = { kind: "ssh", peer: p.peer, label: p.label.trim(), host: p.host };
    for (const r of peerBots ?? PEER_BOTS_SEED) {
      const key = `${p.peer}:${r.name}`;
      bots[key] = { ...r, name: key, host };
      history[key] = [
        { id: `seed-${key}-0`, role: "user", text: "Did the nightly build pass?", ts: BOOT - 3600 },
        { id: `seed-${key}-1`, role: "assistant", text: "Yes. All 412 tests passed on the build box; the artifacts are in `dist/`.", ts: BOOT - 3540 },
      ];
      models[key] = { model: r.model, provider: r.provider, reasoning: r.reasoning };
    }
    setTimeout(() => broadcast({ event: "bots.update", bot: "" }), 0);
    return { peer: p.peer, bots: remoteKeys().filter((k) => k.startsWith(`${p.peer}:`)).map((k) => publicBot(bots[k])) };
  },
  // the bridge restarted: it knows no computer until omher attaches each one again
  "mock.forgetPeer": (p) => {
    dropPeer(p.peer);
    broadcast({ event: "bots.update", bot: "" });
    return {};
  },
  "peers.detach": (p) => {
    if (typeof p.peer !== "string" || !PEER_ID.test(p.peer)) throw new OpError("bad_request", "peer must be a peer id");
    dropPeer(p.peer);
    setTimeout(() => broadcast({ event: "bots.update", bot: "", removed: p.peer }), 0);
    return {};
  },
  "chat.open": (p) => {
    const b = needBot(p);
    // existing_only: a bot outside the sidebar list asked for its waiting prompts; one with no Bot Chat makes none
    if (p.existing_only === true && noBotChat.has(b.name)) throw new OpError("not_found", "this bot has no Bot Chat yet");
    const m = models[b.name];
    // asks still waiting on the person go out again after the reply (the bridge's replay)
    const waiting = [...pending].map(([id, w]) => { const e = asked.get(id); return e && w.until ? { ...e, left_s: Math.max(0, (w.until - Date.now()) / 1000) } : e; })
      .filter((e) => e && e.bot === b.name && !e.session);
    if (waiting.length) setTimeout(() => waiting.forEach(broadcast), 0);
    return {
      session_id: `main-${b.name}`,
      // a message waiting behind a lost turn is not in the transcript: the bridge adds it, marked queued
      messages: [...history[b.name], ...(lostQueue.get(b.name) ?? []).map((q) => ({ id: q.id, role: "user", text: q.text, ts: q.ts, queued: true }))],
      running: Boolean(turns[b.name]),
      lost: lostTurns.get(b.name) ?? [],
      model: m.model,
      provider: m.provider,
      reasoning: m.reasoning,
      reasoning_wire: wireOf(b.name, m),
    };
  },
  "folder.open": (p) => {
    const b = needBot(p);
    if (b.host) throw remoteRefusal(b, "folder.open");
    const cwd = needStr(p, "cwd");
    if (!cwd.startsWith("/") && !/^[A-Za-z]:\\/.test(cwd)) throw new OpError("bad_request", "cwd must be an existing folder");
    const session = nextId("f");
    const stored = nextId("stored-f");
    folders.set(session, { bot: b.name, cwd, open: true, stored });
    const m = models[b.name];
    return { session, stored, cwd, model: m.model, provider: m.provider, reasoning: m.reasoning };
  },
  // a folder chat made before a restart, by the stored id folder.open returned (the real bridge also checks its saved
  // title is `omher · <folder name>`); any other id is not_found
  "folder.resume": (p) => {
    const b = needBot(p);
    if (b.host) throw remoteRefusal(b, "folder.resume");
    const cwd = needStr(p, "cwd");
    const stored = needStr(p, "stored");
    const was = [...folders.entries()].find(([, f]) => !f.thread && f.stored === stored && f.bot === b.name && f.cwd === cwd);
    if (!was) throw new OpError("not_found", "no such folder chat");
    was[1].open = true;
    const m = models[b.name];
    return { session: was[0], stored, cwd, model: m.model, provider: m.provider, reasoning: m.reasoning, messages: [], running: false };
  },
  "thread.project": (p) => {
    const b = needBot(p);
    const entry = botProjects[b.name];
    const project = entry?.supported && entry.projects.find((x) => x.id === p.project_id && !x.is_auto);
    if (b.host || "cwd" in p || !project?.path) throw new OpError("bad_request", "project unavailable");
    return OPS["thread.create"]({ bot: b.name, key: p.key, cwd: project.path });
  },
  "thread.create": (p) => {
    const rule = threadCreateRule;
    if (rule && (rule.delay_ms || rule.line)) {
      // mock.threadCreate: the create takes a while and/or is refused, as a gateway error or the 48-open-thread cap
      return new Promise((resolve, reject) =>
        setTimeout(() => {
          if (rule.line) return reject(new OpError("thread_limit", rule.line));
          resolve(OPS["thread.create.now"](p));
        }, rule.delay_ms || 0),
      );
    }
    return OPS["thread.create.now"](p);
  },
  "thread.create.now": (p) => {
    const b = needBot(p);
    // a peer's bot: its thread is a session on that computer's gateway; a folder here is refused, as the bridge does
    if (b.host && p.cwd !== undefined) throw remoteRefusal(b, "folder.open");
    if (p.title !== undefined && (typeof p.title !== "string" || !p.title.trim())) throw new OpError("bad_request", "title must be text");
    const old = typeof p.key === "string" ? [...folders.entries()].find(([, f]) => f.thread && f.key === `${b.name}:${p.key}`) : null;
    const thread = old ? old[0] : nextId("stored-th");
    if (!old) {
      folders.set(thread, { bot: b.name, cwd: p.cwd ?? "/home/me", open: true, thread: true, title: p.title?.trim() ?? "", started: now(), archived: false,
        key: typeof p.key === "string" ? `${b.name}:${p.key}` : null });
      threadHistory.set(thread, []);
      // a split thread is announced by thread.split, after its task went (the bridge's announce=False)
      if (!p.split) setTimeout(() => broadcast({ event: "thread.added", bot: b.name, thread, title: p.title?.trim() ?? "" }), 0);
      else folders.get(thread).split = true;
    }
    const f = folders.get(thread);
    return { thread, title: f.title, cwd: f.cwd, started_at: f.started, running: false, needs: false, message_count: 0, preview: "", split: !!f.split,
      ...threadModel(b.name, f) };
  },
  "thread.list": (p) => {
    const { delay_ms, fails, bot } = threadListRule;
    if ((!delay_ms && !fails) || (bot && p.bot !== bot)) return listThreads(p);
    const fail = fails !== 0;
    if (fails > 0) threadListRule.fails = fails - 1;
    const answer = () => {
      if (fail) throw new OpError("gateway_error", "session.list timed out");
      return listThreads(p);
    };
    if (!delay_ms) return answer();
    return new Promise((resolve, reject) => setTimeout(() => {
      try {
        resolve(answer());
      } catch (e) {
        reject(e);
      }
    }, delay_ms));
  },
  "mock.threadList": (p) => {
    threadListRule = { delay_ms: Number(p.delay_ms) || 0, fails: Number(p.fails) || 0, bot: typeof p.bot === "string" ? p.bot : "" };
    return {};
  },
  "mock.projects": (p) => {
    const b = needBot(p);
    botProjects[b.name] = {
      supported: p.supported !== false,
      projects: Array.isArray(p.projects) ? p.projects : [],
      session_projects: p.session_projects && typeof p.session_projects === "object" ? p.session_projects : {},
    };
    return {};
  },
  "projects.list": (p) => {
    const b = needBot(p);
    const entry = botProjects[b.name];
    if (!entry) return { supported: true, projects: [], session_projects: {} };
    return {
      supported: entry.supported,
      projects: entry.projects,
      session_projects: entry.session_projects,
    };
  },
  "thread.move": (p) => {
    const b = needBot(p);
    if (b.host) throw remoteRefusal(b, "thread.move");
    const thread = needStr(p, "thread");
    const cwd = needStr(p, "cwd");
    const f = folders.get(thread);
    if (!f || !f.thread || f.bot !== b.name || f.archived) throw new OpError("not_found", "no such thread");
    f.cwd = cwd;
    f.listedCwd = cwd;
    setTimeout(() => broadcast({ event: "thread.moved", bot: b.name, thread, cwd }), 0);
    return { thread, cwd };
  },
  "her.open": (p) => {
    const b = needBot(p);
    const sid = `her-${b.name}`;
    if (!folders.has(sid)) {
      folders.set(sid, { bot: b.name, cwd: "/home/me", open: true, her: true, started: now() });
      herHistory.set(sid, []);
    } else {
      folders.get(sid).open = true;
    }
    const key = folderTurnKey(b.name, sid);
    return {
      session: sid,
      session_id: sid,
      messages: [...(herHistory.get(sid) ?? [])],
      running: Boolean(turns[key]),
      lost: lostTurns.get(key) ?? [],
    };
  },
  "thread.open": (p) => {
    // mock.threadOpen: the read takes a while, as a slow session.resume does (the answer is what it is by then)
    if (threadOpenDelay) return new Promise((resolve, reject) => setTimeout(() => {
      try { resolve(OPS["thread.open.now"](p)); } catch (e) { reject(e); }
    }, threadOpenDelay));
    return OPS["thread.open.now"](p);
  },
  "thread.open.now": (p) => {
    const b = needBot(p);
    const f = needThread(p, b);
    const key = folderTurnKey(b.name, p.thread);
    return { thread: p.thread, session_id: p.thread, title: f.title, cwd: f.cwd,
      messages: [...threadRows(threadHistory.get(p.thread) ?? [], f), ...(lostQueue.get(key) ?? []).map((q) => ({ id: q.id, role: "user", text: q.text, ts: q.ts, queued: true }))],
      split: !!f.split,
      ...(f.bg_waiting > 0 ? { bg_waiting: f.bg_waiting } : {}),
      lost: lostTurns.get(key) ?? [],
      running: Boolean(turns[key]), ...threadModel(b.name, f) };
  },
  "thread.prs": (p) => {
    const b = needBot(p);
    if (b.host) throw new OpError("remote_bot", "thread.prs is not available for a bot on another computer");
    needThread(p, b);
    const seen = new Map();
    for (const m of threadHistory.get(p.thread) ?? []) {
      if (m.role !== "assistant" || typeof m.text !== "string") continue;
      for (const hit of m.text.matchAll(THREAD_PR_URL)) {
        if (hit[2] === "." || hit[2] === "..") continue;
        const key = `${hit[1]}/${hit[2]}#${Number(hit[3])}`;
        seen.delete(key);
        seen.set(key, { number: Number(hit[3]), repo: `${hit[1]}/${hit[2]}`, url: `https://github.com/${hit[1]}/${hit[2]}/pull/${Number(hit[3])}` });
      }
    }
    const prs = [...seen.entries()].reverse().slice(0, 3)
      .map(([key, ref]) => ({ ...ref, ...(prStates.get(key) ?? { state: "unknown", checks: "none" }) }));
    return { prs };
  },
  "thread.remove": (p) => {
    const b = needBot(p);
    if (p.thread === `main-${b.name}`) throw new OpError("bad_request", "that is the bot's main chat, not a thread");
    const f = needThread(p, b);
    const key = folderTurnKey(b.name, p.thread);
    for (const [id, w] of pending) if (w.bot === key) {
      pending.delete(id);
      clearTimeout(w.timer);
      ev(key, "prompt.expired", { request_id: id, reason: "cancelled" });
    }
    if (turns[key]) endTurn(key, "interrupted", { drop: true });
    f.archived = true;
    f.open = false;
    setTimeout(() => broadcast({ event: "thread.removed", bot: b.name, thread: p.thread }), 0);
    return { thread: p.thread, archived: true };
  },
  "folder.close": (p) => {
    needBot(p);
    const f = folders.get(p.session);
    if (!f || !f.open) throw new OpError("not_found", "no such folder chat");
    f.open = false;
    const key = folderTurnKey(f.bot, p.session);
    if (turns[key]) endTurn(key, "interrupted", { drop: true });
    return {};
  },
  "chat.send": (p) => {
    const b = needBot(p);
    const text = needStr(p, "text");
    if (p.attachment_ids !== undefined) {
      if (text.trimStart().startsWith("/")) throw new OpError("bad_request", "a slash command takes no attachments");
      if (!Array.isArray(p.attachment_ids) || p.attachment_ids.some((x) => typeof x !== "string" || !x))
        throw new OpError("bad_request", "attachment_ids must be a list of non-empty strings");
      if (p.attachment_ids.length > 10) throw new OpError("bad_request", "at most 10 image attachments per message");
      if (new Set(p.attachment_ids).size !== p.attachment_ids.length) throw new OpError("bad_request", "duplicate attachment_id");
      for (const aid of p.attachment_ids) {
        if (stagedAttachments.get(aid) !== `${b.name} ${p.session ?? ""}`) throw new OpError("bad_request", "unknown or expired attachment_id");
      }
      for (const aid of p.attachment_ids) stagedAttachments.delete(aid);
    }
    // the pictures this send carries, where Hermes keeps them (the bridge reads them back from the saved row)
    const files = (p.attachment_ids ?? []).flatMap((aid) => {
      const pic = stagedPictures.get(aid);
      stagedPictures.delete(aid);
      if (!pic) return [];
      const path = `/h/profiles/${b.name}/cache/documents/native-inputs/${aid}/${pic.name}`;
      userPictures.set(path, { bot: b.name, name: pic.name, bytes: pic.bytes });
      return [{ name: pic.name, kind: "image", path }];
    });
    // the saved row as the bridge shows it: the typed words, without the attach call's stand-in line
    const shownText = files.length ? text.split("\n").filter((l) => !/^\[User attached image: [^\]]*\]$/.test(l.trim())).join("\n").trim() : text;
    // Same as the real bridge: a reply_to session adds one context block for the bot. Nothing is posted.
    let submitted = text;
    let reply_to = null;
    if (p.reply_to !== undefined) {
      if (typeof p.reply_to !== "string" || !p.reply_to) throw new OpError("bad_request", "reply_to must be a session id");
      const seed = (AWAY_SEED[b.name] ?? []).find((a) => a.id === p.reply_to);
      if (!seed?.target) throw new OpError("bad_request", "that session has no thread to reply in");
      const label = seed.place || seed.source;
      const kind = seed.target.split(":").length >= 3 ? "thread" : "channel";
      reply_to = { target: seed.target, label };
      submitted =
        `${text.trimEnd()}\n\n[omher] Reply target: ${seed.target} (${kind} "${label}"). Post there only if the user asked; ` +
        `use your own messaging tool or \`hermes send --to ${seed.target}\`.`;
    }
    if (p.reply_to === undefined && peerAsk(text)) submitted = `${text.trimEnd()}\n\n${PEER_HINT}`;
    submits.push({ bot: b.name, session_id: `main-${b.name}`, text: submitted, ...(p.session !== undefined ? { session: p.session } : threadsShown.has(b.name) ? { hint: true } : {}) });
    const input_id = nextId("input");
    if (p.session !== undefined) {
      const f = needFolder(p, b);
      const key = folderTurnKey(b.name, p.session);
      if (turns[key] && p.queued !== true) throw new OpError("busy", "a turn is running");
      if (lostTurns.get(key)?.length) {
        const q = lostQueue.get(key) ?? [];
        q.push({ id: `q-${nextId("adm")}`, text, ts: now() });
        lostQueue.set(key, q);
        return { input_id, paused: true };
      }
      if (f.her) {
        herHistory.get(p.session)?.push({ id: nextId("u"), role: "user", text, ts: now() });
      }
      if (f.thread) {
        threadHistory.get(p.session)?.push({ id: nextId("u"), role: "user", text: shownText, ts: now(),
          ...(p.message_reply ? { message_reply: p.message_reply } : {}), ...(files.length ? { files } : {}) });
        if (!f.title) {
          const one = text.split(/\s+/).filter(Boolean).join(" ");
          f.title = one.length <= 40 ? one : `${one.slice(0, 39).trimEnd()}…`;
          setTimeout(() => broadcast({ event: "session.title", bot: b.name, session: p.session, title: f.title }), 0);
        }
      }
      // a message the app held (steer queue, `queued`) waits behind a still-running turn, as Hermes' own FIFO does
      if (turns[key]) (queues[key] ??= []).push(text);
      else startTurn(key, splitShown(text)?.task ?? text, f);
      return { input_id };
    }
    // behind a turn Hermes lost: kept in Hermes' queue (not the transcript), nothing runs, the reply says so
    if (lostTurns.get(b.name)?.length) {
      const q = lostQueue.get(b.name) ?? [];
      q.push({ id: `q-${nextId("adm")}`, text, ts: now() });
      lostQueue.set(b.name, q);
      return { input_id, paused: true };
    }
    const rowId = nextId("u");
    history[b.name].push({ id: rowId, role: "user", text: shownText, ts: now(), ...(reply_to ? { reply_to } : {}), ...(files.length ? { files } : {}) });
    // the bridge's split_asked: the words, Hermes' row id and the input id, for the turn that answers this message
    const said = !text.trimStart().startsWith("/") ? { text: text.trim(), id: rowId, input: input_id } : null;
    if (turns[b.name]) {
      (queues[b.name] ??= []).push(text);
      (askedWaiting[b.name] ??= []).push(said);
    } else {
      lastAsked[b.name] = said;
      startTurn(b.name, text);
    }
    return { input_id };
  },
  // Hermes' session.steer on the main chat or a folder chat / thread the bridge made (any other id: not_found):
  // taken while that chat's turn runs, else rejected; never sent another way
  "chat.steer": (p) => {
    const b = needBot(p);
    const text = needStr(p, "text");
    const key = p.session !== undefined ? (needFolder(p, b), folderTurnKey(b.name, p.session)) : b.name;
    if (!turns[key] || steerMode.get(b.name) === "reject") return { status: "rejected" };
    steers.push({ bot: b.name, text, ...(p.session !== undefined ? { session: p.session } : {}) });
    // a steer Hermes took in the main chat: the threads that turn opens from now quote its words (no saved row yet)
    if (p.session === undefined) lastAsked[b.name] = { text: text.trim() };
    return { status: "queued" };
  },
  // a /usage or /status typed mid-turn: its answer at once, as a note beside the running turn (rule 48)
  "chat.command": (p) => {
    const b = needBot(p);
    const text = needStr(p, "text");
    const name = /^\/([\w-]+)(?:\s|$)/.exec(text.trim())?.[1]?.toLowerCase();
    if (name !== "usage" && name !== "status") throw new OpError("bad_request", "only /usage and /status run during a turn");
    const key = p.session !== undefined ? (needFolder(p, b), folderTurnKey(b.name, p.session)) : b.name;
    commands.push({ bot: b.name, text, ...(p.session !== undefined ? { session: p.session } : {}) });
    setTimeout(() => ev(key, "command.output", { id: `cmd-${commands.length}`, command: text.trim(), text: name === "usage" ? "Session tokens: 1,234 in · 567 out" : "Model: sonnet · gateway: running" }), 30);
    return {};
  },
  "chat.interrupt": (p) => {
    const b = needBot(p);
    if (p.session !== undefined) {
      needFolder(p, b);
      const key = folderTurnKey(b.name, p.session);
      if (turns[key]) endTurn(key, "interrupted", { drop: true });
      return {};
    }
    if (turns[b.name]) endTurn(b.name, "interrupted", { drop: true });
    return {};
  },
  "secure.ready": () => {
    if (secureWay) throw new OpError(`way_${secureWay}`, "What is typed here could be read on its way to the computer.");
    return {};
  },
  "secure.respond": (p) => {
    const b = needBot(p);
    const id = needStr(p, "request_id");
    const wait = pending.get(id);
    if (!wait || wait.bot !== b.name || wait.secure !== p.kind) throw new OpError("not_open", "This request is no longer open in this chat.");
    if (secureFail) throw new OpError(secureFail, "The answer did not reach Hermes.");
    pending.delete(id);
    clearTimeout(wait.timer);
    ev(b.name, "prompt.expired", { request_id: id, reason: "resolved" });
    say(b.name, p.decline ? "Okay, I will leave it." : "Thanks, I have what I need.");
    endTurn(b.name, "done");
    return { status: p.decline ? "declined" : "taken" };
  },
  /** From now on a phone is told only that a bot waits, as the bridge does on every way that is not in its SECURE_WAYS.
   *  Without it the mock takes a phone's login, which the shipped bridge does not yet. */
  "mock.secure_way": (p) => {
    secureWay = p.way ?? null;
    return {};
  },
  "mock.secure_fail": (p) => {
    secureFail = p.code ?? null;
    return {};
  },
  "approval.respond": (p) => {
    const b = needBot(p);
    const id = needStr(p, "request_id");
    const choice = needStr(p, "choice");
    if (!["once", "session", "always", "deny"].includes(choice)) throw new OpError("bad_request", "bad choice");
    const target = p.session !== undefined ? (needFolder(p, b), folderTurnKey(b.name, p.session)) : b.name;
    const wait = pending.get(id);
    if (!wait || wait.bot !== target || wait.kind !== "approval") throw new OpError("not_found", `no pending approval ${id}`);
    // as the bridge and Hermes v1.1.0: an allow of a card that lists jobs names the ones to keep, and no other takes a list
    const listed = wait.jobs?.map((j) => j.index);
    if (choice !== "deny" && (listed ? choice !== "once" || !p.include?.length || !p.include.every((n) => listed.includes(n)) : p.include !== undefined))
      throw new OpError("jobs_required", "This request lists several jobs. Choose the ones to keep on its card in the chat, or deny it.");
    pending.delete(id);
    clearTimeout(wait.timer);
    if (!wait.held) resumeApproval(target, choice); // no scripted turn waits behind a held one
    return {};
  },
  "clarify.respond": (p) => {
    const b = needBot(p);
    const id = needStr(p, "request_id");
    const answers = p.answers;
    if (answers !== undefined) {
      if (!answers || typeof answers !== "object" || Array.isArray(answers) ||
          !Object.values(answers).every((v) => v === null || typeof v === "string"))
        throw new OpError("bad_request", "answers must map question ids to text or null");
    } else if (typeof p.answer !== "string") throw new OpError("bad_request", "missing answer");
    const wait = pending.get(id);
    if (!wait || wait.bot !== b.name || wait.kind !== "clarify") throw new OpError("not_found", `no pending clarification ${id}`);
    pending.delete(id);
    clearTimeout(wait.timer);
    if (wait.qids) {
      const given = wait.qids.filter((q) => answers?.[q] != null).length;
      resumeClarify(b.name, `${given} of ${wait.qids.length} answers`);
    } else resumeClarify(b.name, p.answer ?? Object.values(answers).find((v) => v !== null) ?? "");
    return {};
  },
  "clarify.save": (p) => {
    const b = needBot(p);
    const wait = pending.get(needStr(p, "request_id"));
    if (!wait || wait.bot !== b.name || wait.kind !== "clarify") throw new OpError("already_resolved", "This request is no longer pending.");
    const card = asked.get(p.request_id);
    if (!(wait.qids ?? ["q0"]).includes(p.question_id)) throw new OpError("bad_request", "no such question");
    if (!Number.isInteger(p.rev)) throw new OpError("bad_request", "need rev");
    const rev = card.revs?.[p.question_id] ?? 0;
    if (p.rev !== rev) return { saved: false, rev, answer: card.answers?.[p.question_id] ?? null };
    card.answers = { ...card.answers, [p.question_id]: p.answer };
    if (p.answer === null) delete card.answers[p.question_id];
    card.revs = { ...card.revs, [p.question_id]: rev + 1 };
    ev(b.name, "clarify.saved", { request_id: p.request_id, question_id: p.question_id, answer: p.answer, rev: rev + 1 });
    return { saved: true, rev: rev + 1 };
  },
  "device.declare": (p) => {
    deviceDeclarations.push({ bot: p.bot ?? null, device: p.device ?? null });
    const declared = p.bot ? [p.bot] : bots.map((b) => b.name);
    return { ok: true, declared, unsupported: [] };
  },
  "device.respond": (p) => {
    deviceResponses.push({
      bot: p.bot,
      request_id: p.request_id,
      ...(p.result !== undefined ? { result: p.result } : {}),
      ...(p.error !== undefined ? { error: p.error } : {}),
    });
    return { ok: true };
  },
  "elsewhere.list": (p) => ({ sessions: awayFor(needBot(p).name) }),
  "bots.rename": (p) => {
    const b = needBot(p);
    if (typeof p.name !== "string") throw new OpError("bad_request", "name must be text");
    const name = p.name.split(/\s+/).filter(Boolean).join(" ");
    if (name.length > 64) throw new OpError("bad_request", `name is too long (${name.length} characters, max 64)`);
    const seed = BOT_SEED.find((x) => x.name === b.name);
    b.display_name = name || (b.name === "default" ? "Hermes" : seed?.name[0].toUpperCase() + seed?.name.slice(1));
    broadcast({ event: "bots.update", bot: b.name });
    return { display_name: b.display_name };
  },
  "bots.avatar": (p) => {
    const a = avatars[needBot(p).name];
    return { rev: a?.rev ?? null, data: a?.data ?? null };
  },
  "bots.set_avatar": (p) => {
    const b = needBot(p);
    if (p.clear === true) delete avatars[b.name];
    else {
      if (typeof p.data !== "string" || !/^data:image\/(png|jpeg|webp);base64,/.test(p.data))
        throw new OpError("bad_request", "use a PNG, JPEG or WebP picture");
      if (p.data.length > 2_700_000) throw new OpError("bad_request", "picture is larger than 2 MB");
      avatars[b.name] = { rev: ++idSeq, data: p.data };
    }
    broadcast({ event: "bots.update", bot: b.name });
    return { avatar_rev: avatars[b.name]?.rev ?? null };
  },
  "bots.info": (p) => {
    const b = needBot(p);
    const i = INFO_SEED[b.name] ?? { places: {}, first: null, skills: 0 };
    return {
      places: { ...i.places },
      first_active: i.first === null ? null : now() - i.first,
      last_active: Object.keys(i.places).length ? now() - 20 : null,
      skills: i.skills,
      routines: (ROUTINE_SEED[b.name] ?? []).length,
      // rule 76's dialog: every session in state.db; the role line is profile.yaml's description
      sessions: Object.values(i.places).reduce((a, n) => a + n, 0) + (i.local ?? 0),
      description: b.description ?? "",
    };
  },
  // Delete bot (rule 76): only the exact typed name, never default, a peer bot or a bot whose own gateway runs
  // (mock.deleteGateway {bot}); mock.deleteNext {line} makes the next run fail with Hermes' words
  "bots.delete": (p) => {
    if (typeof p.bot === "string" && p.bot.includes(":")) throw new OpError("remote_bot", "omher deletes a bot only on the computer it runs on.");
    if (typeof p.bot !== "string" || !PROFILE_NAME.test(p.bot)) throw new OpError("bad_request", "bot must be a profile id Hermes accepts");
    const b = bots[p.bot];
    if (!b) throw new OpError("unknown_bot", `no bot named ${p.bot}`);
    if (b.is_default || PROFILE_RESERVED.has(b.name)) throw new OpError("bad_request", `${b.name} is Hermes' main profile; omher never deletes it.`);
    if (p.confirm !== b.name) throw new OpError("bad_request", "Type the bot's name exactly to delete it.");
    if (deleteGateway.has(b.name)) throw new OpError("gateway_running", `${b.display_name}'s own gateway is running. Stop it first with \`hermes -p ${b.name} gateway stop\`, then delete it.`);
    if (turns[b.name]) throw new OpError("busy", `${b.display_name} is working on something. Stop it first, then delete it.`);
    const next = deleteNext;
    deleteNext = null;
    if (next) return { outcome: "failed", reason: "hermes", code: 1, line: next };
    delete bots[b.name];
    delete history[b.name];
    broadcast({ event: "bots.update", bot: b.name });
    return { outcome: "ok", bot: b.name };
  },
  "bots.platforms": () => ({
    ...structuredClone(platformsRead),
    peers: Object.fromEntries(
      [...peers.keys()].map((id) => [
        id,
        structuredClone(
          peerPlatformsRead ?? { available: true, why: "", bots: Object.fromEntries((peerBots ?? PEER_BOTS_SEED).map((b) => [b.name, { log: "read", platforms: [] }])) },
        ),
      ]),
    ),
  }),
  "bots.page": (p) => {
    const b = needBotAny(p);
    if (botPageFail.has(b.name)) throw new OpError("bot_offline", `${b.name} is offline`);
    const seed = b.host ? remotePage : (BOT_PAGE_SEED[b.name] ?? (() => ({ soul: pageFile("SOUL.md", "missing"), memory: [memTarget("memory", "MEMORY.md", "missing", [], 2200), memTarget("user", "USER.md", "missing", [], 1375)] })));
    return seed();
  },
  // Where to reply (rule 75, changes rule 78): the host's routes to this bot, as the bridge's bot_routes reads them (mock.routes)
  "bots.routes": (p) => routesFor(needBot(p).name),
  "bots.routes_set": (p) => {
    const b = needBot(p);
    if (b.is_default) throw new OpError("bad_request", "The main profile already gets every message no route sends elsewhere.");
    if (!["add", "remove", "replace"].includes(p.action) || typeof p.base !== "string") throw new OpError("bad_request", "action is add, remove or replace, with the base the page read");
    const owner = p.owner ?? "default";
    if (p.action !== "remove" && !bots[owner]) throw new OpError("bad_request", "the app's owner is not a bot on this computer");
    for (const who of new Set([b.name, owner])) if (who !== "default" && STANDALONE.has(who)) throw new OpError("standalone", `${who} runs its own gateway, so the host gateway's routes do not reach it.`);
    if (routesBlocked) throw new OpError("not_editable", `Hermes' route list cannot be changed from omher (${routesBlocked}).`);
    if (p.base !== `rev-${routesRev}`) throw new OpError("changed", "The routes changed since this page read them; reload.");
    const id = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/;
    const owned = (r) => r.profile === b.name && r.name === `omher-${b.name}-${r.platform}-${r.chat}`;
    let next = routes.slice();
    if (p.action === "remove") {
      if (!Number.isInteger(p.index) || !routes[p.index] || !owned(routes[p.index])) throw new OpError("bad_request", "omher removes only a route it made for this bot");
      next.splice(p.index, 1);
    } else {
      if (!["slack", "discord"].includes(p.platform) || !id.test(p.chat ?? "") || (p.guild != null && !id.test(p.guild))) throw new OpError("bad_request", "a Slack or Discord channel id");
      const entry = ROUTE({ name: `omher-${b.name}-${p.platform}-${p.chat}`, platform: p.platform, profile: b.name, owner, guild: p.guild ?? null, chat: p.chat });
      const same = routes.map((r, i) => [r, i]).filter(([r]) => r.enabled && r.platform === p.platform && r.owner === owner && r.chat === p.chat && !r.thread && !r.user && (r.guild === entry.guild || !r.guild || !entry.guild));
      if (p.action === "add") {
        if (same.some(([r]) => r.profile === b.name)) throw new OpError("bad_request", "this channel already goes to this bot");
        if (same.length) throw new OpError("conflict", `That channel goes to ${same[0][0].profile} now; replace it to change that.`);
        next.push(entry);
      } else {
        if (!same.some(([r, i]) => i === p.index && r.profile !== b.name)) throw new OpError("bad_request", "that route is not the one that holds this channel now");
        next[p.index] = entry;
      }
    }
    if (routesNext) {
      const line = routesNext.line;
      routesNext = null;
      return { outcome: "failed", line, ...routesFor(b.name) };
    }
    routes = next;
    routesRev += 1;
    return { outcome: "ok", note: "Running gateway applied it now: restarted slack", ...routesFor(b.name) };
  },
  // the Hermes Kanban board (rule 77): the bridge's checked answer, from the same fixture the vitest pins, less its
  // blocked task (typed needs_input, so a Needs-you ask): the specs that predate Needs-you board entries count every
  // ask; a spec that wants a blocked ask sets one with mock.board
  "bots.kanban_board": () =>
    structuredClone(boardRead ?? { omh: "ok", board: { ...KANBAN_BOARD, tasks: KANBAN_BOARD.tasks.filter((t) => t.status !== "blocked") } }),
  "bots.kanban_board_named": (p) => {
    const slug = typeof p.board === "string" ? p.board : "";
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(slug)) throw new OpError("bad_request", "invalid board slug");
    if (mockNamedBoards[slug]) return structuredClone(mockNamedBoards[slug]);
    const fallback = boardRead ?? { omh: "ok", board: { ...KANBAN_BOARD, tasks: KANBAN_BOARD.tasks.filter((t) => t.status !== "blocked") } };
    return structuredClone({ ...fallback, board: fallback.board ? { ...fallback.board, board: slug } : null });
  },
  "bots.templates": () =>
    templatesOmh === "ok" ? { omh: "ok", templates: structuredClone(TEMPLATE_SEED) } : { omh: templatesOmh, templates: [] },
  "bots.create": (p) => {
    const name = p.name;
    if (typeof name !== "string" || !PROFILE_NAME.test(name))
      throw new OpError("bad_request", "Use lowercase letters, numbers, '-' or '_', starting with a letter or number, up to 64 characters.");
    if (PROFILE_RESERVED.has(name)) throw new OpError("bad_request", `${name} is a name Hermes keeps for itself.`);
    if (name === "omh-tui") throw new OpError("bad_request", `${name} is oh-my-hermes' own TUI profile.`);
    if (bots[name]) throw new OpError("exists", `A folder named ${name} is already under Hermes' profiles.`);
    // the role line and the login choice, checked as the bridge's profile_description does
    const d = p.description;
    if (d !== undefined && d !== null && typeof d !== "string") throw new OpError("bad_request", "description must be text");
    if (typeof d === "string" && /[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(d))
      throw new OpError("bad_request", "description must be one line with no control characters");
    const line = typeof d === "string" ? d.trim() : "";
    if (line.length > 200) throw new OpError("bad_request", `description is too long (${line.length} characters, max 200)`);
    if (line.startsWith("-")) throw new OpError("bad_request", "description cannot start with '-'");
    if (p.isolated_auth !== undefined && typeof p.isolated_auth !== "boolean") throw new OpError("bad_request", "isolated_auth must be true or false");
    const next = createNext;
    createNext = null;
    if (next?.unconfirmed) return { outcome: "unconfirmed", reason: "left", leftovers: [`profiles/${name}`], said: "", line: next.line };
    if (next && !next.incomplete && !next.omh_off) return { outcome: "failed", reason: "hermes", line: next.line };
    bots[name] = { name, display_name: name.charAt(0).toUpperCase() + name.slice(1), is_default: false, model: "Haiku 5",
      provider: "claude-proxy", description: line, status: "online", running: false, reasoning: "low" };
    models[name] = { model: "Haiku 5", provider: "claude-proxy", reasoning: "low" };
    history[name] = [];
    if (next?.omh_off) return { outcome: "ok", bot: name, notes: [], omh_off: true, incomplete: false };
    return next ? { outcome: "ok", bot: name, notes: [next.line], incomplete: true } : { outcome: "ok", bot: name, notes: [], incomplete: false };
  },
  "skills.list": (p) => {
    needBot(p);
    if (noSkills.has(p.bot)) return { skills: [] };
    const late = skillsLater.after-- <= 0 ? skillsLater.add : [];
    return { skills: [...SKILL_SEED, ...late].sort((a, b) => a.name.localeCompare(b.name)).map((x) => ({ ...x })) };
  },
  "commands.list": (p) => {
    needBot(p);
    return { commands: COMMAND_SEED.map((x) => ({ ...x, kind: "command", prefix: "/" })) };
  },
  "apps.list": (p) => {
    const b = needBotAny(p);
    const hold = appsHold.get(b.name);
    if (hold && !hold.arrived) {
      hold.arrived = true;
      return hold.gate.then(() => OPS["apps.list"]({ bot: b.name }));
    }
    return {
      catalog: appCatalog,
      read: true,
      hidden: appsHidden,
      apps: [...catalogApps(), ...ownApps(b.name)].map((e) => ({ ...e, asks: [...e.asks], state: appState.get(`${b.name}:${e.name}`) ?? "available" })),
      skills: structuredClone(APP_SKILL_SEED[b.name] ?? []),
    };
  },
  "apps.install": (p) => appRun(p, "install"),
  "apps.login": (p) => appRun(p, "login"),
  "apps.remove": (p) => appRun(p, "remove"),
  "logins.list": async (p) => {
    if (vaults[p.bot]?.slowList) await new Promise((r) => setTimeout(r, vaults[p.bot].slowList));
    const v = vault(p, "logins.list");
    const needs = !!v.browser && p.browser_ok !== true;
    return {
      bot: p.bot,
      needs_browser: needs,
      rows: needs ? [] : structuredClone(v.rows),
      others: needs ? 0 : v.others,
      managers: v.managers.map(({ word, count, ...m }) => ({ ...m, items: !needs && m.enabled && m.unlocked ? (count ?? 0) : null })),
    };
  },
  "logins.add": (p) => {
    const v = vault(p, "logins.add");
    v.rows.push(vaultRow(p, { id: `vault_mock${v.rows.length + 1}`, revision: 0, has_otp: !!p.otp }));
    return {};
  },
  "logins.update": (p) => {
    const v = vault(p, "logins.update");
    const at = v.rows.findIndex((r) => r.id === p.login);
    if (at < 0) throw new OpError("not_found", "Read the list again.");
    if (v.rows[at].revision !== p.revision || v.rows[at].origin !== p.site) throw new OpError("changed", "This login changed meanwhile.");
    const moved = p.address !== undefined || p.identifier !== undefined;
    if (moved && !p.password) throw new OpError("needs_password", "Type the password.");
    v.rows[at] = { ...vaultRow(p, v.rows[at]), revision: p.revision + 1, has_otp: p.otp !== undefined ? !!p.otp : v.rows[at].has_otp && !moved };
    return {};
  },
  "logins.remove": (p) => {
    const v = vault(p, "logins.remove");
    const n = v.rows.length;
    v.rows = v.rows.filter((r) => r.id !== p.login);
    return { removed: v.rows.length < n };
  },
  "logins.used": async (p) => {
    const v = vaultOf(needBotAny(p).name); // read from a file, so also while the bot is off
    if (v.slowUse) await new Promise((r) => setTimeout(r, v.slowUse));
    if (v.fail?.["logins.used"]) throw new OpError(v.fail["logins.used"], "It failed.");
    return { rows: structuredClone(v.uses ?? []) };
  },
  "managers.set": (p) => {
    const m = vault(p, "managers.set").managers.find((x) => x.id === p.name);
    if (!m?.installed) throw new OpError("not_installed", "Its command line program is not on this computer.");
    Object.assign(m, { enabled: p.enabled, unlocked: p.enabled && m.unlocked });
    return {};
  },
  "managers.unlock": async (p) => {
    const v = vault(p, "managers.unlock");
    const m = v.managers.find((x) => x.id === p.name);
    const locks = m.locks;
    if (v.wait) await new Promise((r) => setTimeout(r, v.wait));
    if (m.locks !== locks) throw new OpError("locked", "Lock was pressed meanwhile.");
    if (p.password !== m.word) throw new OpError("refused", "Hermes did not accept it.");
    m.unlocked = true;
    return {};
  },
  "managers.lock": (p) => {
    const m = vault(p, "managers.lock").managers.find((x) => x.id === p.name);
    m.unlocked = !!m.token;
    m.locks = (m.locks ?? 0) + 1;
    return {};
  },
  "keys.models": (p) => ({ bot: p.bot, rows: structuredClone(vault(p, "keys.models").keys) }),
  "keys.model_set": (p) => {
    const r = vault(p, "keys.model_set").keys.find((x) => x.id === p.provider);
    if (!r) throw new OpError("not_found", "Hermes has no such provider.");
    if (r.locked) throw new OpError("locked", "It is set by whoever manages this computer.");
    if (JSON.stringify(p.seen) !== JSON.stringify([r.address, ...[...r.sites, ...r.also].map((x) => x.origin)])) throw new OpError("changed", "The address of this provider changed.");
    if (r.unclear) throw new OpError("unclear", "It cannot be told where this key would be sent.");
    r.saved = true;
    return {};
  },
  "keys.model_remove": (p) => {
    const r = vault(p, "keys.model_remove").keys.find((x) => x.id === p.provider);
    if (!r) throw new OpError("not_found", "Hermes has no such provider.");
    if (!r.saved && !r.store) throw new OpError("nothing", "There was nothing to remove.");
    Object.assign(r, { saved: false, store: false, others: [] });
    return {};
  },
  "apps.keys": (p) => ({ bot: p.bot, rows: structuredClone(vault(p, "apps.keys").apps) }),
  "apps.add": (p) => {
    const v = vault(p, "apps.add");
    if (v.apps.some((x) => x.name === p.name)) throw new OpError("exists", "The bot has an app with this name.");
    const u = new URL(p.address.includes("://") ? p.address : `https://${p.address}`);
    v.apps.push({ name: p.name, saved: !!p.key, old: [], why: "", seen: `h${v.apps.length + 1}`, site: { origin: u.origin, host: u.host } });
    return {};
  },
  "apps.key_set": (p) => {
    const r = vault(p, "apps.key_set").apps.find((x) => x.name === p.name);
    if (!r) throw new OpError("not_found", "Read the list again.");
    if (r.why || r.seen !== p.seen) throw new OpError("changed", "The settings of this app changed.");
    Object.assign(r, { saved: true, old: [] });
    return {};
  },
  "connections.status": (p) => {
    const b = needBotAny(p);
    const seed = connections?.[b.name]?.[p.source] ?? { why: "", rows: [] };
    const answer = { bot: b.name, source: p.source, why: seed.why ?? "", checked_at: Math.floor(Date.now() / 1000) - (seed.ago ?? 0), rows: structuredClone(seed.rows ?? []) };
    return seed.hang ? new Promise(() => {}) : answer;
  },
  "mcp.status": (p) => {
    const b = needBotAny(p);
    if (!mcpLiveState?.supported) return { supported: false, servers: [], hidden: 0, checked_at: null };
    const list = mcpLiveState.servers[b.name] ?? mcpLiveState.servers["*"] ?? [];
    return { supported: true, servers: structuredClone(list), hidden: mcpLiveState.hidden, checked_at: Math.floor(Date.now() / 1000) };
  },
  "mcp.test": (p) => {
    const b = needBotAny(p);
    const name = String(p.name ?? "").trim();
    if (!name) throw new OpError("bad_request", "valid MCP server name is required");
    if (!mcpLiveState?.supported) return { supported: false, name, ok: false, tools: [], oauth_needed: false };
    const hit = mcpLiveState.probes[`${b.name}:${name}`] ?? mcpLiveState.probes[name];
    if (hit) return structuredClone({ supported: true, name, ...hit });
    return {
      supported: true,
      name,
      ok: true,
      tools: [{ name: `${name}_ping`, description: "Check connectivity", read_only: true }],
      error: null,
      prompts: 0,
      resources: 0,
      oauth_needed: false,
      oauth_tokens_present: true,
    };
  },
  "mcp.reload": (p) => {
    const b = needBotAny(p);
    if (!mcpLiveState?.supported) return { supported: false, status: "unsupported", unavailable: [], session_servers: [] };
    const list = mcpLiveState.servers[b.name] ?? mcpLiveState.servers["*"] ?? [];
    const active = list.filter((s) => !s.disabled && s.status !== "failed").map((s) => s.name);
    const unavail = list.filter((s) => s.status === "failed").map((s) => s.name);
    return { supported: true, status: "reloaded", message: null, unavailable: unavail, session_servers: active };
  },
  "omh.delegated_fast": ({ scope, bot, session, choice }) => {
    const scopes = ["global", "bot", "session"];
    const keys = ["global", `bot:${bot}`, `session:${bot}:${session}`];
    const index = scopes.indexOf(scope);
    if (choice === "inherit") delegatedSpeed.delete(keys[index]);
    else if (choice) delegatedSpeed.set(keys[index], choice);
    const source = keys.findLastIndex((key, i) => i <= index && delegatedSpeed.has(key));
    return { choice: delegatedSpeed.get(keys[index]) ?? (index ? "inherit" : "off"),
      source: scopes[source] ?? "default", enabled: delegatedSpeed.get(keys[source]) === "on" };
  },
  "subagents.list": () => ({ subagents: [] }),
  "subagents.roster": () => {
    if (!mockDelegation?.supported) return { supported: false, sessions: [] };
    return { supported: true, sessions: structuredClone(mockDelegation.roster ?? []) };
  },
  "delegation.status": () => {
    if (!mockDelegation?.supported) {
      return { supported: false, paused: false, max_spawn_depth: 0, max_concurrent_children: 0, active: [] };
    }
    return {
      supported: true,
      paused: !!mockDelegation.paused,
      max_spawn_depth: mockDelegation.max_spawn_depth ?? 2,
      max_concurrent_children: mockDelegation.max_concurrent_children ?? 3,
      active: structuredClone(mockDelegation.active ?? []),
    };
  },
  "delegation.pause": (p) => {
    if (typeof p.paused !== "boolean") throw new OpError("bad_request", "paused must be a boolean");
    if (!mockDelegation?.supported) return { supported: false, paused: false };
    mockDelegation.paused = p.paused;
    return { supported: true, paused: mockDelegation.paused };
  },
  "acp.registry": () => {
    if (registryMock.mode === "fail") throw new OpError("registry_unreachable", "omher could not reach the ACP registry.");
    const stale = registryMock.mode === "stale";
    return { agents: structuredClone(ACP_REGISTRY), fetched_at: 1796000000, source: stale ? "cache" : "network", stale, error: stale ? "registry_unreachable" : "" };
  },
  "acp.icon": (p) => {
    const id = String(p.agent ?? "");
    if (!/^[a-z0-9][a-z0-9._-]{0,63}$/.test(id)) throw new OpError("bad_request", "An ACP registry agent id is lowercase letters, digits and . _ -.");
    const icon = !registryMock.noIcon.includes(id) && ACP_ICONS[id];
    return icon ? { id, ...icon } : { id, svg: "", mono: false };
  },
  "cloud.machines": () => structuredClone(cloudState),
  "cloud.refresh": () => structuredClone(cloudState),
  "cloud.start": (p) => {
    const aid = String(p.agent_id ?? "").trim();
    if (!aid) throw new OpError("bad_request", "valid cloud agent_id is required");
    for (const acc of cloudState.accounts ?? []) {
      for (const m of acc.machines ?? []) {
        if (m.id === aid) {
          m.asleep = false;
          m.status = "RUNNING";
          return { ok: true, agent_id: aid, status: "RUNNING", asleep: false, message: `Started ${m.name}.` };
        }
      }
    }
    return { ok: true, agent_id: aid, status: "STARTING", asleep: false, message: "" };
  },
  "cloud.connect": (p) => {
    const aid = String(p.agent_id ?? "").trim();
    if (!aid) throw new OpError("bad_request", "valid cloud agent_id is required");
    for (const acc of cloudState.accounts ?? []) {
      for (const m of acc.machines ?? []) {
        if (m.id === aid) {
          m.connection_id = m.connection_id || `conn-${aid}`;
          m.disconnected = false;
          return {
            ok: true,
            agent_id: aid,
            status: "RUNNING",
            connection_id: m.connection_id,
            dashboard_url: m.dashboard_url || "",
            message: `Connected ${m.name}.`,
          };
        }
      }
    }
    return { ok: true, agent_id: aid, status: "RUNNING", connection_id: `conn-${aid}`, dashboard_url: "", message: "" };
  },
  "rooms.list": () => {
    const list = [...mockRooms.values()].map((r) => ({
      room_id: r.room_id,
      name: r.name,
      members: r.members.map((m) => m.profile),
      disbanded: !!r.disbanded,
      revision: r.revision,
      ...(typeof r.updated_at === "number" ? { updated_at: r.updated_at } : {}),
      ...(mockRoomsMade ? { origin: mockRoomsMade.has(r.room_id) ? "omher" : "elsewhere" } : {}),
    }));
    return {
      rooms: list,
      seatable: Object.values(bots).filter((b) => !b.host).map((b) => b.name),
      can_edit_members: mockRoomsCanEdit,
    };
  },
  "rooms.create": (p) => {
    const name = String(p.name ?? "").trim();
    const members = Array.isArray(p.members) ? p.members.map((m) => String(m).trim()).filter(Boolean) : [];
    if (!name || members.length < 2) throw new OpError("bad_request", "need room name and 2..6 members");
    const rid = `room-${++idSeq}`;
    const meta = members.map((m) => ({
      member_id: m,
      profile: m,
      handle: m.toLowerCase(),
      display_name: bots[m]?.display_name ?? m,
    }));
    const room = {
      room_id: rid,
      name,
      revision: 1,
      updated_at: Date.now() / 1000,
      disbanded: false,
      driver_status: "idle",
      members: meta,
      context: { purpose: "", notes: "", routing: "everyone", lead_member_id: "" },
      events: [],
    };
    mockRooms.set(rid, room);
    (mockRoomsMade ??= new Set()).add(rid);
    return { room_id: rid, name, members };
  },
  "rooms.state": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    return {
      room_id: r.room_id,
      name: r.name,
      revision: r.revision,
      members: r.members.map((m) => m.profile),
      room_members: structuredClone(r.members),
      context: structuredClone(r.context),
      routing_modes: ["everyone", "auto", "lead"],
      driver_status: r.driver_status,
      member_activity: structuredClone(r.member_activity ?? []),
      max_rounds: 6,
      max_continues: 3,
      last_error: null,
      pending_actions_count: (r.pending_actions ?? []).length,
      pending_actions: structuredClone(r.pending_actions ?? []),
      change_events: false,
    };
  },
  "rooms.log": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    const since = Number(p.since_seq ?? 0);
    const evs = r.events.filter((e) => e.seq > since);
    const latest = r.events.reduce((m, e) => Math.max(m, e.seq), 0);
    return { events: structuredClone(evs), cursor: latest, latest_seq: latest, has_more: false };
  },
  "rooms.send": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    const seq = r.events.length + 1;
    r.events.push({
      seq,
      event_id: `ev-${seq}`,
      sender: "user",
      profile: "user",
      kind: "message.user",
      text: String(p.text ?? ""),
      created_at: Math.floor(Date.now() / 1000),
    });
    return { accepted: true, driver_started: false };
  },
  "rooms.approve": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    const tid = String(p.task_id ?? "");
    const rid = String(p.request_id ?? "");
    const held = (r.pending_actions ?? []).find((a) => a.task_id === tid && a.request_id === rid);
    if (held?.deny_only && p.choice !== "deny") throw new OpError("bad_request", "this card can only be denied");
    r.pending_actions = (r.pending_actions ?? []).filter(
      (a) => !(a.task_id === tid && (!rid || a.request_id === rid)),
    );
    return { approved: p.choice !== "deny" };
  },
  "rooms.retry": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    const tid = String(p.task_id ?? "");
    r.pending_actions = (r.pending_actions ?? []).filter((a) => a.task_id !== tid);
    return { ok: true };
  },
  "rooms.discard": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    const tid = String(p.task_id ?? "");
    r.pending_actions = (r.pending_actions ?? []).filter((a) => a.task_id !== tid);
    return { ok: true };
  },
  "rooms.attachUpload": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    const name = String(p.name ?? "file");
    return {
      attachment_id: nextId("att"),
      name,
      mime: String(p.mime ?? "application/octet-stream"),
      kind: String(p.kind ?? "file"),
      size_bytes: Buffer.from(String(p.data_base64 ?? ""), "base64").length,
    };
  },
  "rooms.attachDownload": (p) => ({
    attachment_id: String(p.attachment_id ?? ""),
    name: "file",
    mime: "application/octet-stream",
    data_base64: "",
  }),
  "rooms.rename": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    r.name = String(p.name ?? r.name).trim() || r.name;
    return { room_id: r.room_id, name: r.name };
  },
  "rooms.context": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    r.context = {
      purpose: String(p.purpose ?? r.context.purpose),
      notes: String(p.notes ?? r.context.notes),
      routing: String(p.routing ?? r.context.routing),
      lead_member_id: String(p.lead_member_id ?? r.context.lead_member_id),
    };
    return structuredClone(r.context);
  },
  "rooms.disband": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (r) r.disbanded = true;
    return { disbanded: true };
  },
  "rooms.update_members": (p) => {
    const r = mockRooms.get(String(p.room_id ?? ""));
    if (!r) throw new OpError("not_found", "room not found");
    if (r.driver_status !== "idle") throw new OpError("room_busy", "room has an active discussion");
    if (typeof p.expected_revision === "number" && p.expected_revision !== r.revision) {
      throw new OpError("revision_conflict", "room revision changed");
    }
    const members = Array.isArray(p.members) ? p.members.map((m) => String(m).trim()).filter(Boolean) : [];
    if (members.length < 2 || members.length > 6) throw new OpError("bad_request", "a room requires 2 to 6 members");
    r.members = members.map((m) => ({
      member_id: m,
      profile: m,
      handle: m.toLowerCase(),
      display_name: bots[m]?.display_name ?? m,
    }));
    r.revision += 1;
    const seq = r.events.length + 1;
    r.events.push({
      seq,
      event_id: `ev-${seq}`,
      sender: "system",
      kind: "members.updated",
      text: "",
      member_ids: members,
      created_at: Math.floor(Date.now() / 1000),
    });
    return {
      room_id: r.room_id,
      name: r.name,
      revision: r.revision,
      members,
      room_members: structuredClone(r.members),
    };
  },
  "computer.status": () => {
    if (computerBusy > 0) {
      computerBusy -= 1;
      throw new OpError("busy", "omher is still running a computer-use command");
    }
    return computerWait().then(() => structuredClone(computerState));
  },
  "computer.bot": (p) => {
    const b = needBotAny(p);
    if (b.host) throw computerRefusal(b);
    return { ...computerSwitch(b), code_focus: computerFocus(b) };
  },
  "computer.toggle": (p) => {
    const b = needBotAny(p);
    if (b.host) throw computerRefusal(b);
    if (typeof p.on !== "boolean") throw new OpError("bad_request", "on is true or false");
    if (computerState.pinned) throw new OpError("pinned", "HERMES_TUI_TOOLSETS is set in omher's environment, so omher does not change this switch");
    const before = computerSwitch(b);
    if (before.state === "unknown")
      throw new OpError("cannot_tell", `omher cannot tell whether ${b.display_name} may use this computer, so it changes nothing`);
    const want = p.on ? "on" : "off";
    if (before.state === want) return { outcome: "ok", state: want, why: before.why };
    if (computerState.noHermes) throw new OpError("no_hermes", "Hermes is not on this computer.");
    return computerWait().then(() => {
      const fail = computerNext.toggle;
      delete computerNext.toggle;
      if (fail?.unknown) {
        computerBots.set(b.name, "unknown");
        return { outcome: "failed", state: "unknown", why: "unread", line: fail.line };
      }
      if (fail) return { outcome: "failed", state: before.state, why: before.why, line: fail.line };
      computerBots.set(b.name, want);
      return { outcome: "ok", state: want, why: "" };
    });
  },
  "computer.install": () => computerDriver("install"),
  // rule 105: Hermes' own `machines` list and one SSH machine's bot switch (add + allow, or deny), read back
  "machines.list": () =>
    machinesOld ? { supported: false, why: "old", machines: [] } : { supported: true, why: "", machines: structuredClone(hermesMachines) },
  "machines.set": (p) => {
    if (typeof p.label !== "string" || !p.label.trim() || p.label.length > 40) throw new OpError("bad_request", "label must be 1 to 40 characters and not start with -");
    if (typeof p.host !== "string" || !/^(?:[A-Za-z0-9_][A-Za-z0-9._-]{0,31}@)?[A-Za-z0-9][A-Za-z0-9.-]{0,252}$/.test(p.host))
      throw new OpError("bad_request", "host must be an ssh alias or user@host");
    if (typeof p.on !== "boolean") throw new OpError("bad_request", "on is true or false");
    if (machinesOld) throw new OpError("old_hermes", "Needs Hermes 1.0.5 or newer.");
    const key = p.label.trim().toLowerCase();
    let m = hermesMachines.find((x) => x.label.trim().toLowerCase() === key);
    const read = () => ({ supported: true, why: "", machines: structuredClone(hermesMachines) });
    if (machinesNext) {
      const line = machinesNext.line;
      machinesNext = null;
      return { ...read(), outcome: "failed", on: !!m?.agent_exec, line };
    }
    if (p.on && !m) {
      const id = key.replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "ssh";
      m = { id, label: p.label.trim(), target: `ssh://${p.host}${p.port ? `:${p.port}` : ""}`, agent_exec: false };
      hermesMachines.push(m);
    }
    if (m) m.agent_exec = p.on;
    return { ...read(), outcome: "ok", on: !!m?.agent_exec };
  },
  "mock.machines": (p) => {
    if (Array.isArray(p.machines)) hermesMachines = structuredClone(p.machines);
    if (typeof p.old === "boolean") machinesOld = p.old;
    machinesNext = p.next ?? null;
    return {};
  },
  // voice: a bot on another computer is refused with the bridge's reason; the rest answer as the bridge does
  "voice.info": (p) => voiceOp(p, "info", () => structuredClone(voiceInfo)),
  "voice.transcribe": (p) =>
    voiceOp(p, "transcribe", () => {
      if (typeof p.data_base64 !== "string" || !p.data_base64) throw new OpError("bad_request", "no recording");
      if (typeof p.mime !== "string" || !/^(audio\/|video\/webm)/.test(p.mime)) throw new OpError("bad_request", "the recording's type is not one Hermes takes");
      voiceBusy += 1;
      voiceBusyMax = Math.max(voiceBusyMax, voiceBusy);
      setTimeout(() => (voiceBusy -= 1), voiceMs);
      return { transcript: voiceQueue.length ? voiceQueue.shift() : voiceTranscript, provider: voiceProvider };
    }),
  "voice.speak": (p) =>
    voiceOp(p, "speak", () => {
      if (typeof p.text !== "string") throw new OpError("bad_request", "no text");
      const parts = voiceParts ?? Math.max(1, Math.ceil(p.text.length / 1500));
      if (!Number.isInteger(p.part) || p.part < 0 || p.part >= parts) throw new OpError("bad_request", `this text has ${parts} parts`);
      return { part: p.part, parts, cut: false, text_max: 20000, empty: false, mime: "audio/wav", data_base64: VOICE_AUDIO, provider: "edge" };
    }),
  "voice.live_status": (p) =>
    voiceOp(p, "live_status", mockLiveStatus),
  "voice.live_session": (p) =>
    voiceOp(p, "live_session", () => {
      if (typeof p.sdp !== "string" || !p.sdp.trim()) throw new OpError("bad_request", "missing sdp offer");
      if (!voiceInfo.liveAvailable) throw new OpError("voice_no_provider", "GPT-Live needs an OpenAI API key");
      return { session_id: "mock-live-1", sdp: "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n" };
    }),
  "voice.lease": (p) => voiceOp(p, "lease", () => ({ supported: true, active: Boolean(p.active) })),
  "voice.set_mode": (p) =>
    voiceOp(p, "set_mode", () => {
      if (p.setting && voiceInfo.picker) {
        const { field, value } = p.setting;
        if (field === "auth") {
          const route = voiceInfo.picker.ready.includes(value) ? value : null;
          voiceInfo.liveAvailable = route !== null;
          Object.assign(voiceInfo.picker, { auth: value, route, choose_auth: false },
            route ? voiceInfo.catalogs[route] : { voices: [], models: [] });
        } else voiceInfo[field] = value;
      } else voiceInfo.mode = p.mode === "gpt-live" ? "gpt-live" : "chained";
      return mockLiveStatus();
    }),
  "voice.stt.start": (p) => voiceOp(p, "stt.start", () => ({ stream_id: "mock-stt-1" })),
  "voice.stt.chunk": () => ({}),
  "voice.stt.stop": () => ({}),
  "voice.stt.cancel": () => ({}),
  "voice.tts.start": (p) => voiceOp(p, "tts.start", () => {
    if (voiceInfo.ttsStream) return { stream_id: "mock-tts-1" };
    throw new OpError("voice_unsupported", "mock uses batch voice.speak");
  }),
  "voice.tts.feed": () => ({}),
  "voice.tts.finish": (p) => {
    if (voiceInfo.ttsStream) {
      setTimeout(() => broadcast({ event: "voice.tts.fallback", stream_id: p.stream_id || "mock-tts-1", reason: "empty" }), 10);
    }
    return {};
  },
  "voice.tts.stop": () => ({}),
  "fallback.get": (p) => fallbackRead(fallbackBot(p)),
  "clarify.limit": async (p) => {
    const b = needBotAny(p);
    await limits.get(b.name)?.run; // as the bridge: a change on its way ends first
    return limitOf(b);
  },
  "kanban.list": (p) => {
    kanbanCheck(p, false);
    return { tasks: p.bot === "kami" ? Object.values(kanban).map(kanbanRow) : [] };
  },
  "kanban.show": (p) => ({ task: structuredClone(kanbanCheck(p)), ...(p.board ? { board: p.board } : {}) }),
  "kanban.comment": (p) => {
    const task = kanbanCheck(p);
    if (typeof p.text !== "string" || !p.text.trim() || p.text.length > 4000) throw new OpError("bad_request", "a comment is text of 1 to 4000 characters");
    task.comments.push({ author: "user", body: p.text, at: Math.floor(now()) });
    task.events.push({ kind: "commented", line: "user", at: Math.floor(now()) });
    return { task: p.task };
  },
  "kanban.unblock": (p) => {
    const task = kanbanCheck(p);
    if (task.status !== "blocked" && task.status !== "scheduled") throw new OpError("hermes", `cannot unblock ${p.task} (not blocked/scheduled?)`);
    task.status = "ready";
    task.waiting = null;
    task.events.push({ kind: "unblocked", line: "", at: Math.floor(now()) });
    return { task: p.task };
  },
  "memory.summary": (p) => ({
    bot: typeof p.bot === "string" && p.bot ? p.bot : "default",
    ...structuredClone(memoryState),
  }),
  "memory.list": (p) => {
    const bot = typeof p.bot === "string" && p.bot ? p.bot : "default";
    const recs = [...mockMemoryRecords].sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned));
    return {
      bot,
      records: structuredClone(recs),
      candidates: structuredClone(mockMemoryCandidates),
      counts: {
        approved: recs.length,
        pending: mockMemoryCandidates.length,
        pinned: recs.filter((r) => r.pinned).length,
      },
      truncated: false,
    };
  },
  "memory.lineage": (p) => {
    const bot = typeof p.bot === "string" && p.bot ? p.bot : "default";
    const rid = String(p.record_id || "");
    const rec = mockMemoryRecords.find((r) => r.id === rid);
    const custom = mockMemoryLineage[rid];
    return {
      bot,
      found: !!rec,
      record_id: rid,
      record: rec ? { record_id: rec.id, summary: rec.summary, record_type: rec.record_type || "rule", subject: rec.subject || "", created_at: rec.created_at || "", hop: 0 } : null,
      ancestors: structuredClone(custom?.ancestors ?? []),
      descendants: structuredClone(custom?.descendants ?? []),
      unresolved_refs: [],
      claim_boundary: "OMH-local derived-from links only; prepared context.",
    };
  },
  "memory.approve": (p) => {
    const cid = String(p.candidate_id || "");
    const idx = mockMemoryCandidates.findIndex((c) => c.id === cid);
    if (idx < 0) throw new OpError("not_found", `candidate not found: ${cid}`);
    const [cand] = mockMemoryCandidates.splice(idx, 1);
    const recId = `rec_${cid.replace(/^cand_/, "")}`;
    mockMemoryRecords.unshift({ ...cand, id: recId, state: "record", pinned: true, recall_count: 0, last_served_at: "" });
    memoryState.approved_count = mockMemoryRecords.length;
    return { ok: true, candidate_id: cid, record_id: recId };
  },
  "memory.reject": (p) => {
    const cid = String(p.candidate_id || "");
    const idx = mockMemoryCandidates.findIndex((c) => c.id === cid);
    if (idx < 0) throw new OpError("not_found", `candidate not found: ${cid}`);
    mockMemoryCandidates.splice(idx, 1);
    return { ok: true, candidate_id: cid };
  },
  "memory.pin": (p) => {
    const rid = String(p.record_id || "");
    const rec = mockMemoryRecords.find((r) => r.id === rid);
    if (!rec) throw new OpError("not_found", `record not found: ${rid}`);
    rec.pinned = Boolean(p.pinned);
    return { ok: true, record_id: rid, pinned: rec.pinned };
  },
  "display.status": (p) => {
    const b = needBot(p);
    const d = mockDisplays[b.name];
    return d
      ? { supported: true, installed: true, running: !!d.running, geometry: d.geometry || "1280x800", display: d.display || ":99", blocker: "" }
      : { supported: false, installed: false, running: false, geometry: "", display: "", blocker: "" };
  },
  "display.thumbnail": (p) => {
    const b = needBot(p);
    const d = mockDisplays[b.name];
    return { data_url: d?.data_url || "", suppressed: !d?.data_url };
  },
  "mock.memorySeed": (p) => {
    if (Array.isArray(p.records)) mockMemoryRecords = structuredClone(p.records);
    if (Array.isArray(p.candidates)) mockMemoryCandidates = structuredClone(p.candidates);
    if (p.lineage && typeof p.lineage === "object") mockMemoryLineage = structuredClone(p.lineage);
    memoryState.approved_count = mockMemoryRecords.length;
    return { approved: mockMemoryRecords.length, pending: mockMemoryCandidates.length };
  },
  "mock.namedBoards": (p) => {
    if (p.boards && typeof p.boards === "object") mockNamedBoards = structuredClone(p.boards);
    return { ok: true };
  },
  "mock.displaySeed": (p) => {
    if (p.displays && typeof p.displays === "object") mockDisplays = structuredClone(p.displays);
    return { ok: true };
  },
  "memory.reflect": () => {
    memoryState.graph_entities = Math.max(memoryState.graph_entities, 21);
    memoryState.graph_edges = Math.max(memoryState.graph_edges, 13);
    return { ok: true, entities: memoryState.graph_entities, edges: memoryState.graph_edges, duplicate_clusters: 1, contradiction_candidates: 0 };
  },
  "memory.export_wiki": (p) => {
    if (typeof p.output_dir !== "string" || !p.output_dir.trim() || p.output_dir.includes("\0")) {
      throw new OpError("bad_request", "export_wiki requires a non-empty folder path.");
    }
    return { ok: true, output_dir: p.output_dir.trim(), files_written: 5, record_count: memoryState.approved_count };
  },
  "memory.export_icons": (p) => {
    if (typeof p.output_dir !== "string" || !p.output_dir.trim() || p.output_dir.includes("\0")) {
      throw new OpError("bad_request", "export_icons requires a non-empty folder path.");
    }
    const dir = p.output_dir.trim().replace(/\/+$/, "");
    return { ok: true, dir, svg: `${dir}/omh-memory-book.svg`, png: `${dir}/omh-memory-book.png` };
  },
  "memory.sync_discord_emoji": (p) => {
    if (!memoryState.discord_connected) throw new OpError("no_discord_token", "Discord bot token is not configured for this profile.");
    const glyph = "<:omh_book:123456789012345678>";
    const created = !memoryState.discord_emoji_synced;
    memoryState.discord_emoji_synced = true;
    memoryState.recall_glyphs.discord = glyph;
    return { ok: true, bot: typeof p.bot === "string" && p.bot ? p.bot : "default", emoji_name: "omh_book", emoji_id: "123456789012345678", glyph, created };
  },
  "clarify.limit_set": (p) => {
    const b = needBotAny(p);
    if (![90, 300, 900, 0].includes(p.seconds)) throw new OpError("bad_request", "seconds is one of the waiting times omher offers");
    const now = limits.get(b.name) ?? {};
    if (now.old) throw new OpError("older_key", `clarify.timeout in ${b.display_name}'s config.yaml wins over this setting`);
    const run = new Promise((res) => setTimeout(res, 300));
    limits.set(b.name, { ...now, run });
    return run.then(() => {
      if (now.fail) return { outcome: "failed", line: now.fail, ...limitOf(b) };
      limits.set(b.name, { seconds: p.seconds });
      return { outcome: "ok", ...limitOf(b) };
    });
  },
  "fallback.set": (p) => {
    const b = fallbackBot(p);
    const chain = p.chain;
    if (!Array.isArray(chain) || chain.length > FALLBACK_MAX) throw new OpError("bad_request", `a backup chain is a list of at most ${FALLBACK_MAX} models`);
    const seen = new Set();
    for (const e of chain) {
      if (!e || typeof e !== "object" || Object.keys(e).sort().join() !== "model,provider") throw new OpError("bad_request", "each backup model is a provider and a model, nothing else");
      for (const k of ["provider", "model"]) {
        if (typeof e[k] !== "string" || !FALLBACK_VALUE.test(e[k])) throw new OpError("bad_request", `not a ${k} id omher sets: '${e[k]}'`);
        if (!fallbackText(e[k])) throw new OpError("bad_request", `${e[k]} would not read as text in Hermes' config`);
      }
      const key = `${providerId(e.provider)} ${e.model.toLowerCase()}`;
      if (seen.has(key)) throw new OpError("bad_request", `${e.provider} · ${e.model} is listed twice`);
      seen.add(key);
      // as the bridge compares, against the bot's model as bots.list gives it: a provider's alias and case do not matter
      if (key === `${providerId(models[b.name].provider)} ${models[b.name].model.toLowerCase()}`) throw new OpError("bad_request", `${e.provider} · ${e.model} is ${b.display_name}'s own model; a backup model is another one`);
    }
    if (!Array.isArray(p.base)) throw new OpError("bad_request", "the page sends the backup list it read as base");
    const now = fallbackOf(b);
    if (!now.editable) throw new OpError("not_editable", `${b.display_name}'s backup models were written in Hermes' config, and omher does not rewrite them`);
    const pair = (e) => `${e?.provider} ${e?.model}`;
    if (p.base.map(pair).join("\n") !== now.chain.map(pair).join("\n"))
      throw new OpError("changed", `${b.display_name}'s backup models were changed elsewhere since they were read; read them again`);
    return new Promise((res) => setTimeout(res, 300)).then(() => {
      if (now.fail) return { outcome: "failed", line: now.fail, ...fallbackRead(b) };
      fallbacks.set(b.name, { ...now, chain: chain.map((e) => ({ provider: e.provider, model: e.model })) });
      return { outcome: "ok", ...fallbackRead(b) };
    });
  },
  "computer.grant": () => {
    if (computerState.platform !== "darwin") throw new OpError("bad_request", "Only macOS asks for computer-use permissions.");
    return computerDriver("grant");
  },
  "tasks.linear": (p) => {
    const server = linearMcp.get(needBot(p).name);
    return server ? { configured: true, server } : { configured: false, server: "" };
  },
  "links.places": (p) => ({ places: structuredClone(LINK_PLACES[needBot(p).name] ?? { slack: {}, discord: {} }) }),
  "panel.terminal": (p) => ({
    runs: (PANEL_RUNS[needBot(p).name] ?? []).map(({ ago, ...r }) => ({ ...r, session_id: "s-" + r.id, ts: now() - ago })),
  }),
  "panel.worktrees": (p) => ({
    worktrees: (PANEL_TREES[needBot(p).name] ?? []).map(({ ago, ...w }) => ({ ...w, last: now() - ago })),
  }),
  "files.codegraph": (p) => {
    if (p.bot) needBot(p);
    return structuredClone(CODEGRAPH_FIXTURE);
  },
  "panel.diff": (p) => {
    const b = needBot(p);
    const w = (PANEL_TREES[b.name] ?? []).find((t) => t.path === p.path);
    if (!w || goneTrees.get(w.path) === "not_found") throw new OpError("not_found", "not a worktree this bot worked in");
    if (goneTrees.has(w.path)) throw new OpError("unavailable", "git could not read this worktree");
    if (p.scope === "branch") {
      const br = PANEL_BRANCH_DIFF[w.path];
      if (!br) return { path: w.path, branch: w.branch, repo: w.repo, scope: "branch", files: [], patch: "", truncated: false, uncommittedCount: 0, unavailable: "no_ref" };
      const uncommittedCount = br.uncommittedCount ?? (shipped.get(w.path)?.committed ? 0 : (PANEL_DIFF[w.path]?.files?.length ?? 0));
      return { path: w.path, branch: w.branch, repo: w.repo, truncated: false, ...br, uncommittedCount };
    }
    const d = { path: w.path, branch: w.branch, repo: w.repo, truncated: false, ...PANEL_DIFF[w.path] };
    // after a ship-row commit the tree is clean: the diff is the last commit (tracked files only)
    if (shipped.get(w.path)?.committed) return { ...d, scope: "last commit", files: d.files.filter((f) => !f.untracked) };
    return d;
  },
  "panel.ship_state": (p) => shipState(shipTree(p)),
  "panel.commit": (p) => {
    const w = shipTree(p);
    const message = needStr(p, "message").trim();
    if (shipFail === "commit") {
      shipFail = null;
      throw new OpError("git_failed", "lint failed: gateway/upstream.py:41 line too long");
    }
    if (shipped.get(w.path)?.committed || PANEL_DIFF[w.path]?.scope !== "uncommitted") throw new OpError("git_failed", "nothing to commit, working tree clean");
    const sha = "c0ffee1";
    shipped.set(w.path, { committed: true, sha, message, files: p.files ?? null });
    return { sha, subject: message.split("\n")[0], output: `[${w.branch} ${sha}] ${message.split("\n")[0]}` };
  },
  "panel.push": (p) => {
    const w = shipTree(p);
    if (shipState(w).block === "protected") throw new OpError("refused", `omher never pushes ${w.branch}: start a feature branch first.`);
    if (shipFail === "push") {
      shipFail = null;
      throw new OpError("git_failed", ` ! [rejected]        ${w.branch} -> ${w.branch} (fetch first)\nerror: failed to push some refs`);
    }
    shipped.set(w.path, { ...shipped.get(w.path), sent: true });
    return { branch: w.branch, remote: "origin", output: `branch '${w.branch}' set up to track 'origin/${w.branch}'.` };
  },
  "panel.open_pr": (p) => {
    const w = shipTree(p);
    const title = needStr(p, "title");
    const st = shipState(w);
    if (!st.github) throw new OpError("refused", "a pull request opens only for a github.com remote");
    shipped.set(w.path, { ...shipped.get(w.path), pr: { title, body: p.body ?? "" } });
    return { url: `https://github.com/${st.github}/pull/42`, via: "gh" };
  },
  "media.read": (p) => {
    const b = needBot(p);
    const path = needStr(p, "path");
    if (mediaFail > 0) {
      mediaFail -= 1;
      throw new OpError("unavailable", "the bridge could not read the file just now");
    }
    // the bot's main chat and its threads (as the bridge's media_named reads them)
    const said = (rows) => (rows ?? []).some((m) => m.role === "assistant" && mediaLines(m.text).includes(path));
    const named = said(history[b.name]) || mediaNamed.has(`${b.name}\u0000${path}`) ||
      [...folders.entries()].some(([id, f]) => f.thread && f.bot === b.name && said(threadHistory.get(id)));
    // a picture the person sent in this bot's chat (the bridge's user_picture): its bytes as Hermes kept them
    const mine = userPictures.get(path);
    if (mine && mine.bot === b.name) {
      const out = { path, name: mine.name, mime: MEDIA_TYPES[mine.name.split(".").pop()] ?? "application/octet-stream", size: mine.bytes.length };
      return p.info === true ? out : { ...out, data_base64: mine.bytes.toString("base64") };
    }
    const name = path.split("/").pop();
    if (named && path === "/w/gateway/README.md") {
      const text = Buffer.from("# Gateway notes\n\nUpstream closes idle connections after **60s**.\n\n[Docs](https://example.org/docs)\n\n![External](https://example.org/hidden.png)");
      const meta = { name, path, mime: "text/markdown", size: text.length };
      return p.info ? meta : { ...meta, data_base64: text.toString("base64") };
    }
    const file = join(MEDIA_DIR, name);
    let size;
    try {
      if (!named || !path.startsWith("/w/media/")) throw new Error("not named");
      size = statSync(file).size;
    } catch {
      throw new OpError("not_found", "not a file this bot sent");
    }
    const out = { path, name, mime: MEDIA_TYPES[name.split(".").pop()] ?? "application/octet-stream", size };
    if (p.info === true) return out;
    return { ...out, data_base64: readFileSync(file).toString("base64") };
  },
  // Stages a file for the next chat.send, like Hermes' image.attach_bytes / file.attach.
  // A name starting with "fail" is refused, so the e2e can check that nothing is sent after a failed attach.
  "chat.attach": (p) => {
    const b = needBot(p);
    const kind = needStr(p, "kind");
    const name = needStr(p, "name");
    const data = needStr(p, "data_base64");
    if (!["image", "pdf", "file"].includes(kind)) throw new OpError("bad_request", "need kind image|pdf|file");
    if (name.startsWith("fail")) throw new OpError("attach_failed", `unsupported ${kind}`);
    const bytes = Buffer.from(data, "base64").length;
    if (kind === "image") {
      const attachment_id = `att-${++idSeq}`;
      stagedAttachments.set(attachment_id, `${b.name} ${p.session ?? ""}`);
      stagedPictures.set(attachment_id, { name, bytes: Buffer.from(data, "base64") });
      return { kind, name, text: `[User attached image: ${name}]`, ref_text: "", bytes, attachment_id };
    }
    if (kind === "pdf") return { kind, name, text: `[User attached PDF: ${name} (1 page(s))]`, ref_text: "", bytes };
    return { kind, name, text: "", ref_text: `@file:.hermes/attachments/${name}`, bytes };
  },
  "runs.list": (p) => ({
    runs: (runs[needBot(p).name] ?? [])
      .map(({ nodes, ...r }) => ({ ...r, counts: runCounts({ nodes }) }))
      .sort((a, b) => Number(b.state === "running") - Number(a.state === "running") || b.updated - a.updated),
  }),
  "runs.cli": (p) => {
    const AGENTS = ["claude", "codex", "omo", "pi", "omp", "grok"];
    if (p.agent !== undefined && !AGENTS.includes(p.agent)) throw new OpError("bad_request", `agent must be one of ${AGENTS.join(", ")}`);
    if (p.cwd !== undefined && (typeof p.cwd !== "string" || !p.cwd)) throw new OpError("bad_request", "cwd must be a folder path");
    if (p.since !== undefined && typeof p.since !== "number") throw new OpError("bad_request", "since must be epoch seconds");
    return {
      runs: cliRuns
        .filter((r) => (p.agent === undefined || r.agent === p.agent) && (p.cwd === undefined || r.cwd === p.cwd) && r.started >= (p.since ?? 0))
        .map(({ nodes, ...r }) => ({ ...r, counts: runCounts({ nodes }) }))
        .sort((a, b) => Number(b.state === "running") - Number(a.state === "running") || b.updated - a.updated),
      agents: CLI_FIXTURE.agents,
    };
  },
  // the GitHub state of each PR the run's nodes name (the real bridge asks `gh`): the demo's from DEMO_PRS, any
  // other `unknown` (no gh); a PR with no repo is never asked
  "runs.prs": (p) => {
    const b = needBot(p);
    const id = needStr(p, "run");
    if (cliRuns.some((r) => r.id === id)) return { prs: {} };
    const run = (runs[b.name] ?? []).find((r) => r.id === id);
    if (!run) throw new OpError("not_found", `no run ${id} for ${b.name}`);
    const prs = {};
    for (const n of run.nodes) {
      if (!n.pr) continue;
      const known = n.pr.repo === DEMO_REPO ? DEMO_PRS[n.pr.number] : undefined;
      prs[n.id] = { ...n.pr, state: known?.state ?? "unknown" };
    }
    return { prs };
  },
  "cli.title": (p) => {
    if (p.agent !== "claude" && p.agent !== "codex") throw new OpError("bad_request", "agent must be claude or codex");
    if (typeof p.session !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(p.session))
      throw new OpError("bad_request", "session must be the agent's session id");
    const got = cliTitles.get(`${p.agent}:${p.session}`);
    return got ? { ...got } : { title: "", model: "" };
  },
  "runs.node_session": (p) => nodeSessionOp(p),
  "term_queue.list": () => ({ items: [] }),
  "runs.get": (p) => {
    const id = needStr(p, "run");
    const cli = cliRuns.find((r) => r.id === id);
    if (cli) return { run: cli, handoffs: {} };
    const b = needBot(p);
    const run = (runs[b.name] ?? []).find((r) => r.id === id);
    if (!run) throw new OpError("not_found", `no run ${id} for ${b.name}`);
    return { run, handoffs: HANDOFFS[id] ?? {} };
  },
  "routines.list": (p) => ({
    routines: (ROUTINE_SEED[needBot(p).name] ?? []).map((r) => ({
      id: r.id,
      name: r.name,
      schedule: r.schedule,
      next_run_at: now() + r.next,
      last_run_at: now() + r.last,
      last_status: r.status,
      enabled: r.enabled,
    })),
  }),
  // ---- automations: read from every bot's jobs.json; changes only through the bot's cron.manage
  "automations.list": () => ({ automations: automations.map(automationRow) }),
  "automations.proof": () => {
    if (automationsProof) return structuredClone(automationsProof);
    const byBot = new Map();
    for (const a of automations) {
      if (!byBot.has(a.bot)) byBot.set(a.bot, []);
      const health = a.paused
        ? "paused"
        : a.watch?.state === "not_readable" || (a.status && !["ok", "success", "done", "completed", "delivered"].includes(String(a.status).toLowerCase()))
          ? "needs_action"
          : a.last
            ? "healthy_quiet"
            : "never_ran";
      byBot.get(a.bot).push({
        id: a.id,
        name: a.name,
        enabled: !a.paused,
        schedule: a.schedule,
        deliver: a.deliver ?? "local",
        monitor_script: a.script ?? "",
        health_state: health,
        execution_state: a.status ?? "never_ran",
        delivery_state: a.last ? "delivered" : "none",
        last_status: a.status ?? "",
        last_run_at: a.last ? new Date((now() + a.last) * 1000).toISOString() : "",
        next_run_at: a.next ? new Date((now() + a.next) * 1000).toISOString() : "",
        failure_streak: health === "needs_action" ? 1 : 0,
        last_error: a.error ?? "",
        last_delivery_error: "",
        paused_at: a.paused ? new Date((now() - 60) * 1000).toISOString() : "",
        paused_reason: "",
        retry_pending: null,
        monitor_signal: a.watch?.state === "not_readable" ? { kind: "unreadable", reason: a.watch?.reason?.code ?? "not_readable", silent_green: false } : null,
        executions: a.last
          ? [
              {
                id: `exec_${a.id}`,
                status: a.status ?? "ok",
                started_at: new Date((now() + a.last) * 1000).toISOString(),
                delivery_outcome: "delivered",
                error: a.error ?? undefined,
              },
            ]
          : [],
        incidents: [],
      });
    }
    const profiles = [...byBot.entries()].map(([profile, jobs]) => ({
      profile,
      state: "ok",
      error: "",
      deliveries_present: true,
      deliveries_queue: { pending: 0, delivering: 0, failed: 0, unknown: 0 },
      jobs,
    }));
    const allJobs = profiles.flatMap((p) => p.jobs);
    return {
      omh: "ok",
      proof: {
        schema_version: "omh_cron_proof/v1",
        state: "ok",
        generated_at: new Date(now() * 1000).toISOString(),
        truncated: false,
        proof_boundary: {
          read_only: true,
          local_ledger_only: true,
          missing_row_meaning: "no_recorded_execution",
          execution_separate_from_delivery: true,
        },
        counts: {
          profiles: profiles.length,
          jobs: allJobs.length,
          healthy_quiet: allJobs.filter((j) => j.health_state === "healthy_quiet").length,
          retrying_transient: allJobs.filter((j) => j.health_state === "retrying_transient").length,
          needs_action: allJobs.filter((j) => j.health_state === "needs_action").length,
          paused: allJobs.filter((j) => j.health_state === "paused").length,
          never_ran: allJobs.filter((j) => j.health_state === "never_ran").length,
          unreadable: 0,
          open_incidents: 0,
          pending_deliveries: 0,
        },
        profiles,
      },
    };
  },
  "automations.add": (p) => {
    const b = needWritable(p);
    for (const [k, n] of [["name", 120], ["schedule", 200], ["prompt", 8000]])
      if (typeof p[k] !== "string" || !p[k].trim() || p[k].length > n) throw new OpError("bad_request", `${k} must be text (up to ${n} characters)`);
    if (p.deliver !== undefined && p.deliver !== `bot-chat:${b.name}`) throw new OpError("bad_request", "deliver is the bot's own chat or left out");
    // what Hermes' own schedule parser answers for text it cannot read
    if (!/^(every \d+\s*[mhd]|\d+[mhd]|once at .+|(\S+\s+){4}\S+|every (day|weekday|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b.*|daily.*|weekly.*)$/i.test(p.schedule.trim()))
      throw new OpError("cron_refused", `Invalid schedule '${p.schedule.trim()}'. Use: 30m, every 2h, 0 9 * * *, or once at 2026-12-01 09:00`);
    const id = crypto.randomBytes(6).toString("hex");
    automations.push({ bot: b.name, id, name: p.name.trim(), schedule: p.schedule.trim(), next: 3600, last: null, status: null,
      prompt: p.prompt.trim(), deliver: p.deliver ?? "local", created: now() - BOOT, repeat: { times: null, completed: 0 } });
    setTimeout(() => broadcast({ event: "routines.update", bot: b.name }), 0);
    return { job: id, name: p.name.trim() };
  },
  "automations.pause": (p) => jobAction(p, (j) => { j.paused = true; }),
  "automations.resume": (p) => jobAction(p, (j) => { j.paused = false; if (j.next === null) j.next = 3 * 24 * 3600; }),
  "automations.remove": (p) => jobAction(p, (j) => { automations = automations.filter((x) => x !== j); }),
  // ---- plugins: the catalog is a file read; everything else is the bot's plugins.manage
  "plugins.list": (p) => {
    const { ms, code, line } = pluginsListMode;
    const answer = () => {
      const b = needWritable(p);
      if (code) throw new OpError(code, line || `${b.name}: plugins.list failed`);
      return { plugins: structuredClone(plugins[b.name] ?? []) };
    };
    if (!ms) return answer();
    // a slow answer still answers with the bridge's code when it fails, as the real bridge does
    return new Promise((res) => setTimeout(res, ms)).then(answer);
  },
  "plugins.catalog": (p) => {
    needBot(p);
    if (catalogFail > 0) {
      catalogFail -= 1;
      throw new OpError("unavailable", "the catalog cache could not be read");
    }
    const q = typeof p.query === "string" ? p.query.trim().toLowerCase() : "";
    const category = p.category || "";
    if ((p.query !== undefined && typeof p.query !== "string") || (category && !CATALOG_CATEGORIES.includes(category)))
      throw new OpError("bad_request", "query is text, category one of the catalog's");
    const hits = CATALOG_SEED.filter((e) => (!category || e.category === category) &&
      (!q || e.name.toLowerCase().includes(q) || e.title.toLowerCase().includes(q) || e.description.toLowerCase().includes(q)))
      .sort((a, b) => (TIER_RANK[a.tier] ?? 3) - (TIER_RANK[b.tier] ?? 3) || a.name.localeCompare(b.name));
    const categories = Object.fromEntries(CATALOG_CATEGORIES.map((c) => [c, CATALOG_SEED.filter((e) => e.category === c).length]));
    return { total: CATALOG_SEED.length, matched: hits.length, entries: structuredClone(hits), categories, generated_at: new Date(BOOT * 1000).toISOString() };
  },
  "plugins.inspect": (p) => {
    const b = needBot(p);
    const entry = catalogEntry(p);
    needWritable(p);
    const sha = crypto.createHash("sha1").update(entry.name).digest("hex").slice(0, 12);
    inspected.set(`${b.name}:${entry.name}`, sha);
    return { entry: structuredClone(entry), sha, agent: true, desktop: entry.category === "desktop",
      warnings: entry.tier === "community" ? ["Community plugin: reviewed for the catalog, not maintained by Nous Research."] : [] };
  },
  "plugins.install": (p) => {
    const b = needBot(p);
    const entry = catalogEntry(p);
    if (typeof p.inspected_sha !== "string" || !/^[0-9a-f]{7,64}$/.test(p.inspected_sha)) throw new OpError("bad_request", "install needs the sha its inspect returned");
    needWritable(p);
    const list = plugins[b.name] ?? (plugins[b.name] = []);
    // Hermes' refusals carry a reason, never a message the client has to read
    if (list.some((x) => x.name === entry.name)) throw new OpError("exists", "exists");
    if (entry.name === "brownout" || inspected.get(`${b.name}:${entry.name}`) !== p.inspected_sha) throw new OpError("source_moved", "source_moved");
    inspected.delete(`${b.name}:${entry.name}`);
    list.push({ name: entry.name, key: entry.name, title: entry.title === entry.name ? "" : entry.title, version: entry.version, source: "user",
      enabled: entry.requires_env.length === 0, tier: entry.tier, category: entry.category, catalog_name: entry.name, tools: entry.tools.length,
      hooks: entry.hooks.length, update_available: false, needs_env: [...entry.requires_env] });
    const load = pluginLoadNext ?? "live";
    pluginLoadNext = null;
    return { name: entry.name, enabled: entry.requires_env.length === 0, restart_required: load !== "live", load, restart_bot: "default",
      warnings: [], missing_env: [...entry.requires_env] };
  },
  "plugins.toggle": (p) => {
    const row = pluginOf(p, "key");
    if (typeof p.enable !== "boolean") throw new OpError("bad_request", "enable is true or false");
    row.enabled = p.enable;
    return { name: row.key, restart_required: false };
  },
  "plugins.update": (p) => {
    const row = pluginOf(p, "name");
    const unchanged = !row.update_available;
    row.update_available = false;
    return { name: row.name, unchanged, restart_required: !unchanged };
  },
  "plugins.remove": (p) => {
    const row = pluginOf(p, "name");
    if (row.source === "bundled") throw new OpError("gateway_error", "bundled plugins cannot be removed");
    plugins[p.bot] = plugins[p.bot].filter((x) => x !== row);
    return { name: row.name };
  },
  "bots.ready": (p) => {
    const b = needBot(p);
    if (p.provider !== undefined && !(typeof p.provider === "string" && /^[a-z0-9][a-z0-9_-]{0,40}$/.test(p.provider))) throw new OpError("bad_request", "provider must be a Hermes provider id");
    if (!notReady.has(b.name)) return { ok: true, provider: models[b.name].provider, model: models[b.name].model, error: "" };
    const signed = notReady.get(b.name);
    // the strict check for the provider the person signed in to passes; the bot's own check passes once its chat
    // runs on that provider (chat.set_model), as with `hermes auth add anthropic` and no model in config
    if (p.provider) return signed === p.provider ? { ok: true, provider: p.provider, model: "z-ai/glm-5.3", error: "" } : { ok: false, provider: "", model: "", error: `No usable credentials found for ${p.provider}.` };
    if (signed && models[b.name].provider === signed) return { ok: true, provider: signed, model: models[b.name].model, error: "" };
    return { ok: false, provider: "", model: "", error: NOT_CONNECTED };
  },
  "models.options": (p) => {
    const b = needBot(p);
    const signed = notReady.get(b.name);
    const levels = routeLevels(b.name, models[b.name]);
    if (signed && SIGN_IN_MODELS[signed]) {
      return { providers: withIds([...PROVIDERS, SIGN_IN_MODELS[signed]]), current: current(b.name), reasoning_levels: levels };
    }
    // a Hermes installed a minute ago with no account lists no provider at all (measured on Hermes 0.23.2)
    if (providerFixture === "empty") return { providers: [], current: current(b.name), reasoning_levels: levels };
    if (providerFixture === "long") {
      return { providers: withIds(PROVIDERS_LONG.providers), current: { ...current(b.name), ...PROVIDERS_LONG.current }, reasoning_levels: levels };
    }
    return { providers: withIds(providersOf(b.name)), current: current(b.name), reasoning_levels: levels };
  },
  "chat.set_model": (p) => {
    const b = needBot(p);
    if (p.restore_default === true) {
      if (p.session !== undefined) {
        const f = needFolder(p, b);
        delete f.model;
        return { ...threadModel(b.name, f), restore: "inherited" };
      }
      models[b.name] = profileModel(b.name);
      return { ...current(b.name), reasoning_levels: routeLevels(b.name, models[b.name]), restore: "inherited" };
    }
    if (p.session !== undefined) {
      const f = needFolder(p, b); // a folder chat's model changes for that chat only
      if (f.thread) {
        // a thread's own model and level: kept on the thread, so the bot's main chat and its other threads stay
        if (p.model === undefined && p.reasoning === undefined) throw new OpError("bad_request", "need model or reasoning");
        if (p.model !== undefined && (typeof p.model !== "string" || !p.model.trim())) throw new OpError("bad_request", "model must be a non-empty string");
        if (p.provider !== undefined && p.model === undefined) throw new OpError("bad_request", "provider needs a model");
        if (p.provider !== undefined && !providersOf(b.name).some((x) => x.slug === p.provider)) throw new OpError("bad_request", `unknown provider ${p.provider}`);
        if (p.reasoning !== undefined && !REASONING_LEVELS.includes(p.reasoning)) throw new OpError("bad_request", `unknown reasoning level ${p.reasoning}`);
        const was = f.model ?? profileModel(b.name);
        f.model = { model: p.model ?? was.model, provider: p.provider ?? was.provider, reasoning: p.reasoning ?? was.reasoning };
        return threadModel(b.name, f);
      }
      if (typeof p.model !== "string") throw new OpError("bad_request", "need model");
      return { model: p.model, provider: p.provider ?? models[b.name].provider, reasoning: models[b.name].reasoning };
    }
    const cur = models[b.name];
    if (p.provider !== undefined && !providersOf(b.name).some((x) => x.slug === p.provider) && !(notReady.get(b.name) === p.provider && SIGN_IN_MODELS[p.provider])) throw new OpError("bad_request", `unknown provider ${p.provider}`);
    if (p.reasoning !== undefined && !REASONING_LEVELS.includes(p.reasoning)) throw new OpError("bad_request", `unknown reasoning level ${p.reasoning}`);
    if (p.model !== undefined && typeof p.model !== "string") throw new OpError("bad_request", "model must be a string");
    profiles[b.name] ??= cur; // the main chat's pick is its session's: the profile keeps the model it had
    models[b.name] = {
      model: p.model ?? cur.model,
      provider: p.provider ?? cur.provider,
      reasoning: p.reasoning ?? cur.reasoning,
    };
    // the levels of the route the chat now runs on, so the picker shows a switched model's at once
    return { ...current(b.name), reasoning_levels: routeLevels(b.name, models[b.name]) };
  },
  "usage.read": () => {
    const data = USAGE[usageFixture]();
    return Array.isArray(data) ? { providers: data } : data;
  },
  "term.git_stamps": (p) => {
    if (!Array.isArray(p.folders) || p.folders.length > 32) throw new OpError("bad_request", "folders");
    return { stamps: Object.fromEntries(p.folders.map((f) => [f, gitFolders[f]?.stamp ?? null])) };
  },
  "term.git_status": (p) => ({ state: gitFolders[needStr(p, "folder")]?.state ?? null }),
  "accounts.list": () => accountsList(),
  "accounts.pool": (p) => poolRead(p),
  "mock.pool": (p) => {
    if (typeof p.bot !== "string") throw new OpError("bad_request", "bot");
    if (p.read) poolOver[p.bot] = p.read;
    else delete poolOver[p.bot];
    return {};
  },
  "accounts.add": (p) => {
    if (!ACCT_CLIS.includes(p.cli)) throw new OpError("bad_request", "unknown cli");
    const label = String(p.label ?? "").trim().slice(0, 40);
    const list = acct[p.cli];
    let id = label.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[-.]+|[-.]+$/g, "");
    if (!id || id === "default") {
      let n = 2;
      while (list.some((a) => a.id === `account-${n}`)) n += 1;
      id = `account-${n}`;
    }
    if (list.some((a) => a.id === id)) throw new OpError("exists", `an account named ${id} already exists`);
    list.push({ id, label, logged_in: false });
    acct[p.cli] = [list[0], ...list.slice(1).sort((a, b) => a.id.localeCompare(b.id))];
    acctUpdate();
    return { id, dir: `/mock/.omher/accounts/${p.cli}/${id}` };
  },
  "accounts.set_active": (p) => {
    acctFind(p);
    acctActive[p.cli] = p.account;
    acctUpdate(p.auto === true);
    return {};
  },
  "accounts.label": (p) => {
    const a = acctFind(p);
    const label = String(p.label ?? "").trim().slice(0, 40);
    if (a.id === "default") acctLabels[p.cli] = label;
    else a.label = label;
    acctUpdate();
    return {};
  },
  "accounts.remove": (p) => {
    const a = acctFind(p);
    if (a.id === "default") throw new OpError("bad_request", "bad account id");
    acct[p.cli] = acct[p.cli].filter((x) => x !== a);
    if (acctActive[p.cli] === a.id) acctActive[p.cli] = "default";
    acctUpdate();
    return {};
  },
  "accounts.discard": (p) => {
    const a = acctFind(p);
    if (a.id === "default") throw new OpError("bad_request", "bad account id");
    if (a.logged_in) throw new OpError("signed_in", "this account is signed in; remove it from its menu");
    acct[p.cli] = acct[p.cli].filter((x) => x !== a);
    acctUpdate();
    return {};
  },
  // ---- test control (not part of the protocol)
  // a bot whose gateway runs without oh-my-hermes' tools yet (installed while it ran): its omh row, enabled, 0 live
  "mock.omhUnloaded": (p) => {
    const b = needBot(p);
    const omh = PLUGIN_SEED.find((x) => x.name === "omh");
    plugins[b.name] = [...(plugins[b.name] ?? []).filter((x) => x.name !== "omh"), { ...structuredClone(omh), live_tools: 0 }];
    return {};
  },
  "mock.templates": (p) => {
    templatesOmh = needStr(p, "omh");
    return {};
  },
  "mock.automationsProof": (p) => {
    automationsProof = p.read ?? null;
    return {};
  },
  "mock.deleteNext": (p) => {
    deleteNext = needStr(p, "line");
    return {};
  },
  "mock.deleteGateway": (p) => {
    if (p.on === false) deleteGateway.delete(needStr(p, "bot"));
    else deleteGateway.add(needStr(p, "bot"));
    return {};
  },
  "mock.createNext": (p) => {
    createNext = { line: needStr(p, "line"), unconfirmed: p.unconfirmed === true, incomplete: p.incomplete === true, omh_off: p.omh_off === true };
    return {};
  },
  "mock.skills": (p) => {
    skillsLater = { add: Array.isArray(p.add) ? p.add : [], after: Number(p.after) || 0 };
    return {};
  },
  "mock.git": (p) => {
    // `folders`: folder -> its state (null: a read that fails); `drop`: folders no longer in a repository
    let n = 0;
    for (const [f, state] of Object.entries(p.folders ?? {})) gitFolders[f] = { stamp: `s${Date.now()}-${n++}`, state };
    for (const f of p.drop ?? []) delete gitFolders[f];
    return {};
  },
  "mock.usage": (p) => {
    if (!(p.fixture in USAGE)) throw new OpError("bad_request", "unknown usage fixture");
    usageFixture = p.fixture;
    return {};
  },
  // a bot whose profile runs openai-codex on the codex app-server runtime, on a model whose ladder reaches max: its
  // route sends `ultra` (codex's own harness mode), so the picker offers it there
  "mock.codex": (p) => {
    const b = needBot(p);
    codexRuntime.add(b.name);
    delete profiles[b.name]; // the profile's own config: its threads start on it
    models[b.name] = { model: "gpt-6-sol", provider: "openai-codex", reasoning: p.reasoning ?? "ultra" };
    return current(b.name);
  },
  "mock.providers": (p) => {
    if (!["default", "long", "empty"].includes(p.fixture)) throw new OpError("bad_request", "unknown providers fixture");
    providerFixture = p.fixture;
    return {};
  },
  "mock.accounts": (p) => {
    const cli = typeof p.cli === "string" ? p.cli : "codex";
    if (typeof p.limit === "string") acctLimited[`${cli}:${p.limit}`] = now() + 2 * 3600;
    // usage {id, windows: [{label, used_percent?, resets_in_min?}]}: that account's own usage record
    if (p.usage && typeof p.usage === "object") {
      const windows = (p.usage.windows ?? []).map((w) => ({
        label: w.label,
        ...(typeof w.used_percent === "number" ? { used_percent: w.used_percent } : {}),
        ...(typeof w.resets_in_min === "number" ? { resets_at: now() + w.resets_in_min * MIN } : {}),
      }));
      acctUsage[`${cli}:${p.usage.id}`] = { id: cli, state: "ok", source_mtime: now() - 60, windows };
    }
    if (p.signed_in && typeof p.signed_in === "object") {
      const a = acct[cli]?.find((x) => x.id === p.signed_in.id);
      if (a) Object.assign(a, { logged_in: true, email: p.signed_in.email ?? "" });
    }
    broadcast({ event: "accounts.update", bot: "" });
    return {};
  },
  "mock.botMade": (p) => {
    const b = needBot(p);
    if (p.kind === "routine") {
      const j = { ...structuredClone(BOT_MADE_JOB), bot: b.name, created: now() - BOOT, deliver: `bot-chat:${b.name}` };
      automations = automations.filter((x) => x.id !== j.id);
      automations.push(j);
      const row = automationRow(j);
      broadcast({ event: "routines.update", bot: b.name });
      broadcast({ event: "routine.added", bot: b.name, routine_id: j.id, name: j.name, schedule: j.schedule, next_run_at: row.next_run_at,
        deliver: j.deliver, origin: null, ts: now() });
      return { id: j.id };
    }
    if (p.kind === "plugin") {
      const entry = CATALOG_SEED.find((e) => e.name === "babysit");
      const list = plugins[b.name] ?? (plugins[b.name] = []);
      if (!list.some((x) => x.name === entry.name))
        list.push({ name: entry.name, key: entry.name, title: "", version: entry.version, source: "user", enabled: true, tier: entry.tier,
          category: entry.category, catalog_name: entry.name, tools: entry.tools.length, hooks: entry.hooks.length, update_available: false, needs_env: [] });
      broadcast({ event: "plugin.added", bot: b.name, name: entry.name, title: entry.title, tools: entry.tools.length, hooks: entry.hooks.length, ts: now() });
      broadcast({ event: "plugins.update", bot: b.name });
      return { name: entry.name };
    }
    throw new OpError("bad_request", "kind is routine or plugin");
  },
  // Hermes' own restart of one bot (the real bridge runs `hermes -p <bot> gateway restart`); the mock answers what
  // mock.restart set, then "attaches again" after a short while (bot.restarted)
  // which gateway process serves a bot: OMH TUI runs its own (standalone, as on the owner's Mac); the host gateway
  // (default) serves the others
  "bots.restart_scope": (p) => {
    const b = needBotAny(p);
    const gw = gatewayOf(b.name);
    return { gateway: gw, bots: gatewayBots(gw).map((x) => ({ name: x.name, display_name: x.display_name })) };
  },
  "bots.restart": (p) => {
    if (needBotAny(p).host) throw remoteRefusal(needBotAny(p), "bots.restart");
    const b = needBotAny(p);
    const interrupt = p.interrupt === true;
    const gw = gatewayOf(b.name);
    if (interrupt && !restartRefused.has(gw)) throw new OpError("bad_request", "Restart anyway follows a refusal for live work");
    const next = restartNext.get(b.name) ?? { outcome: "ok" };
    restartRefused.delete(gw);
    if (next.outcome === "refused" && !interrupt) {
      restartRefused.add(gw);
      // the real bridge reads Hermes' unit lines into these plain parts (work_unit): no ids, pids or brackets
      return { outcome: "refused", work: next.work ?? [{ kind: "chat", name: null, secs: 180, bot: b.name }] };
    }
    restartNext.delete(b.name);
    if (next.outcome === "failed") return { outcome: "failed", line: next.line ?? "Gateway service restart failed." };
    const takes = gatewayBots(gatewayOf(b.name));
    const back = () => {
      for (const x of takes) {
        x.status = "online";
        x.running = false;
        broadcast({ event: "bot.status", bot: x.name, status: "online", running: false });
        broadcast({ event: "bot.restarted", bot: x.name, ok: true });
      }
    };
    // "slow" holds the restarting state until the test calls mock.restartDone
    if (next.outcome === "slow") restartNext.set(b.name, { outcome: "held", back });
    else {
      const h = setTimeout(() => {
        restartTimers.delete(h);
        back();
      }, 600);
      restartTimers.add(h);
    }
    return { outcome: "ok", bots: takes.map((x) => x.name) };
  },
  "plugins.reload": (p) => {
    const b = needBot(p);
    const load = pluginLoadNext ?? "live";
    pluginLoadNext = null;
    if (load === "failed") return { load: "failed", line: `${b.display_name}'s Hermes did not answer.` };
    return { load: load === "reload" ? "live" : load, missing: load === "restart" ? ["numpy"] : [], restart_bot: "default" };
  },
  "mock.restart": (p) => {
    needStr(p, "bot");
    restartNext.set(p.bot, { outcome: p.outcome, work: p.work, line: p.line });
    return {};
  },
  "mock.threadOpen": (p) => {
    threadOpenDelay = Number(p.delay_ms) || 0;
    return {};
  },
  "mock.threadCreate": (p) => {
    threadCreateRule = p.delay_ms || p.line ? { delay_ms: p.delay_ms, line: p.line } : null;
    return {};
  },
  "mock.restartDone": (p) => {
    const held = restartNext.get(needStr(p, "bot"));
    if (held?.back) {
      restartNext.delete(p.bot);
      held.back();
    }
    return {};
  },
  "mock.pluginLoad": (p) => {
    pluginLoadNext = p.load ?? null;
    return {};
  },
  "mock.shipFail": (p) => {
    shipFail = p.step ?? null;
    return {};
  },
  "mock.shipped": () => ({ shipped: Object.fromEntries(shipped) }),
  "mock.treeGone": (p) => {
    goneTrees.set(needStr(p, "path"), p.code === "unavailable" ? "unavailable" : "not_found");
    return {};
  },
  "mock.botStatus": (p) => {
    const b = bots[needStr(p, "bot")];
    if (!b) throw new OpError("unknown_bot", p.bot);
    b.status = p.status;
    broadcast({ event: "bot.status", bot: b.name, status: p.status, running: false });
    return {};
  },
  "mock.offline": (p) => {
    needStr(p, "bot");
    if (p.on === false) offlineWrites.delete(p.bot);
    else offlineWrites.add(p.bot);
    return {};
  },
  "mock.manual": (p) => {
    needStr(p, "bot");
    if (p.on === false) manual.delete(p.bot);
    else manual.add(p.bot);
    return {};
  },
  // Hermes' prompt.resolve_unknown on the chat's lost turns: never re-run; the messages queued behind them then run
  "chat.discard": (p) => {
    const b = needBot(p);
    if (p.session !== undefined) needFolder(p, b);
    const key = p.session !== undefined ? folderTurnKey(b.name, p.session) : b.name;
    const n = lostTurns.get(key)?.length ?? 0;
    lostTurns.delete(key);
    const q = lostQueue.get(key) ?? [];
    lostQueue.delete(key);
    const f = p.session !== undefined ? folders.get(p.session) : null;
    // a thread keeps its rows; a plain folder chat has none here, so it gets a list (its rows are never dropped)
    if (f && !threadHistory.has(p.session)) threadHistory.set(p.session, []);
    const rows = f ? threadHistory.get(p.session) : history[b.name];
    for (const { text, ts } of q) rows.push({ id: nextId("u"), role: "user", text, ts });
    if (q.length) {
      queues[key] = [...q.slice(1).map((x) => x.text), ...(queues[key] ?? [])];
      setTimeout(() => (f ? startTurn(key, q[0].text, f) : startTurn(key, q[0].text)), 0);
    }
    return { discarded: n };
  },
  // the bot's main chat comes back with a turn Hermes lost mid-stream (its gateway was killed): `text` was that turn
  // (`session`: a thread of the bot instead of its main chat)
  "mock.lostTurn": (p) => {
    const b = needBot(p);
    const text = needStr(p, "text");
    if (p.session !== undefined) {
      needFolder(p, b);
      threadHistory.get(p.session)?.push({ id: nextId("u"), role: "user", text, ts: now() });
      lostTurns.set(folderTurnKey(b.name, p.session), [{ id: nextId("adm"), text }]);
      return {};
    }
    history[b.name].push({ id: nextId("u"), role: "user", text, ts: now() });
    lostTurns.set(b.name, [{ id: nextId("adm"), text }]);
    return {};
  },
  "mock.steerMode": (p) => {
    const b = needBot(p);
    steerMode.set(b.name, p.mode === "reject" ? "reject" : "accept");
    return {};
  },
  "mock.endTurn": (p) => {
    const b = needBot(p);
    endTurn(b.name, typeof p.outcome === "string" ? p.outcome : "done");
    return {};
  },
  "mock.steers": () => ({ steers: steers.map((x) => ({ ...x })) }),
  "mock.commands": () => ({ commands: commands.map((x) => ({ ...x })) }),
  "mock.ready": (p) => {
    const b = needBotAny(p);
    if (p.ok) notReady.delete(b.name);
    else notReady.set(b.name, typeof p.signIn === "string" ? p.signIn : "");
    return {};
  },
  "mock.noSkills": (p) => {
    noSkills.add(needStr(p, "bot"));
    return {};
  },
  "mock.cliTitle": (p) => {
    cliTitles.set(`${p.agent}:${p.session}`, {
      title: String(p.title ?? ""),
      model: typeof p.model === "string" ? p.model : "",
      ...(typeof p.started === "number" ? { started: p.started } : {}),
    });
    return {};
  },
  "mock.calls": () => ({ calls: calls.map((c) => ({ ...c })) }),
  // the open asks as the bridge would show them again, saved picks and revisions included
  "mock.asked": (p) => ({ asks: [...asked.values()].filter((e) => e.bot === p.bot && pending.has(e.request_id)).map((e) => ({ ...e })) }),
  "mock.submits": () => ({ submits: submits.map((x) => ({ ...x })) }),
  "mock.emit": (p) => {
    if (!Array.isArray(p.events)) throw new OpError("bad_request", "events must be an array");
    for (const ev of p.events) {
      // `held`: an approval sent this way can be answered like any other
      if (p.held && ev.event === "approval.request") pending.set(ev.request_id, { bot: ev.bot, kind: "approval", jobs: ev.jobs, held: true });
      broadcast(ev);
    }
    return { count: p.events.length };
  },
  // mock.sessionRun: the MockHost Claude session's own record appears (as the agent writes it during "/subagents")
  "mock.shellRun": (p) => {
    const sid = needStr(p, "session");
    const t = now() - 300;
    const node = (id, label, started, ended, summary) => ({
      id, label, deps: [], layer: 0, state: ended === undefined ? "running" : "done", model: "claude-fable-5-2", executor: "claude",
      lane: "general-purpose", started, attempts: [{ n: 1, outcome: ended === undefined ? "open" : "completed", started, ...(ended === undefined ? {} : { ended }) }],
      ...(ended === undefined ? {} : { summary, ended }),
    });
    const running = p.running === true;
    const nodes = [node("sa-1", "Map the API routes", t + 20, t + 140, "12 routes"), node("sa-2", "Check the tests", t + 30, running ? undefined : t + 200, "all pass")];
    cliRuns = [
      ...cliRuns.filter((r) => r.id !== `claude:${sid}`),
      { id: `claude:${sid}`, kind: "claude-task", agent: "claude", owner: { type: "session", id: sid }, title: String(p.title ?? "Claude Code session"),
        cwd: needStr(p, "cwd"), state: running ? "running" : "done", started: t, updated: running ? now() : t + 200, ...(running ? {} : { ended: t + 200 }), nodes },
    ];
    return { ok: true };
  },
  "mock.sessionRun": (p) => {
    const ago = typeof p.ago === "number" ? p.ago : undefined;
    cliRuns = [...cliRuns.filter((r) => r.owner?.type !== "session"), p.agent === "omo" ? (p.batch ? omoBatchRun({ ago }) : omoSessionRun({ ago })) : sessionRun({ ago, hold: p.hold === true })];
    return { ok: true };
  },
  "mock.threads": (p) => {
    const b = needBot(p);
    const at = (t) => (typeof t.at === "number" ? t.at : now() - (Number(t.ago) || 0));
    if (!Array.isArray(p.threads)) throw new OpError("bad_request", "threads must be an array");
    const ids = [];
    for (const t of p.threads) {
      const thread = nextId("stored-th");
      folders.set(thread, { bot: b.name, cwd: t.cwd ?? "/home/me/work", open: true, thread: true, title: String(t.title ?? ""),
        // `at` (seconds since epoch) pins the time for a test that fixes the page's clock; else `ago` before now
        started: at(t), archived: false, key: null,
        // a restored row the bridge lists before it attaches the thread: `listedCwd` (often "") until thread.open
        ...(typeof t.listedCwd === "string" ? { listedCwd: t.listedCwd } : {}),
        ...(typeof t.bg_waiting === "number" && t.bg_waiting > 0 ? { bg_waiting: t.bg_waiting } : {}) });
      threadHistory.set(thread, (t.messages ?? []).map(([role, text, stamp], i) => ({
        id: `seed-${thread}-${i}`, role, text, ts: at(t) + i, ...(stamp ? { reply_stamp: stamp } : {}),
      })));
      ids.push(thread);
    }
    setTimeout(() => broadcast({ event: "thread.added", bot: b.name, thread: ids[0] ?? "", title: "" }), 0);
    return { threads: ids };
  },
  "mock.prs": (p) => {
    if (!p.prs || typeof p.prs !== "object") throw new OpError("bad_request", "prs must be an object");
    for (const [key, v] of Object.entries(p.prs)) prStates.set(key, v);
    return {};
  },
  "mock.threadAnswer": (p) => {
    const b = needBot(p);
    needThread(p, b);
    const text = needStr(p, "text");
    const id = nextId("a");
    threadHistory.get(p.thread)?.push({ id, role: "assistant", text, ts: now() });
    const key = folderTurnKey(b.name, p.thread);
    ev(key, "turn.start", {});
    ev(key, "message", { id, text });
    ev(key, "turn.end", { outcome: "done" });
    return { id };
  },
  "mock.answer": (p) => {
    const b = needBot(p);
    (answers[b.name] ??= []).push(needStr(p, "text"));
    return {};
  },
  "mock.appsNoCatalog": () => {
    appCatalog = false;
    return {};
  },
  "mock.appsHidden": (p) => {
    appsHidden = Number(p.n) || 0;
    return {};
  },
  "mock.apps": (p) => {
    const b = needBotAny(p);
    if (p.row) appRows.set(`${b.name}:${p.name}`, p.row);
    if (p.state) appState.set(`${b.name}:${p.name}`, String(p.state));
    else appState.delete(`${b.name}:${p.name}`);
    return {};
  },
  "mock.appsHold": (p) => {
    const b = needBotAny(p);
    let release;
    const gate = new Promise((r) => (release = r));
    appsHold.set(b.name, { arrived: false, gate, release });
    return {};
  },
  "mock.appsRelease": (p) => {
    const b = needBotAny(p);
    const hold = appsHold.get(b.name);
    appsHold.delete(b.name);
    hold?.release();
    return { arrived: !!hold?.arrived };
  },
  "mock.mediaNamed": (p) => {
    const b = needBot(p);
    mediaNamed.add(`${b.name}\u0000${needStr(p, "path")}`);
    return { ok: true };
  },
  "mock.mediaFail": (p) => {
    mediaFail = Number(p.n) || 0;
    return {};
  },
  "mock.catalogFail": (p) => {
    catalogFail = Number(p.n) || 0;
    return {};
  },
  "mock.pluginsList": (p) => {
    pluginsListMode = { ms: Number(p.ms) || 0, code: typeof p.code === "string" ? p.code : "", line: typeof p.line === "string" ? p.line : "" };
    return {};
  },
  "mock.appsDelay": (p) => {
    appsDelay[String(p.verb)] = Number(p.ms);
    return {};
  },
  "mock.voice": (p) => {
    if (p.info && typeof p.info === "object") Object.assign(voiceInfo, p.info);
    if (typeof p.transcript === "string") voiceTranscript = p.transcript;
    if (typeof p.provider === "string") voiceProvider = p.provider;
    if (p.next && typeof p.next === "object") voiceNext[String(p.next.op)] = { code: String(p.next.code), message: String(p.next.message) };
    if (typeof p.ms === "number") voiceMs = p.ms;
    if (typeof p.parts === "number") voiceParts = p.parts;
    if (Array.isArray(p.transcripts)) voiceQueue = p.transcripts.map(String);
    return { busyMax: voiceBusyMax };
  },
  "mock.computer": (p) => {
    if (p.status && typeof p.status === "object") Object.assign(computerState, p.status);
    if (p.bots && typeof p.bots === "object") for (const [k, v] of Object.entries(p.bots)) computerBots.set(k, String(v));
    if (p.next && typeof p.next === "object") computerNext[String(p.next.verb)] = { line: String(p.next.line), unknown: p.next.unknown === true };
    if (typeof p.ms === "number") computerMs = p.ms;
    if (typeof p.busy === "number") computerBusy = p.busy;
    return {};
  },
  // mock.limit {bot, seconds, old?, fail?}: a bot's waiting time as its config holds it, and what Hermes refuses the next set with
  "mock.limit": (p) => {
    limits.set(needBotAny(p).name, { seconds: p.seconds, old: p.old === true, fail: p.fail });
    return {};
  },
  // mock.fallback {bot, chain?, editable?, fail?}: a bot's backup models as its config holds them (an entry may carry
  // `custom: true`), whether omher may rewrite them, and the line Hermes refuses the next set with ("" clears it)
  "mock.fallback": (p) => {
    const b = needBotAny(p);
    const now = fallbackOf(b);
    fallbacks.set(b.name, {
      chain: Array.isArray(p.chain) ? structuredClone(p.chain) : now.chain,
      editable: typeof p.editable === "boolean" ? p.editable : now.editable,
      fail: typeof p.fail === "string" ? p.fail : now.fail,
    });
    return {};
  },
  "mock.appsNext": (p) => {
    appsNext[String(p.verb)] = { line: String(p.line) };
    return {};
  },
  "mock.cloud": (p) => {
    cloudState = {
      supported: p.supported !== false,
      line: typeof p.line === "string" ? p.line : "",
      portal_base_url: typeof p.portal_base_url === "string" ? p.portal_base_url : "https://cloud.nousresearch.com",
      self_machine_id: typeof p.self_machine_id === "string" ? p.self_machine_id : null,
      accounts: Array.isArray(p.accounts) ? structuredClone(p.accounts) : [],
    };
    return {};
  },
  "mock.vault": (p) => {
    vaults[p.bot] = { ...vaultOf(p.bot), ...structuredClone(p.set) };
    return {};
  },
  "mock.connections": (p) => {
    connections = structuredClone(p.bots ?? null);
    return {};
  },
  "mock.mcp": (p) => {
    mcpLiveState = {
      supported: p.supported !== false,
      servers: p.servers && typeof p.servers === "object" ? structuredClone(p.servers) : {},
      probes: p.probes && typeof p.probes === "object" ? structuredClone(p.probes) : {},
      hidden: Number(p.hidden) || 0, // a plugin's servers with a name omher cannot use
    };
    return {};
  },
  "mock.roomSeed": (p) => {
    // Only the rows the bridge can answer (bridge/tests/fixtures/room_pending_actions.json): an approval, or a retry
    // row, which has no words of its own.
    for (const a of Array.isArray(p.pending_actions) ? p.pending_actions : []) {
      const words = a.request_id || a.command || a.description || a.reason;
      if (a.kind === "approval" ? !a.request_id : a.kind !== "retry" || words)
        throw new OpError("bad_request", `Hermes sends no such pending action: ${JSON.stringify(a)}`);
    }
    const rid = String(p.room_id ?? `room-${++idSeq}`);
    const members = (Array.isArray(p.members) ? p.members : ["kami", "friren"]).map((m) => ({
      member_id: String(m),
      profile: String(m),
      handle: String(m).toLowerCase(),
      display_name: bots[String(m)]?.display_name ?? String(m),
    }));
    mockRooms.set(rid, {
      room_id: rid,
      name: String(p.name ?? "Design Room"),
      revision: typeof p.revision === "number" ? p.revision : 1,
      ...(typeof p.updated_at === "number" ? { updated_at: p.updated_at } : {}),
      disbanded: false,
      driver_status: typeof p.driver_status === "string" ? p.driver_status : "idle",
      members,
      context: { purpose: "", notes: "", routing: "everyone", lead_member_id: "" },
      member_activity: Array.isArray(p.member_activity) ? structuredClone(p.member_activity) : [],
      pending_actions: Array.isArray(p.pending_actions) ? structuredClone(p.pending_actions) : [],
      events: Array.isArray(p.events) ? structuredClone(p.events) : [],
    });
    if (typeof p.can_edit_members === "boolean") mockRoomsCanEdit = p.can_edit_members;
    // origin: "omher" records the room as made by omher, "elsewhere" starts a record without it
    if (p.origin === "omher") (mockRoomsMade ??= new Set()).add(rid);
    else if (p.origin === "elsewhere") mockRoomsMade ??= new Set();
    return { room_id: rid };
  },
  "mock.delegation": (p) => {
    mockDelegation = {
      supported: p.supported !== false,
      paused: !!p.paused,
      max_spawn_depth: typeof p.max_spawn_depth === "number" ? p.max_spawn_depth : 2,
      max_concurrent_children: typeof p.max_concurrent_children === "number" ? p.max_concurrent_children : 3,
      active: Array.isArray(p.active) ? structuredClone(p.active) : [],
      roster: Array.isArray(p.roster) ? structuredClone(p.roster) : [],
    };
    return {};
  },
  "mock.linear": (p) => {
    const b = needBot(p);
    if (p.server) linearMcp.set(b.name, String(p.server));
    else linearMcp.delete(b.name);
    return {};
  },
  "mock.routes": (p) => {
    if (Array.isArray(p.routes)) routes = p.routes.map(ROUTE);
    routesState = typeof p.state === "string" ? p.state : "ok";
    routesWhy = typeof p.why === "string" ? p.why : "";
    routesBlocked = typeof p.blocked === "string" ? p.blocked : "";
    routesRev += 1;
    return {};
  },
  // someone else edits the route list after the page read it
  "mock.routesTouch": () => {
    routesRev += 1;
    return {};
  },
  "mock.routesNext": (p) => {
    routesNext = { line: String(p.line ?? "") };
    return {};
  },
  "mock.routesList": () => ({ routes: structuredClone(routes) }),
  "mock.platforms": (p) => {
    platformsRead = { available: p.available !== false, bots: { ...PLATFORMS_NONE(), ...(p.bots ?? {}) } };
    return {};
  },
  "mock.peerPlatforms": (p) => {
    const available = p.available !== false;
    peerPlatformsRead = { available, why: available ? "" : p.why === "offline" ? "offline" : "unread", bots: available ? (p.bots ?? {}) : {} };
    return {};
  },
  "mock.botPageFail": (p) => {
    const b = needBotAny(p);
    if (p.on) botPageFail.add(b.name);
    else botPageFail.delete(b.name);
    return {};
  },
  "mock.kanban": (p) => {
    if (typeof p.hermes === "string") kanbanHermes = p.hermes;
    return {};
  },
  "mock.board": (p) => {
    if (p.omh === "missing" || p.omh === "unavailable") boardRead = { omh: p.omh, board: null };
    else if (p.board && typeof p.board === "object") boardRead = { omh: "ok", board: structuredClone(p.board) };
    for (const [id, d] of Object.entries(p.items ?? {})) kanban[id] = { parents: [], children: [], summary: null, comments: [], events: [], ...structuredClone(d), id };
    return {};
  },
  "mock.nodeSession": (p) => {
    const ref = needStr(p, "ref");
    if (p.session == null) mockNodeSessions.delete(ref);
    else mockNodeSessions.set(ref, structuredClone(p.session));
    return {};
  },
  "mock.reset": () => {
    unmove();
    reset();
    registryMock = { mode: "ok", noIcon: [] };
    return {};
  },
  "mock.registry": (p) => {
    registryMock = { mode: ["ok", "stale", "fail"].includes(p.mode) ? p.mode : "ok", noIcon: Array.isArray(p.noIcon) ? p.noIcon.map(String) : [] };
    return {};
  },
  "mock.deviceLog": () => ({
    declarations: deviceDeclarations,
    responses: deviceResponses,
  }),
  "mock.deviceRequest": (p) => {
    const bot = needBot(p).name;
    const method = needStr(p, "method");
    const fields = { ...(p.fields ?? {}) };
    ev(bot, method, fields);
    return { ok: true };
  },
  "mock.move": (p) => {
    unmove();
    if (!p.on) return {};
    return new Promise((resolve) => {
      const next = http.createServer((req, res) => {
        res.writeHead(426, { "content-type": "text/plain" });
        res.end("omher mock bridge: WebSocket only\n");
      });
      next.on("upgrade", accept);
      next.listen(0, "127.0.0.1", () => {
        moved = next;
        // every connection to the old port drops, as when the bridge process dies; the one asking gets its answer first
        setTimeout(() => {
          for (const c of clients) if (c.localPort === PORT) c.destroy();
        }, 20);
        resolve({ port: next.address().port });
      });
    });
  },
  // a node of a run changes (a helper returned): its state, and the run's `updated`, as the next runs.list reads it
  "mock.runNode": (p) => {
    const run = (runs[needBot(p).name] ?? []).find((r) => r.id === needStr(p, "run"));
    if (!run) throw new OpError("not_found", "no such run");
    const node = run.nodes.find((n) => n.id === needStr(p, "node"));
    if (!node) throw new OpError("not_found", "no such node");
    node.state = needStr(p, "state");
    if (node.state !== "running" && node.state !== "waiting") node.ended = now();
    run.updated = now();
    return {};
  },
  // a whole run of a bot, as its next runs.list and runs.get read it (put first in its list, `updated` now): the Plans
  // panel's blob specs step one plan through its states this way
  "mock.runSet": (p) => {
    const b = needBot(p);
    const run = p.run;
    if (!run || typeof run.id !== "string" || !Array.isArray(run.nodes)) throw new OpError("bad_request", "run must be a run with an id and nodes");
    runs[b.name] = [{ ...structuredClone(run), updated: now() }, ...(runs[b.name] ?? []).filter((r) => r.id !== run.id)];
    return {};
  },
  "mock.demo": () => {
    seedDemo();
    return { run: DEMO_RUN };
  },
  // a bot whose main chat has no messages yet (first run)
  // termui: `n` extra local bots (bot01…), each with a short main chat, for the many-rows sidebar scroll test
  "mock.manyBots": (p) => {
    // `names`: these profile names instead of bot01..botNN (a real machine's scratch profiles: `h2h5-glm-omn`, ...)
    const given = Array.isArray(p.names) ? p.names.filter((x) => typeof x === "string" && PROFILE_NAME.test(x)).slice(0, 40) : null;
    const n = given ? given.length : Math.max(0, Math.min(40, Number(p.n) || 0));
    const names = [];
    for (let i = 1; i <= n; i++) {
      const name = given ? given[i - 1] : `bot${String(i).padStart(2, "0")}`;
      bots[name] = { ...BOT_SEED[1], name, display_name: given ? name : `Bot ${String(i).padStart(2, "0")}`, running: false };
      models[name] = { model: BOT_SEED[1].model, provider: BOT_SEED[1].provider, reasoning: "medium" };
      history[name] = [{ id: `seed-${name}-0`, role: "assistant", text: `Bot ${i} is ready.`, ts: now() - i * 60 }];
      names.push(name);
    }
    return { bots: names };
  },
  "mock.peerBots": (p) => {
    if (!Array.isArray(p.bots)) throw new OpError("bad_request", "bots must be an array");
    peerBots = p.bots.map((b) => ({ ...PEER_BOTS_SEED[0], ...b }));
    return {};
  },
  "mock.clearHistory": (p) => {
    history[needBot(p).name] = [];
    return {};
  },
  "mock.noBotChat": (p) => {
    noBotChat.add(needBot(p).name);
    return {};
  },
  "mock.watchRun": (p) => {
    const b = needBot(p);
    const name = needStr(p, "name");
    if (p.kind === "silent") {
      broadcast({ event: "routines.update", bot: b.name });
      return { count: 0 };
    }
    const text = typeof p.text === "string" ? p.text : `${name}: 1 matching post in #alerts\nThe deploy failed on main.`;
    const at = now();
    const id = nextId("w");
    history[b.name].push({ id, role: "assistant", text, ts: at, watch: { name, ts: at } });
    broadcast({ event: "routine.ran", bot: b.name, routine_id: `job-${name}`, name, status: "ok", ts: at, delivered: b.name });
    broadcast({ event: "routines.update", bot: b.name });
    ev(b.name, "turn.start");
    ev(b.name, "delta", { text });
    ev(b.name, "message", { id, text, watch: { name, ts: at } });
    ev(b.name, "turn.end", { outcome: "done" });
    return { id };
  },
  "mock.brief": (p) => {
    const b = needBot(p);
    const j = { ...BRIEF_JOB(b.name), created: now() - BOOT };
    automations = automations.filter((x) => x.id !== j.id);
    automations.push(j);
    broadcast({ event: "routines.update", bot: b.name });
    broadcast({ event: "brief.ready", bot: b.name, owner_name: "Demo" });
    return { id: j.id };
  },
  "mock.watches": () => {
    for (const w of WATCH_SEED) if (!automations.some((x) => x.id === w.id)) automations.push(structuredClone(w));
    for (const b of new Set(WATCH_SEED.map((w) => w.bot))) broadcast({ event: "routines.update", bot: b });
    return { count: WATCH_SEED.length };
  },
  "mock.watchQueued": (p) => {
    const b = needBot(p);
    const name = needStr(p, "name");
    const n = Number.isInteger(p.n) && p.n > 0 ? p.n : 1;
    const at = now();
    for (let i = 0; i < n; i++)
      history[b.name].push({ id: nextId("w"), role: "assistant", text: `${name}: match ${i + 1}\nA post matched.`, ts: at + i / 1000, watch: { name, ts: at + i / 1000 } });
    return { count: n };
  },
  // rule 59: one bot messages another by itself (message_agent), as the bridge shows it
  "mock.botAsk": (p) => {
    const from = needBot(p).name;
    const to = needStr(p, "to");
    if (!bots[to]) throw new OpError("unknown_bot", `no bot named ${to}`);
    const message = needStr(p, "message");
    const expecting = typeof p.expecting === "string" ? p.expecting : "";
    const refused = typeof p.refused === "string" ? p.refused : "";
    const delivery = [...Array(64)].map(() => "0123456789abcdef"[Math.floor(Math.random() * 16)]).join("");
    const tool_id = nextId("toolu");
    const ask = { target: to, target_bot: to, message, expects_reply: true, ...(expecting ? { expecting } : {}) };
    // what the bridge's delivery_ack makes of Hermes' result
    const sent = refused ? { status: "failed", reason: refused } : { id: delivery, status: "queued", ...(p.noWake ? { wake: false } : {}) };
    const { id: _id, ...ackRow } = sent;
    const card = { id: `botask-${tool_id}`, role: "assistant", text: "", ts: now(), kind: "bot_ask", bot_ask: { ...ask, ...(refused ? {} : { delivery_id: delivery }), ...ackRow } };
    history[from].push(card);
    if (!refused) botDeliveries.set(delivery, { from, to, message, expecting, card });
    turns[from] = { timers: [], text: message };
    bots[from].running = true;
    ev(from, "bot.status", { status: bots[from].status, running: true });
    ev(from, "turn.start");
    schedule(from, [
      [200, () => ev(from, "tool.start", { tool_id, name: "message_agent", detail: to, bot_ask: ask })],
      [450, () => {
        ev(from, "tool.end", { tool_id, name: "message_agent", ok: true, ms: 250 });
        ev(from, "bot.sent", { tool_id, ...sent });
      }],
      [650, () => say(from, refused ? `I could not reach ${bots[to].display_name}.` : `I sent ${bots[to].display_name} the message. Their answer will come here.`)],
      [750, () => endTurn(from, "done")],
    ]);
    return { delivery_id: delivery };
  },
  "mock.botDeliver": (p) => {
    const d = botDeliveries.get(needStr(p, "delivery_id"));
    if (!d) throw new OpError("not_found", "no such delivery");
    const fromBot = bots[d.from];
    const incoming = { delivery_id: p.delivery_id, from_name: fromBot.display_name, from_handle: d.from === "default" ? "hermes" : d.from, from_bot: d.from,
      text: d.message, expects_reply: true, ...(d.expecting ? { expecting: d.expecting } : {}) };
    history[d.to].push({ id: `botin-${p.delivery_id}`, role: "assistant", text: "", ts: now(), kind: "bot_in", bot_in: incoming });
    ev(d.to, "bot.incoming", incoming);
    turns[d.to] = { timers: [], text: d.message };
    bots[d.to].running = true;
    ev(d.to, "bot.status", { status: bots[d.to].status, running: true });
    ev(d.to, "turn.start");
    return {};
  },
  "mock.botAnswer": (p) => {
    const id = needStr(p, "delivery_id");
    const d = botDeliveries.get(id);
    if (!d) throw new OpError("not_found", "no such delivery");
    const status = typeof p.status === "string" ? p.status : "settled";
    const reply = typeof p.reply === "string" ? p.reply : "";
    const reason = typeof p.reason === "string" ? p.reason : "";
    // the wake comes after the sender's own turn (Hermes runs one turn of a chat at a time)
    if (turns[d.from]) endTurn(d.from, "done");
    if (turns[d.to]) {
      if (reply && status === "settled") say(d.to, reply);
      endTurn(d.to, "done");
    }
    Object.assign(d.card.bot_ask, { status, final: true, ...(reply ? { reply } : {}), ...(reason ? { reason } : {}) });
    history[d.from].push({ id: `botreply-${id}`, role: "assistant", text: "", ts: now(), kind: "bot_reply", bot_reply: { delivery_id: id, status, target: d.to, target_bot: d.to } });
    ev(d.from, "bot.reply", { delivery_id: id, status, ...(reply ? { reply } : {}), ...(reason ? { reason } : {}) });
    turns[d.from] = { timers: [], text: "" };
    bots[d.from].running = true;
    ev(d.from, "bot.status", { status: bots[d.from].status, running: true });
    ev(d.from, "turn.start");
    const name = bots[d.to].display_name;
    schedule(d.from, [
      [300, () => say(d.from, status === "settled" ? `${name} answered: ${reply || "(no reply)"}` : `${name} did not answer.`)],
      [400, () => endTurn(d.from, "done")],
    ]);
    return {};
  },
  "mock.processDone": (p) => {
    const b = needBot(p).name;
    const state = typeof p.state === "string" ? p.state : "ok";
    const many = typeof p.count === "number" && p.count > 1;
    const done = many
      ? { state, count: p.count, failed: typeof p.failed === "number" ? p.failed : 0 }
      : { state, ...(typeof p.exit === "number" ? { exit: p.exit } : state === "ok" ? { exit: 0 } : {}) };
    // the bridge gives the live line the id the chat read back has (a digest of Hermes' identity of the completion)
    const id = nextId("procdone");
    // `quiet`: the turn it opens answers only Hermes' silence token (already reported), as the bridge reads it back
    const quiet = p.quiet === true;
    history[b].push({ id, role: "assistant", text: "", ts: now(), kind: "process_done", process_done: quiet ? { ...done, quiet: true } : done });
    ev(b, "process.done", { id, ...done });
    turns[b] = { timers: [], text: "" };
    bots[b].running = true;
    ev(b, "bot.status", { status: bots[b].status, running: true });
    ev(b, "turn.start");
    schedule(b, quiet
      ? [
          [200, () => ev(b, "delta", { text: "[SILENT]" })],
          [300, () => endTurn(b, "done", { quiet: true })],
        ]
      : [
          [300, () => say(b, state === "ok" ? "The build finished." : "The build did not finish.")],
          [400, () => endTurn(b, "done")],
        ]);
    return {};
  },
  "mock.ask": (p) => {
    const b = needBot(p);
    const kind = p.kind ?? "approval";
    if (!["approval", "schedule", "clarify", "interview", "secure"].includes(kind)) throw new OpError("bad_request", "kind is approval, schedule, clarify, interview or secure");
    // a manual turn already running (one the person started) asks inside that turn; any other running turn is busy
    if (turns[b.name] && !manual.has(b.name)) throw new OpError("bad_request", `${b.name} is busy`);
    if (!turns[b.name]) {
      turns[b.name] = { timers: [], text: `(${kind})` };
      bots[b.name].running = true;
      ev(b.name, "bot.status", { status: bots[b.name].status, running: true });
      ev(b.name, "turn.start");
    }
    const timeout = Number.isInteger(p.timeout_ms) && p.timeout_ms > 0 ? p.timeout_ms : 0;
    if (kind === "secure") return { request_id: raiseSecure(b.name, p.card ?? {}, timeout) };
    if (kind === "schedule") return { request_id: raiseSchedule(b.name) };
    if (kind !== "approval" && typeof p.context === "string" && p.context) {
      ev(b.name, "delta", { text: p.context });
      ev(b.name, "tool.start", { tool_id: nextId("tool"), name: "clarify", detail: "" });
    }
    const request_id = kind === "approval" ? raiseApproval(b.name, timeout) : kind === "clarify" ? raiseClarify(b.name, timeout, p.question) : raiseInterview(b.name, timeout);
    return { request_id };
  },
};
vaultLater();

function handleFrame(sock, text) {
  let msg;
  try {
    msg = JSON.parse(text);
  } catch {
    sendJson(sock, { id: null, ok: false, error: { code: "bad_request", message: "frame is not JSON" } });
    return;
  }
  const id = msg && typeof msg === "object" && typeof msg.id === "string" ? msg.id : null;
  if (!id || typeof msg.op !== "string") {
    sendJson(sock, { id, ok: false, error: { code: "bad_request", message: "need string id and op" } });
    return;
  }
  const { id: _id, op, ...params } = msg;
  if (!op.startsWith("mock.")) calls.push({ op, params, ts: now() });
  try {
    const fn = Object.hasOwn(OPS, op) ? OPS[op] : null;
    if (!fn) throw new OpError("unknown_op", `no such op: ${op}`);
    const result = fn(params);
    if (result instanceof Promise) {
      result.then(
        (r) => sendJson(sock, { id, ok: true, result: r }),
        (e) => sendJson(sock, { id, ok: false, error: { code: e instanceof OpError ? e.code : "internal", message: e?.message ?? String(e) } }),
      );
      return;
    }
    sendJson(sock, { id, ok: true, result });
  } catch (e) {
    const code = e instanceof OpError ? e.code : "internal";
    sendJson(sock, { id, ok: false, error: { code, message: e?.message ?? String(e) } });
  }
}

// ---- scripted turns --------------------------------------------------------------------------

const ev = (bot, event, fields = {}) => {
  const [b, session] = bot.split("\u0000");
  if (session !== undefined && event === "bot.status") return; // a folder chat never moves the bot's status
  const out = session !== undefined ? { event, bot: b, session, ...fields } : { event, bot, ...fields };
  if (event === "approval.request" || event === "clarify.request" || event === "secure.request") asked.set(fields.request_id, out);
  broadcast(out);
};
const hangul = /[\u3131-\u318e\uac00-\ud7a3]/;

function schedule(bot, steps) {
  const t = turns[bot];
  for (const [ms, fn] of steps) {
    const h = setTimeout(() => {
      if (turns[bot] === t) fn();
    }, ms);
    t.timers.push(h);
  }
}

function endTurn(bot, outcome, { drop = false, quiet = false } = {}) {
  const t = turns[bot];
  if (!t) return;
  t.timers.forEach(clearTimeout);
  for (const [id, w] of pending) if (w.bot === bot) pending.delete(id);
  delete turns[bot];
  if (bots[bot]) bots[bot].running = false;
  if (drop) queues[bot] = [];
  ev(bot, "turn.end", { outcome, ...(quiet ? { quiet: true } : {}) });
  ev(bot, "bot.status", { status: bots[bot]?.status, running: false });
  const next = queues[bot]?.shift();
  const [, session] = bot.split("\u0000");
  if (next !== undefined && session === undefined && bots[bot]) lastAsked[bot] = askedWaiting[bot]?.shift() ?? null;
  if (next !== undefined) setTimeout(() => startTurn(bot, next, session !== undefined ? folders.get(session) : undefined), 50);
}

function say(bot, text) {
  const id = nextId("a");
  if (history[bot]) history[bot].push({ id, role: "assistant", text, ts: now() });
  ev(bot, "message", { id, text });
}

function tool(bot, tool_id, name, detail, startMs, endMs, extra = []) {
  return [
    [startMs, () => { ev(bot, "tool.start", { tool_id, name, detail }); for (const e of extra) e(); }],
    [endMs, () => ev(bot, "tool.end", { tool_id, name, ok: true, ms: endMs - startMs })],
  ];
}

function startTurn(bot, text, folder) {
  turns[bot] = { timers: [], text };
  if (bots[bot]) bots[bot].running = true;
  ev(bot, "bot.status", { status: bots[bot]?.status, running: true });
  if (folder) {
    ev(bot, "turn.start");
    if (manual.has(bot.split("\u0000")[0])) return;
    if (folder.her) {
      const sid = bot.split("\u0000")[1];
      const ko = hangul.test(text);
      const reply = ko
        ? "방금 로그랑 현재 작업 상태 읽어봤어요. 지금 열려 있는 쪽은 문제없이 잘 돌고 있어요."
        : "I checked the recent logs and workspace state in the background. Everything looks steady right now.";
      return schedule(bot, [
        [150, () => ev(bot, "thinking")],
        ...tool(bot, "h-tool-1", "read_file", "state.db", 350, 1100),
        ...tool(bot, "h-tool-2", "search_files", "recent logs", 1200, 1950),
        [2050, () => ev(bot, "delta", { text: reply.slice(0, 28) })],
        [2220, () => ev(bot, "delta", { text: reply.slice(28) })],
        [2380, () => {
          const id = nextId("a");
          herHistory.get(sid)?.push({ id, role: "assistant", text: reply, ts: now() });
          ev(bot, "message", { id, text: reply });
        }],
        [2500, () => endTurn(bot, "done")],
      ]);
    }
    if (text.startsWith("/approve")) return scriptApproval(bot);
    if (text.startsWith("/delegate")) return scriptDelegate(bot); // a fan-out in a thread or a folder chat
    return schedule(bot, [
      ...tool(bot, "f-tool-1", "terminal", `ls ${folder.cwd}`, 80, 300),
      [360, () => say(bot, `(mock oh-my-hermes) Working in ${folder.cwd}: ${text}`)],
      [460, () => endTurn(bot, "done")],
    ]);
  }
  ev(bot, "turn.start");
  if (answers[bot]?.length) return scriptRecorded(bot, answers[bot].shift());
  if (manual.has(bot)) return;
  if (text.startsWith("/approve")) return scriptApproval(bot);
  if (text.startsWith("/clarify")) return scriptClarify(bot);
  if (text.startsWith("/interview")) return schedule(bot, [[150, () => raiseInterview(bot, 0)]]);
  if (text.startsWith("/delegate")) return scriptDelegate(bot);
  if (text.startsWith("/browser")) return scriptBrowser(bot);
  if (text.startsWith("/diff")) return scriptDiff(bot);
  if (text.startsWith("/failmany")) return scriptFailMany(bot);
  if (text.startsWith("/fail")) return scriptFail(bot);
  if (text.startsWith("/steps")) return scriptSteps(bot);
  if (peerAsk(text)) return scriptPeer(bot, text);
  scriptNormal(bot, text);
}

// The bridge's split parser (omher_bridge.split_blocks), line for line: top-level fences only (not in a `>` quote,
// not inside another fence), strict JSON (exactly the keys of its kind, strings, title <= 80, task <= 4000), at most 3
// thread blocks and 1 route block. Returns the blocks and the text without them.
function splitBlocks(text) {
  const lines = text.split("\n");
  const keep = [];
  const creates = [];
  let route = null;
  const check = (kind, body) => {
    let o;
    try {
      o = JSON.parse(body);
    } catch {
      return null;
    }
    if (!o || typeof o !== "object" || Array.isArray(o)) return null;
    const keys = Object.keys(o).sort().join(",");
    if (kind === "omher-thread") {
      if (keys !== "task,title" || typeof o.title !== "string" || typeof o.task !== "string") return null;
      const title = o.title.trim();
      const task = o.task.trim();
      return title && title.length <= 80 && !title.includes("\n") && task && task.length <= 4000 ? { title, task } : null;
    }
    return keys === "thread" && typeof o.thread === "string" && o.thread.trim() ? { thread: o.thread.trim() } : null;
  };
  const take = (kind, b) => {
    if (b && kind === "omher-thread") creates.push(b);
    else if (b && !route) route = b;
  };
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const inline = /^ {0,3}(`{3,})(omher-thread|omher-thread-route)[ \t]+(\{.*\})[ \t]*\1[ \t]*$/.exec(line);
    if (inline) {
      take(inline[2], check(inline[2], inline[3]));
      continue;
    }
    const m = /^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)[ \t]*(.*?)\s*$/.exec(line);
    // the JSON on the opening fence line, closed on the very next line (its task may hold `code` spans)
    const close1 = m && i + 1 < lines.length ? /^ {0,3}(`{3,}|~{3,})[ \t]*$/.exec(lines[i + 1]) : null;
    const oneLine = !!(m && (m[2] === "omher-thread" || m[2] === "omher-thread-route") && m[3].startsWith("{") && close1 && close1[1][0] === m[1][0] && close1[1].length >= m[1].length);
    if (!m || line.trimStart().startsWith(">") || (m[1][0] === "`" && m[3].includes("`") && !oneLine)) {
      keep.push(line);
      continue;
    }
    let j = i + 1;
    while (j < lines.length) {
      const c = /^ {0,3}(`{3,}|~{3,})[ \t]*$/.exec(lines[j]);
      if (c && c[1][0] === m[1][0] && c[1].length >= m[1].length) break;
      j += 1;
    }
    // the JSON as the body, or on the opening fence line with the close right after it (an empty body)
    if ((m[2] === "omher-thread" || m[2] === "omher-thread-route") && (!m[3] || oneLine)) {
      if (j < lines.length) take(m[2], check(m[2], m[3] || lines.slice(i + 1, j).join("\n")));
    } else keep.push(...lines.slice(i, j + 1));
    i = j;
  }
  return { creates, route: creates.length ? null : route, shown: keep.join("\n").replace(/\n{3,}/g, "\n\n").trim() };
}

// A recorded answer (mock.answer) for a main-chat turn: streamed as written (blocks and all, as Hermes streams it),
// then the final `message` without its blocks, then what the blocks do (the bridge's _split_effects).
function scriptRecorded(bot, text) {
  const { creates, route, shown } = splitBlocks(text);
  const half = Math.ceil(text.length / 2);
  schedule(bot, [
    [80, () => ev(bot, "delta", { text: text.slice(0, half) })],
    [200, () => ev(bot, "delta", { text: text.slice(half) })],
    [
      320,
      () => {
        const id = nextId("a");
        if (shown) {
          history[bot]?.push({ id, role: "assistant", text: shown, ts: now() });
          ev(bot, "message", { id, text: shown });
        }
        if (route) {
          const f = folders.get(route.thread);
          if (f && f.thread && !f.archived && f.bot === bot) ev(bot, "thread.route", { thread: route.thread, title: f.title, message: id });
        }
        // as the bridge's _split_effects: the task goes first (marked as the bot's, with the person's words), then
        // thread.split; past three blocks a turn opens nothing more and says so (thread.split_failed stage limit)
        const said = lastAsked[bot] ?? null;
        const asked = said?.text ?? "";
        creates.forEach((c, n) => {
          if (n >= 3) return ev(bot, "thread.split_failed", { title: c.title, message: id, stage: "limit", error: "" });
          const made = OPS["thread.create.now"]({ bot, title: c.title, key: `split-${id}-${n}`, split: true });
          // omher's record of the thread: the message its task quotes and the main chat it came from
          Object.assign(folders.get(made.thread), { asked: said ? { id: said.id, input: said.input } : {}, parent: `main-${bot}` });
          OPS["chat.send"]({ bot, session: made.thread, text: splitText(c.task, asked) });
          ev(bot, "thread.split", { thread: made.thread, title: made.title || c.title, message: id, task: c.task, ...(asked ? { asked } : {}) });
        });
        endTurn(bot, "done");
      },
    ],
  ]);
}

// A bot asked to connect a Hermes on another computer answers with one `omher-peer` block (the bridge's note asked it
// to); omher turns it into the Connect over SSH chip. Nothing connects here.
function scriptPeer(bot, text) {
  const ko = hangul.test(text);
  const block = '```omher-peer\n{"host": "demo@host.example", "label": "Mac mini"}\n```';
  const answer = ko
    ? `맥미니를 SSH로 붙일게요. 아래 버튼을 누르면 omher가 먼저 확인하고, 연결은 직접 눌러야 돼요.\n\n${block}`
    : `I'll connect the Mac mini over SSH. Press the button below: omher checks it first, and nothing connects until you press Connect.\n\n${block}`;
  schedule(bot, [
    [80, () => ev(bot, "status", { text: "Looking at ~/.ssh/config…" })],
    [300, () => say(bot, answer)],
    [400, () => endTurn(bot, "done")],
  ]);
}

function scriptNormal(bot, text) {
  const ko = hangul.test(text);
  const answer = ko
    ? `확인했어요. 로그에서 \`/v1/responses\` 502는 keep-alive 만료 때문이었고, 재시도 정책을 고쳤어요.\n\n- 원인: upstream 연결 재사용\n- 조치: idle timeout 상향`
    : `Done. The 502s on \`/v1/responses\` came from expired keep-alive connections.\n\n- Cause: upstream connection reuse\n- Fix: raised the idle timeout`;
  const parts = [answer.slice(0, 40), answer.slice(40, 90), answer.slice(90)];
  schedule(bot, [
    [80, () => ev(bot, "status", { text: "Looking into it…" })],
    [200, () => ev(bot, "thinking")],
    ...tool(bot, "tool-1", "terminal", "git log --oneline -5", 350, 700),
    ...tool(bot, "tool-2", "skill_view", "plan", 750, 950, [() => ev(bot, "skill", { name: "plan" })]),
    ...tool(bot, "tool-3", "read_file", "src/gateway/router.py", 1000, 1350),
    ...tool(bot, "tool-4", "search_files", "502 upstream", 1400, 1850),
    [1900, () => ev(bot, "thinking")],
    [2000, () => ev(bot, "delta", { text: parts[0] })],
    [2150, () => ev(bot, "delta", { text: parts[1] })],
    [2300, () => ev(bot, "delta", { text: parts[2] })],
    [2400, () => say(bot, answer)],
    [2500, () => endTurn(bot, "done")],
  ]);
}

// A delegate_task that hands out two parts of the codex-coexist dag run, with Hermes' subagent events in the order a
// real turn sent them (bridge/tests/fixtures/real-subagent-turn.json): spawn, start, thinking, a tool, then complete.
// Like the real background fan-out, the children outlive the turn: the turn ends at 600 ms, the first child returns
// at 1.6 s, the second at 2.6 s (`/delegate fail` makes it fail). The UI events are the bridge's `subagent` shape.
// `/browser`: a turn of browser and computer steps (BOUNDARY rule 53). Each call is what Hermes sends (`args` with the
// code, the CDP params and the text a dialog types, here the secret BROWSER_TYPED), and the event is what the bridge
// makes of it (bridgeStep, omher_bridge.browser_step / computer_step): a `browser_exec` label, a CDP method, a dialog's
// or vault's action, a computer action and app, never the rest. A step Hermes names a capture for gets `tool.shot`
// with the image, as the bridge sends it once it read the file.
const BROWSER_TYPED = "hunter2-typed-in-page";
const SHOT_BLUE =
  "iVBORw0KGgoAAAANSUhEUgAAAEAAAAAoCAIAAADBrGu+AAAAPUlEQVR42u3PQQkAAAgEsEtnJiMayww+hcEKLNXzWgQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQELhYwOzzi5l4FjQAAAABJRU5ErkJggg==";
const SHOT_ORANGE =
  "iVBORw0KGgoAAAANSUhEUgAAAEAAAAAoCAIAAADBrGu+AAAAPUlEQVR42u3PQQkAAAgEsEtnJiMayww+hcEKLNP1WgQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQELhZY0Tzik6vxGQAAAABJRU5ErkJggg==";
// The bridge's label (omher_bridge.browser_label) as far as these scripted calls need it: the first line when it is a
// `#` comment (not `#!`), whitespace folded, control characters dropped, trimmed, clipped to 60 with "…"; the bridge
// also masks secret-shaped text (mask_secrets), which no scripted label here holds. CDP methods: the bridge's
// BROWSER_CDP_METHOD.
const LABEL_MAX = 60;
const CDP_METHOD = /^[A-Z][A-Za-z]{0,39}\.[a-z][A-Za-z]{0,59}$/;
function commentLabel(code) {
  const first = (String(code ?? "").trimStart().split(/\r?\n/)[0] ?? "").trim();
  if (!first.startsWith("#") || first.startsWith("#!")) return "";
  const text = first.replace(/^#+/, "").split(/\s+/).join(" ").replace(/[\u0000-\u001f\u007f-\u009f​-‏‪-‮⁦-⁩]/g, "").trim();
  return text.length <= LABEL_MAX ? text : `${text.slice(0, LABEL_MAX - 1).trimEnd()}…`;
}
function bridgeStep(name, args) {
  if (name === "browser_exec") return { detail: commentLabel(args.code) };
  // a terminal call: the command on one line, clipped to 160 (omher_bridge.tool_detail), and its `# comment` as the
  // step's `label` (the same rule as a browser_exec label) when it starts with one
  if (name === "terminal") {
    const line = String(args.command ?? "").split(/\s+/).join(" ").trim();
    const label = commentLabel(args.command);
    return { detail: line.length <= 160 ? line : `${line.slice(0, 159)}…`, ...(label ? { label } : {}) };
  }
  if (name === "browser_cdp") return { detail: typeof args.method === "string" && CDP_METHOD.test(args.method) ? args.method : "" };
  if (name === "browser_dialog" || name === "browser_vault") return { detail: "", action: args.action };
  if (name === "computer_use") return { detail: args.app ?? "", action: args.action };
  return { detail: "" };
}
function scriptBrowser(bot) {
  const calls = [
    { id: "br1", name: "browser_exec", args: { code: `# Opening the shop's login page\nnew_tab('https://shop.example/login')\nfill_input('#password', '${BROWSER_TYPED}')\ncapture_screenshot()` }, shot: SHOT_BLUE },
    { id: "br2", name: "browser_exec", args: { code: `fill_input('#search', '${BROWSER_TYPED}')\nprint(page_info())` } },
    { id: "br3", name: "browser_cdp", args: { method: "Input.insertText", params: { text: BROWSER_TYPED } } },
    { id: "br4", name: "browser_dialog", args: { action: "accept", prompt_text: BROWSER_TYPED } },
    { id: "br5", name: "browser_vault", args: { action: "fill", handle: "h_7f2c" } },
    { id: "br6", name: "computer_use", args: { action: "capture", app: "Safari" }, shot: SHOT_ORANGE },
  ];
  const steps = calls.flatMap((c, i) => {
    const at = 80 + i * 120;
    const out = [
      [at, () => ev(bot, "tool.start", { tool_id: c.id, name: c.name, ...bridgeStep(c.name, c.args) })],
      [at + 60, () => ev(bot, "tool.end", { tool_id: c.id, name: c.name, ok: true, ms: 60 })],
    ];
    if (c.shot) out.push([at + 70, () => ev(bot, "tool.shot", { tool_id: c.id, mime: "image/png", data_base64: c.shot })]);
    return out;
  });
  schedule(bot, [...steps, [880, () => say(bot, "Logged in and checked the cart.")], [960, () => endTurn(bot, "done")]]);
}

// `/diff`: one file edit whose change has two hunks with line numbers (a `tool.diff` the way the SESSIONS adapters send
// Claude Code's structuredPatch), one with its counts left out, past line 100 so the gutter is three digits wide.
function scriptDiff(bot) {
  const files = [{
    path: "src/calc.py", kind: "update", added: 3, removed: 1,
    lines: ["@@ -5,3 +5,4 @@", " def sub(a, b):", "-    return a + b", "+    return a - b", "+", " ",
            "@@ -98 +99,2 @@", " def mul(a, b):", "+    return a * b"],
  }];
  schedule(bot, [
    [80, () => ev(bot, "tool.start", { tool_id: "df1", name: "patch", detail: "src/calc.py" })],
    [120, () => ev(bot, "tool.diff", { tool_id: "df1", files })],
    [160, () => ev(bot, "tool.end", { tool_id: "df1", name: "patch", ok: true, ms: 80 })],
    [220, () => say(bot, "Fixed sub and added mul.")],
    [300, () => endTurn(bot, "done")],
  ]);
}

// `/fail`: a command that fails, and the end the bridge sends for it (rule 57): the masked, clipped end of Hermes'
// result as `error`, with colour codes, more lines than a closed step shows, and a cut mark; then a read that worked
// (no error on its end) and a failed step whose result had no text (no `error`).
function scriptFail(bot) {
  const out = [
    "\x1b[1mvite v7.1.0\x1b[22m building for production...",
    "transforming (42) src/main.tsx",
    "\x1b[31merror\x1b[39m TS2322: Type 'string' is not assignable to type 'number'.",
    "  src/calc.ts:12:5",
    "\x1b[38;5;208mwarning\x1b[0m 1 chunk is larger than 500 kB",
    "  VITE_MODE was read from .env",
    "\x1b[2K\x1b[1;31mBuild failed in 1.2s\x1b[0m",
  ].join("\n");
  schedule(bot, [
    [80, () => ev(bot, "tool.start", { tool_id: "fl1", name: "terminal", detail: "pnpm build" })],
    [200, () => ev(bot, "tool.end", { tool_id: "fl1", name: "terminal", ok: false, ms: 2140, error: out, error_cut: true })],
    [240, () => ev(bot, "tool.start", { tool_id: "fl2", name: "read_file", detail: "src/calc.ts" })],
    [280, () => ev(bot, "tool.end", { tool_id: "fl2", name: "read_file", ok: true, ms: 40 })],
    [320, () => ev(bot, "tool.start", { tool_id: "fl3", name: "terminal", detail: "pnpm lint" })],
    [360, () => ev(bot, "tool.end", { tool_id: "fl3", name: "terminal", ok: false, ms: 40 })],
    [420, () => say(bot, "The build fails on a type error in src/calc.ts.")],
    [500, () => endTurn(bot, "done")],
  ]);
}

// `/steps`: a long working turn as Hermes sends it (P0-1/P0-2): terminal calls whose commands start with a `# comment`
// (the bridge's `label`) and some without, a run of quick reads, a parallel batch whose ends arrive together (each end
// carries Hermes' own duration, `ms`), a failed command the turn carries on after, and a skill. `/steps live` stops
// before the end, with a command still running.
function scriptSteps(bot) {
  const live = /\blive\b/.test(turns[bot]?.text ?? "");
  const calls = [
    { id: "sp1", name: "skill_view", detail: "vg-code-reel", skill: "vg-code-reel", ms: 300 },
    { id: "sp2", name: "terminal", args: { command: "# Checking the environment\nW=/Users/me/.hermes/environments/7f3a/workspace; cd $W && node -v" }, ms: 900 },
    { id: "sp3", name: "terminal", args: { command: "ffmpeg -version | head -1" }, ms: 400 },
    { id: "sp4", name: "terminal", args: { command: "ls ~/work/videos/grid/capture" }, ms: 300 },
    { id: "sp5", name: "read_file", detail: "capture/director.mjs", ms: 200, batch: true },
    { id: "sp6", name: "read_file", detail: "capture/scenes.json", ms: 300, batch: true },
    { id: "sp7", name: "read_file", detail: "package.json", ms: 100, batch: true },
    { id: "sp8", name: "terminal", args: { command: "# Making the new project folder\ncp ~/work/videos/grid/capture/*.mjs ./new/" }, ms: 500, ok: false, error: "cp: /Users/me/work/videos/grid/capture/*.mjs: No such file or directory\nexit 1" },
    { id: "sp9", name: "terminal", args: { command: "cp ~/work/videos/grid/capture/director2.mjs ./new/" }, ms: 200 },
    { id: "sp10", name: "vision_analyze", detail: "shot-01.png", ms: 1400 },
    { id: "sp11", name: "terminal", args: { command: "# Trying the capture script\nnode capture/director2.mjs --dry" }, ms: 2000, running: live },
  ];
  const steps = [];
  let at = 80;
  let inBatch = false;
  for (const c of calls) {
    const step = c.args ? bridgeStep(c.name, c.args) : { detail: c.detail };
    // a parallel batch: its calls start at the same moment and their ends arrive together 600 ms later, each carrying
    // its own (shorter) duration
    if (c.batch && !inBatch) inBatch = true;
    if (!c.batch && inBatch) {
      inBatch = false;
      at += 650;
    }
    steps.push([at, () => { ev(bot, "tool.start", { tool_id: c.id, name: c.name, ...step }); if (c.skill) ev(bot, "skill", { name: c.skill }); }]);
    if (c.running) break;
    const end = () => ev(bot, "tool.end", { tool_id: c.id, name: c.name, ok: c.ok !== false, ms: c.ms, ...(c.error ? { error: c.error } : {}) });
    if (c.batch) steps.push([at + 600, end]);
    else {
      steps.push([at + 50, end]);
      at += 70;
    }
  }
  if (!live) {
    steps.push([at + 60, () => say(bot, "The dry run works; the capture script is ready.")]);
    steps.push([at + 120, () => endTurn(bot, "done")]);
  }
  schedule(bot, steps);
}

// `/failmany`: 22 failed steps, each with its own error: the page keeps the text of the newest 20 only (ERRORS_KEPT)
function scriptFailMany(bot) {
  const steps = [];
  for (let i = 0; i < 22; i++) {
    steps.push([60 + i * 20, () => ev(bot, "tool.start", { tool_id: `fm${i}`, name: "terminal", detail: `make part${i}` })]);
    steps.push([70 + i * 20, () => ev(bot, "tool.end", { tool_id: `fm${i}`, name: "terminal", ok: false, ms: 5, error: `part${i} failed` })]);
  }
  steps.push([600, () => say(bot, "Every part failed.")]);
  steps.push([640, () => endTurn(bot, "done")]);
  schedule(bot, steps);
}

// `/delegate many`: a fan-out of eight subagents with no dag. Five return quickly, one fails while the rest still run
// (the head says so at once), one keeps running and one waits queued: the card opens the failed, queued and running
// ones and folds the five done into "+5 done".
function scriptDelegateMany(bot) {
  const deleg = `deleg_${Math.random().toString(16).slice(2, 10)}`;
  const models = ["claude-opus-5-5", "gpt-6.1-sol", "gemini-3-pro", "claude-sonnet-5"];
  const kids = Array.from({ length: 8 }, (_, i) => ({ id: `sm-${i}-${(0x1000 + i).toString(16)}`, goal: `Check part ${i + 1} of the release notes`, model: models[i % models.length] }));
  const sub = (k, i, state, extra = {}) => ev(bot, "subagent", { id: k.id, index: i, count: kids.length, goal: k.goal, model: k.model, state, ...(state === "queued" ? {} : { delegation: deleg }), ...extra });
  schedule(bot, [
    [80, () => ev(bot, "tool.start", { tool_id: "dm1", name: "delegate_task", detail: `${kids[0].goal} (+7 more)` })],
    [120, () => kids.forEach((k, i) => sub(k, i, "queued"))],
    [160, () => kids.slice(0, 7).forEach((k, i) => sub(k, i, "running", { tool: "terminal", step: `check part${i + 1}` }))],
    [220, () => ev(bot, "tool.end", { tool_id: "dm1", name: "delegate_task", ok: true, ms: 140 })],
    [300, () => kids.slice(0, 5).forEach((k, i) => sub(k, i, "done", { summary: `Part ${i + 1} reads fine.`, seconds: 0.2 }))],
    [340, () => sub(kids[5], 5, "failed", { summary: "Part 6 links a page that is gone.", seconds: 0.2 })],
    [500, () => say(bot, "Eight subagents are on it.")],
    [600, () => endTurn(bot, "done")],
  ]);
}

function scriptDelegate(bot) {
  if (/\bmany\b/.test(turns[bot]?.text ?? "")) return scriptDelegateMany(bot);
  const dag = [
    { run: "codex-coexist-live", node: "t3-doctor" },
    { run: "codex-coexist-live", node: "t5-verify" },
  ];
  const fail = /\bfail\b/.test(turns[bot]?.text ?? "");
  const deleg = `deleg_${Math.random().toString(16).slice(2, 10)}`;
  const kids = [
    { id: "sa-0-7c1f2a90", goal: "Doctor check for the Codex pack", model: "gpt-6.1-sol", dag: dag[0], cmd: "omh doctor --codex", out: "The Codex pack is current (12 skills)." },
    { id: "sa-1-3e9b44d1", goal: "Independent verify vs base + live probes", model: "claude-opus-5-5", dag: dag[1], cmd: "pnpm test --run", out: fail ? "Two probes timed out." : "All 6 probes pass on the branch." },
  ];
  const sub = (k, i, state, extra = {}) =>
    ev(bot, "subagent", { id: k.id, index: i, count: kids.length, goal: k.goal, model: k.model, dag: k.dag, state, ...(state === "queued" ? {} : { delegation: deleg }), ...extra });
  schedule(bot, [
    [80, () => ev(bot, "tool.start", { tool_id: "d1", name: "delegate_task", detail: "Doctor check for the Codex pack (+1 more)", dag })],
    [120, () => kids.forEach((k, i) => sub(k, i, "queued"))],
    [160, () => kids.forEach((k, i) => sub(k, i, "running"))],
    [220, () => ev(bot, "tool.end", { tool_id: "d1", name: "delegate_task", ok: true, ms: 140 })],
    [300, () => kids.forEach((k, i) => sub(k, i, "thinking"))],
    [420, () => kids.forEach((k, i) => sub(k, i, "running", { tool: "terminal", step: k.cmd }))],
    [500, () => say(bot, "Both subagents are on it.")],
    [600, () => endTurn(bot, "done")],
  ]);
  // after the turn: the children report back on their own
  const later = (ms, fn) => {
    const h = setTimeout(() => {
      subTimers.delete(h);
      fn();
    }, ms);
    subTimers.add(h);
  };
  later(1600, () => sub(kids[0], 0, "done", { summary: kids[0].out, seconds: 1.4 }));
  later(2600, () => sub(kids[1], 1, fail ? "failed" : "done", { summary: kids[1].out, seconds: 2.4 }));
}

function scriptApproval(bot) {
  const request_id = nextId("approval");
  schedule(bot, [
    [100, () => ev(bot, "status", { text: "Preparing to clean the build folder…" })],
    [300, () => {
      pending.set(request_id, { bot, kind: "approval" });
      ev(bot, "approval.request", {
        request_id,
        title: "Run shell command",
        command: "rm -rf ./build",
        choices: ["once", "session", "always", "deny"],
      });
    }],
  ]);
}

function resumeApproval(bot, choice) {
  if (choice === "deny") return endTurn(bot, "interrupted");
  schedule(bot, [
    ...tool(bot, "tool-a1", "terminal", "rm -rf ./build", 100, 500),
    [600, () => say(bot, `Cleaned the build folder (approved: ${choice}).`)],
    [700, () => endTurn(bot, "done")],
  ]);
}

function scriptClarify(bot) {
  const request_id = nextId("clarify");
  schedule(bot, [
    [100, () => ev(bot, "status", { text: "Checking what you meant…" })],
    [250, () => {
      pending.set(request_id, { bot, kind: "clarify" });
      ev(bot, "clarify.request", { request_id, question: "Which environment should I deploy to?", choices: ["staging", "production"] });
    }],
  ]);
}

// An ask the gateway gives up on: after `timeout` ms it stops waiting (prompt.expired) and the turn goes on.
function expireLater(bot, request_id, timeout) {
  if (!timeout) return undefined;
  const t = turns[bot];
  const h = setTimeout(() => {
    if (!pending.has(request_id) || turns[bot] !== t) return;
    const { qids } = pending.get(request_id);
    const answers = asked.get(request_id)?.answers ?? {};
    pending.delete(request_id);
    // every question has a kept pick: the bridge hands the last one over, which Hermes takes as Submit
    const went = !!qids && qids.every((q) => q in answers);
    ev(bot, "prompt.expired", { request_id, ...(went ? { reason: "resolved", answers } : { reason: "timeout", ...(qids ? { got: answers } : {}) }) });
    say(bot, went ? "Thanks, that is all I need." : "No answer, so I left it as it was.");
    endTurn(bot, "done");
  }, timeout);
  t.timers.push(h);
  return h;
}

function raiseApproval(bot, timeout) {
  const request_id = nextId("approval");
  pending.set(request_id, { bot, kind: "approval", timer: expireLater(bot, request_id, timeout) });
  ev(bot, "status", { text: "Preparing to clean the build folder…" });
  ev(bot, "approval.request", {
    request_id,
    title: "Run shell command",
    command: "rm -rf build/",
    choices: ["once", "session", "always", "deny"],
    ...(timeout ? { timeout_s: timeout / 1000 } : {}),
  });
  return request_id;
}

// Hermes v1.1.0: several scheduled jobs proposed in one turn, on one card.
function raiseSchedule(bot) {
  const request_id = nextId("approval");
  const jobs = [
    { index: 1, name: "Pack for Osaka", summary: '"Pack for Osaka" (once, Fri Dec 26 08:00 KST): Remind me to pack the passport, the charger and the rain jacket; runs on your main model, Fable 5.2; results go to this chat' },
    { index: 2, name: "Water the plants", summary: '"Water the plants" (every day at 9am, first run Fri Dec 26 09:00 KST, runs until you stop it): Remind me to water the plants; runs on your main model, Fable 5.2; results go to this chat' },
    { index: 3, name: "Tax papers", summary: '"Tax papers" (every monday at 10am, 4 runs): Ask whether the tax papers are ready; runs on your main model, Fable 5.2; results go to this chat' },
  ];
  pending.set(request_id, { bot, kind: "approval", jobs });
  ev(bot, "approval.request", {
    request_id,
    title: ["Schedule these 3 jobs:", ...jobs.map((j) => `${j.index}. ${j.summary}`), 'Why: you said "I fly to Osaka on Friday, and keep the plants alive"'].join("\n"),
    command: '<cronjob_manage> (schedule "Pack for Osaka")',
    choices: ["once", "deny"],
    jobs,
  });
  return request_id;
}

// rule 121: Hermes' secure prompts. `card` overrides the fields a real one would carry.
const SECURE = {
  "vault.save_login": { origin: "https://login.example.test", host: "login.example.test", left_s: 180 },
  "vault.code": { host: "login.example.test", left_s: 180 },
  "vault.unlock_prompt": { name: "Bitwarden", left_s: 120, computer_only: true },
  secret: { env_var: "DEMO_API_KEY", skill: "demo-search", words: "Paste the key from the site's API page.", left_s: 120, computer_only: true },
  sudo: { command: "sudo systemctl restart demo.service", left_s: 120, computer_only: true },
};
function raiseSecure(bot, card, timeout) {
  const request_id = nextId("secure");
  const kind = card.kind ?? "vault.save_login";
  pending.set(request_id, { bot, kind: "secure", secure: kind, timer: expireLater(bot, request_id, timeout) });
  if (secureWay || card.waiting) ev(bot, "secure.waiting", { request_id, kind, left_s: card.left_s ?? SECURE[kind].left_s });
  else ev(bot, "secure.request", { request_id, kind, ...SECURE[kind], ...card });
  return request_id;
}

/** As the bridge: with a known end the bot gets the picks when time runs out, without one only on Submit. */
const savesFor = (timeout) => (timeout ? { saves: "timeout", left_s: timeout / 1000 } : { saves: "submit" });

function raiseClarify(bot, timeout, question = "Which environment should I deploy to?") {
  const request_id = nextId("clarify");
  pending.set(request_id, { bot, kind: "clarify", timer: expireLater(bot, request_id, timeout), ...(timeout ? { until: Date.now() + timeout } : {}) });
  ev(bot, "clarify.request", {
    request_id,
    qid: "q0",
    ...savesFor(timeout),
    question,
    choices: ["staging", "production"],
    ...(timeout ? { timeout_s: timeout / 1000 } : {}),
  });
  return request_id;
}

// Hermes' clarify tool asking several questions at once: one interview card.
const INTERVIEW = [
  { qid: "q1", question: "Who is the release note for?", choices: ["Users", "Developers", "Both"] },
  { qid: "q2", question: "Which sections should it have?", choices: ["Highlights", "Fixes", "Breaking changes", "Thanks"], multi_select: true },
  { qid: "q3", question: "Anything to leave out?" },
];
function raiseInterview(bot, timeout) {
  const request_id = nextId("interview");
  pending.set(request_id, { bot, kind: "clarify", qids: INTERVIEW.map((q) => q.qid), timer: expireLater(bot, request_id, timeout), ...(timeout ? { until: Date.now() + timeout } : {}) });
  ev(bot, "status", { text: "Planning the release note…" });
  ev(bot, "clarify.request", {
    request_id,
    ...savesFor(timeout),
    question: INTERVIEW[0].question,
    questions: INTERVIEW,
    ...(timeout ? { timeout_s: timeout / 1000 } : {}),
  });
  return request_id;
}

function resumeClarify(bot, answer) {
  schedule(bot, [
    [100, () => say(bot, `Got it, using ${answer}.`)],
    [200, () => endTurn(bot, "done")],
  ]);
}

// ---- boot ------------------------------------------------------------------------------------

server.listen(PORT, "127.0.0.1", () => {
  console.log(`MOCK_READY ${server.address().port}`);
});
const stop = () => {
  for (const c of clients) c.destroy();
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 500).unref();
};
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
