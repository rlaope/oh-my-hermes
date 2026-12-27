import { useCallback, useEffect, useRef, useState } from "react";
import type { Backend } from "../backend";
import { agoText, batteryTone, countText, DASH, loadRatio, loadText, osText, pctText, powerText, progressText, ratio, show, uptimeText, usageText } from "../format";
import { t } from "../texts";
import { networkBlocked } from "../../../omher/src/phone/homeNetwork";
import { asLinkError, type ConfigView, type LinkError, type MobileStatus } from "../types";
import { Cells, ErrorNotice, Metric, needsSetup, PhoneSettings, Rule, Spinner, type Tone, whyNot } from "../ui";

export const POLL_MS = 10_000;

interface Props {
  be: Backend;
  config: ConfigView;
  /** Android's question about the home network is open. */
  asking: boolean;
  onSetup: () => void;
  onOpen: () => void;
}

/** The status payload, polled every 10 s while the app is in front (paused while it is hidden). */
function useStatus(be: Backend, host: string | undefined, asking: boolean) {
  const [status, setStatus] = useState<MobileStatus | null>(null);
  const [error, setError] = useState<LinkError | null>(null);
  const [at, setAt] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const mounted = useRef(false);

  const poll = useCallback(async () => {
    if (inFlight.current || document.hidden) return;
    inFlight.current = true;
    setBusy(true);
    try {
      const s = await be.status();
      // A late response from the previous computer must never be saved with the new computer's label.
      if (!mounted.current) return;
      setStatus(s);
      setError(null);
      setAt(Date.now());
      // the widget reads the last good payload; a failed save does not change what the screen shows
      be.widgetSnapshotSave(s).catch(() => undefined);
    } catch (e) {
      setError(whyNot(asLinkError(e), host));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }, [be, host]);

  useEffect(() => {
    mounted.current = true;
    // a try that Android blocks would hold up the chat's first connection until it times out
    const ask = () => {
      if (!(asking && host && networkBlocked(host))) void poll();
    };
    ask();
    const timer = setInterval(ask, POLL_MS);
    const onVis = () => {
      if (!document.hidden) ask();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      mounted.current = false;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [poll, host, asking]);

  return { status, error, at, busy, poll };
}

function useNow(ms: number) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

/** Meter cells for the system rows: narrow, like block glyphs in a terminal. */
const CELLS = 24;

/** "20.0 GB of 34.4 GB" under a meter, or no detail line when neither figure is known. */
function usageDetail(used: number | null | undefined, total: number | null | undefined): string | undefined {
  return used == null && total == null ? undefined : usageText(used, total);
}

/** Amber at or past `warn`, red at or past `bad`; below both is the normal case and has no colour. */
function toneAt(r: number | null, warn: number, bad?: number): Tone {
  if (r == null) return undefined;
  if (bad != null && r >= bad) return "bad";
  return r >= warn ? "warn" : undefined;
}

/** "key:value" pieces of the HUD line, so the line wraps between pieces and never inside one. */
function hudParts(line: string): { key: string | null; value: string }[] {
  return line
    .split("|")
    .map((p) => p.trim())
    .filter(Boolean)
    .map((p) => {
      const i = p.indexOf(":");
      return i > 0 && !p.includes(" ") ? { key: p.slice(0, i), value: p.slice(i + 1) } : { key: null, value: p };
    });
}

/** Words in a status line; a word with a tone is drawn in it, the rest in the body ink. */
function Flags({ items }: { items: { text: string; tone?: Tone }[] }) {
  return (
    <p className="flags">
      {items.map((f, i) => (
        <span key={i} className={f.tone}>
          {f.text}
        </span>
      ))}
    </p>
  );
}

export function Home({ be, config, asking, onSetup, onOpen }: Props) {
  const link = config.link;
  const { status, error, at, busy, poll } = useStatus(be, link?.host, asking);
  const now = useNow(5000);
  const host = status?.host;
  const sys = status?.system;
  const cpu = sys?.cpu;
  const mem = sys?.memory;
  const disk = sys?.disk;
  const bat = sys?.battery;
  const omh = status?.omh;
  const todo = omh?.todo;

  const freshText = error ? (at ? t("home.last", { ago: agoText(at, now) }) : t("home.notConnected")) : status ? t("home.updated", { ago: agoText(at, now) }) : t("home.connecting");
  // the label the user gave this computer, as the widget shows it; the computer's own name
  // goes in the line under it, and stands in as the title only when there is no label
  const label = link?.label.trim() || null;
  const title = label ?? show(host?.name);
  const address = link ? `${link.user}@${link.host}${link.port !== 22 ? `:${link.port}` : ""}` : DASH;

  const cpuKnown = cpu != null && (cpu.load_1m != null || cpu.load_5m != null || cpu.load_15m != null || cpu.cores != null);
  // load per core, unclamped: at 1.0 every core has a runnable task waiting on average
  const perCore = cpu?.load_1m != null && cpu?.cores ? cpu.load_1m / cpu.cores : null;
  const cpuTone: Tone = perCore == null ? undefined : perCore >= 2 ? "bad" : perCore >= 1 ? "warn" : undefined;
  const memR = ratio(mem?.used_bytes, mem?.total_bytes);
  const diskR = ratio(disk?.used_bytes, disk?.total_bytes);
  const todoR = ratio(todo?.done, todo?.total);
  const todoCells = todo?.total != null && todo.total > 0 ? Math.min(todo.total, CELLS) : CELLS;

  return (
    <div className="screen">
      <header className="topbar">
        <h1>{t("home.title")}</h1>
        <button className="text-btn" onClick={onSetup}>
          {t("home.setup")}
        </button>
      </header>

      <main className="scroll">
        <section className="hero" aria-label={t("setup.computer")}>
          <div className="host-name">{title}</div>
          {status && (
            <div className="host-meta">
              {label && host?.name ? `${host.name} · ` : ""}
              {osText(host?.os, host?.os_version, host?.arch)} · <span>{t("home.up", { time: uptimeText(host?.uptime_seconds) })}</span>
            </div>
          )}
          <div className="fresh" aria-live="polite">
            <span className="addr">{address}</span>
            <span className={error ? "bad" : undefined}>{freshText}</span>
            <Spinner on={busy} />
          </div>
        </section>

        {error && (
          <ErrorNotice error={error}>
            <div className="btn-row">
              {error.kind === "no_network" && <PhoneSettings />}
              {needsSetup(error) ? (
                <button className="btn small" onClick={onSetup}>
                  {t("check")}
                </button>
              ) : (
                <button className="btn small" onClick={() => void poll()} disabled={busy}>
                  {t(busy ? "retrying" : "retry")}
                </button>
              )}
            </div>
          </ErrorNotice>
        )}

        {status && (
          <>
            <section aria-label={t("home.system")}>
              <Rule>{t("home.system")}</Rule>
              <Metric
                name={t("cpu")}
                tone={cpuTone}
                value={loadText(cpu?.load_1m)}
                detail={cpuKnown ? [t("cores", { n: countText(cpu?.cores) }), t("load", { m: 5, v: loadText(cpu?.load_5m) }), t("load", { m: 15, v: loadText(cpu?.load_15m) })].join(" · ") : undefined}
              >
                <Cells label={t("cpu")} ratio={loadRatio(cpu?.load_1m, cpu?.cores)} count={CELLS} tone={cpuTone} />
              </Metric>
              <Metric name={t("mem")} tone={toneAt(memR, 0.9)} value={pctText(memR)} detail={usageDetail(mem?.used_bytes, mem?.total_bytes)}>
                <Cells label={t("mem")} ratio={memR} count={CELLS} tone={toneAt(memR, 0.9)} />
              </Metric>
              <Metric name={t("disk")} tone={toneAt(diskR, 0.9, 0.97)} value={pctText(diskR)} detail={disk ? `${usageDetail(disk.used_bytes, disk.total_bytes) ?? DASH}${disk.path ? ` · ${disk.path}` : ""}` : undefined}>
                <Cells label={t("disk")} ratio={diskR} count={CELLS} tone={toneAt(diskR, 0.9, 0.97)} />
              </Metric>
              {bat && (
                <Metric name={t("battery")} tone={batteryTone(bat.percent, bat.charging, bat.source)} value={bat.percent == null ? DASH : `${Math.round(bat.percent)}%`}>
                  <span className="state">{powerText(bat.charging, bat.source)}</span>
                </Metric>
              )}
            </section>

            <section aria-label="omh">
              <Rule meta={omh?.version ? omh.version : DASH}>omh</Rule>
              {omh?.hud_line ? (
                <p className="hud" aria-label="omh HUD">
                  {hudParts(omh.hud_line).map((p, i) => (
                    <span key={i}>
                      {p.key && <b>{p.key}:</b>}
                      {p.value}
                    </span>
                  ))}
                </p>
              ) : (
                <p className="hud empty">hud {DASH}</p>
              )}
              <Metric name={t("todo")} value={todo?.done == null && todo?.total == null ? DASH : progressText(todo?.done, todo?.total).replace(/ /g, "")} detail={todo?.title ?? undefined}>
                <Cells label={t("todo")} ratio={todoR} count={todoCells} />
              </Metric>
              <Flags
                items={[
                  { text: t("omh.plugin", { state: omh?.plugin === "ready" ? t("omh.ready") : show(omh?.plugin) }), tone: omh?.plugin && omh.plugin !== "ready" ? "bad" : undefined },
                  { text: omh?.live == null ? `${t("omh.live")} ${DASH}` : t(omh.live ? "omh.live" : "omh.idle") },
                  { text: t("omh.calls", { n: countText(omh?.open_call_count) }) },
                ]}
              />
            </section>
          </>
        )}
      </main>

      <footer className="dock">
        <button className="btn primary" onClick={onOpen} disabled={!!error && needsSetup(error)}>
          {t("home.chat")}
        </button>
      </footer>
    </div>
  );
}
