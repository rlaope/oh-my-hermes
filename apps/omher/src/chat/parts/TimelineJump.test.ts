import { expect, it } from "vitest";
import type { MessageItem } from "../../state/store";
import { newMessages, readingPosition } from "./TimelineJump";

const message = (id: string, patch: Partial<MessageItem> = {}): MessageItem =>
  ({ kind: "user", ts: 10, id, text: "check it", ...patch });

it("counts new arrivals while allowing the same row to acquire its final id", () => {
  const at = readingPosition([message("local-1"), message("local-2", { inputId: "i" })]);
  const saved = [message("row-1"), message("row-2", { ts: 12, inputId: "i" })];
  expect(newMessages(at, saved)).toBe(0);
  expect(newMessages(at, [...saved, message("row-3")])).toBe(1);
  expect(newMessages(at, [...saved, message("reply", { kind: "assistant" })])).toBe(1);
  expect(newMessages(at, [message("local-1"), message("row-1")])).toBe(1);
});

it("keeps a queue row read and counts a genuinely different admission or timestamp", () => {
  const at = readingPosition([message("q-a", { admissionKey: "a" })]);
  expect(newMessages(at, [message("saved", { admissionKey: "a", ts: 30 })])).toBe(0);
  expect(newMessages(at, [message("saved", { admissionKey: "b" })])).toBe(1);
  expect(newMessages(readingPosition([message("1")]), [message("2", { ts: 14 })])).toBe(1);
});
