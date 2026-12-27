import { afterEach, describe, expect, it } from "vitest";
import { en } from "../../omher/src/i18n/en";
import { ja } from "../../omher/src/i18n/ja";
import { ko } from "../../omher/src/i18n/ko";
import { zh } from "../../omher/src/i18n/zh";
import { pickLang, setLang, t, TEXTS } from "./texts";

afterEach(() => setLang("en"));

describe("the words of the app's own screens", () => {
  it("have the same slots and the same code in every language", () => {
    const parts = (s: string) => [...s.matchAll(/\{\w+\}|`[^`]+`/g)].map((m) => m[0]).sort();
    for (const [key, [first, ...rest]] of Object.entries(TEXTS)) for (const s of rest) expect(parts(s), `${key}: ${s}`).toEqual(parts(first));
  });

  it("say the same as the chat where both speak of one thing", () => {
    const omher = (key: string) => [en, ko, ja, zh].map((d) => (d as Record<string, string>)[key]);
    for (const [key, row] of Object.entries(TEXTS)) if (key.startsWith("help.")) expect(row, key).toEqual(omher(key.replace("help.", "phone.app.")));
    expect(TEXTS.check).toEqual(omher("phone.app.checkComputer"));
    expect(TEXTS["home.title"]).toEqual(omher("phone.app.status"));
    expect(TEXTS["home.notConnected"]).toEqual(omher("phone.app.notConnected"));
    expect(TEXTS["home.phoneSettings"]).toEqual(omher("phone.app.phoneSettings"));
    expect(TEXTS.retry).toEqual(omher("phone.app.tryAgain"));
  });

  it("follow the chat's language, then the phone's", () => {
    expect(pickLang("ja", ["ko-KR"])).toBe("ja");
    expect(pickLang(null, ["fr-FR", "zh-Hant-TW", "ko"])).toBe("zh");
    expect(pickLang("xx", ["de"])).toBe("en");
    setLang("ko");
    expect(t("ago.m", { n: 3 })).toBe("3분 전");
  });
});
