// In place of peers/forward.ts, which opens an SSH tunnel to a bot's local address: on a phone the link is a plain link.
export const forwardFor = (_url: string, _bot: string | null | undefined, _view: string): { peer: string; port: number } | null => null;
export const clickForward = (_: unknown): Promise<void> => Promise.resolve();
