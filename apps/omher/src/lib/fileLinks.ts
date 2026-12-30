// File links in a terminal's output (rule 60): the shell's two commands. `term_path_probe` says whether the path the
// person hovers is a link and what a click does (`open` a regular file with its default program; `folder` or `reveal`:
// only show it in the file manager); `term_path_open` checks all of it again and does it. Only the terminal's pty id,
// the path's text and the folder its shell reported go out. In a plain browser (dev, e2e) a mock computer answers from
// `window.__omherMockFiles` (an absolute path → its kind) and records every call in `window.__omherFileLinkCalls`;
// `window.__omherMockElsewhere` makes every terminal one that reaches another computer, and `window.__omherMockProbeMs`
// makes each answer about a path take that long.

export type FileLinkAct = "open" | "folder" | "reveal";

export type MockFileLinkCall = { op: "probe" | "open"; id: number; path: string; cwd: string | null; act: FileLinkAct | null };

type MockGlobals = {
  __omherMockFiles?: Record<string, "file" | "exec" | "dir">;
  __omherMockElsewhere?: boolean;
  __omherMockHome?: string;
  __omherMockProbeMs?: number;
  __omherFileLinkCalls?: MockFileLinkCall[];
};

const inTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

function resolveMockPath(path: string, cwd: string | null): string | null {
  const g = globalThis as MockGlobals;
  const home = g.__omherMockHome ?? "/home/you";
  const full = path.startsWith("/") ? path : path.startsWith("~/") ? `${home}/${path.slice(2)}` : cwd?.startsWith("/") ? `${cwd.replace(/\/$/, "")}/${path}` : null;
  if (!full) return null;
  const parts: string[] = [];
  for (const p of full.split("/")) {
    if (p === "..") parts.pop();
    else if (p && p !== ".") parts.push(p);
  }
  return `/${parts.join("/")}`;
}

/** The mock computer's answer for `path` in folder `cwd`: a plain join, as the shell resolves it on macOS. */
function mockAct(path: string, cwd: string | null): FileLinkAct | null {
  const g = globalThis as MockGlobals;
  if (g.__omherMockElsewhere) return null;
  const resolved = resolveMockPath(path, cwd);
  if (!resolved) return null;
  const kind = g.__omherMockFiles?.[resolved];
  return kind === "file" ? "open" : kind === "exec" ? "reveal" : kind === "dir" ? "folder" : null;
}

function record(c: MockFileLinkCall): void {
  ((globalThis as MockGlobals).__omherFileLinkCalls ??= []).push(c);
}

/** Whether `path`, printed in terminal (pty) `id` whose shell is in `cwd`, is a file link now, and what a click does. */
export async function probeFileLink(id: number, path: string, cwd: string | null): Promise<FileLinkAct | null> {
  if (!inTauri()) {
    const act = mockAct(path, cwd);
    record({ op: "probe", id, path, cwd, act });
    const ms = (globalThis as MockGlobals).__omherMockProbeMs;
    if (ms) await new Promise((res) => setTimeout(res, ms));
    return act;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<FileLinkAct | null>("term_path_probe", { id, path, cwd });
}

/** Open it: the shell checks everything again and opens a regular file, or only shows the rest in the file manager. */
export async function openFileLink(id: number, path: string, cwd: string | null): Promise<FileLinkAct> {
  if (!inTauri()) {
    const act = mockAct(path, cwd);
    record({ op: "open", id, path, cwd, act });
    if (!act) throw new Error("not a file link");
    return act;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<FileLinkAct>("term_path_open", { id, path, cwd });
}
