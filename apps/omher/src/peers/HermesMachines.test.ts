import { afterEach, describe, expect, it } from "vitest";
import { setLang, t } from "../i18n";
import { machineFor, machinesWhy } from "./HermesMachines";

const atlas = { id: "atlas", label: "Atlas", target: "ssh://demo@atlas", agent_exec: true };

describe("the bots' switch on a Remote machines row (rule 105)", () => {
  afterEach(() => setLang("en"));

  const peer = { label: " ATLAS ", host: "demo@ATLAS" };

  it("matches the label and host without regard to case and defaults to port 22", () => {
    expect(machineFor([atlas], peer)).toBe(atlas);
    expect(machineFor([atlas], { ...peer, port: 22 })).toBe(atlas);
    const explicit = { ...atlas, target: "ssh://demo@atlas:22" };
    expect(machineFor([explicit], peer)).toBe(explicit);
    const custom = { ...atlas, target: "ssh://atlas:2222" };
    expect(machineFor([custom], { label: "atlas", host: "Atlas", port: 2222 })).toBe(custom);
    expect(machineFor([atlas], { ...peer, label: "atlas-2" })).toBeUndefined();
  });

  it("refuses the same label on a different SSH target even when bots are already allowed", () => {
    for (const target of ["", "atlas", "ssh://demo@other", "ssh://Demo@atlas", "ssh://atlas", "ssh://demo@atlas:2222", "ssh://demo@atlas/path"]) {
      expect(machineFor([{ ...atlas, target }], peer)).toBe("conflict");
    }
    expect(machineFor([atlas], { ...peer, port: 2222 })).toBe("conflict");
    expect(machineFor([atlas], { ...peer, host: "atlas" })).toBe("conflict");
  });

  it("distinguishes a missing label from ambiguous labels and IDs", () => {
    const renamed = { ...atlas, label: "other" };
    expect(machineFor([renamed], peer)).toBeUndefined();
    expect(machineFor([atlas, renamed], peer)).toBe("conflict");
    expect(machineFor([atlas, { ...atlas, id: "second", label: " atlas " }], peer)).toBe("conflict");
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
      for (const key of ["hm.toggle", "hm.old", "hm.missing", "hm.unread", "hm.conflict", "hm.failed"] as const) {
        expect(t(key)).not.toBe(key);
      }
      expect(t("hm.hint", { name: "atlas" })).toContain("atlas");
    }
  });
});
