// A terminal that could not start because its folder's drive is not mounted (`drive not mounted`, rule 11). At login an
// external drive can come a few seconds after omher, so omher looks for it for a moment and then starts that terminal.
import type { ShellHost } from "./host";

/** How long omher looks for a drive, and how often. After that the person starts the terminal (Resume, or Enter). */
export const DRIVE_WATCH_MS = 60_000;
export const DRIVE_LOOK_MS = 1_000;

/** Call `back` once when the drive `folder` is on is there. Ends without it when `DRIVE_WATCH_MS` passed, when `still`
 *  says the terminal waits no more, or when a look fails. */
export async function whenDriveBack(host: ShellHost, folder: string, still: () => boolean, back: () => void): Promise<void> {
  if (!host.driveMissing) return;
  const until = Date.now() + DRIVE_WATCH_MS;
  while (Date.now() < until) {
    await new Promise((r) => setTimeout(r, DRIVE_LOOK_MS));
    if (!still()) return;
    const missing = await host.driveMissing(folder).catch(() => null);
    if (missing === null || !still()) return;
    if (!missing) return back();
  }
}
