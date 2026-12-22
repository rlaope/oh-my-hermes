import { describe, expect, it } from "vitest";
import { browserOf, phoneOf, signInAsked, standalone, startState } from "./PhoneStart";

const IPHONE_SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Mobile/15E148 Safari/604.1";
const IPHONE_CHROME = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1";
const IPAD_DESKTOP = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Safari/605.1.15";
const ANDROID_CHROME = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36";
const SAMSUNG = "Mozilla/5.0 (Linux; Android 15; SM-S928N) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/27.0 Chrome/125.0.0.0 Mobile Safari/537.36";
const KAKAO_IOS = `${IPHONE_SAFARI} KAKAOTALK 10.9.0`;
const INSTAGRAM_ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36 Instagram 360.0.0.0";
const THREADS_IOS = `${IPHONE_SAFARI} Barcelona 360.0.0`;

const base = { online: true, conn: "open" as const, botsRead: true, bots: 2, signInAsked: false, otherServer: false };

describe("the first screen's state", () => {
  it("names each observable fact apart", () => {
    expect(startState(base)).toBe("connected");
    expect(startState({ ...base, bots: 0 })).toBe("nobots");
    expect(startState({ ...base, botsRead: false })).toBe("connecting");
    expect(startState({ ...base, conn: "connecting" })).toBe("connecting");
    expect(startState({ ...base, otherServer: true })).toBe("other");
    expect(startState({ ...base, conn: "closed" })).toBe("unreachable");
    expect(startState({ ...base, conn: "closed", signInAsked: true })).toBe("expired");
    expect(startState({ ...base, online: false })).toBe("offline");
  });

  it("puts a phone with no network before anything its server could say", () => {
    expect(startState({ ...base, online: false, conn: "closed", signInAsked: true })).toBe("offline");
  });

  it("never calls a live connection expired from an earlier sign-in answer", () => {
    expect(startState({ ...base, signInAsked: true })).toBe("connected");
  });
});

describe("which phone and browser", () => {
  it("tells iPhone, iPad in desktop mode and Android apart", () => {
    expect(phoneOf(IPHONE_SAFARI, 5)).toBe("ios");
    expect(phoneOf(IPAD_DESKTOP, 5)).toBe("ios");
    expect(phoneOf(IPAD_DESKTOP, 0)).toBeNull();
    expect(phoneOf(ANDROID_CHROME, 5)).toBe("android");
  });

  it("finds Safari and Chrome, and other browsers on each", () => {
    expect(browserOf(IPHONE_SAFARI, "ios")).toBe("safari");
    expect(browserOf(IPHONE_CHROME, "ios")).toBe("other");
    expect(browserOf(ANDROID_CHROME, "android")).toBe("chrome");
    expect(browserOf(SAMSUNG, "android")).toBe("other");
  });

  it("finds an app's own web view, where no browser menu is reachable", () => {
    expect(browserOf(KAKAO_IOS, "ios")).toBe("inapp");
    expect(browserOf(INSTAGRAM_ANDROID, "android")).toBe("inapp");
    expect(browserOf(THREADS_IOS, "ios")).toBe("inapp");
  });
});

describe("opened from a home screen icon", () => {
  const win = (modes: string[], iosStandalone?: boolean) => ({
    matchMedia: (q: string) => ({ matches: modes.some((m) => q.includes(m)) }) as MediaQueryList,
    navigator: { standalone: iosStandalone } as unknown as Navigator,
  });
  it("is seen from the display mode or iOS's own flag", () => {
    expect(standalone(win(["standalone"]))).toBe(true);
    expect(standalone(win([], true))).toBe(true);
    expect(standalone(win([]))).toBe(false);
  });
});

describe("an expired sign-in", () => {
  const answer = (init: Partial<Response>) => async () => ({ type: "basic", status: 200, ...init }) as Response;
  it("is a redirect or a refusal in place of the app's own file", async () => {
    expect(await signInAsked(answer({ type: "opaqueredirect", status: 0 }))).toBe(true);
    expect(await signInAsked(answer({ status: 403 }))).toBe(true);
    expect(await signInAsked(answer({ status: 200 }))).toBe(false);
    expect(await signInAsked(answer({ status: 404 }))).toBe(false);
  });
  it("is not assumed when the request itself fails", async () => {
    expect(await signInAsked(async () => { throw new TypeError("network"); })).toBe(false);
  });
});
