import { afterEach, expect, it, vi } from "vitest";
import { LiveUtteranceHold } from "./liveUtteranceHold";

function setup() {
  vi.useFakeTimers();
  vi.stubGlobal("window", { setTimeout, clearTimeout });
  const host = {
    busy: vi.fn(() => false), watch: vi.fn(() => vi.fn()),
    stop: vi.fn(), submit: vi.fn(), repeat: vi.fn(),
  };
  const hold = new LiveUtteranceHold(host);
  const say = (text: string) => {
    const word = { speaker: "user" as const, text, startMs: 0, endMs: 1 };
    hold.heard(word);
    return word;
  };
  hold.delegationCreated("early", []);
  return { hold, host, say };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("blocks standby during pending handoffs, not forever for a transcript alone", () => {
  const { hold, host, say } = setup();
  expect(hold.pending).toBe(true);
  vi.advanceTimersByTime(8000);
  expect(hold.pending).toBe(false);
  const word = say("Check");
  expect(hold.pending).toBe(true);
  vi.advanceTimersByTime(1500);
  expect(hold.pending).toBe(false);
  expect(host.submit).not.toHaveBeenCalled();
  const last = say("Again");
  hold.delegationCreated("new", [word, last]);
  vi.advanceTimersByTime(1499);
  expect(hold.pending).toBe(true);
  vi.advanceTimersByTime(1);
  expect(hold.pending).toBe(false);
  expect(host.submit).toHaveBeenCalledOnce();
});

it("asks once after matching speech settles, without replaying the refused words", () => {
  const { hold, host, say } = setup();
  const word = say("delete");
  hold.delegationCreated("early", [{ ...word }]);
  vi.advanceTimersByTime(1500);
  expect(host.repeat).not.toHaveBeenCalled();
  hold.delegationCreated("early", [word]);
  expect(host.repeat).toHaveBeenCalledExactlyOnceWith("early", false);
  hold.delegationCreated("late", [word]);
  const next = say("list");
  hold.delegationCreated("early", [word, next]);
  hold.delegationCreated("fresh", [word, next]);
  vi.advanceTimersByTime(9000);
  expect(host.repeat).toHaveBeenCalledOnce();
  expect(host.submit).toHaveBeenCalledExactlyOnceWith("fresh", { prompt: "list", context: "User: list" });
});

it("expires once even when the provider repeats the id without words", () => {
  const { hold, host, say } = setup();
  vi.advanceTimersByTime(7999);
  hold.delegationCreated("early", []);
  expect(host.repeat).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(host.repeat).toHaveBeenCalledExactlyOnceWith("early", false);
  expect(host.watch).not.toHaveBeenCalled();
  hold.delegationCreated("early", [say("unrelated")]);
  vi.advanceTimersByTime(9000);
  expect(host.repeat).toHaveBeenCalledOnce();
  expect(host.submit).not.toHaveBeenCalled();
});

it.each([true, false])("lets a fresh delegation supersede the orphan (matched: %s)", matched => {
  const { hold, host, say } = setup();
  const word = say("list");
  if (matched) hold.delegationCreated("early", [word]);
  hold.delegationCreated("fresh", [word]);
  hold.delegationCreated("early", [word]);
  vi.advanceTimersByTime(9000);
  expect(host.repeat).not.toHaveBeenCalled();
  expect(host.submit).toHaveBeenCalledExactlyOnceWith("fresh", { prompt: "list", context: "User: list" });
});

it("never promotes a repeat-only hold on a replacement with no matching words", () => {
  const { hold, host, say } = setup();
  hold.delegationCreated("early", [say("delete")]);
  hold.delegationCreated("other", []);
  vi.advanceTimersByTime(9000);
  expect(host.submit).not.toHaveBeenCalled();
  expect(host.repeat).toHaveBeenCalledExactlyOnceWith("early", false);
});

it("does not replay refused speech when a new id arrives after expiry", () => {
  const { hold, host, say } = setup();
  const word = say("delete");
  vi.advanceTimersByTime(8000);
  expect(host.repeat).toHaveBeenCalledExactlyOnceWith("early", false);
  hold.delegationCreated("late", [word]);
  vi.advanceTimersByTime(1600);
  expect(host.submit).not.toHaveBeenCalled();
});

it("defers an expiring warning while the user is still speaking", () => {
  const { hold, host, say } = setup();
  vi.advanceTimersByTime(7900);
  say("please");
  vi.advanceTimersByTime(200);
  expect(host.repeat).not.toHaveBeenCalled();
  say(" check");
  vi.advanceTimersByTime(1500);
  expect(host.repeat).toHaveBeenCalledExactlyOnceWith("early", false);
  expect(host.submit).not.toHaveBeenCalled();
});

it("honors trailing cancellation before asking for a repeat", () => {
  const { hold, host, say } = setup();
  hold.delegationCreated("early", [say("delete")]);
  say(" stop");
  vi.advanceTimersByTime(9000);
  expect(host.stop).toHaveBeenCalledOnce();
  expect(host.repeat).not.toHaveBeenCalled();
  expect(host.submit).not.toHaveBeenCalled();
});

it.each(["dispose", "busy"])("does not interrupt on orphan expiry: %s", state => {
  const { hold, host } = setup();
  if (state === "dispose") hold.dispose();
  else host.busy.mockReturnValue(true);
  vi.advanceTimersByTime(9000);
  expect(host.repeat).not.toHaveBeenCalled();
  expect(host.submit).not.toHaveBeenCalled();
  expect(host.stop).not.toHaveBeenCalled();
});