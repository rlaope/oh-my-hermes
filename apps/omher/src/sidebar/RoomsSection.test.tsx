// The sidebar's "Made elsewhere (N)" group (BOUNDARY rule 98) starts collapsed, but stands open while it holds the
// selected room or a search is on, so neither hides behind a count; its toggle names the list it controls.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, type AppState } from "../state/store";
import type { Bot, OpMap } from "../lib/protocol";

type Room = OpMap["rooms.list"]["result"]["rooms"][number];

let current: AppState & { openRooms: () => void } = { ...initialState(), openRooms: () => undefined };
vi.mock("../state/store", async (orig) => ({ ...(await orig<typeof import("../state/store")>()), useStore: () => current }));
const { RoomsSection } = await import("./RoomsSection");

const bot = (name: string) => ({ name, display_name: name, status: "online", running: false }) as Bot;
const room = (room_id: string, name: string, origin?: Room["origin"], updated_at?: number): Room => ({
  room_id,
  name,
  members: ["alpha", "beta"],
  disbanded: false,
  ...(origin ? { origin } : {}),
  ...(updated_at !== undefined ? { updated_at } : {}),
});
const ROOMS = [room("r-script", "Script test", "elsewhere"), room("r-own", "Ops", "omher"), room("r-old", "Old")];

function render(needle: string, roomId: string | null, rooms: Room[] = ROOMS): string {
  const base = initialState();
  current = {
    ...base,
    bots: [bot("alpha"), bot("beta")],
    rooms,
    ui: { ...base.ui, view: "rooms", roomId, roomsCreating: false },
    openRooms: () => undefined,
  };
  return renderToStaticMarkup(<RoomsSection needle={needle} />);
}

const button = (html: string, testId: string) => new RegExp(`<button[^>]*data-testid="${testId}"[^>]*>`).exec(html)?.[0] ?? "";
const toggle = (html: string) => button(html, "side-rooms-elsewhere");

beforeEach(() => {
  current = { ...initialState(), openRooms: () => undefined };
});

describe("rooms made elsewhere", () => {
  it("fold under one collapsed row while nothing in them is selected or searched", () => {
    const html = render("", "r-own");
    expect(toggle(html)).toContain('aria-expanded="false"');
    expect(html.match(/data-testid="side-room-r-[^"]*"/g)).toEqual([
      'data-testid="side-room-r-own"',
      'data-testid="side-room-r-old"',
    ]);
  });

  it("stand open when the selected room is one of them (rooms.loaded may pick it first)", () => {
    const html = render("", "r-script");
    expect(toggle(html)).toContain('aria-expanded="true"');
    expect(button(html, "side-room-r-script")).toContain('aria-current="page"');
    expect(button(html, "side-room-more-r-script")).toContain('aria-label="Room actions for Script test"');
  });

  it("stand open while a search is on, so a match among them shows", () => {
    const html = render("script", null);
    expect(toggle(html)).toContain('aria-expanded="true"');
    expect(html).toContain('data-testid="side-room-r-script"');
  });

  it("the toggle controls the group's list by id and its chevron is hidden from screen readers", () => {
    const html = render("", null);
    const id = /aria-controls="([^"]+)"/.exec(toggle(html))?.[1];
    expect(id).toBeTruthy();
    expect(html).toContain(`id="${id}"`);
    expect(html).toMatch(/<span class="side-rooms-chevron" aria-hidden="true"><svg/);
  });
});

describe("quiet room cue and bulk selection entry", () => {
  it("shows a quiet-days label only on rooms idle for 7+ days and exposes bulk selection", () => {
    const nowSec = Math.floor(Date.now() / 1000);
    const html = render("", "r-fresh", [
      room("r-fresh", "Fresh", "omher", nowSec - 2 * 86_400),
      room("r-quiet", "Stale", "omher", nowSec - 12 * 86_400),
    ]);
    expect(html).not.toContain('data-testid="side-room-quiet-r-fresh"');
    expect(html).toContain('data-testid="side-room-quiet-r-quiet"');
    expect(html).toContain("12d quiet");
    expect(html).toContain('data-testid="side-rooms-select"');
  });

  it("hides the bulk selection button when there is only one active room", () => {
    const nowSec = Math.floor(Date.now() / 1000);
    const html = render("", "r-only", [room("r-only", "Only", "omher", nowSec - 60)]);
    expect(html).not.toContain('data-testid="side-rooms-select"');
  });
});
