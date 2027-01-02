import { useCallback, useEffect, useRef, useState } from "react";
import { getStore, useBridgeConnection } from "../state/store";
import { t } from "../i18n";
import { getDraft, swarmDraftKey } from "../app/drafts";
import { publishActivity } from "./activity";
import { initialRun, rememberRun, shouldPoll } from "./model";
import type { SwarmParams, SwarmRun, SwarmSummary } from "./types";

const control = (params: SwarmParams) => getStore().actions.swarm(params);
const describe = (e: unknown) => e && typeof e === "object" && "message" in e ? String(e.message) : String(e);

export function useSwarm(target?: string, nonce?: number) {
  const connection = useBridgeConnection();
  const [history, setHistory] = useState<SwarmSummary[]>([]);
  const [run, setRun] = useState<SwarmRun>();
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [readError, setReadError] = useState("");
  const [actionError, setActionError] = useState("");
  // An old list, get or polling answer may arrive after switching runs or writing a message.
  const revision = useRef(0);
  const writing = useRef(false);
  const selected = useRef<string | undefined>(undefined);
  const accept = useCallback((next: SwarmRun) => {
    publishActivity(next);
    selected.current = next.id;
    setRun(next);
    setHistory(rows => rememberRun(rows, next));
    setReadError("");
  }, []);

  const open = useCallback(async (id?: string) => {
    if (writing.current) return;
    const request = ++revision.current;
    setLoading(true);
    setActionError("");
    setReadError("");
    try {
      if (id === undefined) {
        const { runs } = await control({ action: "list" });
        if (revision.current !== request) return;
        if (!runs) throw new Error(t("swarm.unavailable"));
        setHistory(runs);
        id = selected.current ?? initialRun(runs, getDraft(swarmDraftKey()));
      }
      if (!id) {
        selected.current = "";
        setRun(undefined);
        return;
      }
      const response = await control({ action: "get", run: id });
      if (revision.current !== request) return;
      if (response.run?.id !== id) throw new Error(t("swarm.unavailable"));
      accept(response.run);
    } catch (err) {
      if (revision.current === request) setReadError(describe(err));
    } finally {
      if (revision.current === request) setLoading(false);
    }
  }, [accept]);

  const lastTarget = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (nonce !== lastTarget.current) {
      selected.current = target;
      lastTarget.current = nonce;
    }
    if (connection !== null) void open();
    return () => { revision.current++; writing.current = false; setSending(false); };
  }, [connection, open, target, nonce]);

  const poll = !!run && shouldPoll(run);
  const id = run?.id;
  useEffect(() => {
    if (!poll || !id || connection === null || sending || loading) return;
    let timer: number;
    let stopped = false;
    let running = false;
    const refresh = async () => {
      window.clearTimeout(timer);
      if (running || document.hidden || stopped || writing.current) return;
      const snapshot = revision.current;
      running = true;
      try {
        const response = await control({ action: "get", run: id });
        if (!stopped && snapshot === revision.current && response.run?.id === id) accept(response.run);
      } catch (err) {
        if (!stopped && snapshot === revision.current) setReadError(describe(err));
      } finally {
        running = false;
        if (!stopped) timer = window.setTimeout(refresh, 2000);
      }
    };
    timer = window.setTimeout(refresh, 2000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [poll, id, connection, sending, loading, accept]);

  const mutate = async (params: SwarmParams) => {
    if (writing.current || connection === null || loading) return false;
    const request = ++revision.current;
    writing.current = true;
    setSending(true);
    setActionError("");
    try {
      const response = await control(params);
      if (response.run) publishActivity(response.run);
      if (revision.current !== request) return false;
      if (!response.run || (params.run && params.run !== response.run.id)) throw new Error(t("swarm.unavailable"));
      accept(response.run);
      return true;
    } catch (err) {
      if (revision.current === request) setActionError(describe(err));
      return false;
    } finally {
      if (revision.current === request) {
        writing.current = false;
        setSending(false);
      }
    }
  };
  return { history, run, loading, busy: sending || loading || connection === null, mutate, open, actionError,
    readError: connection === null ? t("swarm.disconnected") : readError };
}
