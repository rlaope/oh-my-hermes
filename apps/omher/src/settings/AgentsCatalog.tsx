// Settings › Agents vendor-verified catalog & read-only PATH/version health check (BOUNDARY rule 118).
// Install commands and documentation links are strictly informational — omher never executes them.
import { useEffect, useState } from "react";
import { useNarrow } from "../app/narrow";
import { phoneAgentLabel } from "../harness/registry";
import { useBridgeOpen } from "../state/store";
import { fetchAgentsCatalog } from "../harness/client";
import type { AgentCatalogEntry } from "../lib/protocol";
import { AgentMark } from "../sessions/AgentMark";
import { AGENTS, installLine, type AgentInfo } from "../sessions/agents";
import { t } from "../i18n";

function fallbackEntries(agents: readonly AgentInfo[] | null) {
  const builtins = AGENTS.map(({ id, label, program }) => ({ id, label, program, install: installLine(id) }));
  const generic = (agents ?? []).flatMap(a => a.acp && !a.acp.custom ? [a.acp] : []);
  return [...builtins, ...generic].map(({ id, label, program, install }) => ({
    id, label, program,
    status: "unknown",
    version: "",
    path: "",
    error: "",
    capabilities: null,
    install: agents?.some(a => a.id === id && a.path) ? "" : install,
    docs_url: "",
  }));
}

type Copy = { id: string; command: string; status: "copying" | "copied" | "failed" | "unknown" };

export function AgentsCatalog({ hostAgents }: { hostAgents: readonly AgentInfo[] | null }) {
  const narrow = useNarrow();
  const connected = useBridgeOpen();
  const [entries, setEntries] = useState<AgentCatalogEntry[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [copy, setCopy] = useState<Copy | null>(null);

  useEffect(() => {
    if (!connected) {
      setEntries(null);
      setLoading(false);
      return;
    }
    let current = true;
    setLoading(true);
    void fetchAgentsCatalog(refresh > 0).then(
      result => {
        if (current) setEntries(Array.isArray(result?.agents) && result.agents.length ? result.agents : null);
      },
      () => { if (current) setEntries(null); },
    ).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [connected, refresh]);

  useEffect(() => {
    if (copy?.status !== "copied") return;
    const timeout = window.setTimeout(() => setCopy(null), 1600);
    return () => window.clearTimeout(timeout);
  }, [copy]);

  const copyInstall = async (id: string, command: string, button: HTMLButtonElement) => {
    if (copy?.status === "copying") return;
    setCopy({ id, command, status: "copying" });
    let timer: number | undefined;
    try {
      const status = await Promise.race([
        navigator.clipboard.writeText(command).then(() => "copied" as const),
        new Promise<"unknown">(resolve => { timer = window.setTimeout(() => resolve("unknown"), 5000); }),
      ]);
      setCopy({ id, command, status });
    } catch {
      setCopy({ id, command, status: "failed" });
      const code = button.previousElementSibling;
      if (code?.isConnected && code.textContent === command && (document.activeElement === button || document.activeElement === document.body)) {
        document.getSelection()?.selectAllChildren(code);
      }
    } finally {
      window.clearTimeout(timer);
    }
  };

  const list = entries ?? fallbackEntries(hostAgents);
  const installed = list.filter(e => e.status === "installed").length;
  const summary = loading ? t("ag.catalogChecking") : entries
    ? t("ag.catalogSummary", { installed, total: list.length })
    : t("ag.catalogUnavailable");

  return (
    <div className="agc-wrap" data-testid="agents-catalog">
      <div className="agc-head">
        <span className="agc-summary" role="status" data-testid="agents-catalog-summary">
          {summary}
        </span>
        <button
          type="button"
          className="st-btn agc-refresh"
          disabled={!connected || loading}
          onClick={() => setRefresh(n => n + 1)}
          data-testid="agents-catalog-refresh"
        >
          {t("ag.catalogRefresh")}
        </button>
      </div>
      <div className="agc-list">
        {list.map((a) => {
          const statusKey =
            a.status === "installed"
              ? "ag.catalogStatusInstalled"
              : a.status === "error"
                ? "ag.catalogStatusError"
                : a.status === "missing" ? "ag.catalogStatusMissing" : "mark.unknown";
          const feedback = copy?.id === a.id && copy.command === a.install ? copy.status : null;
          return (
            <div key={a.id} className="agc-item" data-testid={`agents-catalog-row-${a.id}`} data-status={a.status}>
              <div className="agc-top">
                <span className="agc-name">
                  <AgentMark agent={a.id} size={16} />
                  <b>{narrow ? phoneAgentLabel(a.id, a.label) : a.label}</b>
                  <span className="agc-prog">{a.program}</span>
                </span>
                <span className={`agc-badge ${a.status}`} data-testid={`agents-catalog-status-${a.id}`}>
                  {t(statusKey)}
                </span>
              </div>
              <div className="agc-meta">
                {a.version && (
                  <span className="agc-ver" data-testid={`agents-catalog-version-${a.id}`}>
                    {a.version}
                  </span>
                )}
                {a.path && (
                  <span className="agc-path" title={a.path}>
                    {a.path}
                  </span>
                )}
                {a.error && <span className="agc-err">{a.error}</span>}
              </div>
              <div className="agc-caps">
                {a.capabilities?.transcript && <span className="agc-cap">{t("ag.capTranscript")}</span>}
                {a.capabilities?.streaming && <span className="agc-cap">{t("ag.capStreaming")}</span>}
                {a.capabilities?.approvals && <span className="agc-cap">{t("ag.capApprovals")}</span>}
                {a.capabilities?.model_effort && <span className="agc-cap">{t("ag.capModelEffort")}</span>}
              </div>
              {a.status !== "installed" && a.install && (
                <div className="agc-install" data-testid={`agents-catalog-install-${a.id}`}>
                  <code className="agc-install-cmd" id={`agc-cmd-${a.id}`}>{a.install}</code>
                  <button
                    type="button"
                    className="st-btn agc-copy"
                    aria-describedby={`agc-cmd-${a.id}`}
                    aria-live="polite"
                    disabled={copy?.status === "copying"}
                    onClick={e => void copyInstall(a.id, a.install, e.currentTarget)}
                    data-testid={`agents-catalog-copy-${a.id}`}
                  >
                    {t(feedback === "copying" ? "ag.catalogCopying" : feedback === "copied" ? "ag.catalogCopied" : "ag.catalogCopy")}
                  </button>
                  {(feedback === "failed" || feedback === "unknown") && (
                    <span className="agc-copy-error" role="alert">{t(feedback === "unknown" ? "ag.copyUnconfirmed" : "files.copyFailed")}</span>
                  )}
                </div>
              )}
              {a.docs_url && (
                <a className="agc-docs" href={a.docs_url} target="_blank" rel="noreferrer">
                  {t("ag.catalogDocs")}
                </a>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
