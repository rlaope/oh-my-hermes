import { useCallback, useEffect, useState } from "react";
import type { Bot, OpMap } from "../lib/protocol";
import { bridgeErrorText } from "../lib/bridge";
import { getStore } from "../state/store";
import { t } from "../i18n";

type SkillRow = OpMap["skills.detail"]["result"]["skills"][number];
type AuditRes = OpMap["plugins.audit"]["result"];

/** Skills Management tab inside Plugins: shows per-bot skills, estimated context weight, and lock status (rule 87). */
export function SkillsTab({ bot }: { bot: Bot | undefined }) {
  const botName = bot?.name ?? null;
  const [skills, setSkills] = useState<SkillRow[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(
    async (cancelled?: () => boolean) => {
      if (!botName) {
        if (!cancelled?.()) setSkills([]);
        return;
      }
      setLoading(true);
      try {
        const res = await getStore().actions.skillsDetail(botName);
        if (!cancelled?.()) setSkills(res.skills);
      } catch {
        if (!cancelled?.()) setSkills([]);
      } finally {
        if (!cancelled?.()) setLoading(false);
      }
    },
    [botName],
  );

  useEffect(() => {
    let dead = false;
    setSkills([]);
    void load(() => dead);
    return () => {
      dead = true;
    };
  }, [load]);

  const q = query.trim().toLowerCase();
  const filtered = q
    ? skills.filter((sk) => sk.name.toLowerCase().includes(q) || sk.description.toLowerCase().includes(q))
    : skills;

  return (
    <div className="pn-tool-body" data-testid="skills-tab">
      <div className="pn-steer-row">
        <input
          type="text"
          className="pn-input"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t("skills.search")}
          data-testid="skills-search-input"
        />
        <button type="button" className="pn-btn" disabled={loading} onClick={() => void load()}>
          {t("rooms.refresh")}
        </button>
      </div>
      {filtered.length === 0 ? (
        <div className="pg-empty">{t("skills.empty")}</div>
      ) : (
        <ul className="pn-list">
          {filtered.map((sk) => (
            <li key={sk.name} className="pn-card" data-testid={`skill-row-${sk.name}`}>
              <div className="pn-card-top">
                <strong className="pn-card-title">{sk.name}</strong>
                <span className="pn-badge">{t("skills.tokens", { n: sk.est_tokens })}</span>
                {sk.locked && <span className="pn-badge">{t("skills.locked")}</span>}
              </div>
              {sk.description && <div className="pn-sub">{sk.description}</div>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Inline OMH static risk-audit badge trigger for an installed plugin row (rule 87). */
export function PluginRiskAuditBadge({ bot, pluginName }: { bot: string; pluginName: string }) {
  const [audit, setAudit] = useState<AuditRes | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setAudit(null);
    setErr(null);
    setBusy(false);
  }, [bot, pluginName]);

  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      setAudit(await getStore().actions.pluginsAudit(bot, pluginName));
    } catch (e) {
      setAudit(null);
      setErr(bridgeErrorText(e));
    } finally {
      setBusy(false);
    }
  };

  if (!audit) {
    return (
      <span className="pn-actions">
        <button
          type="button"
          className="pn-btn"
          disabled={busy}
          onClick={(e) => {
            e.stopPropagation();
            void run();
          }}
          data-testid={`plugin-audit-${pluginName}`}
        >
          {t("plug.audit")}
        </button>
        {err && (
          <span className="pn-sub" role="alert" data-testid={`plugin-audit-error-${pluginName}`}>
            {err}
          </span>
        )}
      </span>
    );
  }

  return (
    <span className="pn-actions" data-testid={`plugin-audit-result-${pluginName}`}>
      <span className="pn-badge">{t("plug.auditIsolation", { mode: audit.isolation })}</span>
      {audit.risk_categories.length === 0 ? (
        <span className="pn-badge">{t("plug.auditClean")}</span>
      ) : (
        audit.risk_categories.slice(0, 3).map((cat) => (
          <span key={cat} className="pn-badge">
            {cat}
          </span>
        ))
      )}
    </span>
  );
}
