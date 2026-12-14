import type { ApprovalChoice, Bot, BridgeEvent, ClarifyAnswers, OpParams, VoiceSendOptions } from "../../omher/src/lib/protocol";
import { askOpen, initialState, reduce, type Action, type AppState, type ApprovalItem, type ChatItem, type ClarifyDraft, type ClarifyItem } from "../../omher/src/state/store";
import { forgetVoiceInfo } from "../../omher/src/chat/voice/speech";
import { MobileBridge, isMainBotName, type MobileOp } from "./transport";
import { readServers, saveServers } from "./preferences";
import { connectionFailure, needsAttention, sshTunnels, type ConnectionFailure, type Forward, type Server, type SshTunnels } from "./tunnel";

export type Ask = ApprovalItem | ClarifyItem;
export type Route = { serverId: string; bot: string };
export type ActivityKind = "connected" | "disconnected" | "started" | "replied" | "approval" | "question" | "completed" | "stopped" | "failed";
export type Activity = { id: number; at: number; serverId: string; bot?: string; kind: ActivityKind };
export type ServerView = {
  server: Server;
  status: "offline" | "connecting" | "online";
  failure: ConnectionFailure | null;
  turnState: AppState;
  opening: ReadonlySet<string>;
  sending: ReadonlySet<string>;
  answering: ReadonlySet<string>;
  epoch: number;
};

type Waiter = { bot: string; go: (run: boolean) => void };

type Link = {
  forward: Promise<Forward>;
  bridge?: MobileBridge;
  nativeStarted?: boolean;
  unsubscribe?: () => void;
  automatic: boolean;
  // Bots whose history this link already requested. A new link starts empty, so a reconnect rehydrates every chat.
  seen: Set<string>;
  // Background chat.open requests in flight, and those waiting for a free place.
  running: number;
  queue: Waiter[];
  refreshing: boolean;
  refreshAgain: boolean;
  // Roster reads asked and the newest one applied: a slower, older answer never undoes a newer one.
  rosterAsked: number;
  rosterApplied: number;
};

type Slot = {
  view: ServerView;
  link?: Link;
  teardown: Promise<void>;
  saved: boolean;
  resume: boolean;
  opening: Map<string, Promise<void>>;
  pending: Map<string, object>;
  showing: Set<string>;
  attempts: number;
  retry?: () => void;
  // Per bot name: how many times a roster read saw it leave. A bot listed again under the same name is a new bot,
  // so work and state of an earlier generation never reach it. Kept across reconnects.
  generations: Map<string, number>;
};

export type Schedule = (run: () => void, ms: number) => () => void;
type Options = {
  servers?: Server[]; ssh?: SshTunnels; bridge?: (forward: Forward) => MobileBridge; save?: typeof saveServers;
  /** Runs `run` after `ms` and returns a cancel function. Tests pass a manual clock. */
  schedule?: Schedule;
  /** True while the app is visible and the device reports a network. */
  active?: () => boolean;
};
type Snapshot = { servers: readonly ServerView[]; activity: readonly Activity[] };

const EVENTS = new Set([
  "turn.start", "turn.end", "delta", "message", "progress", "status", "thinking", "tool.start", "tool.end",
  "bot.status", "chat.bg", "chat.lost", "chat.reset", "chat.said", "approval.request", "clarify.request", "prompt.expired",
  "voice.stt.partial", "voice.stt.final", "voice.stt.error", "voice.tts.start", "voice.tts.chunk",
  "voice.tts.end", "voice.tts.fallback",
]);

// A chat's items array is replaced on every change, and whether an ask is still open reads only that array. So the
// open asks of one array are found once, not on every render of the bot list and Needs tab.
const openByItems = new WeakMap<ChatItem[], Ask[]>();
function openAsks(items: ChatItem[]): Ask[] {
  let open = openByItems.get(items);
  if (!open) {
    open = items.filter((item): item is Ask => (item.kind === "approval" || item.kind === "clarify") && askOpen(items, item));
    openByItems.set(items, open);
  }
  return open;
}

const askKey = (bot: string, kind: Ask["kind"], id: string) => JSON.stringify([bot, kind, id]);
export const routeKey = (route: Route) => JSON.stringify([route.serverId, route.bot]);
/** Where the shared voice hooks cache a bot's `voice.info` (useVoiceTarget's scope). */
export const voiceScope = ({ serverId, bot }: Route) => JSON.stringify(["mobile", serverId, bot]);
export const displayName = (bot: Bot) => bot.display_name || bot.name;
const connectionError = { code: "disconnected", message: "Server is disconnected", sent: false };
/** Waits before each automatic reconnect after an SSH server drops. After the last one, the app waits for the next
 *  foreground or network event, or for Reconnect. */
export const RECONNECT_DELAYS = [1_000, 2_000, 5_000, 10_000, 20_000, 30_000] as const;
/** Background history reads per server. The chat on screen never waits for this limit. */
export const BACKGROUND_OPENS = 3;

const defaultSchedule: Schedule = (run, ms) => {
  const timer = setTimeout(run, ms);
  return () => clearTimeout(timer);
};
const defaultActive = () => (typeof document === "undefined" || !document.hidden) &&
  (typeof navigator === "undefined" || navigator.onLine !== false);

export class MobileStore {
  readonly #slots = new Map<string, Slot>();
  readonly #listeners = new Set<() => void>();
  readonly #voiceListeners = new Set<(ev: BridgeEvent) => void>();
  readonly #ssh: SshTunnels | undefined;
  readonly #bridge: (forward: Forward) => MobileBridge;
  readonly #save: typeof saveServers;
  readonly #schedule: Schedule;
  readonly #active: () => boolean;
  #suspended = false;
  #activity: Activity[] = [];
  #snapshot: Snapshot = { servers: [], activity: [] };
  #seq = 0;
  #visible: Route | null = null;

  constructor(options: Options = {}) {
    this.#ssh = options.ssh ?? sshTunnels();
    this.#save = options.save ?? saveServers;
    this.#bridge = options.bridge ?? ((forward) => new MobileBridge(forward));
    this.#schedule = options.schedule ?? defaultSchedule;
    this.#active = options.active ?? defaultActive;
    for (const server of options.servers ?? readServers()) this.#slots.set(server.id, this.#slot(server, true));
    this.#publish();
  }

  #slot(server: Server, saved: boolean): Slot {
    return {
      view: { server, status: "offline", failure: null, turnState: initialState(), opening: new Set(),
        sending: new Set(), answering: new Set(), epoch: 0 },
      teardown: Promise.resolve(), saved, resume: false, opening: new Map(), pending: new Map(), showing: new Set(),
      attempts: 0, generations: new Map(),
    };
  }

  #publish() {
    this.#snapshot = { servers: [...this.#slots.values()].map((s) => s.view), activity: this.#activity };
    for (const listener of [...this.#listeners]) listener();
  }

  #update(slot: Slot, changes: Partial<ServerView>) {
    slot.view = { ...slot.view, ...changes };
    this.#publish();
  }

  #dispatch(slot: Slot, action: Action) {
    const turnState = reduce(slot.view.turnState, action);
    if (turnState !== slot.view.turnState) this.#update(slot, { turnState });
  }

  #record(slot: Slot, kind: ActivityKind, bot?: string) {
    this.#activity = [{ id: ++this.#seq, at: Date.now(), serverId: slot.view.server.id, bot, kind }, ...this.#activity].slice(0, 250);
    this.#publish();
  }

  #persist() {
    this.#save([...this.#slots.values()].filter((slot) => slot.saved).map((slot) => slot.view.server));
  }

  getSnapshot = () => this.#snapshot;
  subscribe = (listener: () => void) => {
    this.#listeners.add(listener);
    return () => { this.#listeners.delete(listener); };
  };
  view = (serverId: string) => this.#slots.get(serverId)?.view;

  connect(server: Server, token?: string): Promise<void> { return this.#connect(server, token, false); }

  async #connect(server: Server, token: string | undefined, automatic: boolean): Promise<void> {
    const slot = this.#slots.get(server.id) ?? this.#slot(server, false);
    if (slot.link) throw new Error("Connection already active");
    this.#cancelRetry(slot);
    this.#slots.set(server.id, slot);
    const prior = slot.teardown;
    const epoch = slot.view.epoch + 1;
    const link: Link = { forward: prior.then(async () => {
      if (slot.link !== link) throw connectionError;
      if (server.kind === "manual") return { port: server.port, token: token ?? "" };
      if (!this.#ssh) throw connectionError;
      link.nativeStarted = true;
      return this.#ssh.connect(server);
    }), automatic, seen: new Set(), running: 0, queue: [], refreshing: false, refreshAgain: false,
      rosterAsked: 0, rosterApplied: 0 };
    slot.link = link;
    this.#update(slot, { status: "connecting", failure: null, epoch });
    try {
      const forward = await link.forward;
      if (slot.link !== link) throw connectionError;
      const bridge = this.#bridge(forward);
      link.bridge = bridge;
      const offEvents = bridge.onAny((event) => {
        if (slot.link === link) this.#event(slot, event);
      });
      const offStatus = bridge.onStatus((status) => {
        if (status !== "closed" || slot.link !== link) return;
        // Only a server that was online counts as lost. A failed first setup or attempt reports through connect().
        const lost = slot.view.status === "online";
        this.#drop(slot, "connectionFailed");
        if (lost) this.#retry(slot);
      });
      link.unsubscribe = () => { offStatus(); offEvents(); };

      let timer: ReturnType<typeof setTimeout> | undefined;
      try {
        await Promise.race([
          bridge.connect(),
          new Promise<never>((_, reject) => { timer = setTimeout(() => reject(connectionError), 10_000); }),
        ]);
      } finally {
        clearTimeout(timer);
      }
      await this.#roster(slot, link);
      if (slot.link !== link) throw connectionError;
      slot.saved = true;
      slot.resume = server.kind === "ssh";
      slot.attempts = 0;
      this.#dispatch(slot, { type: "conn", status: "open" });
      this.#update(slot, { server, status: "online" });
      this.#persist();
      this.#record(slot, "connected");
      this.#loadExisting(slot, link);
    } catch (error) {
      const failure = connectionFailure(error, server.kind === "ssh" ? server.host : undefined);
      // A changed host key, a refused device key or a denied local network needs the person: no automatic attempt
      // until they reconnect. The iOS local-network hint may still clear on its own.
      if (needsAttention(failure)) slot.resume = false;
      if (slot.link === link) this.#drop(slot, failure);
      if (!slot.saved && !slot.link) {
        await slot.teardown;
        if (!slot.link && this.#slots.get(server.id) === slot) this.#slots.delete(server.id);
        this.#publish();
      }
      throw error;
    }
  }

  #drop(slot: Slot, failure: ConnectionFailure | null) {
    const link = slot.link;
    if (!link) return;
    const wasOnline = slot.view.status === "online";
    slot.link = undefined;
    link.unsubscribe?.();
    link.bridge?.close();
    for (const waiter of link.queue.splice(0)) waiter.go(false);
    slot.opening.clear();
    slot.pending.clear();
    slot.showing.clear();
    const server = slot.view.server;
    if (link.nativeStarted && this.#ssh) {
      const ssh = this.#ssh;
      const disconnect = ssh.disconnect(server.id);
      slot.teardown = Promise.allSettled([link.forward, disconnect]).then(async ([forward]) => {
        // A native permission dialog can delay tunnel registration until after
        // the first disconnect. Catch that late forward before reusing the ID.
        if (!link.bridge && forward.status === "fulfilled") await ssh.disconnect(server.id).catch(() => {});
      });
    }
    const turnState = reduce(slot.view.turnState, { type: "conn", status: "closed" });
    this.#update(slot, { turnState, status: "offline", failure, opening: new Set(), sending: new Set(), answering: new Set() });
    if (slot.saved && (wasOnline || !link.automatic)) this.#record(slot, "disconnected");
  }

  disconnect(id: string) {
    const slot = this.#slots.get(id);
    if (!slot) return;
    slot.resume = false;
    slot.attempts = 0;
    this.#cancelRetry(slot);
    this.#drop(slot, null);
  }

  remove(id: string) {
    this.disconnect(id);
    this.#slots.delete(id);
    this.#activity = this.#activity.filter((event) => event.serverId !== id);
    this.#persist();
    this.#publish();
  }

  suspendNetwork() {
    this.#suspended = true;
    for (const slot of this.#slots.values()) {
      this.#cancelRetry(slot);
      if (slot.resume) this.#drop(slot, "connectionFailed");
    }
  }

  /** The app is visible with a network again: try every dropped SSH server now, with a fresh retry budget. This also
   *  catches a loss detected late, after the app came back. */
  resumeNetwork() {
    this.#suspended = false;
    for (const slot of this.#slots.values()) {
      if (!slot.resume || slot.link) continue;
      this.#cancelRetry(slot);
      slot.attempts = 0;
      this.#reconnect(slot);
    }
  }

  #cancelRetry(slot: Slot) {
    slot.retry?.();
    slot.retry = undefined;
  }

  #mayReconnect(slot: Slot) {
    return slot.resume && !slot.link && slot.view.server.kind === "ssh" && this.#slots.get(slot.view.server.id) === slot &&
      !this.#suspended && this.#active();
  }

  #retry(slot: Slot) {
    this.#cancelRetry(slot);
    if (!this.#mayReconnect(slot)) return;
    const delay = RECONNECT_DELAYS[slot.attempts];
    if (delay === undefined) return;
    slot.attempts += 1;
    const cancel = this.#schedule(() => {
      if (slot.retry !== cancel) return;
      slot.retry = undefined;
      this.#reconnect(slot);
    }, delay);
    slot.retry = cancel;
  }

  #reconnect(slot: Slot) {
    if (!this.#mayReconnect(slot)) return;
    // The saved entry holds the confirmed pin. Never probe or accept another key here.
    void this.#connect(slot.view.server, undefined, true).catch(() => {
      if (!slot.link) this.#retry(slot);
    });
  }

  async #roster(slot: Slot, link: Link) {
    const asked = ++link.rosterAsked;
    const result = await link.bridge!.request("bots.list", {}, 15_000);
    if (slot.link !== link || asked < link.rosterApplied) return;
    link.rosterApplied = asked;
    const listed = result.bots.filter((bot) => bot && !bot.host && isMainBotName(bot.name));
    const bots = [...new Map(listed.map((bot) => [bot.name, bot])).values()];
    const { bots: current, botsRead } = slot.view.turnState;
    if (botsRead && JSON.stringify(current) === JSON.stringify(bots)) return;
    // Only a read that no longer lists a bot removes it. A disconnect keeps the roster, and a rename keeps the name.
    const names = new Set(bots.map((bot) => bot.name));
    const gone = new Set(botsRead ? current.filter((bot) => !names.has(bot.name)).map((bot) => bot.name) : []);
    if (gone.size) this.#retire(slot, link, gone, bots);
    else this.#dispatch(slot, { type: "bots", bots });
  }

  /** The server stopped listing `gone`: drop their chats, unread counts, asks, answers in flight, sends and reads,
   *  and start a new generation, so a bot listed again under the same name opens fresh. */
  #retire(slot: Slot, link: Link, gone: ReadonlySet<string>, bots: Bot[]) {
    const serverId = slot.view.server.id;
    for (const bot of gone) {
      forgetVoiceInfo(voiceScope({ serverId, bot }));
      slot.generations.set(bot, this.#generation(slot, bot) + 1);
      link.seen.delete(bot);
      slot.opening.delete(bot);
    }
    for (const waiter of link.queue.filter((item) => gone.has(item.bot))) {
      link.queue.splice(link.queue.indexOf(waiter), 1);
      waiter.go(false);
    }
    const owned = (key: string) => gone.has((JSON.parse(key) as [string])[0]);
    for (const key of [...slot.showing]) if (owned(key)) slot.showing.delete(key);
    for (const key of [...slot.pending.keys()]) if (owned(key)) slot.pending.delete(key);
    if (this.#visible?.serverId === serverId && gone.has(this.#visible.bot)) this.#visible = null;
    const { turnState } = slot.view;
    const chats = { ...turnState.chats };
    const unread = { ...turnState.unread };
    for (const bot of gone) {
      delete chats[bot];
      delete unread[bot];
    }
    const selectedBot = turnState.selectedBot !== null && gone.has(turnState.selectedBot) ? null : turnState.selectedBot;
    this.#update(slot, {
      turnState: { ...reduce(turnState, { type: "bots", bots }), chats, unread, selectedBot },
      opening: new Set(slot.opening.keys()),
      sending: new Set([...slot.view.sending].filter((bot) => !gone.has(bot))),
      answering: new Set(slot.pending.keys()),
    });
  }

  #generation(slot: Slot, bot: string) { return slot.generations.get(bot) ?? 0; }

  /** Names one generation of a chat: a bot removed and listed again under the same name gets another key. */
  chatKey = ({ serverId, bot }: Route) => {
    const slot = this.#slots.get(serverId);
    return JSON.stringify([serverId, bot, slot ? this.#generation(slot, bot) : 0]);
  };

  /** False once the chat behind `key` is gone: its server was removed or its bot left the roster. */
  isCurrentChat(key: string) {
    try {
      const [serverId, bot] = JSON.parse(key) as [string, string];
      return this.chatKey({ serverId, bot }) === key && this.#slots.has(serverId);
    } catch { return false; }
  }

  /** One roster read at a time per link. Updates that arrive during a read cause exactly one more read. */
  #refresh(slot: Slot, link: Link) {
    if (link.refreshing) {
      link.refreshAgain = true;
      return;
    }
    link.refreshing = true;
    void (async () => {
      do {
        link.refreshAgain = false;
        try {
          await this.#roster(slot, link);
          if (slot.link === link && slot.view.status === "online") this.#loadExisting(slot, link);
        } catch { /* the next update or reconnect reads again */ }
      } while (link.refreshAgain && slot.link === link);
      link.refreshing = false;
    })();
  }

  /** Reads the history of every listed bot this link has not read yet: all of them after a (re)connect, then only
   *  newly listed bots. The chat on screen goes first and skips the background limit. */
  #loadExisting(slot: Slot, link: Link) {
    const { server, turnState } = slot.view;
    const routes = turnState.bots.filter((bot) => !link.seen.has(bot.name)).map((bot) => ({ serverId: server.id, bot: bot.name }));
    const selected = (route: Route) => !!this.#visible && routeKey(this.#visible) === routeKey(route);
    routes.sort((a, b) => Number(selected(b)) - Number(selected(a)));
    for (const route of routes) void this.#open(route, !selected(route)).catch(() => {});
  }

  #permit(link: Link, bot: string): Promise<boolean> {
    if (link.running < BACKGROUND_OPENS) {
      link.running += 1;
      return Promise.resolve(true);
    }
    return new Promise((resolve) => link.queue.push({ bot, go: (run) => {
      if (run) link.running += 1;
      resolve(run);
    } }));
  }

  #release(link: Link) {
    link.running -= 1;
    if (link.running < BACKGROUND_OPENS) link.queue.shift()?.go(true);
  }

  /** The person opened a chat still waiting for a background place: drop the wait so it opens right away. */
  #promote(link: Link, bot: string) {
    const index = link.queue.findIndex((waiter) => waiter.bot === bot);
    if (index >= 0) link.queue.splice(index, 1)[0].go(false);
  }

  #event(slot: Slot, event: BridgeEvent) {
    if (event.event === "bots.update" && slot.link?.bridge) {
      this.#refresh(slot, slot.link);
      return;
    }
    if (event.session || !EVENTS.has(event.event) || !slot.view.turnState.bots.some((bot) => bot.name === event.bot)) return;
    if (event.event.startsWith("voice.")) {
      const routed = { ...event, bot: this.voiceKey({ serverId: slot.view.server.id, bot: event.bot }) };
      for (const listener of [...this.#voiceListeners]) listener(routed);
      return;
    }
    const previous = slot.view.turnState.chats[event.bot];
    const askKind = event.event === "approval.request" ? "approval" : event.event === "clarify.request" ? "clarify" : null;
    let newAsk = false;
    if (askKind && "request_id" in event) {
      const key = askKey(event.bot, askKind, event.request_id);
      newAsk = !slot.showing.has(key);
      slot.showing.add(key);
    }
    this.#dispatch(slot, { type: "event", ev: event, now: Date.now() });
    const current = slot.view.turnState.chats[event.bot];
    if (event.event === "message" && previous !== current && !previous?.items.some((item) => item.id === event.id)) {
      this.#record(slot, "replied", event.bot);
    }
    if (event.event === "turn.start" && !previous?.turn) this.#record(slot, "started", event.bot);
    if (event.event === "turn.end") {
      const kind = { done: "completed", ended: "stopped", interrupted: "stopped", error: "failed" }[event.outcome] as ActivityKind;
      if (kind) this.#record(slot, kind, event.bot);
    }
    if (newAsk) this.#record(slot, askKind === "approval" ? "approval" : "question", event.bot);
  }

  focus(route: Route | null) {
    if (this.#visible && (!route || routeKey(route) !== routeKey(this.#visible))) {
      const old = this.#slots.get(this.#visible.serverId);
      if (old) this.#update(old, { turnState: { ...old.view.turnState, selectedBot: null } });
    }
    this.#visible = route;
    if (!route) return;
    const slot = this.#slots.get(route.serverId);
    if (slot) this.#dispatch(slot, { type: "select", bot: route.bot });
  }

  open(route: Route) { return this.#open(route, false); }

  async #open({ serverId, bot }: Route, existingOnly: boolean): Promise<void> {
    const slot = this.#slots.get(serverId);
    const link = slot?.link;
    if (!slot || !link?.bridge || slot.view.status !== "online" || !slot.view.turnState.bots.some((b) => b.name === bot)) return;
    const outstanding = slot.opening.get(bot);
    if (outstanding) {
      if (!existingOnly) this.#promote(link, bot);
      await outstanding;
      const chat = slot.view.turnState.chats[bot];
      if (!existingOnly && (!chat?.loaded || chat.openError || chat.stale) && slot.link === link) return this.#open({ serverId, bot }, false);
      return;
    }
    link.seen.add(bot);
    const generation = this.#generation(slot, bot);
    // A read of a bot that has since left the roster must not fill the chat of a new bot with the same name.
    const current = () => slot.link === link && this.#generation(slot, bot) === generation;
    const work = (async () => {
      let permit = false;
      try {
        if (existingOnly) {
          permit = await this.#permit(link, bot);
          if (!permit || !current()) return;
        }
        const since = Date.now();
        const res = await link.bridge!.request("chat.open", { bot, ...(existingOnly ? { existing_only: true } : {}) }, 25_000);
        if (current()) this.#dispatch(slot, { type: "chat.opened", bot, res, since, now: Date.now() });
      } catch (error) {
        if (!current()) return;
        if (existingOnly) {
          // No saved chat yet is final for this link. Anything else may read again on the next roster update.
          if (!(typeof error === "object" && error && "code" in error && error.code === "not_found")) link.seen.delete(bot);
        } else {
          this.#dispatch(slot, { type: "chat.failed", bot, message: typeof error === "object" && error && "message" in error ? String(error.message) : "" });
        }
      } finally {
        if (permit) this.#release(link);
        if (current()) {
          slot.opening.delete(bot);
          this.#update(slot, { opening: new Set(slot.opening.keys()) });
        }
      }
    })();
    slot.opening.set(bot, work);
    this.#update(slot, { opening: new Set(slot.opening.keys()) });
    return work;
  }

  async send(route: Route, draft: string, voice?: VoiceSendOptions) {
    const text = draft.trim();
    const slot = this.#slots.get(route.serverId);
    const link = slot?.link;
    if (!slot || !link?.bridge || slot.view.status !== "online") throw connectionError;
    const bot = route.bot;
    const chat = slot.view.turnState.chats[bot];
    if (!text || !chat?.loaded || chat.stale || chat.openError || slot.view.sending.has(bot) || (!voice && chat.turn)) {
      throw { code: "not_ready", sent: false };
    }
    const id = `local-${++this.#seq}`;
    const epoch = slot.view.epoch;
    const generation = this.#generation(slot, bot);
    const same = () => this.#generation(slot, bot) === generation;
    this.#update(slot, { sending: new Set([...slot.view.sending, bot]) });
    this.#dispatch(slot, { type: "local.user", bot, id, text, now: Date.now() });
    try {
      const result = await link.bridge.request("chat.send", { bot, text, ...voice, auto_thread: false }, 45_000);
      if (slot.link === link && same()) this.#dispatch(slot, { type: "send.ok", bot, id, inputId: result.input_id, paused: result.paused, now: Date.now() });
    } catch (error) {
      if (slot.view.epoch === epoch && same()) {
        this.#dispatch(slot, { type: "send.failed", bot, id, error: "send_failed" });
      }
      throw error;
    } finally {
      if (slot.link === link && same()) this.#update(slot, { sending: new Set([...slot.view.sending].filter((b) => b !== bot)) });
    }
  }

  interrupt({ serverId, bot }: Route) {
    const slot = this.#slots.get(serverId);
    if (slot?.view.status !== "online" || !slot.link?.bridge) return Promise.reject(connectionError);
    return slot.link.bridge.request("chat.interrupt", { bot });
  }

  isAskActive(view: ServerView, bot: string, item: Ask) {
    const slot = this.#slots.get(view.server.id);
    return view.status === "online" && !!slot?.showing.has(askKey(bot, item.kind, item.request_id)) &&
      askOpen(view.turnState.chats[bot]?.items ?? [], item);
  }

  /** The asks of `bot` the person can answer now: open, shown on this connection, and on a server that is online. */
  activeAsks(view: ServerView, bot: string): readonly Ask[] {
    const items = view.turnState.chats[bot]?.items;
    const slot = this.#slots.get(view.server.id);
    if (view.status !== "online" || !items || !slot) return [];
    const open = openAsks(items);
    return open.length ? open.filter((item) => slot.showing.has(askKey(bot, item.kind, item.request_id))) : open;
  }

  askPending(view: ServerView, bot: string, item: Ask) { return view.answering.has(askKey(bot, item.kind, item.request_id)); }

  draftAsk({ serverId, bot }: Route, item: ClarifyItem, draft: ClarifyDraft) {
    const slot = this.#slots.get(serverId);
    if (slot && !this.askPending(slot.view, bot, item)) {
      this.#dispatch(slot, { type: "clarify.draft", bot, request_id: item.request_id, draft });
    }
  }

  async answer({ serverId, bot }: Route, item: Ask, value: ApprovalChoice | string | ClarifyAnswers) {
    const slot = this.#slots.get(serverId);
    const link = slot?.link;
    const request_id = item.request_id;
    const key = askKey(bot, item.kind, request_id);
    const current = slot?.view.turnState.chats[bot]?.items.find((row) => row.id === item.id);
    if (!slot || !link?.bridge || (current?.kind !== "approval" && current?.kind !== "clarify") ||
        !this.isAskActive(slot.view, bot, current) || slot.pending.has(key)) throw connectionError;
    const pending = {};
    const generation = this.#generation(slot, bot);
    const same = () => slot.link === link && this.#generation(slot, bot) === generation;
    slot.pending.set(key, pending);
    this.#update(slot, { answering: new Set(slot.pending.keys()) });
    try {
      if (item.kind === "approval") {
        const choice = value as ApprovalChoice;
        if (!item.choices.includes(choice)) throw new Error("Invalid approval choice");
        await link.bridge.request("approval.respond", { bot, request_id, choice });
        if (same()) this.#dispatch(slot, { type: "approval.resolved", bot, request_id, choice });
      } else {
        const response = typeof value === "string" ? { answer: value } : { answers: value };
        await link.bridge.request("clarify.respond", { bot, request_id, ...response });
        if (same()) this.#dispatch(slot, { type: "clarify.resolved", bot, request_id, answer: typeof value === "string" ? value : "", ...response });
      }
    } finally {
      if (slot.pending.get(key) === pending) {
        slot.pending.delete(key);
        this.#update(slot, { answering: new Set(slot.pending.keys()) });
      }
    }
  }

  /** Names a bot for the shared voice hooks: server, connection epoch, bot and the bot's generation. A reconnect or a
   *  bot that left the roster and came back under the same name makes older keys resolve to nothing. */
  voiceKey = ({ serverId, bot }: Route) => {
    const slot = this.#slots.get(serverId);
    return JSON.stringify([serverId, slot?.view.epoch, bot, slot ? this.#generation(slot, bot) : 0]);
  };

  /** The generation of `bot` on `serverId` (see voiceKey and chatKey). */
  botGeneration = (serverId: string, bot: string) => {
    const slot = this.#slots.get(serverId);
    return slot ? this.#generation(slot, bot) : 0;
  };

  voiceRoute(key: string) {
    try {
      const [serverId, epoch, bot, generation] = JSON.parse(key) as [string, number, string, number];
      const slot = this.#slots.get(serverId);
      if (slot?.view.epoch !== epoch || !isMainBotName(bot) || generation !== this.#generation(slot, bot) ||
          !slot.view.turnState.bots.some((b) => b.name === bot)) return;
      return { slot, bot, serverId };
    } catch { return; }
  }

  voiceRequest<K extends MobileOp>(key: string, op: K, fields: Omit<OpParams<K>, "bot">) {
    const route = this.voiceRoute(key);
    if (!route || route.slot.view.status !== "online" || !route.slot.link?.bridge) return Promise.reject(connectionError);
    return route.slot.link.bridge.request(op, { ...fields, bot: route.bot } as OpParams<K>, 45_000);
  }

  onVoiceEvent = (listener: (ev: BridgeEvent) => void) => {
    this.#voiceListeners.add(listener);
    return () => { this.#voiceListeners.delete(listener); };
  };
}

export const mobileStore = new MobileStore();
