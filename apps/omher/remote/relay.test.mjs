import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import vm from "node:vm";
import net from "node:net";
import zlib from "node:zlib";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createAuthLimiter, createRelay, MAX_PHONE_BACKLOG, MAX_PHONE_MESSAGE, OUTPUT_HIGH_BYTES, OUTPUT_LOW_BYTES, upgradeToken } from "./relay.mjs";

const PHONE = "p".repeat(32);
const HOST = "h".repeat(32);
const ORIGIN = "https://omher.example";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let open = [];
afterEach(async () => {
  for (const close of open.reverse()) await close();
  open = [];
});

async function start(opts = {}) {
  const relay = createRelay({ phoneToken: PHONE, hostToken: HOST, origins: [ORIGIN], ...opts });
  const server = http.createServer((_q, r) => { r.writeHead(404); r.end(); });
  server.on("upgrade", (req, sock) => relay.handleUpgrade(req, sock));
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const { port } = server.address();
  open.push(() => { relay.close(); return new Promise((r) => server.close(r)); });
  return { port, relay, server, url: (role, token) => `ws://127.0.0.1:${port}/?token=${token}&role=${role}` };
}

// An open WebSocket that keeps what it receives in `inbox`, or null when the relay refuses it.
function ws(url, headers) {
  return new Promise((resolve) => {
    const s = new WebSocket(url, { headers });
    s.inbox = [];
    s.onmessage = (e) => s.inbox.push(JSON.parse(e.data));
    s.onopen = () => { open.push(() => s.close()); resolve(s); };
    s.onerror = () => resolve(null);
  });
}
const phoneOf = (r) => ws(r.url("phone", PHONE), { Origin: ORIGIN });
const until = async (cond, ms = 3000) => {
  const t = Date.now();
  while (!cond() && Date.now() - t < ms) await sleep(20);
  return cond();
};
// A raw upgraded TCP socket, for bytes a WebSocket client never sends.
function raw(port, path) {
  return new Promise((resolve) => {
    const s = net.connect(port, "127.0.0.1", () => {
      s.write(`GET ${path} HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n`);
    });
    const chunks = [];
    s.gotBytes = 0;
    Object.defineProperty(s, "got", {
      get() {
        if (chunks.length > 1) {
          const merged = Buffer.concat(chunks, s.gotBytes);
          chunks.length = 0;
          chunks.push(merged);
        }
        return chunks[0] ?? Buffer.alloc(0);
      },
      set(v) {
        chunks.length = 0;
        s.gotBytes = v.length;
        if (v.length) chunks.push(v);
      },
    });
    s.on("data", (d) => {
      chunks.push(d);
      s.gotBytes += d.length;
    });
    s.on("error", () => {});
    open.push(() => s.destroy());
    setTimeout(() => resolve(s), 150);
  });
}
const masked = (op, payload) => {
  const m = crypto.randomBytes(4);
  const d = Buffer.from(payload);
  const h = d.length < 126 ? Buffer.from([0x80 | op, 0x80 | d.length]) : Buffer.from([0x80 | op, 0x80 | 126, d.length >> 8, d.length & 255]);
  return Buffer.concat([h, m, Buffer.from(d.map((b, i) => b ^ m[i & 3]))]);
};
// The host answers `echo` with its args.
function echoHost(h) {
  h.onmessage = (e) => {
    const m = JSON.parse(e.data);
    h.inbox.push(m);
    if (m.t === "inv" && m.cmd === "echo") h.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: m.args }));
  };
  return h;
}

describe("relay admission", () => {
  it("refuses a missing, short or wrong token, an unknown role and a foreign Origin", async () => {
    const r = await start();
    expect(await ws(r.url("phone", "x"))).toBeNull();
    expect(await ws(`ws://127.0.0.1:${r.port}/?role=phone`)).toBeNull();
    expect(await ws(r.url("admin", PHONE))).toBeNull();
    expect(await ws(r.url("phone", PHONE), { Origin: "https://evil.example" })).toBeNull();
    expect(await ws(r.url("phone", PHONE))).toBeNull(); // no Origin while a list is set
    expect(await phoneOf(r)).not.toBeNull();
  });

  it("does not let the phone token claim the host role", async () => {
    const r = await start();
    expect(await ws(r.url("host", PHONE))).toBeNull();
    expect(await ws(r.url("host", HOST))).not.toBeNull();
  });

  it("will not start with tokens unset or equal", () => {
    expect(() => createRelay({ phoneToken: PHONE, hostToken: PHONE })).toThrow();
    expect(() => createRelay({ phoneToken: "", hostToken: HOST })).toThrow();
  });
});

describe("relay messages", () => {
  it("relays a request and its reply, and keeps the connection after malformed JSON", async () => {
    const r = await start();
    echoHost(await ws(r.url("host", HOST)));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const gen = p.inbox.find((m) => m.t === "host" && m.up).gen;
    p.send("x");
    p.send("null");
    p.send("[1,2");
    p.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "echo", args: { a: 1 } }));
    expect(await until(() => p.inbox.some((m) => m.id === 1))).toBe(true);
    expect(p.inbox.find((m) => m.id === 1).ok).toEqual({ a: 1 });
  });

  it("closes only a phone whose frame header is over the cap", async () => {
    const r = await start();
    const s = await raw(r.port, `/?token=${PHONE}&role=phone`);
    const h = Buffer.alloc(14);
    h[0] = 0x81; h[1] = 0x80 | 127;
    h.writeBigUInt64BE(BigInt(MAX_PHONE_MESSAGE + 1), 2);
    s.write(h);
    expect(await until(() => s.destroyed || s.readableEnded)).toBe(true);
    expect(await phoneOf(r)).not.toBeNull();
  });

  it("answers a 125-byte ping with a 125-byte pong", async () => {
    const r = await start();
    const s = await rawPhone(r);
    s.write(masked(9, Buffer.alloc(125, 7)));
    const pong = () => {
      for (let i = 0; i + 1 < s.got.length; i += 2 + (s.got[i + 1] & 127)) if ((s.got[i] & 15) === 10) return s.got[i + 1] & 127;
      return -1;
    };
    expect(await until(() => pong() !== -1)).toBe(true);
    expect(pong()).toBe(125);
  });

  it("delivers a 25 MiB terminal file from the host without applying the phone upload limit", async () => {
    const r = await start();
    const h = await ws(r.url("host", HOST));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const gen = p.inbox.find((m) => m.t === "host" && m.up).gen;
    const bytes = Buffer.alloc(25 * 1024 * 1024, 0x7d);
    bytes[0] = 0;
    bytes[bytes.length - 1] = 0xff;
    const hash = (data) => crypto.createHash("sha256").update(data).digest("hex");
    h.onmessage = ({ data }) => {
      const req = JSON.parse(data);
      if (req.t !== "inv" || req.cmd !== "term_path_read") return;
      h.send(JSON.stringify({ t: "res", p: req.p, id: req.id, ok: { name: "notes.txt", data_base64: bytes.toString("base64") } }));
    };
    p.send(JSON.stringify({ t: "inv", id: 8, gen, cmd: "term_path_read", args: { id: 1, path: "notes.txt", cwd: "/work" } }));
    expect(await until(() => p.inbox.some((m) => m.id === 8), 20000)).toBe(true);
    const file = p.inbox.find((m) => m.id === 8).ok;
    expect(file.name).toBe("notes.txt");
    expect(file.data_base64.length).toBeGreaterThan(MAX_PHONE_MESSAGE);
    expect(hash(Buffer.from(file.data_base64, "base64"))).toBe(hash(bytes));
    expect(p.readyState).toBe(WebSocket.OPEN);
  }, 30000);

  it.skipIf(process.platform === "win32").each(["draining", "stalled"])("keeps the heartbeat deadline during a %s 25 MiB file response", async (state) => {
    const tick = 20_000;
    const r = await start({ heartbeatMs: tick });
    const h = await ws(r.url("host", HOST));
    // Only advance the viewer's periodic checks. The host and socket I/O run in real time.
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    open.push(() => vi.useRealTimers());
    let viewer;
    r.server.once("upgrade", (_req, sock) => { viewer = sock; });
    const s = await rawPhone(r);
    expect(await until(() => serverFrames(s.got).length > 0)).toBe(true);
    s.got = Buffer.alloc(0);
    s.write(masked(1, JSON.stringify({ t: "hello", ptyAck: true })));
    s.write(masked(1, JSON.stringify({ t: "inv", id: 8, gen: 1, cmd: "term_path_read", args: { id: 1, path: "notes.txt", cwd: "/work" } })));
    expect(await until(() => h.inbox.some(m => m.id === 8))).toBe(true);
    const bytes = Buffer.alloc(25 * 1024 * 1024, 0x7d);
    const reply = JSON.stringify({ t: "res", p: 1, id: 8, ok: { name: "notes.txt", data_base64: bytes.toString("base64") } });
    h.send(reply);
    await new Promise(resolve => s.once("data", resolve));
    s.pause();
    const pending = viewer.writableLength;
    expect(pending).toBeGreaterThan(MAX_PHONE_BACKLOG);
    vi.advanceTimersByTime(tick);
    expect(viewer.destroyed, `first check with ${pending} bytes buffered after ${s.gotBytes} received`).toBe(false);
    expect(viewer.writableLength).toBe(pending);

    if (state === "stalled") {
      vi.advanceTimersByTime(tick);
      expect(viewer.destroyed).toBe(false);
      vi.advanceTimersByTime(tick);
      expect(viewer.destroyed).toBe(true);
      expect(await until(() => h.inbox.some(m => m.t === "gone" && m.p === 1))).toBe(true);
      return;
    }

    const other = await phoneOf(r);
    expect(await until(() => other.inbox.some(m => m.t === "host" && m.up))).toBe(true);
    const input = { t: "inv", id: 17, gen: 1, cmd: "session_write", args: { id: 1, data: "a" } };
    other.send(JSON.stringify(input));
    expect(await until(() => h.inbox.some(m => m.id === input.id))).toBe(true);
    expect(h.inbox.find(m => m.id === input.id)).toEqual({ ...input, p: 2 });
    const output = JSON.stringify({ t: "cb", p: 1, cb: 7, msg: { message: { __b64: "YQ==" }, index: 0 } });
    h.send(output);
    // The host's next frame reaches phone 2 only after the relay handled phone 1's output.
    h.send(JSON.stringify({ t: "res", p: 2, id: input.id, ok: null }));
    expect(await until(() => other.inbox.some(m => m.id === input.id && m.ok === null))).toBe(true);
    expect(viewer.destroyed, `PTY output during file write with ${pending} bytes buffered`).toBe(false);
    s.resume();
    expect(await until(() => s.gotBytes >= reply.length + 10 + output.length + 2, 20000)).toBe(true);
    const frames = serverFrames(s.got);
    expect(frames.map(f => f.op)).toEqual([1, 1]);
    const hash = data => crypto.createHash("sha256").update(data).digest("hex");
    expect(hash(frames[0].body)).toBe(hash(reply));
    expect(hash(Buffer.from(JSON.parse(frames[0].body).ok.data_base64, "base64"))).toBe(hash(bytes));
    expect(frames[1].body.toString()).toBe(output);
    s.got = Buffer.alloc(0);
    vi.advanceTimersByTime(tick);
    const ping = () => serverFrames(s.got).find(f => f.op === 9);
    expect(await until(ping)).toBeTruthy();
    const first = ping().body;
    s.write(masked(10, first));
    // The following request reaches the host only after the relay has processed the pong.
    s.write(masked(1, JSON.stringify({ t: "inv", id: 9, gen: 1, cmd: "echo", args: {} })));
    expect(await until(() => h.inbox.some(m => m.id === 9))).toBe(true);
    s.got = Buffer.alloc(0);
    vi.advanceTimersByTime(tick);
    expect(await until(ping)).toBeTruthy();
    expect(ping().body).not.toEqual(first);
  }, 30000);

  it.each(["excess output", "a second file", "a non-file reply"])("keeps the file backlog exception bounded for %s", async (kind) => {
    const r = await start({ maxPhoneBacklog: 1024 });
    const h = await ws(r.url("host", HOST));
    let viewer;
    r.server.once("upgrade", (_req, sock) => { viewer = sock; });
    const p = await phoneOf(r);
    expect(await until(() => p.inbox.some(m => m.t === "host" && m.up))).toBe(true);
    const data_base64 = Buffer.alloc(1024, 0x7d).toString("base64");
    const file = id => JSON.stringify({ t: "res", p: 1, id, ok: { name: "notes.txt", data_base64 } });
    const output = index => JSON.stringify({ t: "cb", p: 1, cb: 7, msg: { message: "x".repeat(320), index } });
    // Completing a file must release this phone's one in-flight slot.
    h.send(file(7));
    expect(await until(() => p.inbox.some(m => m.id === 7))).toBe(true);

    // Hold the next writes on this socket. Two output frames fit in 1 KiB, three do not.
    viewer.cork();
    h.send(output(0));
    h.send(kind === "a non-file reply" ? JSON.stringify({ t: "res", p: 1, id: 8, ok: data_base64 }) : file(8));
    h.send(output(1));
    if (kind !== "a non-file reply") {
      const queued = output(0).length + file(8).length + output(1).length;
      expect(await until(() => viewer.destroyed || viewer.writableLength >= queued)).toBe(true);
      expect(viewer.destroyed).toBe(false);
      h.send(kind === "a second file" ? file(9) : output(2));
    }
    expect(await until(() => h.inbox.some(m => m.t === "gone" && m.p === 1))).toBe(true);
    expect(h.readyState).toBe(WebSocket.OPEN);
  });

  it("takes a 30 MB phone message in 64 KB chunks in one copy, and gives a phone the host's 40 MB reply", async () => {
    const r = await start();
    const h = echoHost(await ws(r.url("host", HOST)));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const gen = p.inbox.find((m) => m.t === "host" && m.up).gen;

    const s = await raw(r.port, `/?token=${PHONE}&role=phone`);
    const msg = Buffer.from(JSON.stringify({ t: "inv", id: 9, gen, cmd: "echo", args: { big: "y".repeat(30 * 1024 * 1024) } }));
    const m = crypto.randomBytes(4);
    const head = Buffer.alloc(14);
    head[0] = 0x81; head[1] = 0x80 | 127;
    head.writeBigUInt64BE(BigInt(msg.length), 2);
    m.copy(head, 10);
    for (let i = 0; i < msg.length; i++) msg[i] ^= m[i & 3];
    let concats = 0;
    const origConcat = Buffer.concat;
    Buffer.concat = (...a) => {
      concats++;
      return origConcat(...a);
    };
    try {
      s.write(head);
      for (let i = 0; i < msg.length; i += 65536) s.write(msg.subarray(i, i + 65536));
      expect(await until(() => s.gotBytes >= 30 * 1024 * 1024, 20000)).toBe(true);
      // O(N) chunking: neither the relay nor the test socket helper should concat on every 64 KB chunk
      expect(concats).toBeLessThan(20);
    } finally {
      Buffer.concat = origConcat;
    }

    h.onmessage = (e) => {
      const x = JSON.parse(e.data);
      if (x.t === "inv" && x.cmd === "huge") h.send(JSON.stringify({ t: "res", p: x.p, id: x.id, ok: "z".repeat(40 * 1024 * 1024) }));
    };
    p.send(JSON.stringify({ t: "inv", id: 11, gen, cmd: "huge", args: {} }));
    expect(await until(() => p.inbox.some((x) => x.id === 11), 20000)).toBe(true);
    expect(p.inbox.find((x) => x.id === 11).ok.length).toBe(40 * 1024 * 1024);
    expect(h.readyState).toBe(WebSocket.OPEN);
  }, 60000);
});

describe("relay host lifecycle", () => {
  it("tells phones when the host goes and comes, and refuses requests while it is gone", async () => {
    const r = await start();
    const h = await ws(r.url("host", HOST));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    h.close();
    expect(await until(() => p.inbox.some((m) => m.t === "host" && m.up === false))).toBe(true);
    p.send(JSON.stringify({ t: "inv", id: 3, gen: 1, cmd: "echo", args: {} }));
    expect(await until(() => p.inbox.some((m) => m.id === 3))).toBe(true);
    expect(p.inbox.find((m) => m.id === 3).err).toBe("no host");
    await ws(r.url("host", HOST));
    expect(await until(() => p.inbox.filter((m) => m.t === "host" && m.up).length === 2)).toBe(true);
  });

  it("announces a replaced host gone before the new one, with a new generation", async () => {
    const r = await start();
    const h1 = await ws(r.url("host", HOST));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const h2 = await ws(r.url("host", HOST));
    expect(await until(() => p.inbox.filter((m) => m.t === "host").length === 3)).toBe(true);
    const seen = p.inbox.filter((m) => m.t === "host").map((m) => [m.up, m.gen]);
    expect(seen).toEqual([[true, 1], [false, undefined], [true, 2]]);
    expect(await until(() => h1.readyState === WebSocket.CLOSED)).toBe(true);
    expect(h2.readyState).toBe(WebSocket.OPEN);
  });

  it("refuses a request meant for a host that was replaced, and never hands it to the new host", async () => {
    const r = await start();
    await ws(r.url("host", HOST));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const h2 = echoHost(await ws(r.url("host", HOST)));
    await until(() => p.inbox.filter((m) => m.t === "host").length === 3);
    // The phone had not heard of the new host yet when it sent this.
    p.send(JSON.stringify({ t: "inv", id: 5, gen: 1, cmd: "echo", args: { late: true } }));
    expect(await until(() => p.inbox.some((m) => m.id === 5))).toBe(true);
    expect(p.inbox.find((m) => m.id === 5).err).toBe("host changed");
    await sleep(100);
    expect(h2.inbox.some((m) => m.t === "inv")).toBe(false);
  });

  it("drops a phone that does not read once its unsent bytes pass the limit, and no other phone or the host", async () => {
    const r = await start({ maxPhoneBacklog: 256 * 1024 });
    const h = echoHost(await ws(r.url("host", HOST)));
    const stalled = await raw(r.port, `/?token=${PHONE}&role=phone`); // phone 1
    stalled.pause(); // reads nothing more, as a phone on a slow link
    let closed = false;
    stalled.on("close", () => (closed = true));
    const p = await phoneOf(r); // phone 2
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const chunk = "x".repeat(64 * 1024);
    const gone = () => h.inbox.some((m) => m.t === "gone" && m.p === 1);
    let sent = 0;
    while (!gone() && sent < 4000) {
      for (let i = 0; i < 16; i++, sent++) h.send(JSON.stringify({ t: "cb", p: 1, cb: 1, msg: { message: chunk, index: sent } }));
      await sleep(5);
    }
    expect(await until(gone)).toBe(true);
    stalled.resume(); // what was already in flight, then the end
    expect(await until(() => closed, 10000)).toBe(true);
    p.send(JSON.stringify({ t: "inv", id: 1, gen: 1, cmd: "echo", args: { still: true } }));
    expect(await until(() => p.inbox.some((m) => m.t === "res" && m.id === 1))).toBe(true);
    expect(p.inbox.find((m) => m.t === "res").ok).toEqual({ still: true });
    expect(h.readyState).toBe(WebSocket.OPEN);
  }, 20000);
});

// The server frames in `buf` (unmasked, as a server sends them): [{ op, body }].
function serverFrames(buf) {
  const out = [];
  let i = 0;
  while (i + 2 <= buf.length) {
    let len = buf[i + 1] & 127, off = 2;
    if (len === 126) { len = buf.readUInt16BE(i + 2); off = 4; }
    else if (len === 127) { len = Number(buf.readBigUInt64BE(i + 2)); off = 10; }
    if (i + off + len > buf.length) break;
    out.push({ op: buf[i] & 15, body: buf.subarray(i + off, i + off + len) });
    i += off + len;
  }
  return out;
}
// A raw phone after the handshake: what it got so far is only frames.
async function rawPhone(r) {
  const s = await raw(r.port, `/?token=${PHONE}&role=phone`);
  // raw() resolves after a fixed wait; under load the 101 may not be in yet, and stripping before it is would
  // leave the status line in front of the frames.
  await until(() => s.got.includes("\r\n\r\n"));
  s.got = s.got.subarray(s.got.indexOf("\r\n\r\n") + 4);
  s.ended = false;
  s.on("end", () => (s.ended = true));
  s.on("close", () => (s.ended = true));
  return s;
}
const closeOf = (s) => serverFrames(s.got).find((f) => f.op === 8);
const closeCode = (s) => { const f = closeOf(s); return f && f.body.length >= 2 ? f.body.readUInt16BE(0) : null; };
// A frame as `masked` makes it, with the first byte given whole (FIN, RSV and opcode) and the mask bit as asked.
const frame = (b0, payload, mask = true) => {
  const d = Buffer.from(payload);
  const m = crypto.randomBytes(4);
  const h = Buffer.from([b0, (mask ? 0x80 : 0) | d.length]);
  return mask ? Buffer.concat([h, m, Buffer.from(d.map((b, i) => b ^ m[i & 3]))]) : Buffer.concat([h, d]);
};

describe("commands a phone may not run (RS-1)", () => {
  it("refuses every PHONE_LOCAL command and a command that is not a string, and never hands one to the host", async () => {
    const r = await start();
    const h = echoHost(await ws(r.url("host", HOST)));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const gen = p.inbox.find((m) => m.t === "host" && m.up).gen;
    const wire = fs.readFileSync(new URL("./wire.js", import.meta.url), "utf8");
    const local = vm.runInNewContext(`${wire}\nOmherWire.PHONE_LOCAL`, {});
    const pinned = ["bridge_url", "session_close_all", "update_install", "plugin:process|exit", "hermes_pool_remove"];
    expect(local).toEqual(expect.arrayContaining(pinned));
    const refused = [...new Set([...pinned, ...local]), ["bridge_url"], { cmd: "x" }, null];
    refused.forEach((cmd, i) => p.send(JSON.stringify({ t: "inv", id: 100 + i, gen, cmd, args: {} })));
    p.send(JSON.stringify({ t: "inv", id: 1, gen, cmd: "echo", args: { ok: 1 } }));
    expect(await until(() => p.inbox.filter((m) => m.t === "res").length === refused.length + 1)).toBe(true);
    expect(p.inbox.find((m) => m.id === 100).err).toBe("bridge_url is not available from a phone");
    for (let i = 0; i < refused.length; i++) expect(p.inbox.find((m) => m.id === 100 + i).err).toMatch(/is not available from a phone$/);
    expect(p.inbox.find((m) => m.id === 1).ok).toEqual({ ok: 1 });
    await sleep(100);
    expect(h.inbox.filter((m) => m.t === "inv").map((m) => m.cmd)).toEqual(["echo"]);
  });

  it("still runs the web server's own bridge_url on the host", async () => {
    const r = await start();
    const h = await ws(r.url("host", HOST));
    h.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.t === "inv" && m.cmd === "bridge_url") h.send(JSON.stringify({ t: "res", p: m.p, id: m.id, ok: "ws://127.0.0.1:9/?token=b" }));
    };
    await sleep(50);
    expect(await r.relay.invokeAsServer("bridge_url")).toBe("ws://127.0.0.1:9/?token=b");
  });
});

describe("frames RFC 6455 does not allow from a client (NET-14)", () => {
  const cases = [
    ["an unmasked frame", () => frame(0x81, "{}", false)],
    ["RSV1 set with no extension", () => frame(0xc1, "{}")],
    ["RSV3 set", () => frame(0x91, "{}")],
    ["an unknown data opcode", () => frame(0x83, "{}")],
    ["an unknown control opcode", () => frame(0x8b, "")],
    ["a fragmented ping", () => frame(0x09, "x")],
    ["a continuation with no message begun", () => frame(0x80, "{}")],
    ["a new message inside a fragmented one", () => Buffer.concat([frame(0x01, "{\"a\""), frame(0x81, "{}")])],
    ["a close with a one-byte body", () => frame(0x88, "x")],
  ];
  it.each(cases)("closes on %s with 1002, and keeps every other phone", async (_name, bytes) => {
    const r = await start();
    const s = await rawPhone(r);
    s.write(bytes());
    expect(await until(() => closeOf(s) !== undefined && s.ended)).toBe(true);
    expect(closeCode(s)).toBe(1002);
    expect(await phoneOf(r)).not.toBeNull();
  });

  it("a ping over 125 bytes is refused too", async () => {
    const r = await start();
    const s = await rawPhone(r);
    const d = Buffer.alloc(126, 1);
    const m = crypto.randomBytes(4);
    s.write(Buffer.concat([Buffer.from([0x89, 0x80 | 126, 0, 126]), m, Buffer.from(d.map((b, i) => b ^ m[i & 3]))]));
    expect(await until(() => closeCode(s) === 1002)).toBe(true);
  });

  it("answers a close with a close carrying its code, then ends", async () => {
    const r = await start();
    const s = await rawPhone(r);
    s.write(masked(8, Buffer.from([0x03, 0xe8, 0x62, 0x79, 0x65]))); // 1000 "bye"
    expect(await until(() => closeOf(s) !== undefined && s.ended)).toBe(true);
    expect(closeCode(s)).toBe(1000);
  });

  // RFC 6455 section 7.4: a code that may not be sent is not echoed; the close is answered with 1002 (R-4)
  it.each([0, 999, 1004, 1005, 1006, 1015, 1016, 2999, 5000, 65535])("answers a close carrying %i, a code that may not be sent, with 1002", async (code) => {
    const r = await start();
    const s = await rawPhone(r);
    s.write(masked(8, Buffer.from([code >> 8, code & 255])));
    expect(await until(() => closeOf(s) !== undefined && s.ended)).toBe(true);
    expect(closeCode(s)).toBe(1002);
  });

  it.each([1000, 1001, 1003, 1007, 1011, 1014, 3000, 4999])("echoes a close carrying %i, a code that may be sent", async (code) => {
    const r = await start();
    const s = await rawPhone(r);
    s.write(masked(8, Buffer.from([code >> 8, code & 255])));
    expect(await until(() => closeOf(s) !== undefined && s.ended)).toBe(true);
    expect(closeCode(s)).toBe(code);
  });

  it("still takes a message in fragments with a ping between them", async () => {
    const r = await start();
    echoHost(await ws(r.url("host", HOST)));
    const s = await rawPhone(r);
    await until(() => serverFrames(s.got).some((f) => f.op === 1 && JSON.parse(f.body).up));
    const gen = JSON.parse(serverFrames(s.got).find((f) => f.op === 1).body).gen;
    const text = JSON.stringify({ t: "inv", id: 4, gen, cmd: "echo", args: { parts: 2 } });
    s.write(Buffer.concat([frame(0x01, text.slice(0, 10)), frame(0x89, "p"), frame(0x80, text.slice(10))]));
    const reply = () => serverFrames(s.got).filter((f) => f.op === 1).map((f) => JSON.parse(f.body)).find((m) => m.id === 4);
    expect(await until(() => reply() !== undefined)).toBe(true);
    expect(reply().ok).toEqual({ parts: 2 });
    expect(serverFrames(s.got).some((f) => f.op === 10)).toBe(true);
    expect(closeOf(s)).toBeUndefined();
  });
});

describe("relay hardening regressions", () => {
  it("ignores JSON arrays and non-primitive invoke ids without throwing or polluting checks", async () => {
    const r = await start();
    const h = echoHost(await ws(r.url("host", HOST)));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const gen = p.inbox.find((m) => m.t === "host" && m.up).gen;

    p.send(JSON.stringify([1, 2, 3]));
    p.send(JSON.stringify({ t: "inv", id: { bad: 1 }, gen, cmd: "remote_check", args: {} }));
    p.send(JSON.stringify({ t: "inv", id: "x".repeat(256), gen, cmd: "echo", args: {} }));
    p.send(JSON.stringify({ t: "inv", id: 77, gen, cmd: "echo", args: { ok: true } }));

    expect(await until(() => p.inbox.some((m) => m.id === 77))).toBe(true);
    expect(p.inbox.find((m) => m.id === 77).ok).toEqual({ ok: true });
    await sleep(80);
    expect(h.inbox.filter((m) => m.t === "inv").map((m) => m.id)).toEqual([77]);
  });

  it("does not replace a live host when handleUpgrade receives an already-closed or half-closed socket", async () => {
    const r = await start();
    const h = echoHost(await ws(r.url("host", HOST)));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const gen = p.inbox.find((m) => m.t === "host" && m.up).gen;

    const deadSock = {
      destroyed: false,
      readableEnded: true,
      writableEnded: false,
      writableLength: 0,
      on() {},
      write() {},
      end() {},
      destroy() { this.destroyed = true; },
    };
    r.relay.handleUpgrade(
      { url: `/?token=${HOST}&role=host`, headers: { upgrade: "websocket", "sec-websocket-key": "dGhlIHNhbXBsZSBub25jZQ==" } },
      deadSock,
    );
    expect(deadSock.destroyed).toBe(true);
    expect(h.readyState).toBe(WebSocket.OPEN);

    p.send(JSON.stringify({ t: "inv", id: 88, gen, cmd: "echo", args: { alive: true } }));
    expect(await until(() => p.inbox.some((m) => m.id === 88))).toBe(true);
    expect(p.inbox.find((m) => m.id === 88).ok).toEqual({ alive: true });
  });

  it("rejects protocol-relative upgrade URLs and missing Upgrade: websocket header", async () => {
    const r = await start();
    const sendRaw = (reqText) => new Promise((resolve) => {
      const c = net.connect(r.port, "127.0.0.1", () => c.write(reqText));
      c.once("data", (d) => { resolve(d.toString().split("\r\n")[0]); c.destroy(); });
    });
    const relStatus = await sendRaw(
      `GET //evil.example/?token=${PHONE}&role=phone HTTP/1.1\r\nHost: x\r\nOrigin: ${ORIGIN}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n`,
    );
    expect(relStatus).toBe("HTTP/1.1 400 Bad Request");

    const fakeSock = {
      destroyed: false,
      readableEnded: false,
      writableEnded: false,
      writableLength: 0,
      ended: "",
      on() {},
      write() {},
      end(d) { this.ended = String(d); this.writableEnded = true; },
      destroy() { this.destroyed = true; },
    };
    r.relay.handleUpgrade(
      { url: `/?token=${PHONE}&role=phone`, headers: { origin: ORIGIN, "sec-websocket-key": "dGhlIHNhbXBsZSBub25jZQ==" } },
      fakeSock,
    );
    expect(fakeSock.ended.startsWith("HTTP/1.1 401")).toBe(true);
  });

  it("enforces maxPhoneBacklog on pong replies to ping floods without affecting other phones or the host", async () => {
    const r = await start({ maxPhoneBacklog: 16 * 1024 });
    const h = echoHost(await ws(r.url("host", HOST)));
    let viewer;
    r.server.once("upgrade", (_req, sock) => { viewer = sock; });
    const stalled = await rawPhone(r);
    let closed = false;
    stalled.on("close", () => { closed = true; });
    const otherPhone = await phoneOf(r);
    expect(await until(() => otherPhone.inbox.some((m) => m.t === "host" && m.up))).toBe(true);

    // Pausing the reader still lets the kernel absorb replies. Hold the relay's
    // writes instead and verify two batches fit before crossing the limit.
    viewer.cork();
    const ping = masked(9, Buffer.alloc(125, 0x41));
    const batch = Buffer.concat(Array.from({ length: 64 }, () => ping));
    const gone = () => h.inbox.some((m) => m.t === "gone" && m.p === 1);
    stalled.write(Buffer.concat([batch, batch]));
    expect(await until(() => viewer.writableLength === 128 * (2 + 125))).toBe(true);
    expect(gone()).toBe(false);
    stalled.write(batch);
    expect(await until(gone, 5000)).toBe(true);
    expect(await until(() => closed, 5000)).toBe(true);

    otherPhone.send(JSON.stringify({ t: "inv", id: 91, gen: 1, cmd: "echo", args: { ok: 1 } }));
    expect(await until(() => otherPhone.inbox.some((m) => m.id === 91))).toBe(true);
    expect(h.readyState).toBe(WebSocket.OPEN);
  }, 15000);
});

describe("per-viewer PTY flow control & output-only compression (rule 96)", () => {
  it("pauses PTY cb output above OUTPUT_HIGH_BYTES while Ctrl+C input still passes immediately, and resumes on pty-ack", async () => {
    expect(OUTPUT_HIGH_BYTES).toBe(256 * 1024);
    expect(OUTPUT_LOW_BYTES).toBe(64 * 1024);
    const r = await start({ outputHighBytes: 4096, outputLowBytes: 1024, stallRecoveryMs: 60_000 });
    const h = echoHost(await ws(r.url("host", HOST)));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const gen = p.inbox.find((m) => m.t === "host" && m.up).gen;

    p.send(JSON.stringify({ t: "hello", ptyAck: true }));
    await sleep(30);

    const mkChunk = (idx, fill) => ({
      t: "cb",
      p: 1,
      cb: 7,
      msg: { message: { __b64: Buffer.alloc(3000, fill).toString("base64") }, index: idx },
    });
    // First 2 chunks push unacked to 6000 >= 4096 -> pauses; chunks 2 and 3 queue in order
    h.send(JSON.stringify(mkChunk(0, 65)));
    h.send(JSON.stringify(mkChunk(1, 66)));
    h.send(JSON.stringify(mkChunk(2, 67)));
    h.send(JSON.stringify(mkChunk(3, 68)));

    expect(await until(() => p.inbox.filter((m) => m.t === "cb").length === 2)).toBe(true);
    await sleep(80);
    expect(p.inbox.filter((m) => m.t === "cb").length).toBe(2);

    // Even while outbound PTY output is paused, Ctrl+C (session_write) passes immediately to host
    p.send(JSON.stringify({ t: "inv", id: 501, gen, cmd: "session_write", args: { id: 1, data: "\x03" } }));
    expect(await until(() => h.inbox.some((m) => m.t === "inv" && m.id === 501 && m.cmd === "session_write"))).toBe(true);
    expect(h.inbox.find((m) => m.id === 501).args).toEqual({ id: 1, data: "\x03" });

    // Acking 5500 drops unacked to 500 <= 1024 -> resumes and delivers chunks 2 and 3 in contiguous index order
    p.send(JSON.stringify({ t: "pty-ack", bytes: 5500 }));
    expect(await until(() => p.inbox.filter((m) => m.t === "cb").length === 4)).toBe(true);
    expect(p.inbox.filter((m) => m.t === "cb").map((m) => m.msg.index)).toEqual([0, 1, 2, 3]);
  });

  it("auto-recovers a paused queue after stallRecoveryMs when a mobile tab resumes without sending pty-ack", async () => {
    const r = await start({ outputHighBytes: 2048, outputLowBytes: 512, stallRecoveryMs: 120 });
    const h = echoHost(await ws(r.url("host", HOST)));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    p.send(JSON.stringify({ t: "hello", ptyAck: true }));
    await sleep(30);

    for (let i = 0; i < 3; i++) {
      h.send(JSON.stringify({ t: "cb", p: 1, cb: 9, msg: { message: { __b64: Buffer.alloc(2100, 65 + i).toString("base64") }, index: i } }));
    }
    expect(await until(() => p.inbox.filter((m) => m.t === "cb").length === 1)).toBe(true);
    // Without pty-ack, stall recovery flushes remaining chunks in index order
    expect(await until(() => p.inbox.filter((m) => m.t === "cb").length === 3, 2000)).toBe(true);
    expect(p.inbox.filter((m) => m.t === "cb").map((m) => m.msg.index)).toEqual([0, 1, 2]);
  });

  it("closes only the slow phone whose paused queue overflows maxPhoneBacklog without affecting other phones or the host", async () => {
    const r = await start({ outputHighBytes: 2048, outputLowBytes: 512, maxPhoneBacklog: 16 * 1024, stallRecoveryMs: 60_000 });
    const h = echoHost(await ws(r.url("host", HOST)));
    const slow = await phoneOf(r); // phone 1
    const fast = await phoneOf(r); // phone 2
    await until(() => slow.inbox.some((m) => m.t === "host" && m.up) && fast.inbox.some((m) => m.t === "host" && m.up));
    const gen = fast.inbox.find((m) => m.t === "host" && m.up).gen;

    slow.send(JSON.stringify({ t: "hello", ptyAck: true }));
    await sleep(30);

    const payload = { __b64: Buffer.alloc(4096, 88).toString("base64") };
    for (let i = 0; i < 12; i++) {
      h.send(JSON.stringify({ t: "cb", p: 1, cb: 3, msg: { message: payload, index: i } }));
    }
    expect(await until(() => slow.readyState === WebSocket.CLOSED && h.inbox.some((m) => m.t === "gone" && m.p === 1))).toBe(true);
    expect(h.readyState).toBe(WebSocket.OPEN);

    fast.send(JSON.stringify({ t: "inv", id: 700, gen, cmd: "echo", args: { alive: true } }));
    expect(await until(() => fast.inbox.some((m) => m.t === "res" && m.id === 700))).toBe(true);
    expect(fast.inbox.find((m) => m.id === 700).ok).toEqual({ alive: true });
  });

  it("compresses only server -> phone PTY cb output above threshold when opted into deflate-raw, never input or control frames", async () => {
    const r = await start({ compressMinBytes: 256 });
    const h = echoHost(await ws(r.url("host", HOST)));
    const p = await phoneOf(r);
    await until(() => p.inbox.some((m) => m.t === "host" && m.up));
    const gen = p.inbox.find((m) => m.t === "host" && m.up).gen;

    p.send(JSON.stringify({ t: "hello", ptyAck: true, compress: "deflate-raw" }));
    await sleep(30);

    // Large repetitive PTY output chunk gets compressed with z:1
    const bigText = "line output 0123456789\n".repeat(80);
    h.send(JSON.stringify({ t: "cb", p: 1, cb: 5, msg: { message: { __b64: Buffer.from(bigText).toString("base64") }, index: 0 } }));
    // Tiny PTY output chunk stays uncompressed
    h.send(JSON.stringify({ t: "cb", p: 1, cb: 5, msg: { message: { __b64: Buffer.from("hi").toString("base64") }, index: 1 } }));
    // Control response (`res`) is NEVER compressed even when large
    p.send(JSON.stringify({ t: "inv", id: 801, gen, cmd: "echo", args: { secret: "S".repeat(2000) } }));

    expect(await until(() => p.inbox.filter((m) => m.t === "cb").length === 2 && p.inbox.some((m) => m.t === "res" && m.id === 801))).toBe(true);
    const cbs = p.inbox.filter((m) => m.t === "cb");
    expect(cbs[0].z).toBe(1);
    expect(typeof cbs[0].d).toBe("string");
    const decoded0 = JSON.parse(zlib.inflateRawSync(Buffer.from(cbs[0].d, "base64")).toString("utf8"));
    expect(decoded0.index).toBe(0);
    expect(Buffer.from(decoded0.message.__b64, "base64").toString("utf8")).toBe(bigText);

    expect(cbs[1].z).toBeUndefined();
    expect(cbs[1].msg.index).toBe(1);

    const res = p.inbox.find((m) => m.t === "res" && m.id === 801);
    expect(res.z).toBeUndefined();
    expect(res.ok).toEqual({ secret: "S".repeat(2000) });
    // Phone -> server input reached host uncompressed
    const inv = h.inbox.find((m) => m.t === "inv" && m.id === 801);
    expect(inv.z).toBeUndefined();
    expect(inv.args).toEqual({ secret: "S".repeat(2000) });
  });
});

describe("harden-remote: relay limits", () => {
  const statusOf = (port, path, headers = {}) => new Promise((resolve) => {
    const c = net.connect(port, "127.0.0.1", () => {
      const extra = Object.entries(headers).map(([k, v]) => k + ": " + v + "\r\n").join("");
      c.write("GET " + path + " HTTP/1.1\r\nHost: x\r\nOrigin: " + ORIGIN + "\r\n" + extra + "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n");
    });
    c.once("data", (d) => { resolve(d.toString("latin1").split("\r\n")[0]); c.destroy(); });
    c.on("error", () => resolve("error"));
  });

  it("reads a garbled auth subprotocol as a wrong token, never a throw or the URL's token", () => {
    const u = new URL("ws://127.0.0.1/relay?role=phone&token=" + PHONE);
    for (const junk of ["!!!", "%%%=", "\u0000\uffff", "", "a=b==", "\ud800"]) {
      const got = upgradeToken({ headers: { "sec-websocket-protocol": `omher, omher.auth.${junk}` } }, u);
      expect(got.offered).toBe(true);
      expect(typeof got.token).toBe("string");
      expect(got.token).not.toBe(PHONE);
    }
    expect(upgradeToken({ headers: { "sec-websocket-protocol": "omher, omher.auth." + Buffer.from(PHONE).toString("base64url") } }, u))
      .toEqual({ token: PHONE, offered: true });
    expect(upgradeToken({ headers: {} }, u)).toEqual({ token: PHONE, offered: false });
  });

  it("bad token upgrades are rate limited (and ignores spoofed Cf-Connecting-Ip unless trusted)", async () => {
    // Behind Cloudflare Access (trustCfHeader: true), clients are isolated by Cf-Connecting-Ip.
    const r = await start({ trustCfHeader: true, limiter: createAuthLimiter({ max: 3, cooldownMs: 60_000 }) });
    const from = { "Cf-Connecting-Ip": "198.51.100.7" };
    for (const token of ["nope", HOST, "x"]) expect(await statusOf(r.port, "/?role=phone&token=" + token, from)).toBe("HTTP/1.1 401 Unauthorized");
    const locked = await statusOf(r.port, "/?role=phone&token=" + PHONE, from);
    expect(locked).toBe("HTTP/1.1 429 Too Many Requests");
    expect(await statusOf(r.port, "/?role=host&token=" + HOST, from)).toBe("HTTP/1.1 429 Too Many Requests");
    // Another client is not held back by this one's failures.
    expect(await statusOf(r.port, "/?role=phone&token=" + PHONE, { "Cf-Connecting-Ip": "198.51.100.8" })).toBe("HTTP/1.1 101 Switching Protocols");

    // Without Cloudflare Access (trustCfHeader: false, default), changing Cf-Connecting-Ip cannot bypass lockout.
    const rUntrusted = await start({ limiter: createAuthLimiter({ max: 2, cooldownMs: 60_000 }) });
    expect(await statusOf(rUntrusted.port, "/?role=phone&token=bad1", { "Cf-Connecting-Ip": "203.0.113.1" })).toBe("HTTP/1.1 401 Unauthorized");
    expect(await statusOf(rUntrusted.port, "/?role=phone&token=bad2", { "Cf-Connecting-Ip": "203.0.113.2" })).toBe("HTTP/1.1 401 Unauthorized");
    expect(await statusOf(rUntrusted.port, "/?role=phone&token=" + PHONE, { "Cf-Connecting-Ip": "203.0.113.3" })).toBe("HTTP/1.1 429 Too Many Requests");
  });

  it("pty output compressed once per frame", async () => {
    const r = await start({ compressMinBytes: 256 });
    const h = echoHost(await ws(r.url("host", HOST)));
    const p1 = await phoneOf(r);
    const p2 = await phoneOf(r);
    for (const p of [p1, p2]) {
      await until(() => p.inbox.some((m) => m.t === "host" && m.up));
      p.send(JSON.stringify({ t: "hello", ptyAck: true, compress: "deflate-raw" }));
    }
    await sleep(30);
    const spy = vi.spyOn(zlib, "deflateRawSync");
    try {
      const bigText = "same output to every viewer 0123456789\n".repeat(80);
      const message = { __b64: Buffer.from(bigText).toString("base64") };
      // host.js sends one watched terminal's output to each phone, differing only in the Channel index.
      h.send(JSON.stringify({ t: "cb", p: 1, cb: 5, msg: { message, index: 0 } }));
      h.send(JSON.stringify({ t: "cb", p: 2, cb: 9, msg: { message, index: 7 } }));
      expect(await until(() => p1.inbox.some((m) => m.t === "cb") && p2.inbox.some((m) => m.t === "cb"))).toBe(true);
      const big = spy.mock.calls.filter(([input]) => Buffer.byteLength(input) >= 256);
      expect(big).toHaveLength(1);
      const decode = (m) => JSON.parse(zlib.inflateRawSync(Buffer.from(m.d, "base64")).toString("utf8"));
      const f1 = p1.inbox.find((m) => m.t === "cb");
      const f2 = p2.inbox.find((m) => m.t === "cb");
      expect([f1.z, f1.cb, f2.z, f2.cb]).toEqual([1, 5, 1, 9]);
      expect(decode(f1)).toEqual({ message, index: 0 });
      expect(decode(f2)).toEqual({ message, index: 7 });
    } finally {
      spy.mockRestore();
    }
  });
});

describe("relay state across terminal and host lifetimes", () => {
  async function paused() {
    const r = await start({ outputHighBytes: 16, outputLowBytes: 4, stallRecoveryMs: 60_000 });
    const h = await ws(r.url("host", HOST));
    const p = await phoneOf(r);
    expect(await until(() => p.inbox.some(m => m.t === "host" && m.up))).toBe(true);
    p.send(JSON.stringify({ t: "hello", ptyAck: true }));
    p.send(JSON.stringify({ t: "inv", cmd: "echo", id: 1, gen: 1 }));
    expect(await until(() => h.inbox.some(m => m.id === 1))).toBe(true);
    for (const index of [0, 1]) h.send(JSON.stringify({ t: "cb", p: 1, cb: 4, msg: { message: "0123456789abcdef", index } }));
    expect(await until(() => p.inbox.some(m => m.t === "cb"))).toBe(true);
    return { r, h, p };
  }

  it("keeps terminal metadata behind paused output and resumes the same channel", async () => {
    const { h, p } = await paused();
    h.send(JSON.stringify({ t: "term", p: 1, boot: "a", id: 9, data: 4, exit: 5, at: 32, next: 2, exitNext: 0 }));
    h.send(JSON.stringify({ t: "res", p: 1, id: 1, ok: 9 }));
    expect(await until(() => p.inbox.some(m => m.t === "res"), 600)).toBe(true);
    expect(p.inbox.map(m => m.t)).toEqual(["host", "cb", "res"]);
    p.send(JSON.stringify({ t: "pty-ack", bytes: 16 }));
    expect(await until(() => p.inbox.filter(m => m.t === "cb").length === 2)).toBe(true);
    p.send(JSON.stringify({ t: "pty-ack", bytes: 16 }));
    expect(await until(() => p.inbox.some(m => m.t === "term"))).toBe(true);
    expect(p.inbox.slice(-2).map(m => m.t)).toEqual(["cb", "term"]);
  });

  it("a private chat delivers its approval and exit ahead of its RPC reply even if PTY output is paused", async () => {
    const { h, p } = await paused();
    const frames = [
      { index: 0, message: { event: "approval", id: 2 } },
      { index: 1, message: { event: "exit", kind: "ok" } },
      { index: 2, end: true },
    ];
    for (const msg of frames) h.send(JSON.stringify({ t: "cb", p: 1, cb: 8, chat: true, msg }));
    h.send(JSON.stringify({ t: "res", p: 1, id: 2, ok: 12 }));
    expect(await until(() => p.inbox.some(m => m.t === "res"))).toBe(true);
    expect(p.inbox.filter(m => m.cb === 8).map(m => m.msg)).toEqual(frames);
    expect(p.inbox.filter(m => m.cb === 4)).toHaveLength(1);
    expect(p.inbox.at(-1)).toMatchObject({ t: "res", id: 2 });
  });

  it("discards paused frames belonging to the former host", async () => {
    const { r, p } = await paused();
    const h2 = await ws(r.url("host", HOST));
    expect(await until(() => p.inbox.some(m => m.t === "host" && m.gen === 2))).toBe(true);
    p.send(JSON.stringify({ t: "pty-ack", bytes: 16 }));
    p.send(JSON.stringify({ t: "inv", id: 2, gen: 2, cmd: "echo" }));
    expect(await until(() => h2.inbox.some(m => m.id === 2))).toBe(true);
    h2.send(JSON.stringify({ t: "res", p: 1, id: 2, ok: true }));
    expect(await until(() => p.inbox.some(m => m.t === "res"))).toBe(true);
    expect(p.inbox.filter(m => m.t === "cb").map(m => m.msg.index)).toEqual([0]);
  });

  it("returns a route without the local bridge secret and retires it with the host", async () => {
    const r = await start();
    const h = await ws(r.url("host", HOST));
    const p = await phoneOf(r);
    expect(await until(() => p.inbox.some(m => m.t === "host" && m.up))).toBe(true);
    p.send(JSON.stringify({ t: "inv", id: 9, gen: 1, cmd: "remote_check", args: {} }));
    expect(await until(() => h.inbox.some(m => m.id === 9))).toBe(true);
    const url = "ws://127.0.0.1:42700/?token=fixture-only";
    h.send(JSON.stringify({ t: "res", p: 1, id: 9, ok: { check: 38, url } }));
    expect(await until(() => p.inbox.some(m => m.t === "res"))).toBe(true);
    expect(r.relay.linkUrl(42700)).toBe(url);
    expect(p.inbox.at(-1).ok).toEqual({ check: 38, url: "ws://127.0.0.1:42700/" });
    await ws(r.url("host", HOST));
    expect(await until(() => p.inbox.some(m => m.gen === 2))).toBe(true);
    expect(r.relay.linkUrl(42700)).toBeNull();
  });
});

it("reaps a half-open viewer without interrupting an idle healthy viewer or host", async () => {
  const r = await start({ heartbeatMs: 120 });
  const h = echoHost(await ws(r.url("host", HOST)));
  const silent = await raw(r.port, "/?role=phone&token=" + PHONE);
  const p = await phoneOf(r);
  expect(await until(() => p.inbox.some(m => m.t === "host" && m.up))).toBe(true);
  expect(await until(() => silent.destroyed, 1800)).toBe(true);
  expect(await until(() => h.inbox.some(m => m.t === "gone" && m.p === 1))).toBe(true);
  p.send(JSON.stringify({ t: "inv", gen: 1, id: 9, cmd: "echo", args: { value: 22 } }));
  expect(await until(() => p.inbox.some(m => m.id === 9 && m.ok?.value === 22))).toBe(true);
});
