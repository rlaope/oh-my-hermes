import { expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { createElement } from "react";
import { late, useLate } from "./late";

const now = () => {
  let got: ReturnType<typeof useLate> | undefined;
  renderToString(createElement(() => ((got = useLate()), null)));
  return got!;
};
it("keeps every result, two of one bot too, until it is dropped", () => {
  late.add({ bot: "kami", name: "Kami", text: "one", bad: true, form: { who: "me", cleared: "" } });
  late.add({ bot: "kami", name: "Kami", text: "two", bad: false });
  const [one, two] = now().items;
  expect([one.text, two.text]).toEqual(["one", "two"]);
  expect(two.n).toBeGreaterThan(one.n);
  late.drop(one);
  late.drop(one);
  expect(now().items).toEqual([two]);
  late.drop(two);
  expect(now().items).toEqual([]);
});
