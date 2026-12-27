// Settings › General › Phone app › Show code: what a phone scans to find this computer and to know its key. The link comes
// from `omh mobile code`; it lets no phone in, which takes the command the app shows.
import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import type { PhoneCodes } from "../lib/protocol";
import { t } from "../i18n";
import { useStore } from "../state/store";

export function PhoneCode() {
  const { phoneCodes } = useStore();
  const [found, setFound] = useState<PhoneCodes | null>(null);
  const [failed, setFailed] = useState("");
  const [at, setAt] = useState(0);
  const [drawn, setDrawn] = useState<{ link: string; size: number; path: string } | null>(null);
  const [copied, setCopied] = useState("");
  const code = found?.codes[at];

  useEffect(() => {
    phoneCodes().then(setFound, (e: { message?: string }) => setFailed(t("page.failed", { error: e?.message ?? String(e) })));
  }, [phoneCodes]);

  useEffect(() => {
    if (!code) return;
    let alive = true;
    invoke<{ size: number; path: string }>("phone_code_qr", { link: code.link }).then(
      (d) => alive && setDrawn({ ...d, link: code.link }),
      () => {}, // the link below works without the picture
    );
    return () => {
      alive = false;
    };
  }, [code]);

  if (failed) return <p className="phone-code" role="alert">{failed}</p>;
  if (!found) return <p className="phone-code">{t("phoneApp.codeLoading")}</p>;
  if (!code) return <p className="phone-code" data-testid="phone-code-none">{t(found.omh === "ok" ? "phoneApp.codeNoSsh" : "phoneApp.codeNoOmh")}</p>;
  return (
    <div className="phone-code" data-testid="phone-code">
      {drawn?.link === code.link && (
        <svg viewBox={`-4 -4 ${drawn.size + 8} ${drawn.size + 8}`} role="img" aria-label={t("phoneApp.codeLabel", { host: code.host })} shapeRendering="crispEdges">
          <rect x={-4} y={-4} width="100%" height="100%" fill="#fff" />
          <path d={drawn.path} fill="#000" />
        </svg>
      )}
      <div>
        <p>{t("phoneApp.codeHow")}</p>
        {found.ssh === false && <p className="phone-code-warn">{t("phoneApp.codeSshOff")}</p>}
        <div className="phone-code-hosts" role="radiogroup" aria-label={t("phoneApp.codeAddress")}>
          {found.codes.map((c, i) => (
            <button type="button" role="radio" aria-checked={i === at} className={`st-btn${i === at ? " on" : ""}`} key={c.host} onClick={() => setAt(i)}>
              {c.host}
            </button>
          ))}
        </div>
        <p>{t("phoneApp.codeKey")}</p>
        {found.fingerprints.map((f) => (
          <code key={f}>{f}</code>
        ))}
        <button type="button" className="st-btn" onClick={() => void navigator.clipboard?.writeText(code.link).then(() => setCopied(code.link), () => {})}>
          {t(copied === code.link ? "phoneApp.codeCopied" : "phoneApp.codeCopy")}
        </button>
      </div>
    </div>
  );
}
