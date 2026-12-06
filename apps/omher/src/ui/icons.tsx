// Stroke icons used by the shell (copied from the sketch).
const s = { fill: "none", stroke: "currentColor" } as const;

export const PlusIcon = ({ size = 15 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="2"><path d="M12 5v14M5 12h14" /></svg>
);
export const SearchIcon = () => (
  <svg width="12" height="12" viewBox="0 0 24 24" {...s} strokeWidth="2.2"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
);
export const CalendarIcon = () => (
  <svg viewBox="0 0 24 24" {...s} strokeWidth="1.8"><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></svg>
);
export const GridIcon = () => (
  <svg viewBox="0 0 24 24" {...s} strokeWidth="1.8"><rect x="4" y="4" width="7" height="7" rx="1.5" /><rect x="13" y="4" width="7" height="7" rx="1.5" /><rect x="4" y="13" width="7" height="7" rx="1.5" /><rect x="13" y="13" width="7" height="7" rx="1.5" /></svg>
);
/** Apps: a plug (an outside app connected to a bot). */
export const PlugIcon = () => (
  <svg viewBox="0 0 24 24" {...s} strokeWidth="1.8"><path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0V8zM12 17v4" /></svg>
);
export const GearIcon = ({ size }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="1.8"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-2.8 1.2V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-2.9-1.2l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1A1.7 1.7 0 0 0 3.2 14H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.2-2.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 2.9-1.2V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 2.9 1.2l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0 1.2 2.9H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" /></svg>
);
export const ChevronDown = ({ size = 9 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="2.6"><path d="m6 9 6 6 6-6" /></svg>
);
export const ChevronRight = ({ size = 10 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="2.6"><path d="m9 6 6 6-6 6" /></svg>
);
/** A page's back arrow (top left of Settings, Automations and Plugins). */
export const ArrowLeft = ({ size = 14 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="2.2" aria-hidden="true"><path d="M19 12H5M11 6l-6 6 6 6" /></svg>
);
export const ArrowUp = () => (
  <svg width="13" height="13" viewBox="0 0 24 24" {...s} strokeWidth="2.6"><path d="M12 19V5M5 12l7-7 7 7" /></svg>
);
export const StopIcon = () => (
  <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor"><rect x="5" y="5" width="14" height="14" rx="2" /></svg>
);
export const CloseIcon = () => (
  <svg width="12" height="12" viewBox="0 0 24 24" {...s} strokeWidth="2.2"><path d="M6 6l12 12M18 6 6 18" /></svg>
);
/** A terminal window with a prompt: the session header's "Open in Terminal". */
export const TerminalIcon = ({ size = 14 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="1.9" aria-hidden="true"><rect x="3" y="4.5" width="18" height="15" rx="2.5" /><path d="m7.5 10 2.5 2.5-2.5 2.5M12.5 15.5h4" /></svg>
);
/** A speech bubble: back to the chat from the terminal view. */
export const ChatIcon = ({ size = 14 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="1.9" aria-hidden="true"><path d="M5 5.5h14a1.5 1.5 0 0 1 1.5 1.5v8.5A1.5 1.5 0 0 1 19 17h-8l-4.5 3.5V17H5a1.5 1.5 0 0 1-1.5-1.5V7A1.5 1.5 0 0 1 5 5.5z" /></svg>
);
/** A window with a column on its right: the header's button for the right-hand panel. */
export const PanelIcon = ({ size = 15 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="1.8" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="4.5" width="18" height="15" rx="2.5" /><path d="M14.5 4.5v15" /></svg>
);
/** Two corners pulling apart: open something at full size (the plan's full view). */
export const ExpandIcon = ({ size = 14 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" {...s} strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M14 4h6v6M10 20H4v-6M20 4l-6.5 6.5M4 20l6.5-6.5" /></svg>
);
/** Editorial line-art open book (codex): OMH memory recall indicator. */
export const OmhBookIcon = ({ size = 13, className }: { size?: number; className?: string }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    {...s}
    strokeWidth="1.65"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    aria-hidden="true"
  >
    <path d="M12 7.2V19.2" />
    <path d="M12 7.2C10.25 5.6 7.5 4.85 4.25 5.05A1.5 1.5 0 0 0 2.75 6.55V16.65A1.5 1.5 0 0 0 4.25 18.15C7.45 17.95 10.15 18.25 12 19.2" />
    <path d="M12 7.2C13.75 5.6 16.5 4.85 19.75 5.05A1.5 1.5 0 0 1 21.25 6.55V16.65A1.5 1.5 0 0 1 19.75 18.15C16.55 17.95 13.85 18.25 12 19.2" />
    <path d="M5.9 9.35C7.15 9.25 8.4 9.45 9.45 9.95" strokeWidth="1.35" />
    <path d="M5.9 13.05C7.15 12.95 8.4 13.15 9.45 13.65" strokeWidth="1.35" />
    <path d="M18.1 9.35C16.85 9.25 15.6 9.45 14.55 9.95" strokeWidth="1.35" />
    <path d="M18.1 13.05C16.85 12.95 15.6 13.15 14.55 13.65" strokeWidth="1.35" />
  </svg>
);
