import { describe, expect, it } from "vitest";
import { WriteQueue } from "./writeQueue";

const enc = new TextEncoder();
const dec = new TextDecoder();

function harness() {
  const calls: { id: number; text: string; release: () => void }[] = [];
  const q = new WriteQueue((id, b) => new Promise<void>((release) => calls.push({ id, text: dec.decode(b), release })));
  const settle = () => new Promise((r) => setTimeout(r, 0));
  return { q, calls, settle };
}

describe("write queue", () => {
  it("keeps what is typed before the session id and sends it first, in order", async () => {
    const { q, calls, settle } = harness();
    q.push(enc.encode("l"));
    q.push(enc.encode("s"));
    await settle();
    expect(calls).toHaveLength(0);
    q.setId(7);
    await settle();
    expect(calls.map((c) => [c.id, c.text])).toEqual([[7, "ls"]]);
  });

  it("one write at a time; what is typed meanwhile goes out together, after it", async () => {
    const { q, calls, settle } = harness();
    q.setId(1);
    q.push(enc.encode("a"));
    await settle();
    q.push(enc.encode("b"));
    q.push(enc.encode("c"));
    await settle();
    expect(calls.map((c) => c.text)).toEqual(["a"]);
    calls[0].release();
    await settle();
    expect(calls.map((c) => c.text)).toEqual(["a", "bc"]);
    calls[1].release();
    await settle();
    q.push(enc.encode("\r"));
    await settle();
    expect(calls.map((c) => c.text)).toEqual(["a", "bc", "\r"]);
  });

  it("a failed write does not stop the next ones", async () => {
    let n = 0;
    const sent: string[] = [];
    const q = new WriteQueue(async (_id, b) => {
      sent.push(dec.decode(b));
      if (n++ === 0) throw new Error("gone");
    });
    q.setId(1);
    q.push(enc.encode("x"));
    await new Promise((r) => setTimeout(r, 0));
    q.push(enc.encode("y"));
    await new Promise((r) => setTimeout(r, 0));
    expect(sent).toEqual(["x", "y"]);
  });

  it("after detach, what is typed waits for the next session id", async () => {
    const { q, calls, settle } = harness();
    q.setId(1);
    q.push(enc.encode("a"));
    await settle();
    calls[0].release();
    await settle();
    q.detach();
    q.push(enc.encode("b"));
    await settle();
    expect(calls).toHaveLength(1);
    q.setId(2);
    await settle();
    expect(calls.map((c) => [c.id, c.text])).toEqual([
      [1, "a"],
      [2, "b"],
    ]);
  });

  it("sends nothing after close", async () => {
    const { q, calls, settle } = harness();
    q.push(enc.encode("late"));
    q.close();
    q.setId(3);
    q.push(enc.encode("more"));
    await settle();
    expect(calls).toHaveLength(0);
  });
});
