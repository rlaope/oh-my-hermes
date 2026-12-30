// In place of app/shortcuts.ts on the phone page: a phone has no app shortcuts, only the name of the modifier key.
export const isMac = (): boolean => /Mac|iPhone|iPad/.test(navigator.platform);
