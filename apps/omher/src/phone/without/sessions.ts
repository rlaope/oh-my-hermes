// In place of sessions/sessions.ts on the phone page: no terminal is known here and none can be started, typed into or
// closed. Shared chat code reads the list; it is empty and never changes.
import type { SessionsState, SessionsStore } from "../../sessions/sessions";

const NONE: SessionsState = { agents: null, home: null, list: [], recent: [], opens: {}, models: {}, notes: {}, live: {}, unseen: {} };
const store = {
  getState: () => NONE,
  subscribe: () => () => undefined,
} as unknown as SessionsStore;

export const getSessions = (): SessionsStore => store;
export const useSessions = (): SessionsState => NONE;
