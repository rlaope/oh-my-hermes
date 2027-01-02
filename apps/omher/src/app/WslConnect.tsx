// Connect native Windows omher to a WSL2 Linux backend (BOUNDARY rule 136): pick an installed WSL2
// distribution, verify that Hermes is installed there (`wsl_probe`), and persist `~/.omher/wsl.json`
// (`wsl_use`). No SSH daemon is required; the bridge speaks strictly over localhost loopback.
import { useEffect, useMemo, useRef, useState } from "react";
import { t } from "../i18n";
import { Spinner } from "../ui";
import type { GateShell, WslDistro, WslProbe } from "./BridgeGate";
import "../peers/peers.css";

type Step =
  | { at: "idle" }
  | { at: "checking" }
  | { at: "probed"; probe: WslProbe }
  | { at: "connecting" };

export function WslConnect({
  shell,
  distros: initialDistros,
  onCancel,
  onDone,
}: {
  shell: () => Promise<GateShell>;
  distros?: WslDistro[];
  onCancel?: () => void;
  onDone?: (distro: string) => void;
}) {
  const [distros, setDistros] = useState<WslDistro[]>(initialDistros ?? []);
  const [loaded, setLoaded] = useState(Boolean(initialDistros));
  const [selected, setSelected] = useState("");
  const [step, setStep] = useState<Step>({ at: "idle" });
  const [err, setErr] = useState("");
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (initialDistros) {
      setDistros(initialDistros);
      setLoaded(true);
      return;
    }
    let alive = true;
    void shell()
      .then((s) => s.wslList?.() ?? [])
      .then((list) => {
        if (!alive) return;
        setDistros(list);
        setLoaded(true);
      })
      .catch((e) => {
        if (!alive) return;
        setErr(String(e));
        setLoaded(true);
      });
    return () => {
      alive = false;
    };
  }, [initialDistros, shell]);

  const v2Distros = useMemo(() => distros.filter((d) => d.version === 2), [distros]);

  useEffect(() => {
    if (selected && v2Distros.some((d) => d.name === selected)) return;
    const preferred = v2Distros.find((d) => d.default) ?? v2Distros[0];
    setSelected(preferred?.name ?? "");
  }, [selected, v2Distros]);

  const busy = step.at === "checking" || step.at === "connecting";
  const probe = step.at === "probed" ? step.probe : null;
  const canConnect = Boolean(selected) && !busy && (!probe || probe.ok);

  const check = async () => {
    if (!selected || busy) return;
    setErr("");
    setStep({ at: "checking" });
    try {
      const s = await shell();
      if (!mountedRef.current) return;
      if (!s.wslProbe) throw new Error(t("wsl.unreachable", { distro: selected }));
      const p = await s.wslProbe(selected);
      if (!mountedRef.current) return;
      setStep({ at: "probed", probe: p });
    } catch (e) {
      if (!mountedRef.current) return;
      setErr(String(e));
      setStep({ at: "idle" });
    }
  };

  const connect = async () => {
    if (!selected || busy) return;
    const target = selected;
    setErr("");
    setStep({ at: "connecting" });
    try {
      const s = await shell();
      if (!mountedRef.current) return;
      if (!s.wslUse) throw new Error(t("wsl.unreachable", { distro: target }));
      await s.wslUse(target);
      if (!mountedRef.current) return;
      onDone?.(target);
    } catch (e) {
      if (!mountedRef.current) return;
      setErr(String(e));
      setStep({ at: "idle" });
    }
  };

  return (
    <div className="gate-remote" data-testid="wsl-connect">
      <p className="gate-text">{t("wsl.text")}</p>
      {!loaded ? (
        <div className="gate-actions">
          <Spinner />
        </div>
      ) : v2Distros.length === 0 ? (
        <p className="gate-error" data-testid="wsl-empty">
          {t("wsl.noDistros")}
        </p>
      ) : (
        <div className="peer-form">
          <label className="peer-f">
            <span>{t("wsl.distro")}</span>
            <select
              value={selected}
              disabled={busy}
              data-testid="wsl-distro-select"
              onChange={(e) => {
                setSelected(e.target.value);
                setStep({ at: "idle" });
                setErr("");
              }}
            >
              {distros.map((d) => (
                <option key={d.name} value={d.name} disabled={d.version !== 2}>
                  {d.name} ({d.version === 2 ? t("wsl.v2Badge") : t("wsl.v1Badge")})
                </option>
              ))}
            </select>
          </label>
          {step.at === "checking" && (
            <p className="gate-text" data-testid="wsl-checking">
              {t("wsl.checking", { distro: selected })}
            </p>
          )}
          {probe && probe.ok && (
            <p className="gate-text" data-testid="wsl-probe-ok">
              {t("wsl.ready", { distro: probe.distro })}
              {probe.python ? (
                <>
                  {" "}
                  <code>{probe.python}</code>
                </>
              ) : null}
            </p>
          )}
          {probe && !probe.ok && (
            <p className="gate-error gate-error--bad" role="alert" data-testid="wsl-probe-bad">
              {probe.error || t("wsl.notFound", { distro: probe.distro })}
            </p>
          )}
          {err && (
            <p className="gate-error gate-error--bad" role="alert" data-testid="wsl-error">
              {err}
            </p>
          )}
          <div className="gate-actions">
            <button
              type="button"
              className="gate-retry gate-quiet"
              data-testid="wsl-check"
              disabled={!selected || busy}
              onClick={() => void check()}
            >
              {t("wsl.check")}
            </button>
            <button
              type="button"
              className="gate-retry gate-primary"
              data-testid="wsl-connect-btn"
              disabled={!canConnect}
              onClick={() => void connect()}
            >
              {t("wsl.connect")}
            </button>
            {onCancel && (
              <button
                type="button"
                className="gate-retry gate-quiet"
                disabled={busy}
                onClick={onCancel}
              >
                {t("update.cancel")}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
