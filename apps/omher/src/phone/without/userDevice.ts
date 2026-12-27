// In place of lib/userDevice.ts: a phone never offers the computer as a device for a bot to run commands on.
export const syncUserDeviceDeclaration = (_declare: unknown, _bot?: string): Promise<void> => Promise.resolve();
export const handleDeviceBridgeEvent = (_ev: unknown, _respond: unknown): Promise<boolean> => Promise.resolve(false);
export const clearPendingDeviceAuthorizesForBot = (_bot: string): void => undefined;
