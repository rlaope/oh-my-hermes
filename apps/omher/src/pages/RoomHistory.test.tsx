import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { RoomHistory, roomWindow } from "./RoomHistory";

it("mounts all small rooms and only recent messages when opening a long history", () => {
  for (const count of [1, 12, 96, 97, 600, 5000, 10200]) {
    const rows: number[] = [];
    const html = renderToStaticMarkup(<RoomHistory count={count} renderRow={(index) => {
      rows.push(index);
      return <span key={index}>{index}</span>;
    }} />);
    const expected = count <= 96 ? count : count - (Math.ceil(count / 16) - 3) * 16;
    expect(rows).toEqual(Array.from({ length: expected }, (_, i) => count - expected + i));
    expect(html.includes("rm-show-all")).toBe(count > 96);
    expect(rows.length).toBeLessThanOrEqual(96);
  }
});

it("covers every visible page and its neighbours for variable heights, dividers, and scrollbar jumps", () => {
  const pages = 640;
  let y = 20;
  const blocks = Array.from({ length: pages }, (_, i) => {
    const top = y;
    const bottom = top + [371, 1120, 6800, 1440, 95][i % 5];
    y = bottom + 16;
    return { top, bottom };
  });
  for (const offset of [0, 391, 397, 405, 407, 931, 1450, 95432, 248750, y - 900, y + 200]) {
    const bounds = vi.fn((i: number) => blocks[i]);
    const view = { top: offset, bottom: offset + 800 };
    const { start, end, anchor } = roomWindow(pages, view, bounds);
    expect(bounds.mock.calls.length).toBeLessThan(20);
    expect(start).toBeGreaterThanOrEqual(0);
    expect(end).toBeLessThanOrEqual(pages);
    expect(start).toBeLessThan(end);
    const visible = blocks.flatMap((b, i) => b.top < view.bottom && b.bottom > view.top ? [i] : []);
    expect(anchor).toBe(visible[0] ?? pages - 1);
    for (const i of visible) {
      expect(start).toBeLessThanOrEqual(Math.max(0, i - 1));
      expect(end).toBeGreaterThanOrEqual(Math.min(pages, i + 2));
    }
  }
});
