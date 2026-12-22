import { describe, expect, it } from "vitest";
import { lastPrintedLine } from "./agents";
import { filterTuiLine, isTuiNoise } from "./termLiveParse";

describe("termLiveParse 사이드바 터미널 노이즈 필터", () => {
  it("TUI 상태바·푸터 장식과 일반 출력 문장을 일관되게 분류한다", () => {
    expect(isTuiNoise("claude · ⏵⏵ bypass permissions on (shift+tab to cycle)")).toBe(true);
    expect(isTuiNoise("? for shortcuts")).toBe(true);
    expect(isTuiNoise("codex · running tests", false)).toBe(false);
    expect(isTuiNoise("codex · running tests", true)).toBe(true);
    expect(isTuiNoise("Finished refactoring the handler.")).toBe(false);
  });

  it("OmO/OMH Native 배너와 mem/branch/effort 상태바를 걸러내고 실제 출력만 남긴다", () => {
    const omoBanner = "(🐱 OmO Native by Q Kim) mem:hstack-7c9cfd75 3...";
    const omhStatus = "[♆ OMH Native v5.0.2] branch:main | ?1 claude-mythos-5-2 · effort medium";

    expect(isTuiNoise(omoBanner)).toBe(true);
    expect(isTuiNoise(omhStatus)).toBe(true);
    expect(isTuiNoise("Native v5.0.2 ready")).toBe(true);
    expect(isTuiNoise("mem:hstack-7c9cfd75")).toBe(true);
    expect(isTuiNoise("branch:feature/mobile effort high")).toBe(true);

    expect(filterTuiLine("  Implemented   retry jitter  ")).toBe("Implemented retry jitter");
    expect(filterTuiLine(omhStatus)).toBe("");
    expect(lastPrintedLine(["Implemented retry jitter", omoBanner, omhStatus])).toBe("Implemented retry jitter");
    expect(lastPrintedLine([omoBanner, omhStatus, "esc to interrupt"])).toBe("");
  });

  it("실측 유휴 상태바(컨텍스트/토큰, 모델:effort)와 입력창 플레이스홀더 노이즈를 걸러낸다", () => {
    const idleSamples = [
      "... 153K/1M (15.3%) (auto) claude-fable-5-2:med...",
      "153K/1M (15.3%) (auto)",
      "claude-fable-5-2:med",
      "Ask Hermes anything",
      "Type a message",
      "Send a message",
      "Ask anything",
    ];
    for (const sample of idleSamples) {
      expect(isTuiNoise(sample), sample).toBe(true);
      expect(filterTuiLine(sample), sample).toBe("");
    }
    expect(lastPrintedLine(["Running migration 004", ...idleSamples])).toBe("Running migration 004");
  });
});
