#!/usr/bin/env node
// The UI <-> bridge protocol as data: reads src/lib/protocol.ts with the TypeScript compiler API (no type checker, no
// new dependency) and writes
//   api/protocol.json      every op (params: name -> optional + type text; result type text), every event (fields),
//                          the frame shapes and the protocol version;
//   docs/omher/api.md      the generated op and event tables between `<!-- ops:start -->` and `<!-- ops:end -->`.
// `--bless` also rewrites api/released.json, the surface a client may rely on (op names with each param's
// required/optional flag, event names). The contract test (src/lib/protocol.contract.test.ts) compares the current
// surface with it: ops only grow. `--check` writes nothing and exits 1 when a generated file is stale.
//
//   pnpm protocol:schema     regenerate api/protocol.json and the doc block
//   pnpm protocol:bless      the same, then accept the current surface as released (an intended break)
//
// Output is deterministic: object keys sorted, two-space JSON, LF, one trailing newline.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const HERE = dirname(fileURLToPath(import.meta.url));
export const APP = resolve(HERE, "..");
export const PATHS = {
  source: resolve(APP, "src/lib/protocol.ts"),
  schema: resolve(APP, "api/protocol.json"),
  released: resolve(APP, "api/released.json"),
  doc: resolve(APP, "../../docs/omher/api.md"),
};
export const BLOCK_START = "<!-- ops:start -->";
export const BLOCK_END = "<!-- ops:end -->";
export const BLESS_HINT =
  "If this break is intended, run `pnpm protocol:bless` in apps/omher (it rewrites api/released.json) and explain " +
  "the break in the PR and in a CHANGELOG line.";

const printer = ts.createPrinter({ removeComments: true, newLine: ts.NewLineKind.LineFeed });

/** A type node as one line of TypeScript, comments dropped. */
function typeText(node, sf) {
  return printer.printNode(ts.EmitHint.Unspecified, node, sf).replace(/\s+/g, " ").replace(/;\s*}/g, " }").trim();
}

function propName(name) {
  if (ts.isIdentifier(name) || ts.isStringLiteral(name)) return name.text;
  throw new Error(`unsupported property name: ${name.getText()}`);
}

/** Property members of a type literal or interface as { name: { optional, type } }. */
function fieldsOf(members, sf) {
  const out = {};
  for (const m of members) {
    if (ts.isIndexSignatureDeclaration(m)) {
      out[`[${m.parameters[0].name.getText(sf)}: string]`] = { optional: false, type: typeText(m.type, sf) };
      continue;
    }
    if (!ts.isPropertySignature(m)) throw new Error(`unsupported member: ${m.getText(sf)}`);
    out[propName(m.name)] = { optional: Boolean(m.questionToken), type: typeText(m.type, sf) };
  }
  return out;
}

function sortKeys(value) {
  if (Array.isArray(value)) return value.map(sortKeys);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.keys(value).sort().map((k) => [k, sortKeys(value[k])]));
  }
  return value;
}

/** Stable JSON text: sorted keys, two spaces, LF, trailing newline. */
export function formatJson(value) {
  return `${JSON.stringify(sortKeys(value), null, 2)}\n`;
}

/** The schema of protocol.ts' source text. Throws on a shape it does not know, so a new kind of op is never skipped. */
export function buildSchema(sourceText) {
  const sf = ts.createSourceFile("protocol.ts", sourceText, ts.ScriptTarget.ES2022, true, ts.ScriptKind.TS);
  const decls = new Map();
  for (const s of sf.statements) {
    if (ts.isInterfaceDeclaration(s) || ts.isTypeAliasDeclaration(s)) decls.set(s.name.text, s);
  }
  const need = (name) => {
    const d = decls.get(name);
    if (!d) throw new Error(`protocol.ts has no ${name}`);
    return d;
  };
  /** A params/fields type: a literal, `Record<string, never>`, or a local interface (with its `extends`). */
  const membersOf = (node) => {
    if (ts.isTypeLiteralNode(node)) return fieldsOf(node.members, sf);
    if (ts.isTypeReferenceNode(node)) {
      const name = node.typeName.getText(sf);
      if (name === "Record" && node.typeArguments?.[1]?.kind === ts.SyntaxKind.NeverKeyword) return {};
      const d = need(name);
      if (ts.isInterfaceDeclaration(d)) {
        let base = {};
        for (const h of d.heritageClauses ?? []) for (const t of h.types) base = { ...base, ...membersOf(t) };
        return { ...base, ...fieldsOf(d.members, sf) };
      }
      return membersOf(d.type);
    }
    if (ts.isExpressionWithTypeArguments(node)) {
      return membersOf(ts.factory.createTypeReferenceNode(node.expression.getText(sf), node.typeArguments));
    }
    if (ts.isParenthesizedTypeNode(node)) return membersOf(node.type);
    if (ts.isIntersectionTypeNode(node)) return Object.assign({}, ...node.types.map(membersOf));
    throw new Error(`unsupported params/fields type: ${node.getText(sf)}`);
  };

  const version = Number(/UI <-> bridge protocol v(\d+)/.exec(sourceText)?.[1]);
  if (!Number.isInteger(version)) throw new Error("protocol.ts' header names no `UI <-> bridge protocol v<N>`");

  const ops = {};
  for (const m of need("OpMap").members) {
    if (!ts.isPropertySignature(m) || !m.type || !ts.isTypeLiteralNode(m.type)) {
      throw new Error(`unsupported OpMap member: ${m.getText(sf)}`);
    }
    const parts = Object.fromEntries(m.type.members.map((p) => [propName(p.name), p.type]));
    if (!parts.params || !parts.result) throw new Error(`op ${propName(m.name)} needs params and result`);
    ops[propName(m.name)] = { params: membersOf(parts.params), result: typeText(parts.result, sf) };
  }

  const events = {};
  const union = need("BridgeEvent").type;
  if (!ts.isUnionTypeNode(union)) throw new Error("BridgeEvent is not a union");
  for (const member of union.types) {
    const fields = membersOf(member);
    const tag = fields.event;
    if (!tag) throw new Error(`event without an \`event\` field: ${member.getText(sf)}`);
    delete fields.event;
    const names = tag.type.split("|").map((t) => /^\s*"([^"]+)"\s*$/.exec(t)?.[1]);
    if (names.some((n) => !n)) throw new Error(`event tag is not string literals: ${tag.type}`);
    for (const n of names) {
      if (events[n]) throw new Error(`event ${n} declared twice`);
      events[n] = { fields };
    }
  }

  const frames = {
    request: { fields: fieldsOf(need("RequestFrame").members, sf), note: "the op's params sit beside `id` and `op`" },
    reply: { type: typeText(need("ReplyFrame").type, sf) },
    error: { fields: fieldsOf(need("BridgeError").members, sf) },
    event: { note: "one BridgeEvent: `event` names it, `bot` and optional `session` say where it belongs" },
  };

  return { $comment: "Generated by apps/omher/scripts/protocol-schema.mjs from src/lib/protocol.ts. Do not edit.",
    version, ops, events, frames };
}

/** What a client may rely on: op names, each param required or optional, event names. */
export function surfaceOf(schema) {
  return {
    $comment: "Released UI <-> bridge surface. Ops only grow; rewrite only with `pnpm protocol:bless`.",
    version: schema.version,
    ops: Object.fromEntries(Object.entries(schema.ops).map(([name, op]) => [name, {
      params: Object.fromEntries(Object.entries(op.params).map(([p, f]) => [p, f.optional ? "optional" : "required"])),
    }])),
    events: Object.keys(schema.events).sort(),
  };
}

/** Every way `current` breaks a client written against `released` (empty: compatible). Adding ops, events and
 *  optional params is fine; removing an op, event or param, making a param required, or adding a required param to
 *  an existing op is a break. */
export function contractBreaks(released, current) {
  const out = [];
  for (const [name, op] of Object.entries(released.ops)) {
    const now = current.ops[name];
    if (!now) { out.push(`op removed: ${name}`); continue; }
    for (const [p, flag] of Object.entries(op.params)) {
      if (!(p in now.params)) out.push(`param removed: ${name}.${p}`);
      else if (flag === "optional" && now.params[p] === "required") out.push(`param became required: ${name}.${p}`);
    }
    for (const [p, flag] of Object.entries(now.params)) {
      if (!(p in op.params) && flag === "required") out.push(`required param added: ${name}.${p}`);
    }
  }
  const events = new Set(current.events);
  for (const e of released.events) if (!events.has(e)) out.push(`event removed: ${e}`);
  return out;
}

const cell = (s) => s.replace(/\|/g, "\\|");
const paramList = (params) => {
  const names = Object.entries(params).map(([p, f]) => `\`${p}${f.optional ? "?" : ""}\``);
  return names.length ? names.join(", ") : "none";
};

/** The doc's generated block, markers included. */
export function renderOpsBlock(schema) {
  const lines = [BLOCK_START, "<!-- Generated by `pnpm protocol:schema`; edit protocol.ts, not this block. -->", "",
    `Protocol version ${schema.version}: ${Object.keys(schema.ops).length} ops, ` +
      `${Object.keys(schema.events).length} events. \`?\` marks an optional param. Types are TypeScript from ` +
      "`apps/omher/src/lib/protocol.ts`; full shapes are in `apps/omher/api/protocol.json`.", "",
    "### Ops", "", "| op | params | result |", "|---|---|---|"];
  for (const name of Object.keys(schema.ops).sort()) {
    const op = schema.ops[name];
    lines.push(`| \`${name}\` | ${paramList(op.params)} | \`${cell(op.result)}\` |`);
  }
  lines.push("", "### Events", "", "Every event also carries `bot` and, for a folder chat, `session`.", "",
    "| event | fields |", "|---|---|");
  for (const name of Object.keys(schema.events).sort()) {
    const { bot: _b, session: _s, ...rest } = schema.events[name].fields;
    lines.push(`| \`${name}\` | ${paramList(rest)} |`);
  }
  lines.push(BLOCK_END);
  return lines.join("\n");
}

/** The doc text with its block replaced by `block`. Throws when the markers are missing. */
export function withOpsBlock(doc, block) {
  const a = doc.indexOf(BLOCK_START);
  const b = doc.indexOf(BLOCK_END);
  if (a < 0 || b < a) throw new Error(`docs/omher/api.md needs ${BLOCK_START} ... ${BLOCK_END}`);
  return doc.slice(0, a) + block + doc.slice(b + BLOCK_END.length);
}

function main(argv) {
  const check = argv.includes("--check");
  const bless = argv.includes("--bless");
  const schema = buildSchema(readFileSync(PATHS.source, "utf8"));
  const want = new Map([
    [PATHS.schema, formatJson(schema)],
    [PATHS.doc, withOpsBlock(readFileSync(PATHS.doc, "utf8"), renderOpsBlock(schema))],
  ]);
  if (bless) want.set(PATHS.released, formatJson(surfaceOf(schema)));
  let stale = 0;
  for (const [path, text] of want) {
    let have = null;
    try { have = readFileSync(path, "utf8"); } catch { /* missing: written below */ }
    if (have === text) continue;
    if (check) { stale += 1; console.error(`stale: ${path} (run pnpm protocol:schema)`); continue; }
    writeFileSync(path, text);
    console.log(`wrote ${path}`);
  }
  if (!bless) {
    const breaks = contractBreaks(JSON.parse(readFileSync(PATHS.released, "utf8")), surfaceOf(schema));
    if (breaks.length) { console.error(`${breaks.join("\n")}\n${BLESS_HINT}`); return 1; }
  }
  return stale ? 1 : 0;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = main(process.argv.slice(2));
}
