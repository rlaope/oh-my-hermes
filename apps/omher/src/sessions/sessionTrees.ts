import type { Worktree } from "../lib/protocol";
import { createTtlCache } from "../lib/ttlCache";
import { getStore } from "../state/store";

const TREES_TTL = 10_000;
const cache = createTtlCache<string, { worktrees: Worktree[] }>(TREES_TTL, (cwd) => getStore().actions.panelSessionWorktrees(cwd));

/** 터미널 세션의 작업 폴더 기준 worktree 목록을 TTL 캐시로 공유한다. */
export const loadSessionTrees = (cwd: string, fresh = false): Promise<{ worktrees: Worktree[] }> => cache.load(cwd, fresh);

/** 캐시된 터미널 세션 worktree 목록이 TTL 내에 있으면 동기 반환한다. */
export const peekSessionTrees = (cwd: string): { worktrees: Worktree[] } | null => cache.peek(cwd);
