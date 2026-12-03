// e2e-only bridge: the page reaches React and AgentChat through Vite's own module graph (the same React instance the
// app uses), never through `node_modules/.vite/deps/*` paths, which do not exist until Vite has optimized its deps (a
// cold CI runner fetches them before they are written: "Failed to fetch dynamically imported module").
export { createElement } from "react";
export { createRoot } from "react-dom/client";
export { flushSync } from "react-dom";
export { AgentChat } from "../src/harness/AgentChat";
