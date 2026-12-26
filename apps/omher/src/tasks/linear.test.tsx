import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { setLang, t, type Lang } from "../i18n";
import { LinearState } from "./TasksPage";

const html = (res: Parameters<typeof LinearState>[0]["res"]) => renderToStaticMarkup(<LinearState res={res} bot="Demo" onApps={() => {}} />);

describe("the Linear source says only what was read", () => {
  it("a read that failed says so: neither connected nor missing, and no way to connect twice", () => {
    const got = html("unread");
    expect(got).toContain('data-testid="tasks-linear-unread"');
    expect(got).toContain(t("tasks.linearUnread", { bot: "Demo" }).replace(/'/g, "&#x27;"));
    expect(got).not.toMatch(/tasks-linear-(on|connect|apps)/);
  });

  it("a server in the config is named, and whether it is connected was not checked", () => {
    const got = html({ configured: true, server: "linear-work" });
    expect(got).toContain('data-testid="tasks-linear-on"');
    expect(got).toContain("linear-work");
    expect(got).toContain("Whether it is connected was not checked here");
    expect(got).toContain('data-testid="tasks-linear-apps"');
  });

  it("none in the config offers Apps; before the answer nothing is said", () => {
    expect(html({ configured: false, server: "" })).toContain('data-testid="tasks-linear-connect"');
    expect(html(null)).not.toContain("tasks-linear-");
  });

  it("each language has its own words for a failed read", () => {
    try {
      const said = (["en", "ko", "ja", "zh"] as Lang[]).map((l) => (setLang(l), t("tasks.linearUnread", { bot: "Demo" })));
      expect(new Set(said).size).toBe(4);
    } finally {
      setLang("en");
    }
  });
});
