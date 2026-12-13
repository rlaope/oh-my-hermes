import type { Bot, OpMap } from "../lib/protocol";

export type RoomEvent = OpMap["rooms.log"]["result"]["events"][number];
type Member = NonNullable<OpMap["rooms.state"]["result"]["room_members"]>[number];

/** Hosted rooms can be announced by a sibling profile on this computer. A push is only an
 *  invalidation: the page still reads from its selected host, never from the sender of the event. */
export function affectsRoom(ev: { bot: string; room_ids: string[] }, id: string, bots: readonly Bot[]): boolean {
  return (!ev.room_ids?.length || ev.room_ids.includes(id)) && bots.some((b) => !b.host && b.name === ev.bot);
}

/** A poll returns fresh objects even when the names and handles used by every row are unchanged. */
export function sameMembers(a: Member[], b: Member[]): boolean {
  return a.length === b.length && a.every((m, i) => {
    const n = b[i];
    return m.member_id === n.member_id && m.profile === n.profile && m.handle === n.handle && m.display_name === n.display_name;
  });
}

type Options = { showBusy?: boolean; full?: boolean; keepErr?: boolean; poll?: boolean };

/** A push can arrive after Hermes took its snapshot but before the response reaches us. Keep one
 *  follow-up for changes, even in an idle room with no poller. Never queue a poll behind a slow read. */
export function createRoomRefresh(read: (opts: Options, current: () => boolean) => Promise<void>) {
  type Request = { next?: Options };
  let active: Request | undefined;

  async function load(opts: Options = {}): Promise<void> {
    if (active) {
      if (!opts.poll && (opts.full || !active.next?.full)) active.next = opts;
      return;
    }
    const request: Request = {};
    active = request;
    try {
      await read(opts, () => active === request);
    } finally {
      if (active === request) {
        active = undefined;
        if (request.next) void load(request.next);
      }
    }
  }

  return { load, cancel: () => { active = undefined; } };
}

export function mergeEventsBySeq(prev: RoomEvent[], incoming: RoomEvent[]): RoomEvent[] {
  if (incoming.length === 0) return prev;
  // Previous pages have already been reconciled. A strictly newer run needs no index or sort.
  // An unsequenced tail still belongs after every positive sequence, so take the general route then.
  const last = prev.at(-1)?.seq;
  if ((last === undefined || last > 0) &&
      incoming.every((e, i) => e.seq > (i ? incoming[i - 1].seq : last ?? 0))) {
    return prev.concat(incoming);
  }
  const bySeq = new Map<number, RoomEvent>();
  const unsequenced: RoomEvent[] = [];
  for (const e of prev) {
    if (e.seq > 0) bySeq.set(e.seq, e);
    else unsequenced.push(e);
  }
  for (const e of incoming) {
    if (e.seq > 0) bySeq.set(e.seq, e);
    else unsequenced.push(e);
  }
  const sequenced = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
  return unsequenced.length > 0 ? [...sequenced, ...unsequenced] : sequenced;
}
