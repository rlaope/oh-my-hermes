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

/** An absent label can be registered. A conflicting one must never show another computer's permission. */
export function machineFor(list: HermesMachine[], peer: Pick<PeerStatus, "label" | "host" | "port">): HermesMachine | "conflict" | undefined {
  const key = peer.label.trim().toLowerCase();
  const matches = list.filter((m) => m.label.trim().toLowerCase() === key);
  if (!matches.length) return undefined;
  const row = matches[0];
  if (matches.length !== 1 || list.filter((m) => m.id === row.id).length !== 1) return "conflict";

  // Hermes omits port 22. Only the hostname is case-insensitive, never the SSH account.
  const start = peer.host.indexOf("@") + 1;
  const prefix = `ssh://${peer.host.slice(0, start)}`;
  if (!row.target?.startsWith(prefix)) return "conflict";
  const endpoint = row.target.slice(prefix.length).toLowerCase();
  const host = peer.host.slice(start).toLowerCase();
  const port = peer.port ?? 22;
  return endpoint === `${host}:${port}` || (port === 22 && endpoint === host) ? row : "conflict";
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
  const { machinesList } = useStore();
  const read = useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    () => current,
  );
  const reload = useCallback(async () => {
    if (loading) return loading;
    setMachines(null);
    loading = machinesList()
      .then((r) => setMachines(r))
      .catch(() => setMachines({ supported: false, why: "unread", machines: [] }))
      .finally(() => {
        loading = null;
      });
    return loading;
  }, [machinesList]);
  return { read, reload };
}

export function BotMachineSwitch({ peer }: { peer: PeerStatus }) {
  const s = useStore();
  const { read, reload } = useHermesMachines();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [conflict, setConflict] = useState(false);
  useEffect(() => {
    // Refresh permissions on entry, including after a failed read. All mounted rows share the request.
    void reload();
  }, [reload]);
  const machine = read && machineFor(read.machines, peer);
  const why = machinesWhy(read) || (conflict || machine === "conflict" ? t("hm.conflict") : "");
  const on = !why && machine !== "conflict" && machine?.agent_exec === true;
  const flip = async (want: boolean) => {
    setBusy(true);
    setErr("");
    try {
      const out = await s.machinesSet({ label: peer.label, host: peer.host, ...(peer.port ? { port: peer.port } : {}), on: want });
      setMachines({ supported: out.supported, why: out.why, machines: out.machines });
      if (out.outcome !== "ok") setErr(out.line || t("hm.failed"));
    } catch (e) {
      if ((e as { code?: string })?.code === "machine_conflict") {
        setConflict(true);
        await reload();
      } else {
        setErr(String((e as { message?: string })?.message ?? e));
      }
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
