// The shared chat reducer lives in a module that also imports desktop
// notifications. The companion exposes foreground activity and badges only.
export async function isPermissionGranted() { return false; }
export async function requestPermission() { return "denied"; }
export function sendNotification(_options: { id: number; title: string; body: string }) {}
