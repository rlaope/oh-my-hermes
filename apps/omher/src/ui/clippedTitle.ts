import type { SyntheticEvent } from "react";

type Hover = Pick<SyntheticEvent<HTMLElement>, "currentTarget">;

function updateTitle(el: HTMLElement, fields: ArrayLike<Element>) {
  const title = Array.from(fields)
    .filter((field) => field.scrollWidth > field.clientWidth)
    .map((field) => field.textContent?.trim())
    .filter(Boolean)
    .join(" · ");
  if (title) el.title = title;
  else el.removeAttribute("title");
}

/** Only measure on intent. A live label or resized column can change since the last hover. */
export function clippedTitle({ currentTarget: el }: Hover) {
  updateTitle(el, [el]);
}

/** A picker description can shrink to zero. Reveal any clipped fields from anywhere in the row. */
export function clippedRowTitle({ currentTarget: row }: Hover) {
  updateTitle(row, row.children);
}
