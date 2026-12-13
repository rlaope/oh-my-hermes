// In remote mode each shell-owned SSH tunnel terminates at its own client. Only the page sees the qualified keys.
import { modeIsKnown, modeKnown, remoteOnly } from "../app/remote";
import { t } from "../i18n";
import { BridgeClient, type BridgeStatus } from "../lib/bridge";
import type { Bot, BridgeEvent, Msg, Op, OpParams, OpResult } from "../lib/protocol";
import { remoteRefusal } from "../lib/remoteOps";
import type { PeerStatus } from "./host";

const BOT_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const SERVER_ID = /^(?!fold$|agent$)[a-z0-9][a-z0-9-]{0,31}$/;
const LIST_WAIT_MS = 5_000;
const DISCOVERY_TIMEOUT_MS = 30_000;

export const directBridgeUrl = (url: string) => /^ws:\/\/127\.0\.0\.1:[0-9]{1,5}\/\?token=[0-9a-f]{32}$/.test(url);
const bareBot = (bot: unknown): bot is string => typeof bot === "string" && BOT_NAME.test(bot);

function serverBots(bots: Bot[], peer?: PeerStatus): Bot[] {
  const rows = new Map<string, Bot>();
  for (const bot of Array.isArray(bots) ? bots : []) {
    if (!bareBot(bot?.name) || rows.has(bot.name)) continue;
    const { host: _host, ...row } = bot;
    rows.set(bot.name, peer ? {
      ...row,
      name: `${peer.id}:${row.name}`,
      is_default: false,
      host: { kind: "ssh", peer: peer.id, label: peer.label, host: peer.host },
    } : row);
  }
  return [...rows.values()];
}

// Only per-bot chat and its supporting reads and controls travel on a secondary connection.
const BOT_OPS = new Set([
  "her.open", "session.context", "approval.respond", "clarify.respond",
  "bots.avatar", "bots.info", "bots.page", "bots.ready", "bots.rename", "bots.set_avatar",
  "models.options", "commands.list", "skills.list", "skills.detail", "links.places",
  "elsewhere.list", "routines.list", "inbox.list", "inbox.read", "media.read",
  "subagents.list", "subagents.tail", "subagents.steer", "subagents.interrupt", "subagents.roster",
  "delegation.status", "delegation.pause", "rollback.list", "rollback.diff", "rollback.restore",
  "runs.list", "runs.get", "runs.prs", "runs.node_session",
  "thread.list", "thread.open", "thread.create", "thread.remove",
  "plugins.list", "display.status", "display.thumbnail", "panel.terminal", "panel.worktrees", "panel.diff",
]);

const directBotOp = (op: string) => op.startsWith("chat.") || op.startsWith("voice.") || BOT_OPS.has(op);
const offline = () => ({ code: "disconnected", message: t("remote.serverOffline"), sent: false as const });
const unavailable = () => ({ code: "remote_only", message: t("remote.serverChatOnly"), sent: false as const });

type Listener = (ev: BridgeEvent) => void;
type DirectLink = {
  peer: PeerStatus;
  client?: BridgeClient;
  ready: boolean;
  loaded: boolean;
  bots: Bot[];
  opening?: Promise<void>;
  reading?: Promise<void>;
  retry?: ReturnType<typeof setTimeout>;
  failures: number;
  sessions: Map<string, Set<string>>;
};

function learnSession(link: DirectLink, bot: string, session: unknown) {
  if (typeof session !== "string" || !session) return;
  if (!link.sessions.has(bot)) link.sessions.set(bot, new Set());
  link.sessions.get(bot)!.add(session);
}

function learnFromReply(link: DirectLink, bot: string, op: string, result: unknown) {
  if (!result || typeof result !== "object") return;
  const row = result as Record<string, unknown>;
  if (op === "thread.list" && Array.isArray(row.threads)) {
    for (const thread of row.threads) learnSession(link, bot, thread?.thread);
  } else if (op === "her.open") learnSession(link, bot, row.session);
  else if (op === "thread.remove" && typeof row.thread === "string") link.sessions.get(bot)?.delete(row.thread);
  else if (op === "thread.open" || op === "thread.create") learnSession(link, bot, row.thread);
}

const botRef = (peer: string, bot: unknown): string | undefined =>
  bareBot(bot) ? (peer ? `${peer}:${bot}` : bot) : undefined;

function chatMessage(peer: string, msg: Msg): Msg {
  return {
    ...msg,
    ...(msg.bot_ask ? { bot_ask: { ...msg.bot_ask, target_bot: botRef(peer, msg.bot_ask.target_bot) } } : {}),
    ...(msg.bot_reply ? { bot_reply: { ...msg.bot_reply, target_bot: botRef(peer, msg.bot_reply.target_bot) } } : {}),
    ...(msg.bot_in ? { bot_in: { ...msg.bot_in, from_bot: botRef(peer, msg.bot_in.from_bot) } } : {}),
  };
}

function chatEvent(peer: string, ev: BridgeEvent, bot: string): BridgeEvent {
  if (ev.event === "bot.incoming") return { ...ev, bot, from_bot: botRef(peer, ev.from_bot) };
  if (ev.event === "tool.start" && ev.bot_ask)
    return { ...ev, bot, bot_ask: { ...ev.bot_ask, target_bot: botRef(peer, ev.bot_ask.target_bot) } };
  return { ...ev, bot };
}

function chatReply(peer: string, op: string, result: unknown): unknown {
  if (!result || typeof result !== "object") return result;
  const reply = result as Record<string, unknown>;
  const readChat = op === "chat.open" || op === "thread.open" || op === "her.open";
  return {
    ...reply,
    ...(readChat && Array.isArray(reply.messages) ? { messages: reply.messages.map((m: Msg) => chatMessage(peer, m)) } : {}),
    ...(peer && op.startsWith("thread.") && "cwd" in reply ? { cwd: "" } : {}),
    ...(peer && op === "thread.list" && Array.isArray(reply.threads)
      ? { threads: reply.threads.map((row: object) => ({ ...row, cwd: "" })) } : {}),
    ...(peer && op === "media.read" ? { remote: true } : {}),
  };
}

/** Store-facing bridge. The same bot name or request id on another tunnel has no authority over this one. */
export class DirectBridge {
  private links = new Map<string, DirectLink>();
  private listeners = new Set<Listener>();
  private linkListeners = new Set<() => void>();
  private lossListeners = new Set<(bots: string[]) => void>();
  private primaryBots: Bot[] | undefined;
  private primaryRead?: Promise<{ bots: Bot[] }>;

  constructor(
    private primary = new BridgeClient(),
    private makeClient: (url: string) => BridgeClient = (url) => new BridgeClient({ url }),
  ) {
    this.primary.onAny((ev) => {
      if (!remoteOnly()) this.emit(ev);
      else if (ev.bot === "" || bareBot(ev.bot)) this.emit(chatEvent("", ev, ev.bot));
    });
  }

  connect() { return this.primary.connect(); }
  onStatus(fn: (status: BridgeStatus) => void) { return this.primary.onStatus(fn); }
  onAny(fn: Listener) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }
  onDirectLost(fn: (bots: string[]) => void) {
    this.lossListeners.add(fn);
    return () => this.lossListeners.delete(fn);
  }
  onDirectChange(fn: () => void) {
    this.linkListeners.add(fn);
    return () => this.linkListeners.delete(fn);
  }

  isReady(id: string) { return this.links.get(id)?.ready === true; }
  hasOpened(id: string) { return this.links.get(id)?.loaded === true; }

  private emit(ev: BridgeEvent) {
    for (const fn of this.listeners) fn(ev);
  }

  private changed() {
    for (const fn of this.linkListeners) fn();
    this.emit({ event: "bots.update", bot: "" });
  }

  private lose(link: DirectLink) {
    if (!link.ready) return;
    link.ready = false;
    for (const fn of this.lossListeners) fn(link.bots.map((b) => b.name));
  }

  private stopDiscovery(link: DirectLink) {
    clearTimeout(link.retry);
    link.retry = undefined;
  }

  clear() {
    const links = [...this.links.values()];
    this.links.clear();
    for (const link of links) {
      this.lose(link);
      this.stopDiscovery(link);
      link.client?.close();
    }
    this.primaryBots = undefined;
    this.primaryRead = undefined;
  }

  sync(peer: PeerStatus) {
    if (!remoteOnly() || peer.mode === "ssh" || !SERVER_ID.test(peer.id)) return;
    const before = this.links.get(peer.id);
    const url = peer.state === "connected" && peer.url && directBridgeUrl(peer.url) ? peer.url : undefined;
    if (peer.state !== "removed" && before?.peer.url === url && before?.client && url) {
      before.peer = peer;
      return;
    }

    if (before) {
      this.links.delete(peer.id);
      this.lose(before);
      this.stopDiscovery(before);
      before.client?.close();
    }
    if (peer.state === "removed") {
      this.changed();
      return;
    }

    const link: DirectLink = {
      peer, ready: false, loaded: before?.loaded ?? false, bots: before?.bots ?? [], sessions: new Map(), failures: 0,
    };
    this.links.set(peer.id, link);
    if (url) {
      const client = this.makeClient(url);
      link.client = client;
      client.onStatus((status) => {
        if (this.links.get(peer.id) !== link) return;
        if (status === "open") void this.refresh(link);
        else {
          this.lose(link);
          this.stopDiscovery(link);
          link.sessions.clear();
          this.changed();
        }
      });
      client.onAny((ev) => this.fromLink(link, ev));
      let timer: ReturnType<typeof setTimeout>;
      const deadline = new Promise<void>((resolve) => { timer = setTimeout(resolve, LIST_WAIT_MS); });
      link.opening = Promise.race([client.connect().then(() => link.reading, () => {}), deadline]).finally(() => {
        clearTimeout(timer);
        link.opening = undefined;
      });
    }
    this.changed();
  }

  private refresh(link: DirectLink): Promise<void> {
    if (link.reading) return link.reading;
    this.stopDiscovery(link);
    const client = link.client!;
    const reading = client.request("bots.list", undefined, DISCOVERY_TIMEOUT_MS).then(({ bots }) => {
      if (this.links.get(link.peer.id) !== link || client.status !== "open") return;
      link.bots = serverBots(bots, link.peer);
      link.loaded = link.ready = true;
      link.failures = 0;
      this.changed();
    }, () => {
      if (this.links.get(link.peer.id) !== link || client.status !== "open") return;
      this.lose(link);
      const delay = Math.min(LIST_WAIT_MS, 250 * 2 ** link.failures++);
      link.retry = setTimeout(() => {
        if (this.links.get(link.peer.id) === link && client.status === "open") void this.refresh(link);
      }, delay);
      this.changed();
    }).finally(() => {
      if (link.reading === reading) link.reading = undefined;
    });
    return (link.reading = reading);
  }

  private fromLink(link: DirectLink, ev: BridgeEvent) {
    const peer = link.peer.id;
    if (!remoteOnly() || this.links.get(peer) !== link || link.client?.status !== "open") return;
    // An empty bot is the bridge's global list change. A qualified name from the wire has no authority here.
    if (ev.event === "bots.update" && (ev.bot === "" || bareBot(ev.bot))) {
      void this.refresh(link);
      return;
    }
    const bot = botRef(peer, ev.bot);
    if (!link.ready || !bot || !link.bots.some((row) => row.name === bot)) return;
    if (ev.event.startsWith("rooms.") || ev.event.startsWith("device.") ||
        ev.event === "folder.closed" || ev.event === "accounts.update" || ev.event === "platforms.update") return;

    const { event, thread } = ev as { event: string; thread?: string };
    if (event === "thread.added" || event === "thread.split") learnSession(link, bot, thread);
    if (event === "thread.removed" && thread) link.sessions.get(bot)?.delete(thread);
    if (ev.session !== undefined && !link.sessions.get(bot)?.has(ev.session)) return;
    if (ev.event === "bot.status" && !ev.session) {
      link.bots = link.bots.map((row) => row.name === bot ? { ...row, status: ev.status, running: ev.running } : row);
    }
    this.emit(chatEvent(peer, ev, bot));
  }

  private async list(): Promise<{ bots: Bot[] }> {
    if (!this.primaryRead) {
      const reading = this.primary.request("bots.list", undefined, LIST_WAIT_MS).then(({ bots }) => {
        const rows = serverBots(bots);
        if (this.primaryRead === reading) this.primaryBots = rows;
        return { bots: rows };
      }).finally(() => {
        if (this.primaryRead === reading) this.primaryRead = undefined;
      });
      this.primaryRead = reading;
    }
    // A server whose SSH tunnel is available has a bounded window to discover its bots on startup.
    const primary = this.primaryRead.catch((e) => {
      if (!this.primaryBots) throw e;
      return { bots: this.primaryBots.map((bot): Bot => ({ ...bot, status: "offline", running: false })) };
    });
    const [{ bots }] = await Promise.all([
      primary,
      Promise.all([...this.links.values()].map((link) => link.opening)),
    ]);
    return { bots: [...bots, ...[...this.links.values()].flatMap((link) => link.ready
      ? link.bots
      : link.bots.map((bot): Bot => ({ ...bot, status: "offline", running: false })))] };
  }

  async request<K extends Op>(op: K, params?: OpParams<K>): Promise<OpResult<K>> {
    if (!modeIsKnown()) await modeKnown();
    if (!remoteOnly()) return this.primary.request(op, params);
    const fields = params as Record<string, unknown> | undefined;
    const why = remoteRefusal(op, fields);
    if (why) throw { code: "remote_only", message: t(why), sent: false };
    if (op === "bots.list") return this.list() as Promise<OpResult<K>>;
    const bot = fields?.bot;
    if (op.startsWith("rooms.") && Array.isArray(fields?.members) && !fields.members.every(bareBot)) throw unavailable();
    if (typeof bot !== "string" || !bot.includes(":")) {
      return chatReply("", op, await this.primary.request(op, params)) as OpResult<K>;
    }

    const [id, name, ...rest] = bot.split(":");
    const link = this.links.get(id);
    if (!directBotOp(op)) throw unavailable();
    if (!link?.ready || !link.client || !bareBot(name) || rest.length || !link.bots.some((row) => row.name === bot)) throw offline();
    if (fields?.session != null &&
        (typeof fields.session !== "string" || !link.sessions.get(bot)?.has(fields.session))) throw unavailable();

    const result = await link.client.request(op, { ...fields, bot: name } as OpParams<K>);
    if (this.links.get(id) !== link || !link.ready) throw { code: "disconnected", message: t("remote.serverOffline") };
    learnFromReply(link, bot, op, result);
    return chatReply(id, op, result) as OpResult<K>;
  }
}

export const directBridge = new DirectBridge();
