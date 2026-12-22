import { expect, it } from "vitest";
import { LiveStandby } from "./liveStandby";

it("starts a new quiet minute when a short renderer stall outlasts the audio window", () => {
  const idle = new LiveStandby();
  for (let now = 0; now < 60_000; now += 150) expect(idle.poll(now, true)).toBe(false);
  expect(idle.poll(60_350, true)).toBe(false);
  for (let i = 1; i < 400; i++) expect(idle.poll(60_350 + i * 150, true)).toBe(false);
  expect(idle.poll(120_350, true)).toBe(true);
});

it("counts only a continuous quiet minute, never the time spent on work or a suspended page", () => {
  const idle = new LiveStandby();
  let now = 0;
  const poll = (quiet = true) => idle.poll(now += 150, quiet);
  const almost = () => { for (let i = 0; i < 399; i++) expect(poll()).toBe(false); };
  expect(poll()).toBe(false);
  almost();
  expect(poll(false)).toBe(false);
  almost();
  idle.reset();
  almost();
  now += 80_000;
  expect(poll()).toBe(false);
  almost();
  expect(poll()).toBe(true);
});
