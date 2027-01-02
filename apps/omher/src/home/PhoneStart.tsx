import "./phone-start.css";
import { useEffect, useId, useState, useSyncExternalStore } from "react";
import type { BridgeStatus } from "../lib/bridge";
import type { Bot } from "../lib/protocol";
import { useBridgeAttestation } from "../state/store";
import mark from "../assets/omher-mark.png";
import { AV, Avatar } from "../ui";
import { t } from "../i18n";
import { phonePage, serverLabel, useServerMode } from "../app/remote";
import { NARROW_QUERY } from "../app/narrow";
import { FirstReply, type Interruption } from "./FirstReplyCard";
import { clearGreetingSnapshot, greetingOwnerScope } from "./firstReply";

export type StartState = "connected" | "connecting" | "expired" | "nobots" | "other" | "unreachable" | "offline";
export type Phone = "ios" | "android";
export type Browser = "safari" | "chrome" | "inapp" | "other";

const PROBLEM: ReadonlySet<StartState> = new Set(["expired", "unreachable", "offline"]);

/** One state per fact the phone can observe: no network on the phone, the address answering with a sign-in instead of
 *  the app, the relay closed without either, the bot list not read yet, this server showing another server's bots. */
export function startState(i: {
  online: boolean;
  conn: BridgeStatus;
  botsRead: boolean;
  bots: number;
  signInAsked: boolean;
  otherServer: boolean;
}): StartState {
  if (!i.online) return "offline";
  if (i.conn === "open") {
    if (!i.botsRead) return "connecting";
    if (i.otherServer) return "other";
    return i.bots > 0 ? "connected" : "nobots";
  }
  if (i.signInAsked) return "expired";
  return i.conn === "connecting" ? "connecting" : "unreachable";
}

export function phoneOf(ua: string, touchPoints: number): Phone | null {
  if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && touchPoints > 1)) return "ios";
  if (/Android/.test(ua)) return "android";
  return null;
}

/** Apps that open links in their own web view, where neither Safari's share sheet nor Chrome's menu is reachable. */
const IN_APP = /FBAN|FBAV|FB_IAB|Instagram|Barcelona|Line\/|KAKAOTALK|NAVER\(inapp|DaumApps|everytimeApp|Snapchat|musical_ly|BytedanceWebview|Twitter|GSA\/|; wv\)/;

export function browserOf(ua: string, phone: Phone | null): Browser {
  if (IN_APP.test(ua)) return "inapp";
  if (phone === "ios") return /CriOS|FxiOS|EdgiOS|OPiOS/.test(ua) ? "other" : "safari";
  if (phone === "android") return /Chrome\//.test(ua) && !/SamsungBrowser|EdgA|OPR\/|Firefox|YaBrowser|UCBrowser/.test(ua) ? "chrome" : "other";
  return "other";
}

export function standalone(w: Pick<Window, "matchMedia" | "navigator">): boolean {
  const mode = (q: string) => typeof w.matchMedia === "function" && w.matchMedia(q).matches;
  return mode("(display-mode: standalone)") || mode("(display-mode: fullscreen)") || (w.navigator as { standalone?: boolean }).standalone === true;
}

/** Cloudflare Access answers an expired session's request with a redirect to its sign-in page (or a refusal) instead of
 *  the file; the relay socket only sees a close. A same-origin file read with redirects left unfollowed tells them apart. */
export async function signInAsked(read: typeof fetch = fetch): Promise<boolean> {
  try {
    const r = await read("/manifest.webmanifest", { redirect: "manual", cache: "no-store", credentials: "same-origin" });
    return r.type === "opaqueredirect" || r.status === 401 || r.status === 403;
  } catch {
    return false;
  }
}

/** Chrome's own install offer on a phone-width page, held until the person asks for it. Closing it (or a prompt the
 *  browser refuses) is the answer for this visit: a later offer is held back and never shown. A desktop-width window
 *  keeps the browser's own offer. */
type InstallOffer = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: "accepted" | "dismissed" }> };
type OfferState = { offer: InstallOffer | null; declined: boolean };
let offerState: OfferState = { offer: null, declined: false };
const offerSubs = new Set<() => void>();
const setOffer = (next: OfferState) => {
  offerState = next;
  offerSubs.forEach((f) => f());
};
if (typeof window !== "undefined" && phonePage()) {
  window.addEventListener("beforeinstallprompt", (e) => {
    if (typeof window.matchMedia !== "function" || !window.matchMedia(NARROW_QUERY).matches) return;
    e.preventDefault();
    if (!offerState.declined) setOffer({ offer: e as InstallOffer, declined: false });
  });
}
const useOffer = () =>
  useSyncExternalStore(
    (f) => (offerSubs.add(f), () => offerSubs.delete(f)),
    () => offerState,
    () => offerState,
  );

async function promptInstall() {
  const held = offerState.offer;
  if (!held) return;
  setOffer({ offer: null, declined: false });
  try {
    await held.prompt();
    if ((await held.userChoice).outcome === "dismissed") setOffer({ offer: null, declined: true });
  } catch {
    setOffer({ offer: null, declined: true });
  }
}

export const useOnline = () =>
  useSyncExternalStore(
    (f) => {
      window.addEventListener("online", f);
      window.addEventListener("offline", f);
      return () => {
        window.removeEventListener("online", f);
        window.removeEventListener("offline", f);
      };
    },
    () => navigator.onLine !== false,
    () => true,
  );

function safeSessionStorage() {
  try { return typeof sessionStorage === "undefined" ? null : sessionStorage; } catch { return null; }
}

function StateGlyph({ state }: { state: StartState }) {
  return (
    <svg className="ps-glyph" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {state === "connected" && <path d="m3.5 8.3 3 2.9 6-6.4" />}
      {state === "connecting" && <circle className="ps-pulse" cx="8" cy="8" r="2.5" fill="currentColor" stroke="none" />}
      {state === "nobots" && (
        <>
          <circle cx="8" cy="8" r="5.75" />
          <path d="M8 7.25v3.5M8 5.1v.01" />
        </>
      )}
      {state === "other" && <path d="M2.75 5.5h9l-2.5-2.5M13.25 10.5h-9l2.5 2.5" />}
      {state === "expired" && (
        <>
          <rect x="3.25" y="7.25" width="9.5" height="6" rx="1.25" />
          <path d="M5.5 7.25V5.5a2.5 2.5 0 0 1 5 0v1.75" />
        </>
      )}
      {(state === "unreachable" || state === "offline") && <path d="M2.5 6.2a8 8 0 0 1 11 0M4.6 8.6a5 5 0 0 1 6.8 0M7 11.1a1.6 1.6 0 0 1 2 0M2.5 2.5l11 11" />}
    </svg>
  );
}

function SafariArt() {
  return (
    <svg className="ps-art" viewBox="0 0 120 168" fill="none" aria-hidden="true">
      <rect className="ps-art-body" x="18" y="4" width="84" height="160" rx="16" />
      <rect className="ps-art-line" x="28" y="22" width="64" height="5" rx="2.5" />
      <rect className="ps-art-line ps-art-soft" x="28" y="34" width="46" height="5" rx="2.5" />
      <rect className="ps-art-sheet" x="24" y="64" width="72" height="66" rx="8" />
      <rect className="ps-art-line ps-art-soft" x="32" y="74" width="40" height="5" rx="2.5" />
      <rect className="ps-art-line ps-art-soft" x="32" y="88" width="48" height="5" rx="2.5" />
      <rect className="ps-art-pick" x="28" y="98" width="64" height="16" rx="5" />
      <rect className="ps-art-mark" x="33" y="101.5" width="9" height="9" rx="2" />
      <path className="ps-art-mark" d="M37.5 104v4M35.5 106h4" />
      <rect className="ps-art-line ps-art-strong" x="46" y="103.5" width="38" height="5" rx="2.5" />
      <path className="ps-art-line-s" d="M18 142h84" />
      <circle className="ps-art-dot" cx="40" cy="153" r="1.6" />
      <path className="ps-art-mark" d="M57.5 148h-2v8h9v-8h-2M60 151.5v-9M57.8 144.7 60 142.5l2.2 2.2" />
      <g className="ps-art-mark">
        <circle cx="76" cy="153" r="1.3" />
        <circle cx="80.5" cy="153" r="1.3" />
        <circle cx="85" cy="153" r="1.3" />
      </g>
      <circle className="ps-ring" cx="80.5" cy="153" r="9" />
      <circle className="ps-ring" cx="60" cy="150" r="9" />
    </svg>
  );
}

function ChromeArt() {
  return (
    <svg className="ps-art" viewBox="0 0 120 168" fill="none" aria-hidden="true">
      <rect className="ps-art-body" x="18" y="4" width="84" height="160" rx="16" />
      <rect className="ps-art-sheet" x="26" y="14" width="56" height="12" rx="6" />
      <g className="ps-art-mark">
        <circle cx="92" cy="16" r="1.3" />
        <circle cx="92" cy="20" r="1.3" />
        <circle cx="92" cy="24" r="1.3" />
      </g>
      <circle className="ps-ring" cx="92" cy="20" r="9" />
      <rect className="ps-art-sheet" x="48" y="34" width="50" height="62" rx="8" />
      <rect className="ps-art-line ps-art-soft" x="55" y="44" width="30" height="5" rx="2.5" />
      <rect className="ps-art-line ps-art-soft" x="55" y="56" width="36" height="5" rx="2.5" />
      <rect className="ps-art-pick" x="51" y="66" width="44" height="16" rx="5" />
      <rect className="ps-art-mark" x="55" y="69.5" width="6" height="9" rx="1.5" />
      <path className="ps-art-mark" d="M58 71.5v4M56.6 74.2 58 75.6l1.4-1.4" />
      <rect className="ps-art-line ps-art-strong" x="64" y="71.5" width="26" height="5" rx="2.5" />
      <rect className="ps-art-line ps-art-soft" x="28" y="108" width="64" height="5" rx="2.5" />
      <rect className="ps-art-line ps-art-soft" x="28" y="120" width="44" height="5" rx="2.5" />
    </svg>
  );
}

function InAppArt() {
  return (
    <svg className="ps-art" viewBox="0 0 120 168" fill="none" aria-hidden="true">
      <rect className="ps-art-body" x="18" y="4" width="84" height="160" rx="16" />
      <path className="ps-art-line-s" d="M18 30h84" />
      <path className="ps-art-line-s" d="m30 13 -4 4 4 4" />
      <rect className="ps-art-line ps-art-soft" x="40" y="15" width="34" height="5" rx="2.5" />
      <g className="ps-art-mark">
        <circle cx="84" cy="17" r="1.3" />
        <circle cx="88.5" cy="17" r="1.3" />
        <circle cx="93" cy="17" r="1.3" />
      </g>
      <circle className="ps-ring" cx="88.5" cy="17" r="9" />
      <rect className="ps-art-sheet" x="26" y="104" width="68" height="48" rx="8" />
      <rect className="ps-art-pick" x="30" y="110" width="60" height="16" rx="5" />
      <circle className="ps-art-mark" cx="38.5" cy="118" r="4.5" />
      <path className="ps-art-mark" d="m37 119.5 3-3M38.6 116.5H40v1.4" />
      <rect className="ps-art-line ps-art-strong" x="47" y="115.5" width="36" height="5" rx="2.5" />
      <rect className="ps-art-line ps-art-soft" x="34" y="136" width="40" height="5" rx="2.5" />
    </svg>
  );
}

function CopyAddress() {
  const [copied, setCopied] = useState<"idle" | "ok" | "failed">("idle");
  const address = location.origin;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(address);
      setCopied("ok");
    } catch {
      setCopied("failed");
    }
  };
  return (
    <div className="ps-copy">
      <span className="ps-address" data-testid="phone-address">{address}</span>
      <button type="button" className="ps-btn ps-quiet" data-testid="phone-copy" onClick={() => void copy()}>
        {t("home.copyAddress")}
      </button>
      <p className="ps-note" role="status" data-testid="phone-copy-status">
        {copied === "ok" ? t("home.copied") : copied === "failed" ? t("home.copyFailed") : ""}
      </p>
    </div>
  );
}

export function InstallHelp({ phone, browser, id, labelId }: { phone: Phone | null; browser: Browser; id: string; labelId: string }) {
  const [shown, setShown] = useState<Phone>(phone ?? "ios");
  const { offer: chromeOffer, declined } = useOffer();
  if (browser === "inapp") {
    const android = phone === "android";
    // the server's address only: a link that brought the person here may carry more than Chrome should be handed
    const intent = `intent://${location.host}/#Intent;scheme=https;package=com.android.chrome;end`;
    return (
      <section className="ps-guide" id={id} aria-labelledby={labelId} data-testid="phone-install" data-guide="inapp">
        <InAppArt />
        <h3 className="ps-guide-h">{t("home.inapp.title")}</h3>
        <p className="ps-note">{t("home.inapp.body")}</p>
        <p className="ps-note">{t(android ? "home.inapp.androidHow" : "home.inapp.iosHow")}</p>
        {android && (
          <a className="ps-btn ps-quiet ps-link" href={intent} data-testid="phone-open-chrome">
            {t("home.inapp.openChrome")}
          </a>
        )}
        <CopyAddress />
      </section>
    );
  }
  const ios = shown === "ios";
  const elsewhere = ios ? browser !== "safari" && phone === "ios" : browser !== "chrome" && phone === "android";
  const steps = ios
    ? (["home.install.ios1", "home.install.ios2", "home.install.ios3"] as const)
    : (["home.install.android1", "home.install.android2", "home.install.android3"] as const);
  return (
    <section className="ps-guide" id={id} aria-labelledby={labelId} data-testid="phone-install" data-guide={shown}>
      {ios ? <SafariArt /> : <ChromeArt />}
      <h3 className="ps-guide-h">{t(ios ? "home.install.ios" : "home.install.android")}</h3>
      {elsewhere && <p className="ps-note">{t(ios ? "home.install.iosSafari" : "home.install.androidChrome")}</p>}
      <ol className="ps-steps">
        {steps.map((k) => (
          <li key={k}>{t(k)}</li>
        ))}
      </ol>
      {!ios && chromeOffer && (
        <button type="button" className="ps-btn ps-quiet" data-testid="phone-install-prompt" onClick={() => void promptInstall()}>
          {t("home.install.prompt")}
        </button>
      )}
      {!ios && declined && <p className="ps-note" role="status">{t("home.install.declined")}</p>}
      <p className="ps-note">{t("home.install.none")}</p>
      {elsewhere && <CopyAddress />}
      <button type="button" className="ps-switch" data-testid="phone-install-other" onClick={() => setShown(ios ? "android" : "ios")}>
        {t(ios ? "home.install.showAndroid" : "home.install.showIos")}
      </button>
    </section>
  );
}

export const LABEL: Record<StartState, Parameters<typeof t>[0]> = {
  connected: "home.connected",
  connecting: "home.state.connecting",
  nobots: "home.state.nobots",
  other: "home.state.other",
  expired: "home.state.expired",
  unreachable: "home.state.unreachable",
  offline: "home.state.offline",
};

/** A phone's first arrival at its server: who it reached, one way in, and adding an icon only if the person asks. */
export function PhoneStart({
  conn,
  botsRead,
  bots,
  onEnter,
}: {
  conn: BridgeStatus;
  botsRead: boolean;
  bots: Pick<Bot, "name" | "display_name" | "host">[];
  onEnter: () => void;
}) {
  const online = useOnline();
  const server = useServerMode();
  const attestation = useBridgeAttestation();
  // Only an explicit server-attested owner scope received on this live primary bridge
  // connection (produced by remote/server.mjs from verified Access claims + server) may
  // carry a greeting draft across socket replacements or reloads. Without one, isolate
  // strictly to the live connection id (fail-closed; never open an extra socket or guess).
  const ownerReady =
    botsRead && server.mode === "local" && conn === "open" && attestation.ready && attestation.connection !== null;
  const owner = ownerReady ? greetingOwnerScope(attestation.ownerScope) : null;
  const scope = ownerReady ? (owner ? `owner:${owner}` : attestation.connection) : null;
  // Only the reason for a warning survives replacement of the keyed form.
  const [interruption, setInterruption] = useState<Interruption>(null);
  const [greetingOpen, setGreetingOpen] = useState(false);
  const [asked, setAsked] = useState(false);

  // a sign-in once asked for stays asked for through the retries in between, until the link opens again
  useEffect(() => {
    if (!online) return;
    if (conn === "open") {
      setAsked(false);
      return;
    }
    if (conn !== "closed") return;
    let alive = true;
    void signInAsked().then((required) => {
      if (alive && required) setAsked(true);
    });
    return () => {
      alive = false;
    };
  }, [conn, online]);

  const state = startState({ online, conn, botsRead, bots: bots.length, signInAsked: asked, otherServer: server.mode === "remote" });
  useEffect(() => {
    if (state === "expired" || state === "other") {
      clearGreetingSnapshot(safeSessionStorage());
      setInterruption(null);
    }
  }, [state]);
  const enter = () => {
    clearGreetingSnapshot(safeSessionStorage());
    onEnter();
  };
  const help =
    state === "connected" ? t("home.connectionHelp")
    : state === "other" ? t("home.help.other", { server: serverLabel(server) })
    : t(`home.help.${state}`);
  const problem = PROBLEM.has(state);
  const status = (
    <span role="status" className={`ps-state ps-st-${state}`} data-testid="phone-state" data-state={state}>
      <StateGlyph state={state} />
      {t(LABEL[state])}
    </span>
  );

  return (
    <section className="hm-welcome ps" data-testid="phone-welcome" data-state={state}>
      <div className="hm-brand">
        <img src={mark} width={32} height={32} alt="" />
        {t("home.product")}
      </div>
      <h2>
        {t("home.welcomeTitle")} <span>{t("home.welcomeAccent")}</span>
      </h2>
      <p>{t("home.welcomeBody")}</p>
      <div className="hm-connection ps-conn">
        {problem ? (
          <div className="ps-conn-row">
            <div className="ps-conn-head">
              {status}
              <span className="ps-host">{location.host}</span>
            </div>
            <p className="ps-help" data-testid="phone-state-help">{help}</p>
          </div>
        ) : (
          <details>
            <summary>
              {status}
              <span className="ps-host">{location.host}</span>
            </summary>
            <p data-testid="phone-state-help">{help}</p>
          </details>
        )}
        {(state === "connected" || state === "other") &&
          bots.map((b) => (
            <div className="hm-profile" key={b.name}>
              <Avatar bot={b.name} size={AV.md} />
              <strong>{b.display_name}</strong>
            </div>
          ))}
      </div>
      {state === "expired" ? (
        <button type="button" className="hm-open ps-btn" data-testid="phone-signin" onClick={() => location.reload()}>
          {t("home.signInAgain")}
        </button>
      ) : (
        <button type="button" className={greetingOpen ? "ps-add ps-btn" : "hm-open ps-btn"} data-testid="phone-open" onClick={enter}>
          {t("home.useNow")}
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M4 12h16m-7-7 7 7-7 7" />
          </svg>
        </button>
      )}
      <PhoneInstallHelp />
      {((state === "connected" && ownerReady) || state === "nobots" || state === "unreachable" || (state === "offline" && scope !== null)) && (
        <FirstReply key={scope ?? state} state={state} bots={bots} owner={owner} onEnter={enter}
          initialNotice={interruption} onRisk={setInterruption} onVisibility={setGreetingOpen} />
      )}
    </section>
  );
}

export function PhoneInstallHelp({ settings = false }: { settings?: boolean }) {
  const [guide, setGuide] = useState(false);
  const guideId = useId();
  const toggleId = useId();
  if (standalone(window)) return null;
  const phone = phoneOf(navigator.userAgent, navigator.maxTouchPoints ?? 0);
  const content = (
    <>
      <button
        type="button"
        className="ps-add ps-btn"
        id={toggleId}
        data-testid="phone-add-home"
        aria-expanded={guide}
        aria-controls={guide ? guideId : undefined}
        onClick={() => setGuide((v) => !v)}
      >
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
          <rect x="2.75" y="2.75" width="10.5" height="10.5" rx="2.5" />
          <path d="M8 5.5v5M5.5 8h5" />
        </svg>
        {t("home.addToHome")}
        <span className="ps-optional">{t("home.addOptional")}</span>
      </button>
      {guide && <InstallHelp phone={phone} browser={browserOf(navigator.userAgent, phone)} id={guideId} labelId={toggleId} />}
    </>
  );
  return settings ? <div className="st-grp ps-settings">{content}</div> : content;
}
