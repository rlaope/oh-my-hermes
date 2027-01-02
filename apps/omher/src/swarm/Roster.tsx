import { useId, useRef, useState } from "react";
import { slots } from "../features";
import { t } from "../i18n";
import type { Bot } from "../lib/protocol";
import { AttachCard } from "../peers/AttachCard";
import { modelName } from "../runs/format";
import { AV, Avatar, ChevronDown, markFor, ModelIcon, PlusIcon, Popover } from "../ui";
import { MAX_TEAM, members, nextRole, setRole, teamRole, type Team, type TeamRole } from "./model";
import { machine } from "./people";
import "./Roster.css";

type Role = Exclude<TeamRole, "none">;
const roles = ["lead", "reviewer", "worker"] as const;
const roleName = (role: Role) => t(role === "lead" ? "lead.title" : role === "reviewer" ? "swarm.reviewer" : "swarm.worker");

function Check() {
  return <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m3 8 3.2 3.2L13 4.5"/></svg>;
}

function RolePicker({ name, role, change }: { name: string; role: Role; change: (role: Role) => void }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const current = useRef<HTMLButtonElement>(null);
  const id = useId();
  const label = t("swarm.role", {name});
  function close(why: "escape" | "outside" | "select") {
    setOpen(false);
    if (why !== "outside") trigger.current?.focus();
  }
  return <>
    <button ref={trigger} className="sw-role" type="button" data-testid={`swarm-role-${name}`}
      aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? id : undefined}
      aria-label={label + " · " + roleName(role)} onClick={() => setOpen(!open)}>
      {roleName(role)}<ChevronDown size={12}/>
    </button>
    <Popover open={open} onClose={close} anchor={trigger} initialFocus={current} width={178} label={label} id={id}>
      <div className="sw-roles" onBlur={e => {
        if (!e.currentTarget.contains(e.relatedTarget) && e.relatedTarget !== trigger.current) close("outside");
      }} onKeyDown={e => {
        if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
        e.preventDefault();
        const items = Array.from(e.currentTarget.querySelectorAll("button"));
        const index = items.indexOf(e.target as HTMLButtonElement);
        items[(index + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
      }}>
        {roles.map(choice => <button type="button" key={choice} aria-pressed={choice === role}
          ref={choice === role ? current : undefined} onClick={() => { change(choice); close("select"); }}>
          {roleName(choice)}{choice === role && <Check/>}
        </button>)}
      </div>
    </Popover>
  </>;
}

export function Roster({ bots, listed = [], team, missing, change }: {
  bots: Bot[]; /** The bots this person keeps in the sidebar. They come first. */ listed?: readonly string[];
  team: Team; missing: string[]; change: (next: Team) => void;
}) {
  const [ssh, setSsh] = useState(false);
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const AddBot = slots.addBot;
  const full = members(team).length >= MAX_TEAM;
  const next = nextRole(team);
  const filter = bots.length > MAX_TEAM ? query.trim().toLowerCase() : "";
  // Display names and host labels can both collide. Only disambiguate those rows.
  const labels = new Map<string, number>();
  const label = (b: Bot) => JSON.stringify([b.display_name || b.name, machine(b)]);
  const matching = new Set<Bot>();
  for (const b of bots) {
    const key = label(b);
    labels.set(key, (labels.get(key) ?? 0) + 1);
    if (!filter || [b.name, b.display_name, b.model, modelName(b.model), machine(b)]
      .some(s => s.toLowerCase().includes(filter))) matching.add(b);
  }
  const visible = bots.filter(b => matching.has(b) || teamRole(team, b.name) !== "none")
    .sort((a, b) => Number(listed.includes(b.name)) - Number(listed.includes(a.name)) ||
      Number(a.status === "offline") - Number(b.status === "offline"));
  return <div className="sw-roster">
    <div className="sw-row">
      <h2>{t("swarm.teamName")}</h2>
      <button type="button" className="sw-link" onClick={() => setSsh(true)}>{t("swarm.connect")}</button>
    </div>
    {bots.length < 2 ? <div className="sw-row sw-guide">
      <p>{t("swarm.needBots")}</p>
      {AddBot && <div>
        <button className="pg-btn" type="button" onClick={() => setAdding(true)}>{t("nav.addBot")}</button>
        {adding && <AddBot onClose={() => setAdding(false)} onSsh={() => setSsh(true)}/>}
      </div>}
    </div> : <p className="sw-guide" role="status">{t(full ? "swarm.teamFull" : next === "lead" ? "swarm.pickLead" :
      next === "reviewer" ? "swarm.pickReviewer" : "swarm.pickWorkers")}</p>}
    {ssh && <AttachCard seed={{}} onClose={() => setSsh(false)} />}
    {bots.length > MAX_TEAM && <input type="search" aria-label={t("nav.search")} placeholder={t("nav.search")}
      value={query} onChange={e => setQuery(e.target.value)} />}
    {missing.length > 0 && <button className="sw-link" onClick={() => change(missing.reduce((acc, n) => setRole(acc, n, "none"), team))}>
      {t("swarm.inactive")} · {missing.join(", ")}
    </button>}
    {!matching.size && filter && <p className="sw-guide">{t("ab.noMatch", {q: query})}</p>}
    {visible.map(b => {
      const role = teamRole(team, b.name);
      const picked = role !== "none";
      const stale = missing.includes(b.name);
      const name = b.display_name || b.name;
      const host = machine(b);
      const status = b.running ? t("swarm.working") : b.status === "offline" ? t("swarm.offline") : "";
      const model = b.model && modelName(b.model);
      return <div key={b.name} className="sw-member" data-active={picked} data-offline={b.status === "offline"}>
        <button className="sw-pick" type="button" data-testid={`swarm-pick-${b.name}`}
          title={[b.name, host, b.model].filter(Boolean).join(" · ")}
          aria-pressed={picked} disabled={stale || (!picked && full)}
          onClick={() => change(setRole(team, b.name, picked ? "none" : next))}>
          <Avatar bot={b.name} size={AV.list}/>
          <span className="sw-person">
            <strong>{name}</strong>
            <small>
              <span>{host}{labels.get(label(b))! > 1 && name !== b.name && " · " + b.name}</span>
              {model && <span className="sw-model">
                {markFor(b.model, b.provider) && <ModelIcon model={b.model} provider={b.provider} size={13}/>}
                {model}
              </span>}
              {status && <span>{status}</span>}
            </small>
          </span>
        </button>
        {picked && !stale && <RolePicker name={b.name} role={role} change={choice => change(setRole(team, b.name, choice))}/>}
        <span className="sw-pick-mark" aria-hidden="true">{picked ? <Check/> : <><PlusIcon size={14}/>{roleName(next)}</>}</span>
      </div>;
    })}
  </div>;
}
