import { describe, expect, it } from "vitest";
import { phonesLine } from "./PhoneApp";

const phone = (name: string, id = name) => ({ id, name, since: 1 });
const state = (o: object) => ({ supported: true, on: true, open: true, phones: [], ...o });

describe("the phone app row's state", () => {
  it("says what is true: off, not open, nobody, or who", () => {
    expect(phonesLine(state({ on: false, open: false }))).toBe("Off. No phone can connect.");
    expect(phonesLine(state({ open: false }))).toMatch(/could not open/);
    expect(phonesLine(state({}))).toBe("On. No phone is connected.");
    expect(phonesLine(state({ phones: [phone("Pixel"), phone("Pixel"), phone("", "SHA256:x")] }))).toBe(
      "Connected: Pixel, a phone without a name",
    );
  });
});
