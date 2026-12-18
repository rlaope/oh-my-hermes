// The official ACP registry browser (BOUNDARY rule 94), shared by Settings › Agents and the + menu's registry step.
// The bridge reads and checks the registry and rebuilds each icon from an SVG allow-list; this component searches it
// and shows each agent's icon, name, version, short description, licence and state. An agent omher already offers
// keeps its own mark (AgentMark, unchanged); only a registry-only agent draws the registry's icon, through an <img> or
// a CSS mask of a data: URL (no script can run in either), its own size the same as every mark; when the icon is
// missing the neutral generic mark is drawn. Nothing here installs or runs anything: an install line is only copied.
import { useEffect, useMemo, useState } from "react";
import "./acpRegistry.css";
import type { AcpRegistryIcon, AcpRegistryResult } from "../lib/protocol";
import { getStore } from "../state/store";
import { t } from "../i18n";
import { AgentMark } from "./AgentMark";
import { HarnessMark } from "../harness/HarnessMark";
import { getHost } from "./host";
import { getSessions, useSessions } from "./sessions";
import { registryRows, searchRegistry, type RegistryRow } from "./acpRegistry";

// ---- icons -----------------------------------------------------------------------------------------------------

const icons = new Map<string, AcpRegistryIcon | null>();
const asked = new Map<string, Promise<void>>();
const heard = new Set<() => void>();

function askIcon(id: string): void {
  if (icons.has(id) || asked.has(id)) return;
  asked.set(
    id,
    getStore()
      .actions.acpIcon(id)
      .then(
        (r) => void icons.set(id, r && typeof r.svg === "string" && r.svg.startsWith("<svg") ? r : null),
        () => void icons.set(id, null),
      )
      .finally(() => {
        asked.delete(id);
        heard.forEach((f) => f());
      }),
  );
}

function useIcon(id: string): AcpRegistryIcon | null | undefined {
  const [, bump] = useState(0);
  useEffect(() => {
    const f = () => bump((n) => n + 1);
    heard.add(f);
    askIcon(id);
    return () => void heard.delete(f);
  }, [id]);
  return icons.get(id);
}

/** A registry-only agent's icon at `size`: a single-colour icon as a mask filled with the text colour (so it shows
 *  on both themes), a coloured one as an <img>; the generic mark while it loads or when there is none. */
export function RegistryIcon({ id, size = 16 }: { id: string; size?: number }) {
  const icon = useIcon(id);
  if (!icon) return <HarnessMark id="generic" size={size} />;
  const url = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(icon.svg)}`;
  if (icon.mono)
    return (
      <span
        className="ar-ic ar-mono"
        data-registry-icon={id}
        aria-hidden="true"
        style={{ width: size, height: size, WebkitMaskImage: `url("${url}")`, maskImage: `url("${url}")` }}
      />
    );
  return <img className="ar-ic" src={url} width={size} height={size} alt="" aria-hidden="true" draggable={false} data-registry-icon={id} />;
}

// ---- the list --------------------------------------------------------------------------------------------------

type Load = { state: "loading" } | { state: "failed"; why: string } | { state: "ok"; reg: AcpRegistryResult };

/** The registry with each row's state: read once per mount (the bridge keeps it a day), then the programs looked up. */
export function useRegistry() {
  const ss = useSessions();
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [found, setFound] = useState<Record<string, boolean>>({});
  const read = async (refresh = false) => {
    setLoad({ state: "loading" });
    try {
      setLoad({ state: "ok", reg: await getStore().actions.acpRegistry(refresh) });
    } catch (e) {
      setLoad({ state: "failed", why: e instanceof Error ? e.message : String(e ?? "") });
    }
  };
  useEffect(() => {
    void read();
    if (ss.agents === null) void getSessions().loadAgents();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const added = useMemo(() => (ss.agents ?? []).filter((a) => a.acp?.custom).map((a) => a.acp!.program), [ss.agents]);
  const rows = useMemo(() => (load.state === "ok" ? registryRows(load.reg.agents, added, found) : []), [load, added, found]);
  const programs = useMemo(() => [...new Set(rows.filter((r) => r.state !== "builtin" && r.state !== "refused" && r.launch).map((r) => r.launch!.program))], [rows]);
  const look = async () => {
    if (!programs.length) return;
    try {
      const got = await getHost().customFound(programs);
      setFound(Object.fromEntries(programs.map((p, i) => [p, got[i] === true])));
    } catch {
      setFound({});
    }
  };
  useEffect(() => {
    void look();
  }, [programs.join(" ")]); // eslint-disable-line react-hooks/exhaustive-deps
  return { load, rows, read, look };
}

const STATE_KEY = { builtin: "ag.reg.builtin", refused: "ag.reg.refused", added: "ag.reg.added", installed: "ag.reg.installed", available: "ag.reg.notInstalled" } as const;

/** One agent's row. `onAdd`: an installed registry-only agent fills the Add agent form; `compact` (the + menu): one
 *  line of description and the whole row a button. */
export function RegistryRowView({ row, onAdd, onPick, compact = false }: { row: RegistryRow; onAdd?: (r: RegistryRow) => void; onPick?: (r: RegistryRow) => void; compact?: boolean }) {
  const [copied, setCopied] = useState(false);
  const a = row.agent;
  const install = row.launch?.install ?? "";
  const copy = () =>
    void navigator.clipboard?.writeText(install).then(
      () => setCopied(true),
      () => undefined,
    );
  const body = (
    <>
      <span className="ar-mark">{row.builtin ? <AgentMark agent={row.builtin} size={16} /> : <RegistryIcon id={a.id} size={16} />}</span>
      <span className="ar-main">
        <span className="ar-head">
          <b className="ar-name">{a.name}</b>
          <span className="ar-ver">{a.version}</span>
          {a.license && <span className="ar-lic">{a.license}</span>}
        </span>
        {a.description && <span className="ar-desc">{a.description}</span>}
        {!compact && row.state === "available" && (
          <span className="ar-install">
            {install ? (
              <code className="ar-cmd" data-testid={`registry-install-${a.id}`}>
                {install}
              </code>
            ) : (
              <span className="ar-quiet">{t("ag.reg.binary")}</span>
            )}
          </span>
        )}
      </span>
      <span className={`ar-state ${row.state}`} data-testid={`registry-state-${a.id}`}>
        {t(STATE_KEY[row.state])}
      </span>
    </>
  );
  if (compact)
    return (
      <button type="button" role="menuitem" className="ss-item ar-row compact" onClick={() => onPick?.(row)} data-testid={`registry-row-${a.id}`} data-state={row.state}>
        {body}
      </button>
    );
  return (
    <div className="ar-row" data-testid={`registry-row-${a.id}`} data-state={row.state}>
      {body}
      <span className="ar-acts">
        {row.state === "installed" && onAdd && (
          <button type="button" className="st-btn" onClick={() => onAdd(row)} data-testid={`registry-add-${a.id}`}>
            {t("ag.reg.add")}
          </button>
        )}
        {row.state === "available" && install && (
          <button type="button" className="st-btn" onClick={copy} data-testid={`registry-copy-${a.id}`}>
            {copied ? t("ag.reg.copied") : t("ag.reg.copy")}
          </button>
        )}
      </span>
    </div>
  );
}

/** The + menu's registry step: the launcher's own search filters the registry; picking a row opens Settings › Agents
 *  on it (where an installed agent is added through the confirm card). Rendered inside the launcher's menu list, so
 *  its arrow keys move through the rows. */
export function RegistryStep({ query, onPick, onBack }: { query: string; onPick: (r: RegistryRow) => void; onBack: () => void }) {
  const { load, rows } = useRegistry();
  const shown = searchRegistry(rows, query);
  return (
    <div className="ar-step" data-testid="registry-step">
      <div className="ar-step-head">
        <button type="button" onClick={onBack} data-testid="registry-step-back">
          ‹ {t("ss.regBack")}
        </button>
        <span>{t("ag.reg.title")}</span>
      </div>
      {load.state === "loading" && <div className="ss-empty">{t("ag.reg.loading")}</div>}
      {load.state === "failed" && <div className="ss-empty">{t("ag.reg.failed")}</div>}
      {load.state === "ok" && shown.length === 0 && <div className="ss-empty">{t("ag.reg.empty")}</div>}
      {shown.map((r) => (
        <RegistryRowView key={r.agent.id} row={r} onPick={onPick} compact />
      ))}
    </div>
  );
}

/** Settings › Agents' registry browser: a search, the rows, a refresh, and the offline note. */
export function RegistryBrowser({ initialQuery = "", onAdd, onClose }: { initialQuery?: string; onAdd: (r: RegistryRow) => void; onClose: () => void }) {
  const { load, rows, read, look } = useRegistry();
  const [q, setQ] = useState(initialQuery);
  const shown = searchRegistry(rows, q);
  return (
    <div className="ar-browser" data-testid="registry-browser">
      <div className="ar-bar">
        <input
          className="ag-in ar-search"
          value={q}
          placeholder={t("ag.reg.search")}
          aria-label={t("ag.reg.search")}
          spellCheck={false}
          autoComplete="off"
          autoCapitalize="off"
          autoFocus
          onChange={(e) => setQ(e.target.value)}
          data-testid="registry-search"
        />
        <button type="button" className="st-btn" disabled={load.state === "loading"} onClick={() => void read(true).then(look)} data-testid="registry-refresh">
          {t("ag.reg.refresh")}
        </button>
        <button type="button" className="st-btn" onClick={onClose} data-testid="registry-close">
          {t("ag.reg.close")}
        </button>
      </div>
      <p className="st-note ar-note">{t("ag.reg.hint")}</p>
      {load.state === "ok" && load.reg.stale && (
        <p className="ar-quiet ar-stale" data-testid="registry-stale">
          {t("ag.reg.offline", { date: new Date(load.reg.fetched_at * 1000).toLocaleDateString() })}
        </p>
      )}
      <div className="st-grp ar-list" data-testid="registry-list">
        {load.state === "loading" && <div className="st-row ag-empty">{t("ag.reg.loading")}</div>}
        {load.state === "failed" && (
          <div className="st-row ag-empty" data-testid="registry-failed">
            <span>{t("ag.reg.failed")}</span>
            <button type="button" className="st-btn" onClick={() => void read(true)}>
              {t("ag.reg.retry")}
            </button>
          </div>
        )}
        {load.state === "ok" && shown.length === 0 && <div className="st-row ag-empty">{t("ag.reg.empty")}</div>}
        {shown.map((r) => (
          <RegistryRowView key={r.agent.id} row={r} onAdd={onAdd} />
        ))}
      </div>
    </div>
  );
}
