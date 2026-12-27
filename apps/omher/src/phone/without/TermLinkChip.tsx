// In place of the chip a terminal link draws: its name, or the address. A phone opens no terminal; a tap says so
// (phone/links.ts).
export const TermLinkChip = ({ url, label }: { url: string; label?: string }) => <a href={url} data-testid="term-link">{label || url}</a>;
