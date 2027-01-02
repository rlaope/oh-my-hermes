import { afterEach, expect, it, vi } from "vitest";
import { trackBoard } from "./useBoardMotion";

function card(id: string, lane: string, left: number, top: number) {
  const cancel = vi.fn();
  return {
    dataset: {ticket: id}, isConnected: true,
    closest: () => ({dataset: {column: lane}}),
    getBoundingClientRect: vi.fn(() => ({left, top})),
    focus: vi.fn(), animate: vi.fn(() => ({cancel})), cancel,
  };
}

function scene(...cards: ReturnType<typeof card>[]) {
  const doc = Object.assign(new EventTarget(), {hidden: false, body: {}, activeElement: {}});
  const media = Object.assign(new EventTarget(), {matches: false});
  vi.stubGlobal("document", doc);
  vi.stubGlobal("window", {matchMedia: () => media});
  const board = Object.assign(new EventTarget(), {
    width: 900, scrollLeft: 0, scrollTop: 0,
    querySelectorAll: () => cards,
    getBoundingClientRect: vi.fn((): {left: number; top: number; width: number} => ({left: 0, top: 0, width: board.width})),
  });
  const tracker = trackBoard(board as unknown as HTMLDivElement);
  tracker.update();
  return {doc, media, board, cards, ...tracker};
}

afterEach(() => vi.unstubAllGlobals());

it("glides the replacement from the old lane and shifts its sibling, without replaying on a poll", () => {
  const first = card("A", "pending", 10, 10);
  const sibling = card("B", "pending", 10, 110);
  const s = scene(first, sibling);
  expect(first.animate).not.toHaveBeenCalled();
  s.board.scrollLeft = 50;
  s.board.scrollTop = 10;
  const moved = card("A", "running", 160, 0);
  const shifted = card("B", "pending", -40, 0);
  s.cards.splice(0, 2, shifted, moved);
  s.update();
  expect(moved.animate).toHaveBeenCalledWith([
    expect.objectContaining({transform: "translate3d(-200px,0px,0)"}), expect.anything(),
  ], expect.objectContaining({duration: 360}));
  expect(shifted.animate).toHaveBeenCalledWith([
    expect.objectContaining({transform: "translate3d(0px,100px,0)"}), expect.anything(),
  ], expect.objectContaining({duration: 240}));
  s.update();
  expect(moved.getBoundingClientRect).toHaveBeenCalledTimes(1);
  expect(moved.animate).toHaveBeenCalledTimes(1);
  expect(moved.cancel).not.toHaveBeenCalled();
  s.dispose();
  expect(moved.cancel).toHaveBeenCalledOnce();
  expect(shifted.cancel).toHaveBeenCalledOnce();
});

it("resets on a width change, skips reduced and hidden motion and cancels when hidden", () => {
  const s = scene(card("A", "pending", 0, 0));
  const move = (lane: string, left: number) => {
    const replacement = card("A", lane, left, 0);
    s.cards[0] = replacement;
    s.update();
    return replacement;
  };
  s.board.width = 720;
  expect(move("running", 180).animate).not.toHaveBeenCalled();
  s.media.matches = true;
  expect(move("reviewing", 360).animate).not.toHaveBeenCalled();
  s.media.matches = false;
  const running = move("running", 180);
  expect(running.animate).toHaveBeenCalledOnce();
  s.doc.hidden = true;
  s.doc.dispatchEvent(new Event("visibilitychange"));
  expect(running.cancel).toHaveBeenCalledOnce();
  expect(move("done", 540).animate).not.toHaveBeenCalled();
  s.doc.hidden = false;
  s.update();
  expect(s.cards[0].animate).not.toHaveBeenCalled();
  s.dispose();
});

it("does not move unchanged cards for a scroll, or replay a prior run's positions", () => {
  const s = scene(card("A", "pending", 16, 100));
  s.board.scrollTop = 50;
  const scrolled = card("A", "pending", 16, 50);
  const added = card("B", "running", 250, 50);
  s.cards.splice(0, 1, scrolled, added);
  s.update();
  expect(scrolled.animate).not.toHaveBeenCalled();
  expect(added.animate).not.toHaveBeenCalled();
  s.dispose();
  s.cards[0] = card("A", "done", 660, 50);
  const next = trackBoard(s.board as unknown as HTMLDivElement);
  next.update();
  expect(s.cards[0].animate).not.toHaveBeenCalled();
  next.dispose();
});

it("restores the focused ticket after reparenting without stealing focus from the composer", () => {
  for (const composerFocused of [false, true]) {
    const first = card("A", "pending", 0, 0);
    const s = scene(first);
    const event = new Event("focusin");
    Object.defineProperty(event, "target", {value: {closest: () => first}});
    s.board.dispatchEvent(event);
    s.board.dispatchEvent(new Event("focusout"));
    first.isConnected = false;
    s.doc.activeElement = composerFocused ? {} : s.doc.body;
    const moved = card("A", "running", 180, 0);
    s.cards[0] = moved;
    s.update();
    if (composerFocused) expect(moved.focus).not.toHaveBeenCalled();
    else expect(moved.focus).toHaveBeenCalledWith({preventScroll: true});
    s.dispose();
  }
});

it("introduces a new batch once when the planner gives way to work", () => {
  const s = scene(card("plan", "running", 180, 0));
  const work = card("A", "running", 180, 0);
  const review = card("review", "pending", 0, 0);
  s.cards.splice(0, 1, work, review);
  s.update();
  s.update();
  expect(work.animate).toHaveBeenCalledOnce();
  expect(review.animate).toHaveBeenCalledWith(expect.any(Array), expect.objectContaining({delay: 35}));
  s.dispose();
});
