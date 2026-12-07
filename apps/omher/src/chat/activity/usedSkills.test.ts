import { describe, expect, it, vi } from "vitest";
import { createStore, type BridgeLike } from "../../state/store";
import { skillDescription, skillName, usedSkillCatalog } from "./usedSkills";
function fixture(fail = false) {
  const request = vi.fn(async (op: string) => {
    if (op === "skills.list") {
      if (fail) throw new Error("unavailable");
      return { skills: [{ name: "plan", description: "<b>plain text</b>" }] };
    }
    return {};
  });
  const store = createStore({ request } as unknown as BridgeLike);
  return { store, request };
}
describe("used skill catalogue", () => {
  it("is lazy, shares a bot's cached lookup across its folder / thread turns", async () => {
    const { store, request } = fixture();
    expect(request).not.toHaveBeenCalled();
    const first = usedSkillCatalog(store, "fold:kami:thread:one");
    expect(usedSkillCatalog(store, "kami")).toBe(first);
    expect(usedSkillCatalog(store, "fold:kami:folder")).toBe(first);
    expect(await first).toEqual([{ name: "plan", description: "<b>plain text</b>" }]);
    expect(request).toHaveBeenCalledExactlyOnceWith("skills.list", { bot: "kami" });
  });
  it("uses longest known SSH identity and never retries failed hover reads", async () => {
    const { store, request } = fixture(true);
    store.getState().threads["peer:kami"] = [];
    expect(await usedSkillCatalog(store, "fold:peer:kami:a:b")).toEqual([]);
    expect(await usedSkillCatalog(store, "peer:kami")).toEqual([]);
    expect(request).toHaveBeenCalledExactlyOnceWith("skills.list", { bot: "peer:kami" });
  });
  it("preserves full CJK names and unknown names with no invented description", () => {
    const long = "매우긴스킬이름-日本語-".repeat(12);
    expect(skillName(long)).toBe(`/${long}`);
    expect(skillName("/plan")).toBe("/plan");
    expect(skillDescription("/plan", [{ name: "plan", description: "<b>plain</b>" }])).toBe("<b>plain</b>");
    expect(skillDescription(long, [])).toBe("");
  });
});
