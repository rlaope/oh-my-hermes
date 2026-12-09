// The small mark of each session agent: Claude and OpenAI marks (shared with the model pill), the Grok mark, and
// for every other agent its mark file through AgentIcon (src/assets/agents, drawn at its optical scale): OMH's Kami
// face, pi's (pi.dev/favicon.svg, its fill turned to currentColor), oh-my-pi's (omp.sh/favicon.svg), OmO's icon
// (oh-my-openagent `.github/assets/omo-icon-light.svg`, its viewBox trimmed to the tile), DeepSeek Harness's for DSH
// (deepseek-harness `apps/web/public/favicon.svg`, MIT, its black fill turned to currentColor), OpenCode's, and the
// mark file a generic ACP agent's row from the shell names (`mark`: Lobe Icons' Gemini CLI, Qwen Code, Kimi, GitHub
// Copilot, Cline and Antigravity marks, `@lobehub/icons-static-svg` 1.107.0, MIT). For a person with Hermes but not
// oh-my-hermes, the oh-my-hermes row is a plain Hermes chat and shows Hermes Agent's mark (Lobe Icons
// `hermesagent.svg`, MIT). `tile` sets the mark on a small muted tile, for the lists where an agent is chosen (the
// Cmd+T launcher, Settings › Agents); everywhere else it is drawn bare.
import type { ReactNode } from "react";
import { AgentIcon, fileMark, MarkTile, ModelIcon } from "../ui";
import { acpRow, agentDef, hermesOnly, isBuiltin, type AgentId } from "./agents";
import { useSessions } from "./sessions";

const FILE: Partial<Record<AgentId, string>> = { omp: "omp.svg", pi: "pi.svg", dsh: "dsh.svg", omh: "omh.svg" };

function bare(agent: AgentId, size: number, hermes: boolean): ReactNode {
  if (agent === "claude") return <ModelIcon model="claude" size={size} className="ag-mark" />;
  if (agent === "codex") return <ModelIcon model="codex" size={size} className="ag-mark ag-codex" />;
  if (agent === "grok") return <ModelIcon model="grok" size={size} className="ag-mark" />;
  if (agent === "opencode") return <AgentIcon id="opencode" size={size} className="ag-mark" />;
  if (agent === "omo") return <AgentIcon id="omo" file="omo.svg" size={size} className="ag-mark" />;
  const row = acpRow(agent);
  if (row) {
    const m = fileMark(row.mark, row.label);
    if (m.kind === "img") return <img src={m.src} alt="" className="ag-mark ag-img" style={{ width: size, height: size }} data-mark={agent} />;
    return <AgentIcon id={row.label} file={row.mark} size={size} className="ag-mark" />;
  }
  // an agent the shell has not described (yet), or one omher no longer offers: its initials, never another agent's mark
  if (!isBuiltin(agent)) return <AgentIcon id={agentDef(agent).label} file="-" size={size} className="ag-mark" />;
  const file = agent === "omh" && hermes ? "hermes-agent.svg" : FILE[agent];
  const mark = agent === "omh" && hermes ? "hermes" : agent;
  if (!file) return <AgentIcon id={agentDef(agent).label} file="-" size={size} className="ag-mark" />;
  return (
    <span className="ag-mark ag-file" data-mark={mark} style={{ width: size, height: size }}>
      <AgentIcon id={agentDef(agent).label} file={file} size={size} />
    </span>
  );
}

export function AgentMark({ agent, size = 16, tile = false }: { agent: AgentId; size?: number; tile?: boolean }) {
  const hermes = hermesOnly(useSessions().agents);
  if (!tile) return <>{bare(agent, size, hermes)}</>;
  return <MarkTile size={size}>{bare(agent, Math.round(size * 0.7), hermes)}</MarkTile>;
}
