// In place of the chip a terminal link draws: its name, or the address, as plain text. A phone opens no terminal.
export const TermLinkChip = ({ url, label }: { url: string; label?: string }) => <span>{label || url}</span>;
