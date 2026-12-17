import { afterEach, describe, expect, it } from "vitest";
import { setLang, t } from "../i18n";
import { machineFor, machinesWhy } from "./HermesMachines";

const atlas = { id: "atlas", label: "Atlas", target: "ssh://demo@atlas", agent_exec: true };

describe("the bots' switch on a Remote machines row (rule 105)", () => {
  afterEach(() => setLang("en"));

  it("finds the machine Hermes would resolve the label to (trimmed, any case)", () => {
    expect(machineFor([atlas], "atlas")).toBe(atlas);
    expect(machineFor([atlas], " ATLAS ")).toBe(atlas);
    expect(machineFor([atlas], "atlas-2")).toBeUndefined();
  });

  it("says why the switch cannot be used, in one line", () => {
    expect(machinesWhy(null)).toBe("");
    expect(machinesWhy({ supported: true, why: "", machines: [] })).toBe("");
    expect(machinesWhy({ supported: false, why: "old", machines: [] })).toBe("Needs Hermes 1.0.5 or newer");
    expect(machinesWhy({ supported: false, why: "missing", machines: [] })).toBe("Hermes is not on this computer.");
    expect(machinesWhy({ supported: true, why: "unread", machines: [] })).toBe("omher could not read Hermes' machines.");
  });

  it("has its words in every language", () => {
    for (const lang of ["ko", "ja", "zh"] as const) {
      setLang(lang);
      for (const key of ["hm.toggle", "hm.old", "hm.missing", "hm.unread", "hm.failed"] as const) {
        expect(t(key)).not.toBe(key);
      }
      expect(t("hm.hint", { name: "atlas" })).toContain("atlas");
    }
  });
});
