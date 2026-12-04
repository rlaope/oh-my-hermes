// node --test bench/many/ratchet.test.mjs: the ratchet passes today's numbers and fails each simulated regression.
import { test } from "node:test";
import assert from "node:assert/strict";
import { check } from "./ratchet.mjs";

const m = (v) => ({ median: v, min: v, max: v });
const bg = (o = {}) => ({ summary: { scenario: "bg", n: 8, mb: 1, updates: m(0), selHidden: m(0), rendersHidden: m(0), ...o } });
const park = (o = {}) => ({ summary: { scenario: "park", n: 8, mb: 1, parked: m(7), bufParkMB: m(8.7), snapMB: m(4), heapParkMB: m(18.3), ...o } });

test("today's numbers pass", () => assert.deepEqual(check([bg(), park()]).fails, []));

test("updates=5 fails", () => {
  const { fails } = check([bg({ updates: m(5) }), park()]);
  assert.equal(fails.length, 1);
  assert.match(fails[0], /updates 5 > 0/);
});

test("selHidden > 0 fails", () => assert.match(check([bg({ selHidden: m(3) }), park()]).fails[0], /selHidden 3/));

test("a hidden terminal rendering its rows fails on its own (updates and selHidden still 0)", () => {
  const { fails } = check([bg({ rendersHidden: m(1) }), park()]);
  assert.equal(fails.length, 1);
  assert.match(fails[0], /rendersHidden 1 > 0/);
});

test("a bg file without rendersHidden fails instead of passing", () =>
  assert.match(check([bg({ rendersHidden: undefined }), park()]).fails[0], /rendersHidden undefined/));

test("fewer than N-1 parked fails", () => assert.match(check([bg(), park({ parked: m(0) })]).fails[0], /parked 0 < 7/));

test("total over the ceiling fails (no parking keeps the buffers)", () => assert.match(check([bg(), park({ bufParkMB: m(66) })]).fails[0], /> ceiling 62/));

test("a missing scenario or an unknown size fails", () => {
  assert.match(check([bg()]).fails[0], /no park/);
  assert.match(check([bg(), park({ n: 20 })]).fails.join(" "), /no ceiling/);
});
