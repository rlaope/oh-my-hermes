// A Space's folder and the bots that cannot work in it. The bridge refuses a `cwd` for a bot on another computer
// (BOUNDARY rule 31), and in remote-only mode every `cwd` start and `thread.move` is refused before it is sent (rule
// 47): the Spaces list, a Space's page and a thread's header offer neither. A Space without a folder stays open to all.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { noteServerMode } from "../app/remote";
import { setLang } from "../i18n";
import type { Bot } from "../lib/protocol";
import { initialState, reduce, type AppState } from "../state/store";
import type { HermesProject, ThreadRow } from "../threads/types";
import { NO_PROJECT_SPACE_ID } from "./spaceModel";

let current: AppState = initialState();
vi.mock("../state/store", async (orig) => ({ ...(await orig<typeof import("../state/store")>()), useStore: () => current }));
// of a thread's view only the header's own actions are read here, not its timeline, composer or panel button
vi.mock("../chat/parts/Timeline", () => ({ Timeline: () => null }));
vi.mock("../chat/parts/Composer", () => ({ Composer: () => null }));
vi.mock("../chat/parts/PanelButton", () => ({ PanelButton: () => null }));
const asked = vi.hoisted((): string[] => []);
vi.mock("../sessions/folderGit", async (orig) => ({
  ...(await orig<typeof import("../sessions/folderGit")>()),
  useFolderGit: (cwd: string) => (asked.push(cwd), null),
}));
const { SpacesList } = await import("./SpacesList");
const { SpacePage } = await import("./SpacePage");
const { ThreadChat } = await import("../threads/ThreadChat");

const KAMI: Bot = { name: "kami", display_name: "Kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false };
const MINI: Bot = { ...KAMI, name: "mac:mini", display_name: "Mini", is_default: false, host: { kind: "ssh", peer: "mac", label: "Mac mini", host: "demo@host.example" } };
const row = (thread: string, cwd = ""): ThreadRow => ({ thread, title: thread, cwd, started_at: 1, running: false, needs: false, message_count: 1, last: 1 });
const project = (id: string, path: string): HermesProject => ({ id, name: id, path, folders: [path] });
const REMOTE = { mode: "remote", host: "demo@host.example" };

/** Both bots have the project `shared`, only the one on the other computer has `away`; each has a thread in no project. */
function listed(bots: Bot[], selected: string): AppState {
  let s = reduce(initialState(), { type: "bots", bots });
  s = { ...s, selectedBot: selected, ui: { ...s.ui, roster: bots.map((b) => b.name) } };
  for (const b of bots) {
    const projects = b.host ? [project("shared", "/work/shared"), project("away", "/home/demo/away")] : [project("shared", "/work/shared")];
    s = reduce(s, { type: "projects", bot: b.name, data: { supported: true, projects, session_projects: { [`in-${b.name}`]: "shared" } } });
    s = reduce(s, { type: "threads", bot: b.name, threads: [row(`in-${b.name}`), row(`loose-${b.name}`)] });
  }
  return s;
}
/** The markup of one Space in the list. */
const group = (id: string) => renderToStaticMarkup(<SpacesList />).split('data-testid="space-group"').find((part) => part.includes(`data-space-id="${id}"`)) ?? "";
const newThread = (html: string) => /<button[^>]*data-testid="space-page-new-thread"[^>]*>/.exec(html)?.[0] ?? "";
const options = (html: string) => [...html.matchAll(/<option value="([^"]*)"( selected="")?/g)].map((m) => (m[2] ? `${m[1]}*` : m[1]));

beforeEach(() => setLang("en"));
afterEach(() => noteServerMode({ mode: "local" }));

describe("New thread in a Space's folder", () => {
  it("starts on a bot of this computer, though the other computer's bot is selected and listed first", () => {
    current = listed([MINI, KAMI], "mac:mini");
    expect(group("project:shared")).toContain('data-testid="space-new-thread"');
    // the page offers the one bot that can: no choice to make, and it is not greyed out
    const page = renderToStaticMarkup(<SpacePage spaceId="project:shared" />);
    expect(options(page)).toEqual([]);
    expect(newThread(page)).not.toContain("disabled");
  });

  it("is not offered in a folder only the other computer's bots name", () => {
    current = listed([MINI, KAMI], "mac:mini");
    expect(group("project:away")).not.toContain('data-testid="space-new-thread"');
    const button = newThread(renderToStaticMarkup(<SpacePage spaceId="project:away" />));
    expect(button).toContain("disabled");
    expect(button).toContain("on another computer");
  });

  it("is offered for a registered project on a server without the disabled folderAway tooltip", () => {
    current = listed([KAMI], "kami");
    expect(group("project:shared")).toContain('data-testid="space-new-thread"');
    expect(newThread(renderToStaticMarkup(<SpacePage spaceId="project:shared" />))).not.toContain("disabled");
    noteServerMode(REMOTE);
    expect(group("project:shared")).toContain('data-testid="space-new-thread"');
    const btn = newThread(renderToStaticMarkup(<SpacePage spaceId="project:shared" />));
    expect(btn).not.toContain("disabled");
    expect(btn).not.toContain("on another computer");

    // An auto-discovered project on a server stays disabled and keeps the folderAway tooltip.
    current = reduce(current, {
      type: "projects",
      bot: KAMI.name,
      data: {
        supported: true,
        projects: [project("shared", "/work/shared"), { ...project("auto-only", "/work/auto"), is_auto: true }],
        session_projects: { "in-kami": "shared" },
      },
    });
    const autoBtn = newThread(renderToStaticMarkup(<SpacePage spaceId="project:auto-only" />));
    expect(autoBtn).toContain("disabled");
    expect(autoBtn).toContain("on another computer");
  });

  it("without a folder takes every bot, also one on another computer or a server", () => {
    current = listed([MINI, KAMI], "mac:mini");
    expect(group(NO_PROJECT_SPACE_ID)).toContain('data-testid="space-new-thread"');
    expect(options(renderToStaticMarkup(<SpacePage spaceId={NO_PROJECT_SPACE_ID} />))).toEqual(["mac:mini*", "kami"]);
    noteServerMode(REMOTE);
    expect(group(NO_PROJECT_SPACE_ID)).toContain('data-testid="space-new-thread"');
    expect(newThread(renderToStaticMarkup(<SpacePage spaceId={NO_PROJECT_SPACE_ID} />))).not.toContain("disabled");
  });
});

it("asks this computer's git only about a folder of this computer", () => {
  current = listed([MINI, KAMI], "mac:mini");
  for (const [space, folder] of [["project:shared", "/work/shared"], ["project:away", ""], [NO_PROJECT_SPACE_ID, ""], ["project:gone", ""]] as const) {
    asked.length = 0;
    renderToStaticMarkup(<SpacePage spaceId={space} />);
    expect([space, ...asked]).toEqual([space, folder]);
  }
  noteServerMode(REMOTE);
  asked.length = 0;
  renderToStaticMarkup(<SpacePage spaceId="project:shared" />);
  expect(asked).toEqual([""]);
});

describe("Move to project…", () => {
  const places = () => [
    group("project:shared"),
    renderToStaticMarkup(<SpacePage spaceId="project:shared" />),
    renderToStaticMarkup(<ThreadChat bot={KAMI} thread="in-kami" />),
  ].map((html) => html.includes('data-testid="thread-move-in-kami"'));

  it("is offered for a thread of a bot here, and nowhere on a server", () => {
    current = listed([KAMI, MINI], "kami");
    expect(places()).toEqual([true, true, true]);
    expect(group("project:shared")).not.toContain('data-testid="thread-move-in-mac:mini"');
    noteServerMode(REMOTE);
    expect(places()).toEqual([false, false, false]);
  });
});
