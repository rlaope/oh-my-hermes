import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { clippedTitle, clippedRowTitle } from "./clippedTitle";
import { CommandPicker, SkillPicker } from "../chat/parts/Skills";
import { ThreadPicker } from "../chat/parts/ThreadPicker";

function label(textContent: string, clientWidth: number, scrollWidth: number, children: HTMLElement[] = []) {
  return {
    textContent, clientWidth, scrollWidth, children,
    removeAttribute: vi.fn(),
  } as unknown as HTMLElement;
}

it("measures on hover and removes a stale title when the label fits", () => {
  const el = label(" A long name ", 40, 84);
  clippedTitle({ currentTarget: el });
  expect(el.title).toBe("A long name");
  Object.assign(el, { clientWidth: 84 });
  clippedTitle({ currentTarget: el });
  expect(el.removeAttribute).toHaveBeenCalledWith("title");
});

it("reveals only truncated fields, even when a description has no space left", () => {
  const row = label("", 90, 90, [label("/review", 60, 60), label("<path>", 30, 46), label("Review a file", 0, 84)]);
  clippedRowTitle({ currentTarget: row });
  expect(row.title).toBe("<path> · Review a file");
});

it("keeps picker names, hints and selection in the row without a duplicate native tooltip", () => {
  const props = { onPick: vi.fn(), onHover: vi.fn(), active: 0, popRef: null };
  const entry = { name: "review", description: "Review a file" };
  const html = renderToStaticMarkup(
    <>
      <SkillPicker {...props} items={[entry]} />
      <CommandPicker {...props} items={[{ ...entry, kind: "command", prefix: "/", hint: "<path>" }]} more={0} />
      <ThreadPicker {...props} bot="Kami" active />
    </>,
  );
  expect(html.match(/aria-selected="true"/g)).toHaveLength(3);
  expect(html).toContain("/review");
  expect(html).toContain("&lt;path&gt;");
  expect(html.match(/Review a file/g)).toHaveLength(2);
  expect(html).not.toContain("title=");
});
