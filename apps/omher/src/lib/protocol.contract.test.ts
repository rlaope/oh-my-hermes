// The UI <-> bridge protocol only grows: api/protocol.json and docs/omher/api.md's op table are what
// scripts/protocol-schema.mjs makes of protocol.ts today, and nothing a client of api/released.json relies on is gone.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  BLESS_HINT,
  BLOCK_END,
  BLOCK_START,
  PATHS,
  buildSchema,
  contractBreaks,
  formatJson,
  renderOpsBlock,
  surfaceOf,
  type Surface,
} from "../../scripts/protocol-schema.mjs";

const read = (p: string) => readFileSync(p, "utf8");
const schema = buildSchema(read(PATHS.source));
const released = JSON.parse(read(PATHS.released)) as Surface;
const REGEN = "out of date with src/lib/protocol.ts: run `pnpm protocol:schema` in apps/omher and commit the result";

// This test imports the generator, so vitest transforms it. On a Windows checkout (CRLF) a `#!` first line made that
// transform fail with "SyntaxError: Invalid or unexpected token" before any test ran; the script runs through
// `node scripts/protocol-schema.mjs` (package.json), so it needs no shebang.
it("the generator this test imports has no shebang line", () => {
  expect(read(fileURLToPath(new URL("../../scripts/protocol-schema.mjs", import.meta.url))).startsWith("#!")).toBe(false);
});

describe("generated files are current", () => {
  it("api/protocol.json", () => {
    expect(read(PATHS.schema) === formatJson(schema), `api/protocol.json is ${REGEN}`).toBe(true);
  });

  it("the op table in docs/omher/api.md", () => {
    const doc = read(PATHS.doc);
    const block = doc.slice(doc.indexOf(BLOCK_START), doc.indexOf(BLOCK_END) + BLOCK_END.length);
    expect(block === renderOpsBlock(schema), `docs/omher/api.md's ops block is ${REGEN}`).toBe(true);
  });

  it("the schema is the same text every run", () => {
    expect(formatJson(buildSchema(read(PATHS.source)))).toBe(formatJson(schema));
  });
});

describe("ops only grow (api/released.json)", () => {
  it("nothing released is removed or tightened", () => {
    const breaks = contractBreaks(released, surfaceOf(schema));
    expect(breaks, `${breaks.join("\n")}\n${BLESS_HINT}`).toEqual([]);
  });

  it("every op and event in protocol.ts is in the schema", () => {
    expect(Object.keys(schema.ops)).toContain("chat.send");
    expect(schema.ops["chat.send"].params.session).toEqual({ optional: true, type: "string" });
    expect(Object.keys(schema.events)).toContain("turn.end");
    expect(Object.keys(schema.ops).length).toBeGreaterThanOrEqual(Object.keys(released.ops).length);
  });
});

describe("contractBreaks", () => {
  const base: Surface = {
    version: 1,
    ops: { "a.b": { params: { bot: "required", note: "optional" } } },
    events: ["x.y"],
  };
  const clone = (): Surface => JSON.parse(JSON.stringify(base)) as Surface;

  it("adding an op, an event or an optional param passes", () => {
    const now = clone();
    now.ops["c.d"] = { params: { bot: "required" } };
    now.ops["a.b"].params.extra = "optional";
    now.events.push("z.w");
    expect(contractBreaks(base, now)).toEqual([]);
  });

  it("making a required param optional passes", () => {
    const now = clone();
    now.ops["a.b"].params.bot = "optional";
    expect(contractBreaks(base, now)).toEqual([]);
  });

  it("a removed op fails", () => {
    const now = clone();
    delete now.ops["a.b"];
    expect(contractBreaks(base, now)).toEqual(["op removed: a.b"]);
  });

  it("a removed param fails", () => {
    const now = clone();
    delete now.ops["a.b"].params.note;
    expect(contractBreaks(base, now)).toEqual(["param removed: a.b.note"]);
  });

  it("an optional param that became required fails", () => {
    const now = clone();
    now.ops["a.b"].params.note = "required";
    expect(contractBreaks(base, now)).toEqual(["param became required: a.b.note"]);
  });

  it("a required param added to an existing op fails", () => {
    const now = clone();
    now.ops["a.b"].params.cwd = "required";
    expect(contractBreaks(base, now)).toEqual(["required param added: a.b.cwd"]);
  });

  it("no op has a param the request frame uses itself", () => {
    const ops = JSON.parse(readFileSync(new URL("../../api/protocol.json", import.meta.url), "utf8")).ops as Record<string, { params: object }>;
    expect(Object.keys(ops).filter((op) => "id" in ops[op].params || "op" in ops[op].params)).toEqual([]);
  });

  it("a removed event fails", () => {
    const now = clone();
    now.events = [];
    expect(contractBreaks(base, now)).toEqual(["event removed: x.y"]);
  });

  it("the failure tells how to bless an intended break", () => {
    expect(BLESS_HINT).toContain("pnpm protocol:bless");
    expect(BLESS_HINT).toContain("PR");
  });
});
