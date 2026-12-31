import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ComponentDetails } from "./ComponentDetails";
import type { ComponentId, ComponentRow } from "./componentUpdates";

const details = (id: ComponentId, changes: Partial<ComponentRow>) => {
  const row: ComponentRow = {
    installed: "1.2.3", available: "1.2.4", status: "available", source: "unknown",
    checkedAt: 1, stale: false, checking: false, background: false, visible: true, ...changes,
  };
  return renderToStaticMarkup(<ComponentDetails id={id} row={row} />);
};

it("suggests only the next step supported by the installation", () => {
  for (const source of ["installer", "npm"] as const) expect(details("omh", { source })).toContain("<code>omh update</code>");
  expect(details("hermes", { source: "source" })).toContain("<code>hermes update</code>");
  const bundled = details("hermes", { source: "bundled", status: "unsupported", available: null });
  expect(bundled).toContain("app store");
  expect(bundled).not.toContain("<code>");
  expect(details("omh", { status: "unsupported", installed: null, available: null })).toContain("installation source is unclear");
});

it("reports the local package without offering an update or declaring an unknown install absent", () => {
  const detected = details("omh", { source: "standalone", status: "unsupported", available: null });
  expect(detected).toContain("Installed 1.2.3");
  expect(detected).toContain("default Hermes profile");
  expect(detected).not.toContain("installation source is unclear");
  expect(detected).not.toContain("omh update");
  const missing = { status: "missing", installed: null, available: null } as const;
  expect(details("omh", missing)).toContain("omh --version");
  expect(details("omh", missing)).not.toContain("Not installed");
  expect(details("hermes", missing)).toContain("Not installed");
});

it("keeps stale versions distinct from current or actionable releases", () => {
  const stale = details("hermes", { source: "source", status: "failed", stale: true });
  expect(stale).toContain("Last known version 1.2.4");
  expect(stale).toContain("may be out of date");
  expect(stale).not.toContain("<code>");
  for (const status of ["failed", "disabled", "missing", "unsupported"] as const) {
    expect(details("omh", { status, available: null })).not.toContain("Up to date");
  }
  expect(details("omh", { status: "current", available: "1.2.3" })).toContain("Up to date");
});
