// Settings › Remote machines: under each computer omher reaches over SSH, a switch that lets the bots run commands
// there (BOUNDARY rule 105). Hermes 1.0.5 keeps that list itself (`hermes machines`); omher only reads it through
// `machines.list` and changes one machine through `machines.set` (Hermes' own add/allow/deny), so the switch always
// shows what Hermes stored. A Hermes before 1.0.5 has no `machines` command: the switch is off and says why.
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { t } from "../i18n";
import { Toggle } from "../pages/kit";
import { useStore } from "../state/store";
import type { HermesMachine, HermesMachines } from "../lib/protocol";
import type { PeerStatus } from "./host";

/** The machine Hermes would resolve this label to (its `label_key`: trimmed, lower case). */
export function machineFor(list: HermesMachine[], label: string): HermesMachine | undefined {
  const key = label.trim().toLowerCase();
  return list.find((m) => m.label.trim().toLowerCase() === key);
}

/** The one line under a switch that cannot be used, or "" when it can. */
export function machinesWhy(read: HermesMachines | null): string {
  if (!read) return "";
  if (!read.supported) return read.why === "old" ? t("hm.old") : read.why === "missing" ? t("hm.missing") : t("hm.unread");
  return read.why ? t("hm.unread") : "";
}

// one read shared by every row of the page
let current: HermesMachines | null = null;
let loading: Promise<void> | null = null;
const subs = new Set<() => void>();
const emit = () => subs.forEach((f) => f());

export function setMachines(next: HermesMachines | null): void {
  current = next;
  emit();
}

export function useHermesMachines(): { read: HermesMachines | null; reload: () => Promise<void> } {
  const s = useStore();
  const read = useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    () => current,
  );
  const reload = useCallback(async () => {
    if (loading) return loading;
    loading = s
      .machinesList()
      .then((r) => setMachines(r))
      .catch(() => setMachines({ supported: false, why: "unread", machines: [] }))
      .finally(() => {
        loading = null;
      });
    return loading;
  }, [s]);
  return { read, reload };
}

export function BotMachineSwitch({ peer }: { peer: PeerStatus }) {
  const s = useStore();
  const { read, reload } = useHermesMachines();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => {
    if (!current && !loading) void reload();
  }, [reload]);
  const why = machinesWhy(read);
  const on = !!(read && machineFor(read.machines, peer.label)?.agent_exec);
  const flip = async (want: boolean) => {
    setBusy(true);
    setErr("");
    try {
      const out = await s.machinesSet({ label: peer.label, host: peer.host, ...(peer.port ? { port: peer.port } : {}), on: want });
      setMachines({ supported: out.supported, why: out.why, machines: out.machines });
      if (out.outcome !== "ok") setErr(out.line || t("hm.failed"));
    } catch (e) {
      setErr(String((e as { message?: string })?.message ?? e));
    } finally {
      setBusy(false);
    }
  };
  const hint = `hm-hint-${peer.id}`;
  return (
    <div className="peer-hm" data-testid={`remote-bots-${peer.id}`} data-on={on ? "true" : "false"}>
      <span className="peer-hm-row">
        <Toggle
          on={on}
          label={t("hm.toggle")}
          onChange={(v) => void flip(v)}
          disabled={!read || !!why || busy}
          describedBy={hint}
          testId={`remote-bots-toggle-${peer.id}`}
        />
        <b>{t("hm.toggle")}</b>
      </span>
      <span className="peer-hm-l" id={hint} data-testid={`remote-bots-line-${peer.id}`}>
        {why || t("hm.hint", { name: peer.label })}
      </span>
      {err && (
        <span className="peer-hm-err" role="alert" data-testid={`remote-bots-err-${peer.id}`}>
          {err}
        </span>
      )}
    </div>
  );
}
