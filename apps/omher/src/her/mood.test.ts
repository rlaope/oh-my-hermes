import { describe, expect, it } from "vitest";
import { bubbleText, chatText, isCommand, DONE_MS, ERROR_MS, herState, LOOKS, TYPING_MS, type Signals } from "./mood";
import { isCalm, parsePrefs } from "./prefs";

const base: Signals = { turn: false, typedAt: null, asks: 0, ended: null, now: 100_000 };

describe("herState", () => {
  it("rests when nothing happens", () => {
    expect(herState(base)).toBe("idle");
  });

  it("listens while the person types, over everything else, and only for a moment after the last key", () => {
    expect(herState({ ...base, typedAt: base.now - 500, turn: true, asks: 2 })).toBe("typing");
    expect(herState({ ...base, typedAt: base.now - TYPING_MS - 1, turn: true })).toBe("working");
  });

  it("puts an open ask before a running turn", () => {
    expect(herState({ ...base, asks: 1, turn: true })).toBe("needs");
  });

  it("shows a finished turn for a short while and a failed one a little longer", () => {
    expect(herState({ ...base, ended: { ok: true, at: base.now - 1000 } })).toBe("done");
    expect(herState({ ...base, ended: { ok: true, at: base.now - DONE_MS - 1 } })).toBe("idle");
    expect(herState({ ...base, ended: { ok: false, at: base.now - 1000 } })).toBe("error");
    expect(herState({ ...base, ended: { ok: false, at: base.now - ERROR_MS - 1 } })).toBe("idle");
  });

  it("works on, whatever the last turn was, once a new one runs", () => {
    expect(herState({ ...base, turn: true, ended: { ok: false, at: base.now - 100 } })).toBe("working");
  });
});

describe("LOOKS", () => {
  it("keeps every weight between 0 and 1 and never smiles and worries at once", () => {
    for (const look of Object.values(LOOKS)) {
      for (const v of [look.happy, look.sad, look.surprised, look.lids, look.attention]) {
        expect(v).toBeGreaterThanOrEqual(0);
        expect(v).toBeLessThanOrEqual(1);
      }
      expect(look.happy > 0 && look.sad > 0).toBe(false);
    }
  });

  it("turns to the content, left of the panel, while the person types or something waits", () => {
    expect(LOOKS.typing.focus!.yaw).toBeLessThan(0);
    expect(LOOKS.needs.focus!.yaw).toBeLessThan(0);
    expect(LOOKS.idle.focus).toBeNull();
  });
});

describe("bubbleText", () => {
  it("keeps the first sentence or two as plain text", () => {
    expect(bubbleText("**Done.** The fix is in `gateway.py`. Three more notes follow. And more.")).toBe("Done. The fix is in gateway.py.");
  });

  it("drops code blocks, headings, list marks and link targets", () => {
    const md = "## Result\n\n- Opened [the PR](https://example.com/pr/1).\n\n```sh\nrm -rf build\n```\n";
    expect(bubbleText(md)).toBe("Result Opened the PR.");
  });

  it("cuts a long sentence with an ellipsis and says nothing for an empty answer", () => {
    const long = bubbleText("a".repeat(300), 40);
    expect(long.length).toBe(40);
    expect(long.endsWith("…")).toBe(true);
    expect(bubbleText("```\ncode only\n```")).toBe("");
  });

  it("reads Korean and Japanese sentence ends", () => {
    expect(bubbleText("끝났어요. 테스트도 통과했습니다. 세 번째 문장.")).toBe("끝났어요. 테스트도 통과했습니다.");
    expect(bubbleText("終わりました。次です。三つ目。")).toBe("終わりました。次です。");
  });
});

describe("prefs", () => {
  it("starts shown, unfolded, following the pointer, with motion left to the system", () => {
    expect(parsePrefs(null)).toEqual({ hidden: false, folded: false, gaze: true, calm: null, character: null, model: null });
    expect(parsePrefs("not json")).toEqual({ hidden: false, folded: false, gaze: true, calm: null, character: null, model: null });
  });

  it("reads back what was saved and ignores anything that is not a boolean", () => {
    expect(parsePrefs('{"hidden":true,"folded":true,"gaze":false,"calm":true}')).toEqual({ hidden: true, folded: true, gaze: false, calm: true, character: null, model: null });
    expect(parsePrefs('{"hidden":"yes","calm":1}')).toEqual({ hidden: false, folded: false, gaze: true, calm: null, character: null, model: null });
  });

  it("follows the system's reduce-motion until the person chooses", () => {
    const p = parsePrefs(null);
    expect(isCalm(p, true)).toBe(true);
    expect(isCalm(p, false)).toBe(false);
    expect(isCalm({ ...p, calm: false }, true)).toBe(false);
  });
});

describe("herState with the microphone", () => {
  it("listens while the composer's microphone records", () => {
    expect(herState({ ...base, listening: true, turn: true })).toBe("typing");
  });
});

describe("chatText", () => {
  it("keeps plain words and leaves out links, commands and code", () => {
    const md = "Done. The retry fix is up.\n\nCode https://github.com/a/b/blob/main/x.ts#L41\n\n$ pnpm test\n\n```sh\nrm -rf build\n```\nSee ~/work/app/notes.md for more.";
    const out = chatText(md);
    expect(out).toContain("Done. The retry fix is up.");
    for (const bad of ["http", "Code", "pnpm", "rm -rf"]) expect(out).not.toContain(bad);
    // a path inside a sentence stays, so the sentence still reads
    expect(chatText("The 502s on /v1/responses came from expired connections.")).toBe("The 502s on /v1/responses came from expired connections.");
  });

  it("stops at three sentences", () => {
    expect(chatText("One. Two. Three. Four. Five.")).toBe("One. Two. Three.");
  });

  it("knows a command the person sent from small talk", () => {
    expect(isCommand("/plan the release")).toBe(true);
    expect(isCommand("$skill run")).toBe(true);
    expect(isCommand("what changed today?")).toBe(false);
  });
});
