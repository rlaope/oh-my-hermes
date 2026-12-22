/** Fresh across tabs and devices, including when their clocks agree. */
export function randomId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) => n.toString(16).padStart(2, "0")).join("");
}
