import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { t } from "../i18n";
import * as board from "../items/board";
import * as access from "../items/blocked";
import type { KanbanBoard, KanbanTask } from "../lib/kanbanBoard";
import type { Away } from "../lib/protocol";
import type { ThreadRow } from "../threads/types";
import { sessionSources, SwarmSources, ticketSources } from "./SwarmSources";

const ticket = {id:"t_123", title:"Check the total", status:"ready", assignee:"alpha", lane:"queued",
  evidence:"not run", updated_at:1, retry_pending:false} as KanbanTask;
const channel: Away = {id:"private-session", source:"slack", title:"Release check", label:"Release check",
  place:"#builds", last_reply:"Ready to review", started_at:1, last_active:2, message_count:3,
  running:false, url:"https://example.test/hidden", reply_target:"slack:PRIVATE"};
const thread: ThreadRow = {thread:"private-thread", title:"Next build", cwd:"/private/workspace", preview:"Update docs",
  needs:false, started_at:1, running:false, message_count:2};

afterEach(() => vi.restoreAllMocks());

it("offers only unclaimed pending work and keeps the editable draft to title, blocker and citation", () => {
  const pending = (["ready", "todo", "triage", "scheduled"] as const).map((status, i) => ({...ticket, status, id:"t_" + i, updated_at:i}));
  const excluded = (["done", "review", "blocked", "running", "archived", "unknown"] as const).map(status => ({...ticket, status}));
  const rows = ticketSources([...pending, ...excluded, {...ticket, retry_pending:true}, {...ticket, completed_at:1},
    {...ticket, lane:"running"}, {...ticket, evidence:"running"}, {...ticket, evidence:"cancelled"}]);
  expect(rows.map(x => x.key)).toEqual(["t_3","t_2","t_1","t_0"]);
  expect(rows[0].meta).toContain("alpha");
  expect(rows[0].draft).toBe("Check the total\n[t_3]");
  expect(ticketSources([{...ticket, block_reason:"Missing receipt"}])[0].draft).toBe("Check the total\nMissing receipt\n[t_123]");
});

it("mixes local and remote summaries by activity without transporting destinations or coordinator payloads", () => {
  const rows = sessionSources([thread, {...thread,pending:true}, {...thread,title:"Swarm d3abcdef · Plan tasks"}],
    [channel, {...channel,id:"a",source:"discord",last_active:7}, {...channel,id:"b",source:"telegram",last_active:6}]);
  expect(rows.map(x => x.source)).toEqual(["discord","telegram","slack","thread"]);
  expect(rows[2].draft).toBe("Release check\nReady to review\nSlack · #builds");
  expect(rows[3].draft).toContain("Next build\nUpdate docs");
  expect(rows.map(row => row.draft).join(" ")).not.toMatch(/private|hidden|coordinator/i);
});

it("drops raw session IDs even when a fallback label repeats them", () => {
  const rows = sessionSources([{...thread, title:thread.thread}], [{...channel, label:channel.id, place:channel.id}]);
  expect(rows.map(row => row.title)).toEqual(["Release check", "Update docs"]);
  expect(rows.map(row => row.draft).join(" ")).not.toContain("private");
});

it("masks the same fields in the displayed text and draft, and drops non-prose previews", () => {
  const rows = sessionSources([{...thread,preview:'{"tasks":[{"id":"secret"}]}'},
    {...thread,title:"Draft",preview:"OMH Swarm · plan Plan only."}], [{...channel,label:"Check token=verysecretvalue",
      last_reply:"Follow https://example.test/private"}]);
  expect(rows[0].draft).toContain("••••");
  for (const {title,preview,draft} of rows) {
    expect(title + preview + draft).not.toMatch(/verysecretvalue|private|tasks|Plan only/);
  }
});

it("shows the real board state, never reading cached tickets when the local board is disabled", () => {
  const allowed = vi.spyOn(access, "useBoardOn").mockReturnValue(true);
  const read = vi.spyOn(board, "useBoard").mockReturnValue(null);
  const onInsert = vi.fn();
  const render = () => renderToStaticMarkup(<SwarmSources onInsert={onInsert}/>);
  expect(render()).toContain(t("plug.loading"));
  read.mockReturnValue({omh:"ok", board:{state:"no_board",tasks:[]} as unknown as KanbanBoard});
  expect(render()).toContain(t("swarm.noTickets"));
  read.mockReturnValue({omh:"ok", board:{state:"ok",tasks:[ticket]} as KanbanBoard});
  expect(render()).toContain('data-testid="swarm-source-ticket"');
  expect(render()).toContain(ticket.title);
  allowed.mockReturnValue(false);
  expect(render()).not.toContain(ticket.title);
  expect(render()).toContain(t("kv.unavailable"));
  expect(onInsert).not.toHaveBeenCalled();
});
