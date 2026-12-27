import crypto from "node:crypto";
import dns from "node:dns";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  b64urlDecode,
  b64urlEncode,
  buildVapidHeaders,
  createPushService,
  decryptWebPushPayload,
  encryptWebPushPayload,
  generateVapidKeys,
  HIDDEN_PART,
  isBlockedIp,
  loadOrCreateVapidKeys,
  safePost,
  validateExternalUrl,
} from "./push.mjs";
import { HIDDEN_PART as CARD_HIDDEN_PART } from "../src/chat/cards/hiddenPart";
import { startServer } from "./server.mjs";

// The made-up push services these tests subscribe to; the default list holds only the browsers' own.
const TEST_PUSH_HOSTS = ["push.example.com", "push.example"];

const cleanup = [];
afterEach(async () => {
  while (cleanup.length) await cleanup.pop()();
});

function tempDir(prefix = "omher-push-") {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  cleanup.push(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

function makeSubscriberKeys() {
  const ecdh = crypto.createECDH("prime256v1");
  ecdh.generateKeys();
  const auth = crypto.randomBytes(16);
  return {
    privateKey: ecdh.getPrivateKey(),
    publicKey: ecdh.getPublicKey(null, "uncompressed"),
    auth,
    keys: {
      p256dh: b64urlEncode(ecdh.getPublicKey(null, "uncompressed")),
      auth: b64urlEncode(auth),
    },
  };
}

describe("RFC 8291 aes128gcm & RFC 8292 VAPID ES256 crypto", () => {
  it("matches the browser-independent ciphertext from RFC 8291 Appendix A", () => {
    const body = encryptWebPushPayload(
      b64urlDecode("V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24"),
      {
        p256dh: "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
        auth: "BTBZMqHH6r4Tts7J_aSIgg",
      },
      {
        salt: b64urlDecode("DGv6ra1nlYgDCS1FRnbzlw"),
        ephemeralPrivateKey: b64urlDecode("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"),
      },
    );
    expect(b64urlEncode(body.subarray(86))).toBe(
      "8pfeW0KbunFT06SuDKoJH9Ql87S1QUrdirN6GcG7sFz1y1sqLgVi1VhjVkHsUoEsbI_0LpXMuGvnzQ",
    );
  });

  it("encrypts and decrypts a Web Push payload end-to-end with valid 86-byte aes128gcm header", () => {
    const sub = makeSubscriberKeys();
    const message = JSON.stringify({ title: "Kami", body: "승인이 필요해요", tag: "kami:approval" });
    const encrypted = encryptWebPushPayload(message, sub.keys);
    expect(encrypted.length).toBeGreaterThan(86 + 16);
    expect(encrypted.readUInt32BE(16)).toBe(4096);
    expect(encrypted[20]).toBe(65);
    const decrypted = decryptWebPushPayload(encrypted, sub.privateKey, sub.auth);
    expect(decrypted.toString("utf8")).toBe(message);
  });

  it("signs a verifiable ES256 VAPID JWT bound to the push endpoint origin", () => {
    const vapid = generateVapidKeys("mailto:omher@example.com");
    const { Authorization } = buildVapidHeaders("https://push.example.com/sub/abc", vapid, 1_700_000_000);
    const m = /^vapid t=([^,]+), k=(.+)$/.exec(Authorization);
    expect(m).not.toBeNull();
    expect(m[2]).toBe(vapid.publicKey);
    const [h, p, s] = m[1].split(".");
    const header = JSON.parse(b64urlDecode(h).toString("utf8"));
    const payload = JSON.parse(b64urlDecode(p).toString("utf8"));
    expect(header).toEqual({ typ: "JWT", alg: "ES256" });
    expect(payload).toEqual({ aud: "https://push.example.com", exp: 1_700_000_000 + 43200, sub: "mailto:omher@example.com" });
    const pubKey = crypto.createPublicKey({ key: vapid.publicJwk, format: "jwk" });
    const ok = crypto.verify("sha256", Buffer.from(`${h}.${p}`, "utf8"), { key: pubKey, dsaEncoding: "ieee-p1363" }, b64urlDecode(s));
    expect(ok).toBe(true);
  });
});

describe("VAPID persistence, retired endpoints & SSRF guard", () => {
  it("persists vapid.json with mode 0600 requested and refuses silent rotation on corruption", () => {
    const dir = tempDir();
    const open = vi.spyOn(fs, "openSync");
    cleanup.push(() => open.mockRestore());
    const first = loadOrCreateVapidKeys(dir);
    const second = loadOrCreateVapidKeys(dir);
    expect(second.publicKey).toBe(first.publicKey);
    const file = path.join(dir, "vapid.json");
    expect(open).toHaveBeenCalledWith(expect.stringContaining(file), expect.any(Number), 0o600);
    if (process.platform !== "win32") expect(fs.statSync(file).mode & 0o777).toBe(0o600);

    fs.writeFileSync(file, "{corrupt json", "utf8");
    expect(() => loadOrCreateVapidKeys(dir)).toThrow();
    const svc = createPushService({ stateDir: dir });
    expect(svc.getHealth().vapidOk).toBe(false);
    expect(svc.subscribe({ endpoint: "https://push.example.com/x", keys: makeSubscriberKeys().keys }).status).toBe(503);
    svc.close();
  });

  it("blocks private, loopback, link-local, CGNAT, and IPv6 special/mapped/translated/6to4 addresses", () => {
    for (const ip of [
      "127.0.0.1", "10.0.0.1", "172.16.5.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
      "::1", "0:0:0:0:0:0:0:1", "::ffff:127.0.0.1", "0:0:0:0:0:ffff:127.0.0.1",
      "::ffff:0:127.0.0.1", "::127.0.0.1", "fe80::1", "fec0::1", "fc00::1", "100::1", "2002:7f00:1::1",
    ]) {
      expect(isBlockedIp(ip), ip).toBe(true);
    }
    expect(isBlockedIp("93.184.216.34")).toBe(false);
    expect(() => validateExternalUrl("http://push.example.com/sub")).toThrow(/https/);
    expect(() => validateExternalUrl("https://169.254.169.254/latest")).toThrow(/blocked/);
    expect(() => validateExternalUrl("https://[::ffff:0:127.0.0.1]/x")).toThrow(/blocked/);
    expect(() => validateExternalUrl("https://localhost/hook")).toThrow(/blocked/);
  });

  it("checks a new DNS answer on retry and stops on a blocked address", async () => {
    const lookup = vi.spyOn(dns, "lookup")
      .mockImplementationOnce((_host, _opts, done) => done(new Error("temporary lookup failure")))
      .mockImplementation((_host, _opts, done) => done(null, [{ address: "127.0.0.1", family: 4 }]));
    try {
      await expect(safePost("https://push.example/only-a-fixture", { retries: 3 }))
        .rejects.toThrow("blocked resolved address");
      expect(lookup).toHaveBeenCalledTimes(2);
      expect(lookup).toHaveBeenLastCalledWith("push.example", { all: true, verbatim: true }, expect.any(Function));
    } finally {
      lookup.mockRestore();
    }
  });

  it("posts once to an explicitly enabled test listener and never follows a redirect", async () => {
    const visits = [];
    const server = http.createServer((req, res) => {
      visits.push([req.method, req.url]);
      if (req.url === "/redirect") res.writeHead(307, { Location: "/other" });
      res.end("ok");
    });
    await new Promise((resolve, reject) => server.once("error", reject).listen(0, "127.0.0.1", resolve));
    try {
      const url = "http://127.0.0.1:" + server.address().port;
      await expect(safePost(url + "/blocked")).rejects.toThrow();
      const options = { allowLoopback: true, body: "test" };
      await expect(safePost(url + "/accepted", options)).resolves.toMatchObject({ status: 200, body: "ok" });
      await expect(safePost(url + "/redirect", options)).rejects.toThrow("redirects are not allowed");
      expect(visits).toEqual([["POST", "/accepted"], ["POST", "/redirect"]]);
    } finally {
      await new Promise((resolve) => server.close(resolve));
    }
  });

  it("auto-prunes 410 Gone endpoints and blocks stale re-registration via push-retired.json", async () => {
    const dir = tempDir();
    const sub = makeSubscriberKeys();
    const calls = [];
    const svc = createPushService({
      stateDir: dir,
      pushHosts: TEST_PUSH_HOSTS,
      askDelayMs: 0,
      transport: async (url, opts) => {
        calls.push({ url, opts });
        return { status: 410, headers: {}, body: "" };
      },
    });
    cleanup.push(() => svc.close());
    const ep = "https://push.example.com/sub/expired";
    expect(svc.subscribe({ endpoint: ep, keys: sub.keys, lang: "ko" }).ok).toBe(true);
    expect(svc.getHealth().subscriptionCount).toBe(1);

    await svc.sendTestPush();
    expect(calls).toHaveLength(1);
    expect(svc.getHealth().subscriptionCount).toBe(0);
    expect(svc.getHealth().retiredCount).toBe(1);

    const retry = svc.subscribe({ endpoint: ep, keys: sub.keys, lang: "ko" });
    expect(retry.ok).toBe(false);
    expect(retry.status).toBe(409);
    expect(retry.error).toBe("retired_endpoint");
  });
});

describe("Actionable banners, stale prompt refusal, dismissal & server endpoints", () => {
  it("delivers approval push, answers once-only via signed actionToken, refuses replay/stale prompts, and broadcasts dismissal", async () => {
    const dir = tempDir();
    const sub = makeSubscriberKeys();
    const sentPayloads = [];
    const bridgeCalls = [];

    const svc = createPushService({
      stateDir: dir,
      pushHosts: TEST_PUSH_HOSTS,
      askDelayMs: 10,
      transport: async (_url, opts) => {
        const plain = decryptWebPushPayload(opts.body, sub.privateKey, sub.auth);
        sentPayloads.push(JSON.parse(plain.toString("utf8")));
        return { status: 201, headers: {}, body: "" };
      },
    });
    cleanup.push(() => svc.close());
    svc.setBridgeCaller(async (op, params) => {
      bridgeCalls.push({ op, params });
      return { ok: true };
    });
    for (const id of ["live", "peer"]) {
      const device = { endpoint: "https://push.example.com/sub/" + id, keys: sub.keys, lang: "ko" };
      svc.subscribe(device);
      expect(svc.setDeviceDetails({ ...device, ...svc.deviceStatus(device), details: true }).ok).toBe(true);
    }

    svc.handleBridgeEvent({
      event: "approval.request",
      bot: "kami",
      request_id: "req-42",
      title: "Run tests",
      command: "pnpm test",
      choices: ["once", "always", "deny"],
    });

    await vi.waitFor(() => expect(sentPayloads).toHaveLength(2));
    const [note, peer] = sentPayloads;
    expect(peer.actionToken).not.toBe(note.actionToken);
    expect(note.kind).toBe("permission");
    expect(note.actions.map((a) => a.action)).toEqual(["once", "deny"]);
    expect(typeof note.actionToken).toBe("string");

    // Non-once-only action is rejected even with valid phone token auth.
    const badChoice = await svc.answerPrompt({ ...note, action: "always", authedByPhoneToken: true });
    expect(badChoice).toMatchObject({ ok: false, status: 401, error: "invalid_action_token" });
    expect(bridgeCalls).toHaveLength(0);

    // Valid signed actionToken answers once and dispatches close-notification.
    const ok = await svc.answerPrompt({ promptKey: note.promptKey, action: "once", actionToken: note.actionToken });
    expect(ok.ok).toBe(true);
    expect(bridgeCalls).toEqual([{ op: "approval.respond", params: { bot: "kami", request_id: "req-42", choice: "once" } }]);
    expect(sentPayloads.some((p) => p.type === "close-notification" && p.tag === note.tag)).toBe(true);

    // Replaying the same actionToken or answering an already resolved prompt fails cleanly.
    const replay = await svc.answerPrompt({ promptKey: note.promptKey, action: "once", actionToken: note.actionToken });
    expect(replay.ok).toBe(false);
    expect(replay.status).toBe(401);
    const stale = await svc.answerPrompt({ ...peer, action: "once" });
    expect(stale.ok).toBe(false);
    expect(stale.status).toBe(409);
    expect(stale.error).toBe("stale_prompt");
  });

  it("exposes authenticated /api/push/* routes and fans out to external webhooks", async () => {
    const dist = tempDir("omher-dist-");
    fs.mkdirSync(path.join(dist, "phone"));
    fs.writeFileSync(path.join(dist, "phone", "phone.html"), "<!doctype html><html><head><title>omher</title></head><body></body></html>");
    const stateDir = tempDir("omher-state-");
    const hookHits = [];
    const hookSrv = http.createServer((req, res) => {
      const chunks = [];
      req.on("data", (c) => chunks.push(c));
      req.on("end", () => {
        hookHits.push({ url: req.url, body: Buffer.concat(chunks).toString("utf8") });
        res.writeHead(200);
        res.end("ok");
      });
    });
    await new Promise((r) => hookSrv.listen(0, "127.0.0.1", r));
    cleanup.push(() => new Promise((r) => hookSrv.close(r)));

    const phoneToken = "p".repeat(32);
    const hostToken = "h".repeat(32);
    const origin = "https://omher.example";
    const s = await startServer({
      dist,
      origin,
      phoneToken,
      hostToken,
      stateDir,
      pushOpts: { allowLoopbackEndpoints: true },
    });
    cleanup.push(s.close);
    const base = `http://127.0.0.1:${s.port}`;
    const headers = { "X-Omher-Token": phoneToken, Origin: origin, "Content-Type": "application/json" };

    expect((await fetch(`${base}/api/push/vapid`)).status).toBe(401);
    const vapidRes = await fetch(`${base}/api/push/vapid`, { headers });
    expect(vapidRes.status).toBe(200);
    expect((await vapidRes.json()).publicKey).toMatch(/^[A-Za-z0-9_-]{80,}$/);

    const post = (name, data) => fetch(base + "/api/push/" + name, { method: "POST", headers, body: JSON.stringify(data) });
    const target = { endpoint: "http://127.0.0.1:23341/virtual/only", keys: makeSubscriberKeys().keys };
    expect((await post("subscribe", target)).status).toBe(200);
    const status = await (await post("registered", target)).json();
    expect(status).toMatchObject({ ok: true, registered: true, details: false });
    expect(status.keys).toBeUndefined();
    const update = { ...target, details: true, deviceRevision: status.deviceRevision };
    expect((await post("details", update)).status).toBe(200);
    expect((await post("details", update)).status).toBe(409);
    expect(await (await post("registered", target)).json()).toMatchObject({ details: true });
    expect((await post("unsubscribe", { endpoint: target.endpoint })).status).toBe(200);

    const hookUrl = `http://127.0.0.1:${hookSrv.address().port}/hook`;
    const prefRes = await fetch(`${base}/api/push/prefs`, {
      method: "POST",
      headers,
      body: JSON.stringify({ webhooks: [{ id: "w1", kind: "slack", url: hookUrl, enabled: true }] }),
    });
    // Third-party webhooks (Slack/Discord/Telegram/etc.) are intentionally excluded under OMHER-BOUNDARY rule 2 & 5.
    expect(prefRes.status).toBe(400);
    expect(hookHits).toHaveLength(0);
  });

  it("cancels held fallback push when prompt.expired(resolved) arrives from an in-app response", async () => {
    const dir = tempDir("omher-resolved-");
    const sent = [];
    const svc = createPushService({
      stateDir: dir,
      pushHosts: TEST_PUSH_HOSTS,
      askDelayMs: 10,
      unansweredFallbackMs: 40,
      transport: async (_url, opts) => {
        sent.push(opts.body);
        return { status: 201, body: "" };
      },
    });
    const keys = crypto.generateKeyPairSync("ec", { namedCurve: "prime256v1" });
    const rawPub = Buffer.concat([Buffer.from([0x04]), Buffer.from(keys.publicKey.export({ format: "jwk" }).x, "base64url"), Buffer.from(keys.publicKey.export({ format: "jwk" }).y, "base64url")]);
    svc.subscribe({
      endpoint: "https://push.example/sub/focused",
      keys: { p256dh: rawPub.toString("base64url"), auth: crypto.randomBytes(16).toString("base64url") },
    });
    svc.updateFocus({ focused: true, bot: "kami", session: "" });
    svc.handleBridgeEvent({
      event: "approval.request",
      bot: "kami",
      request_id: "req-focused-1",
      title: "Run check",
      choices: ["once", "deny"],
    });
    await new Promise((r) => setTimeout(r, 20));
    expect(sent).toHaveLength(0);
    // In-app response causes bridge to broadcast prompt.expired(reason="resolved").
    svc.handleBridgeEvent({
      event: "prompt.expired",
      bot: "kami",
      request_id: "req-focused-1",
      reason: "resolved",
    });
    await new Promise((r) => setTimeout(r, 60));
    expect(sent).toHaveLength(0);
    svc.close();
  });

  it("a card that lists several jobs: the banner names them and offers Deny alone", async () => {
    const sub = makeSubscriberKeys();
    const notes = [];
    const calls = [];
    const svc = createPushService({
      stateDir: tempDir(), pushHosts: TEST_PUSH_HOSTS, askDelayMs: 1,
      transport: async (_url, opts) => {
        notes.push(JSON.parse(decryptWebPushPayload(opts.body, sub.privateKey, sub.auth).toString("utf8")));
        return { status: 201, headers: {}, body: "" };
      },
    });
    cleanup.push(() => svc.close());
    svc.setBridgeCaller(async (op, params) => void calls.push([op, params]));
    const device = { endpoint: "https://push.example.com/sub/jobs", keys: sub.keys, lang: "en" };
    svc.subscribe(device);
    svc.setDeviceDetails({ ...device, ...svc.deviceStatus(device), details: true });
    svc.handleBridgeEvent({
      event: "approval.request", bot: "kami", request_id: "s1", title: "Schedule these 2 jobs:", command: '<cronjob_manage> (schedule "Pack")',
      choices: ["once", "deny"], jobs: [{ index: 1, name: "Pack", summary: "a" }, { index: 2, name: "Water", summary: "b" }],
    });
    await vi.waitFor(() => expect(notes).toHaveLength(1));
    const [note] = notes;
    expect(note.body).toContain("Pack, Water");
    expect(note.actions.map((a) => a.action)).toEqual(["deny"]);
    expect((await svc.answerPrompt({ promptKey: note.promptKey, action: "once", actionToken: note.actionToken })).ok).toBe(false);
    expect(calls).toEqual([]);
    expect((await svc.answerPrompt({ promptKey: note.promptKey, action: "deny", actionToken: note.actionToken })).ok).toBe(true);
    expect(calls).toEqual([["approval.respond", { bot: "kami", request_id: "s1", choice: "deny" }]]);
  });

});

describe("harden-remote: push answers and subscriptions", () => {
  // A service with one live approval prompt; resolves to the push note that carries its action token.
  async function withPrompt(dir, bridge, sub = makeSubscriberKeys(), pair = false) {
    const sent = [];
    const svc = createPushService({
      stateDir: dir,
      pushHosts: TEST_PUSH_HOSTS,
      askDelayMs: 5,
      transport: async (_url, opts) => {
        sent.push(JSON.parse(decryptWebPushPayload(opts.body, sub.privateKey, sub.auth).toString("utf8")));
        return { status: 201, headers: {}, body: "" };
      },
    });
    cleanup.push(() => svc.close());
    svc.setBridgeCaller(bridge);
    const device = { endpoint: "https://push.example.com/sub/a", keys: sub.keys, lang: "en" };
    if (!svc.getHealth().subscriptionCount) {
      svc.subscribe(device);
      expect(svc.setDeviceDetails({ ...device, ...svc.deviceStatus(device), details: true }).ok).toBe(true);
    }
    expect(svc.deviceStatus(device).details).toBe(true);
    if (pair) {
      const peer = { ...device, endpoint: "https://push.example.com/sub/b" };
      svc.subscribe(peer);
      expect(svc.setDeviceDetails({ ...peer, ...svc.deviceStatus(peer), details: true }).ok).toBe(true);
    }
    svc.handleBridgeEvent({ event: "approval.request", bot: "kami", request_id: "req-7", title: "Run", command: "ls", choices: ["once", "deny"] });
    const notes = () => sent.filter((n) => n.kind === "permission");
    await vi.waitFor(() => expect(notes()).toHaveLength(pair ? 2 : 1), { timeout: 3000 });
    return { svc, note: notes()[0], peer: notes()[1], sub, sent };
  }

  it.each([undefined, "", null])("requires a signed notification even with a phone credential (%s)", async actionToken => {
    const bridge = vi.fn(async () => ({ ok: true }));
    const { svc, note } = await withPrompt(tempDir(), bridge);
    const unsigned = { promptKey: note.promptKey, action: "once", actionToken, authedByPhoneToken: true };
    expect(await svc.answerPrompt(unsigned)).toMatchObject({ ok: false, status: 401, error: "invalid_action_token" });
    expect(bridge).not.toHaveBeenCalled();
    expect((await svc.answerPrompt({ ...note, action: "deny" })).ok).toBe(true);
    expect(bridge).toHaveBeenCalledTimes(1);
  });

  it("concurrent answers call the bridge once", async () => {
    const calls = [];
    let release;
    const gate = new Promise((r) => { release = r; });
    const { svc, note, peer } = await withPrompt(tempDir(), async (op, params) => { calls.push([op, params.choice]); await gate; return { ok: true }; }, undefined, true);
    expect(note).toBeTruthy();
    const first = svc.answerPrompt({ promptKey: note.promptKey, action: "once", actionToken: note.actionToken });
    const second = await svc.answerPrompt({ ...peer, action: "deny" });
    expect(second).toMatchObject({ ok: false, status: 409 });
    release();
    expect(await first).toMatchObject({ ok: true, status: 200 });
    expect(calls).toEqual([["approval.respond", "once"]]);
  });

  it("a failed bridge call gives the prompt and its token back", async () => {
    let fail = true;
    const { svc, note } = await withPrompt(tempDir(), async () => { if (fail) throw Object.assign(new Error("bridge not open"), { sent: false }); return { ok: true }; });
    expect(await svc.answerPrompt({ promptKey: note.promptKey, action: "once", actionToken: note.actionToken })).toMatchObject({ ok: false, status: 503 });
    fail = false;
    expect(await svc.answerPrompt({ promptKey: note.promptKey, action: "once", actionToken: note.actionToken })).toMatchObject({ ok: true, status: 200 });
  });

  it("consumed action token survives restart", async () => {
    const dir = tempDir();
    const first = await withPrompt(dir, async () => ({ ok: true }));
    expect(await first.svc.answerPrompt({ promptKey: first.note.promptKey, action: "once", actionToken: first.note.actionToken })).toMatchObject({ ok: true });
    first.svc.close();
    // The server restarts inside the token's TTL and the same prompt is live again.
    const again = await withPrompt(dir, async () => ({ ok: true }), first.sub);
    expect(again.note.promptKey).toBe(first.note.promptKey);
    const replay = await again.svc.answerPrompt({ promptKey: first.note.promptKey, action: "once", actionToken: first.note.actionToken });
    expect(replay).toMatchObject({ ok: false, status: 401, error: "invalid_action_token" });
  });

  it("does not restore the answer slot on duplicate announcements or after a lost reply", async () => {
    const { promise, reject } = Promise.withResolvers();
    const bridge = vi.fn(() => promise);
    const { svc, note, peer } = await withPrompt(tempDir(), bridge, undefined, true);
    const answer = { promptKey: note.promptKey, action: "once", actionToken: note.actionToken };
    const pending = svc.answerPrompt(answer);
    svc.handleBridgeEvent({ event: "approval.request", bot: "kami", request_id: "req-7", title: "Run", command: "ls", choices: ["once", "deny"] });
    const overlap = svc.answerPrompt({ ...peer, action: "deny" });
    reject(new Error("bridge timeout"));
    expect(await pending).toMatchObject({ ok: false, error: "answer_unconfirmed" });
    expect(await overlap).toMatchObject({ ok: false, status: 409 });
    expect((await svc.answerPrompt(answer)).ok).toBe(false);
    expect((await svc.answerPrompt({ ...answer, authedByPhoneToken: true })).ok).toBe(false);
    expect(bridge).toHaveBeenCalledTimes(1);
  });

  it("retires an archived thread's banner without touching a different live request", async () => {
    const bridge = vi.fn(async () => ({}));
    const { svc, note, sent } = await withPrompt(tempDir(), bridge);
    svc.handleBridgeEvent({
      event: "approval.request", bot: "kami", session: "archived", request_id: "req-7", command: "read",
      choices: ["once", "deny"],
    });
    await vi.waitFor(() => expect(sent.filter(m => m.kind === "permission")).toHaveLength(2));
    const second = sent.find(m => m.session === "archived");
    svc.handleBridgeEvent({ event: "thread.removed", bot: "kami", thread: "archived" });
    expect(await svc.answerPrompt({ ...second, action: "once" })).toMatchObject({ ok: false, status: 409 });
    expect(await svc.answerPrompt({ ...note, action: "once" })).toMatchObject({ ok: true });
    expect(bridge).toHaveBeenCalledTimes(1);
    expect(bridge.mock.calls[0][1].session).toBeUndefined();
  });

  it("binds even an unused action token to one occurrence of the request", async () => {
    const bridge = vi.fn(async () => ({}));
    const { svc, note, sent } = await withPrompt(tempDir(), bridge);
    svc.handleBridgeEvent({ event: "prompt.expired", bot: "kami", request_id: "req-7" });
    svc.handleBridgeEvent({ event: "approval.request", bot: "kami", request_id: "req-8", command: "second", choices: ["once", "deny"] });
    await vi.waitFor(() => expect(sent.filter((m) => m.kind === "permission")).toHaveLength(2));
    const fresh = sent.findLast((m) => m.kind === "permission");
    expect(fresh.tag).not.toBe(note.tag);
    expect((await svc.answerPrompt({ ...note, action: "once" })).ok).toBe(false);
    expect(bridge).not.toHaveBeenCalled();
    expect((await svc.answerPrompt({ ...fresh, action: "once" })).ok).toBe(true);
    expect(bridge).toHaveBeenCalledTimes(1);
  });

  it("does not dismiss a new prompt when the older answer settles", async () => {
    const { promise, resolve } = Promise.withResolvers();
    const { svc, note } = await withPrompt(tempDir(), () => promise);
    const pending = svc.answerPrompt({ ...note, action: "once" });
    svc.handleBridgeEvent({ event: "prompt.expired", bot: "kami", request_id: "req-7" });
    svc.handleBridgeEvent({ event: "approval.request", bot: "kami", request_id: "req-8", title: "Second" });
    resolve({});
    expect((await pending).ok).toBe(true);
    expect(svc.getHealth().openAsks).toBe(1);
  });

  it("invalidates old notifications when their bot changes or the bridge disconnects", async () => {
    for (const change of ["restarted", "offline", "bridge"]) {
      const bridge = vi.fn(async () => ({}));
      const { svc, note } = await withPrompt(tempDir(), bridge);
      if (change === "bridge") {
        svc.setBridgeCaller(null);
        svc.setBridgeCaller(bridge);
      } else {
        svc.handleBridgeEvent({ event: change === "offline" ? "bot.status" : "bot.restarted", bot: "kami", status: change });
      }
      expect(await svc.answerPrompt({ ...note, action: "once" })).toMatchObject({ ok: false, status: 409 });
      expect(bridge).not.toHaveBeenCalled();
    }
  });

  it("does not transfer an action token across a restart even if it was never used", async () => {
    const dir = tempDir();
    const first = await withPrompt(dir, async () => ({}));
    first.svc.close();
    const bridge = vi.fn(async () => ({}));
    const again = await withPrompt(dir, bridge, first.sub);
    expect((await again.svc.answerPrompt({ ...first.note, action: "once" })).ok).toBe(false);
    expect(bridge).not.toHaveBeenCalled();
    expect((await again.svc.answerPrompt({ ...again.note, action: "deny" })).ok).toBe(true);
  });

  it("refuses expired prompts even before a settlement event arrives", async () => {
    const bridge = vi.fn(async () => ({}));
    const { svc } = await withPrompt(tempDir(), bridge);
    vi.useFakeTimers();
    try {
      svc.handleBridgeEvent({ event: "approval.request", bot: "kami", request_id: "short", timeout_s: 2 });
      await vi.advanceTimersByTimeAsync(2001);
      expect(svc.getHealth().openAsks).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("invalidates old actions across key rotation, including an A to B to A replacement", async () => {
    const bridge = vi.fn(async () => ({}));
    const { svc, note, sub } = await withPrompt(tempDir(), bridge);
    const endpoint = "https://push.example.com/sub/a";
    expect(svc.subscribe({ endpoint, keys: makeSubscriberKeys().keys }).ok).toBe(true);
    expect(svc.subscribe({ endpoint, keys: sub.keys }).ok).toBe(true);
    expect((await svc.answerPrompt({ ...note, action: "once" })).ok).toBe(false);
    expect(bridge).not.toHaveBeenCalled();
  });

  it.each(["resolved", "unknown", "changed"])("never re-arms a %s request with the same occurrence id", async state => {
    const bridge = vi.fn(async () => { throw Error("ack lost"); });
    const { svc, note } = await withPrompt(tempDir(), bridge);
    const event = { event: "approval.request", bot: "kami", request_id: "req-7", title: "Run", command: "ls", choices: ["once", "deny"] };
    if (state === "resolved") svc.handleBridgeEvent({ ...event, event: "approval.resolved" });
    if (state === "changed") svc.handleBridgeEvent({ ...event, command: "another" });
    if (state === "unknown") expect((await svc.answerPrompt({ ...note, action: "once" })).error).toBe("answer_unconfirmed");
    svc.handleBridgeEvent(event);
    expect(svc.getHealth().openAsks).toBe(0);
    expect((await svc.answerPrompt({ ...note, action: "once" })).ok).toBe(false);
    expect(bridge).toHaveBeenCalledTimes(state === "unknown" ? 1 : 0);
  });

  it("shortens an outstanding deadline without ever extending it", async () => {
    const bridge = vi.fn(async () => ({}));
    const { svc, note } = await withPrompt(tempDir(), bridge);
    const event = { event: "approval.request", bot: "kami", request_id: "req-7", title: "Run", command: "ls", choices: ["once", "deny"] };
    vi.useFakeTimers();
    try {
      svc.handleBridgeEvent({ ...event, timeout_s: 2 });
      svc.handleBridgeEvent({ ...event, timeout_s: 120 });
      await vi.advanceTimersByTimeAsync(2001);
      expect((await svc.answerPrompt({ ...note, action: "once" })).ok).toBe(false);
      expect(bridge).not.toHaveBeenCalled();
      expect(svc.getHealth().openAsks).toBe(0);
    } finally { vi.useRealTimers(); }
  });

  it("honors a muted thread on failure and keeps the original unmuted target", async () => {
    const { svc, sent } = await withPrompt(tempDir(), async () => ({}));
    svc.setPrefs({ kinds: { error: true }, mutedTargets: ["session:quiet"] });
    const failure = { event: "turn.end", outcome: "error", bot: "kami", error: "PRIVATE-TEXT" };
    svc.handleBridgeEvent({ ...failure, session: "quiet" });
    svc.handleBridgeEvent({ ...failure, session: "한 글/2" });
    await vi.waitFor(() => expect(sent.some(m => m.kind === "error")).toBe(true));
    expect(sent.filter(m => m.kind === "error")).toMatchObject([
      { bot: "kami", session: "한 글/2", url: "/?omherBot=kami&omherFolder=" + encodeURIComponent("한 글/2") },
    ]);
    expect(JSON.stringify(sent)).not.toContain("PRIVATE-TEXT");
  });

  it("knows a hidden part by the same rule as the approval card", () => expect(String(HIDDEN_PART)).toBe(String(CARD_HIDDEN_PART)));

  it("does not offer an action when the message or its options differ from what the phone can show", async () => {
    const { svc, sent } = await withPrompt(tempDir(), async () => ({}));
    const examples = [
      { command: "a\nb" }, { command: "a  b" }, { command: "a\u202eb" }, { command: "a\u3164b" }, { command: "a\u2800b" }, { command: "ls; API_TOKEN=***" },
      { command: "API_TOKEN=x;evil...step ls" }, { command: "secret=••••|sh" }, { command: "docker login ghcr.io -u ci -pmy app...uild" }, { command: "gh-tool --token \\rbuild$...done" }, { command: "ls", title: "Use password=*** here" }, { command: "a".repeat(141) },
      { title: "Approve", command: "" }, { question: "", choices: ["yes", "no"] },
      { question: "ok?", choices: ["1\n2", "3"] }, { question: "ok?", choices: ["é", "e\u0301"] },
    ];
    examples.forEach((value, i) => svc.handleBridgeEvent({
      event: "question" in value ? "clarify.request" : "approval.request", bot: "kami", request_id: "p" + i, choices: ["once", "deny"], ...value,
    }));
    await vi.waitFor(() => expect(sent).toHaveLength(examples.length + 1));
    expect(sent.slice(1).filter(m => m.actionToken || m.actions)).toEqual([]);
  });

  it("hides request details by default and binds the lock-screen choice to a single registration", async () => {
    const devices = [makeSubscriberKeys(), makeSubscriberKeys()];
    const sent = [[], []];
    const svc = createPushService({
      stateDir: tempDir(), pushHosts: TEST_PUSH_HOSTS, askDelayMs: 0,
      transport: async (url, opts) => {
        const i = Number(url.slice(-1));
        sent[i].push(JSON.parse(decryptWebPushPayload(opts.body, devices[i].privateKey, devices[i].auth).toString()));
        return { status: 201 };
      },
    });
    cleanup.push(() => svc.close());
    const bridge = vi.fn(async () => ({}));
    svc.setBridgeCaller(bridge);
    const subs = devices.map(({ keys }, i) => ({ keys, endpoint: "https://push.example.com/" + i }));
    for (const sub of subs) expect(svc.subscribe(sub).ok).toBe(true);
    const request = { event: "approval.request", bot: "example", command: "PRIVATE-TEXT", choices: ["once", "deny"] };
    svc.handleBridgeEvent({ ...request, request_id: "one" });
    await vi.waitFor(() => expect(sent[1]).toHaveLength(1));
    expect(JSON.stringify(sent)).not.toContain("PRIVATE-TEXT");
    expect(sent[0][0].actions).toBeUndefined();
    const settings = { ...subs[0], ...svc.deviceStatus(subs[0]), details: true };
    expect(svc.setDeviceDetails(settings).ok).toBe(true);
    expect(svc.setDeviceDetails({ ...settings, details: false }).status).toBe(409);
    expect(svc.setDeviceDetails({ ...settings, ...subs[1] }).status).toBe(409);
    expect(svc.deviceStatus(subs[1]).details).toBe(false);
    svc.handleBridgeEvent({ ...request, request_id: "two" });
    await vi.waitFor(() => expect(sent[1]).toHaveLength(2));
    expect(sent[0][1].body).toBe(request.command);
    expect(sent[0][1].actions.map(a => a.action)).toEqual(["once", "deny"]);
    expect(sent[1][1].actionToken).toBeUndefined();
    expect(sent[1][1].body).not.toContain("PRIVATE-TEXT");
    expect(svc.setDeviceDetails({ ...subs[0], ...svc.deviceStatus(subs[0]), details: false }).ok).toBe(true);
    expect((await svc.answerPrompt({ ...sent[0][1], action: "once" })).ok).toBe(false);
    expect(bridge).not.toHaveBeenCalled();
  });

  it.each([404, 410])("does not retire a new registration when a slow %s response is for the old keys", async status => {
    const { promise, resolve } = Promise.withResolvers();
    const svc = createPushService({ stateDir: tempDir(), pushHosts: TEST_PUSH_HOSTS, askDelayMs: 0, transport: () => promise });
    cleanup.push(() => svc.close());
    const endpoint = "https://push.example.com/a";
    const next = { endpoint, keys: makeSubscriberKeys().keys };
    svc.subscribe({ endpoint, keys: makeSubscriberKeys().keys });
    const sending = svc.sendTestPush();
    expect(svc.subscribe(next).ok).toBe(true);
    resolve({ status });
    const result = await sending;
    expect(result.webpush).toEqual([{ ok: false, status, retired: false }]);
    expect(svc.registered(next)).toBe(true);
    expect(svc.getHealth().retiredCount).toBe(0);
  });

  it.each([404, 410])("reports retirement on %s for the current subscription", async status => {
    const svc = createPushService({ stateDir: tempDir(), pushHosts: TEST_PUSH_HOSTS, transport: async () => ({ status }) });
    cleanup.push(() => svc.close());
    const sub = { endpoint: "https://push.example.com/a", keys: makeSubscriberKeys().keys };
    expect(svc.subscribe(sub).ok).toBe(true);
    expect((await svc.sendTestPush()).webpush).toEqual([{ ok: false, status, retired: true }]);
    expect(svc.registered(sub)).toBe(false);
    expect(svc.getHealth().retiredCount).toBe(1);
  });

  it("subscribe refuses non push host", () => {
    const svc = createPushService({ stateDir: tempDir() });
    cleanup.push(() => svc.close());
    const keys = makeSubscriberKeys().keys;
    expect(svc.subscribe({ endpoint: "https://evil.example/collect", keys })).toMatchObject({ ok: false, status: 400, error: "push_host_not_allowed" });
    expect(svc.subscribe({ endpoint: "https://push.apple.com.evil.example/x", keys })).toMatchObject({ ok: false, status: 400 });
    expect(svc.subscribe({ endpoint: "https://fcm.googleapis.com/fcm/send/abc", keys }).ok).toBe(true);
    expect(svc.subscribe({ endpoint: "https://api.push.apple.com/3/device/abc", keys }).ok).toBe(true);
  });
});

describe("push privacy and durability", () => {
  function service(options = {}) {
    const svc = createPushService({ stateDir: tempDir(), pushHosts: TEST_PUSH_HOSTS, ...options });
    cleanup.push(() => svc.close());
    return svc;
  }

  describe("a bot waits for a login or a code", () => {
    const ASK = { event: "secure.waiting", bot: "kami", request_id: "srq-1", kind: "vault.save_login", left_s: 170 };
    // what a phone reads on its lock screen, and what the bridge is told
    function waiting({ status = 201, lang = "en", details = true, prefs, ...options } = {}) {
      vi.useFakeTimers();
      const phone = makeSubscriberKeys(), notes = [], calls = [];
      const svc = service({ askDelayMs: 0, takesLogins: true, ...options, transport: async (_url, { body }) => {
        notes.push(JSON.parse(decryptWebPushPayload(body, phone.privateKey, phone.auth)));
        return { status: typeof status === "function" ? status() : status };
      } });
      const sub = { endpoint: "https://push.example.com/a", keys: phone.keys, lang };
      expect(svc.subscribe(sub).ok).toBe(true);
      if (details) expect(svc.setDeviceDetails({ ...sub, ...svc.deviceStatus(sub), details }).ok).toBe(true);
      if (prefs) svc.setPrefs({ revision: svc.getPrefs().revision, ...prefs });
      svc.setBridgeCaller(async (op, params) => { calls.push({ op, ...params }); return { held: params.accepted }; });
      return { svc, notes, calls, shown: () => notes.filter((n) => n.type === "notification"), tick: (ms = 5) => vi.advanceTimersByTimeAsync(ms) };
    }
    const held = (accepted, over = {}) => ({ op: "secure.hold", bot: "kami", request_id: "srq-1", kind: "vault.save_login", accepted, ...over });
    afterEach(() => vi.useRealTimers());

    it.each([
      ["en", "kami is waiting for a login", "kami is waiting for a code"], ["ko", "kami 로그인 대기 중", "kami 인증 코드 대기 중"],
      ["ja", "kami がログインを待っています", "kami がコードを待っています"], ["zh", "kami 正在等待登录", "kami 正在等待验证码"],
    ])("says only that, in the phone's language (%s), and holds the bot", async (lang, login, code) => {
      const w = waiting({ lang });
      // more than the bridge ever sends: none of it may reach a lock screen
      w.svc.handleBridgeEvent({ ...ASK, host: "bank.example", origin: "https://bank.example", words: "private words", command: "private command" });
      w.svc.handleBridgeEvent({ ...ASK, request_id: "srq-2", kind: "vault.code", session: "t1" });
      await w.tick();
      expect(w.shown().map((n) => n.title)).toEqual([login, code]);
      expect(JSON.stringify(w.notes)).not.toMatch(/bank|private|actionToken|"actions"/);
      expect(w.shown()[1].url).toBe("/?omherBot=kami&omherFolder=t1");
      expect(w.calls).toEqual([held(true), held(true, { request_id: "srq-2", kind: "vault.code", session: "t1" })]);
    });

    it("does not even name the bot on a phone that shows no requests on its lock screen", async () => {
      const w = waiting({ details: false });
      w.svc.handleBridgeEvent(ASK);
      await w.tick();
      expect(w.shown().map((n) => n.title)).toEqual(["omher is waiting for a login"]);
      expect(w.calls).toEqual([held(true)]);
    });

    it.each([["a dead address", 410], ["an error", 500], ["no answer", () => { throw new Error("down"); }]])("holds nobody after %s", async (_n, status) => {
      const w = waiting({ status });
      w.svc.handleBridgeEvent(ASK);
      await w.tick();
      expect(w.calls).toEqual([held(false)]);
    });

    it.each([["questions are switched off", { kinds: { question: false } }], ["the bot is muted", { mutedTargets: ["bot:kami"] }]])(
      "tells nobody and holds nobody when %s", async (_n, prefs) => {
        const w = waiting({ prefs });
        w.svc.handleBridgeEvent(ASK);
        await w.tick();
        expect(w.notes).toEqual([]);
        expect(w.calls).toEqual([held(false)]);
      });

    it.each([{ takesLogins: false }, { takesLogins: undefined }])("tells nobody and holds nobody where no phone may answer (%o)", async (options) => {
      const w = waiting(options);
      w.svc.handleBridgeEvent(ASK);
      await w.tick();
      expect([w.notes, w.calls]).toEqual([[], [held(false)]]);
    });

    it("says nothing of a manager's password, a key or the sudo password", async () => {
      const w = waiting();
      for (const kind of ["vault.unlock_prompt", "secret", "sudo", "toString", undefined]) w.svc.handleBridgeEvent({ ...ASK, kind });
      await w.tick();
      expect([w.notes, w.calls]).toEqual([[], []]);
    });

    it("is one notice however often the bridge raises it, and goes when the request ends", async () => {
      const w = waiting();
      w.svc.handleBridgeEvent(ASK);
      await w.tick();
      w.svc.handleBridgeEvent({ ...ASK, left_s: 160 });
      await w.tick();
      expect(w.shown()).toHaveLength(1);
      expect(w.calls).toEqual([held(true), held(true)]); // the bridge may have forgotten it
      w.svc.handleBridgeEvent({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "resolved" });
      await w.tick();
      expect(w.notes.at(-1)).toMatchObject({ type: "close-notification", tag: w.shown()[0].tag });
      w.svc.handleBridgeEvent(ASK); // a late copy of one that ended
      await w.tick();
      expect(w.shown()).toHaveLength(1);
    });

    it("comes when the person leaves the open chat, to look up the code, and not before", async () => {
      const w = waiting();
      w.svc.updateFocus({ focused: true, bot: "kami", session: "" });
      w.svc.handleBridgeEvent(ASK);
      await w.tick(5000);
      expect([w.notes, w.calls]).toEqual([[], []]);
      w.svc.updateFocus({ focused: false, bot: "kami", session: "" });
      await w.tick(1100);
      expect(w.shown()).toHaveLength(1);
      expect(w.calls).toEqual([held(true)]);
      let here = true; // a page that was killed: its last word was that the chat is open
      const w2 = waiting({ phoneHere: () => here });
      w2.svc.updateFocus({ focused: true, bot: "kami", session: "" });
      w2.svc.handleBridgeEvent(ASK);
      await w2.tick(3000);
      expect(w2.calls).toEqual([]);
      here = false;
      await w2.tick(1100);
      expect(w2.calls).toEqual([held(true)]);
      const gone = { ...ASK, request_id: "srq-3" };
      w.svc.updateFocus({ focused: true, bot: "kami", session: "" });
      w.svc.handleBridgeEvent(gone);
      w.svc.handleBridgeEvent({ event: "prompt.expired", bot: "kami", request_id: "srq-3", reason: "resolved" });
      w.svc.updateFocus({ focused: false, bot: "kami", session: "" });
      await w.tick(5000);
      expect(w.shown()).toHaveLength(1);
      expect(w.calls).toHaveLength(1);
    });
  });

  it("rejects a subscriber key that is not on P-256 before accepting or sending to it", async () => {
    const transport = vi.fn();
    const svc = service({ transport });
    const keys = { ...makeSubscriberKeys().keys, p256dh: b64urlEncode(Buffer.concat([Buffer.from([4]), Buffer.alloc(64)])) };
    expect(svc.subscribe({ endpoint: "https://push.example.com/a", keys })).toMatchObject({ ok: false, status: 400 });
    expect(svc.getHealth().subscriptionCount).toBe(0);
    expect((await svc.sendTestPush()).delivered).toBe(0);
    expect(transport.mock.calls.length).toBe(0);
  });

  it.each(["push-config.json", "push-retired.json", "push-retired-recovery.json", "push-subscriptions.json"])(
    "stops delivery without replacing unreadable %s",
    async (name) => {
      const stateDir = tempDir();
      const transport = vi.fn(async () => ({ status: 201 }));
      const previous = service({ stateDir, transport });
      previous.subscribe({ endpoint: "https://push.example.com/a", keys: makeSubscriberKeys().keys });
      previous.close();
      const file = path.join(stateDir, name);
      fs.writeFileSync(file, "{broken");
      const next = service({ stateDir, transport, askDelayMs: 0 });
      expect(next.getHealth().stateError).toBe(true);
      next.handleBridgeEvent({ event: "approval.request", bot: "a", request_id: "r" });
      expect(next.subscribe({ endpoint: "https://push.example.com/a", keys: makeSubscriberKeys().keys }).ok).toBe(false);
      expect((await next.sendTestPush()).delivered).toBe(0);
      expect(transport.mock.calls.length).toBe(0);
      expect(fs.readFileSync(file, "utf8")).toBe("{broken");
    },
  );

  it("checks registration on this device without exposing another subscription", () => {
    const svc = service();
    const sub = { endpoint: "https://push.example.com/device", keys: makeSubscriberKeys().keys };
    expect(svc.registered(sub)).toBe(false);
    expect(svc.subscribe(sub).ok).toBe(true);
    expect(svc.registered(sub)).toBe(true);
    expect(svc.registered({ ...sub, keys: makeSubscriberKeys().keys })).toBe(false);
    expect(svc.registered({})).toBe(false);
    expect(svc.unsubscribe(sub.endpoint).ok).toBe(true);
    expect(svc.registered(sub)).toBe(false);
  });

  it("rejects stale changes from a second device and preserves adjacent preferences", () => {
    const svc = service();
    const tab = svc.getPrefs();
    const saved = svc.setPrefs({ revision: tab.revision, kinds: { done: false } });
    expect(() => svc.setPrefs({ revision: tab.revision, kinds: { ...tab.kinds, error: true } })).toThrow("prefs_changed");
    expect(svc.getPrefs()).toEqual(saved);
    expect(saved.kinds.done).toBe(false);
  });

  it("never evicts a gone address when unknown phones unsubscribe or the ledger fills", async () => {
    const stateDir = tempDir();
    const ledger = path.join(stateDir, "push-retired.json");
    const values = Array.from({ length: 1023 }, (_, n) => crypto.createHash("sha256").update(String(n)).digest("hex"));
    const lost = "https://push.example.com/gone";
    values.unshift(crypto.createHash("sha256").update(lost).digest("hex"));
    fs.writeFileSync(ledger, JSON.stringify(values), { mode: 0o600 });
    const keys = makeSubscriberKeys().keys;
    const svc = service({ stateDir, transport: async () => ({ status: 410 }) });
    expect(svc.unsubscribe("https://push.example.com/unregistered").ok).toBe(true);
    expect(JSON.parse(fs.readFileSync(ledger, "utf8"))).toEqual(values);
    expect(svc.subscribe({ endpoint: "https://push.example.com/another", keys }).ok).toBe(true);
    await svc.sendTestPush();
    const next = service({ stateDir });
    expect(next.subscribe({ endpoint: lost, keys })).toMatchObject({ error: "retired_endpoint" });
    expect(next.getHealth().retiredCount).toBe(1025);
    const full = Array.from({ length: 8191 }, (_, n) => crypto.createHash("sha256").update(String(n)).digest("hex"));
    full.unshift(values[0]);
    fs.writeFileSync(ledger, JSON.stringify(full), { mode: 0o600 });
    const capped = service({ stateDir });
    expect(capped.subscribe({ endpoint: "https://push.example.com/new", keys })).toMatchObject({ error: "subscription_limit" });
    expect(capped.subscribe({ endpoint: lost, keys })).toMatchObject({ error: "retired_endpoint" });
  });

  it("keeps a gone endpoint retired across a failed ledger replacement and restart", async () => {
    const stateDir = tempDir();
    const svc = service({ stateDir, transport: async () => ({ status: 410 }) });
    const sub = { endpoint: "https://push.example.com/gone", keys: makeSubscriberKeys().keys };
    expect(svc.subscribe(sub).ok).toBe(true);
    const rename = fs.renameSync;
    const spy = vi.spyOn(fs, "renameSync").mockImplementation((from, to) => {
      if (to === path.join(stateDir, "push-retired.json")) throw new Error("cannot rename");
      return rename(from, to);
    });
    try { await svc.sendTestPush(); } finally { spy.mockRestore(); }
    expect(svc.getHealth().stateError).toBe(true);
    const recovery = path.join(stateDir, "push-retired-recovery.json");
    const sha = crypto.createHash("sha256").update(sub.endpoint).digest("hex");
    expect(JSON.parse(fs.readFileSync(recovery, "utf8"))).toEqual([sha]);
    const after = service({ stateDir });
    expect(after.getHealth().subscriptionCount).toBe(0);
    expect(after.subscribe(sub)).toMatchObject({ ok: false, error: "retired_endpoint" });
    const another = "https://push.example.com/other";
    expect(after.subscribe({ ...sub, endpoint: another }).ok).toBe(true);
    expect(after.unsubscribe(another).ok).toBe(true);
    expect(fs.existsSync(recovery)).toBe(false);
    const final = service({ stateDir });
    expect(final.getHealth().retiredCount).toBe(2);
    expect(final.subscribe(sub)).toMatchObject({ ok: false, error: "retired_endpoint" });
  });

  it("stops delivery and rejects changes if neither retirement record can be saved", async () => {
    const stateDir = tempDir();
    const transport = vi.fn(async () => ({ status: 410 }));
    const svc = service({ stateDir, transport });
    const sub = { endpoint: "https://push.example.com/gone", keys: makeSubscriberKeys().keys };
    expect(svc.subscribe(sub).ok).toBe(true);
    fs.mkdirSync(path.join(stateDir, "push-retired.json"));
    fs.mkdirSync(path.join(stateDir, "push-retired-recovery.json"));
    expect((await svc.sendTestPush()).webpush).toEqual([{ ok: false, status: 410, retired: false }]);
    expect(svc.getHealth().stateError).toBe(true);
    expect(svc.watchEnabled()).toBe(false);
    expect(svc.subscribe(sub)).toMatchObject({ ok: false, status: 503 });
    await svc.sendTestPush();
    expect(transport).toHaveBeenCalledTimes(1);
    const onDisk = JSON.parse(fs.readFileSync(path.join(stateDir, "push-subscriptions.json"), "utf8"));
    expect(onDisk.map((s) => s.endpoint)).toEqual([sub.endpoint]);
  });

  it("keeps the subscription on disk when two sends in flight find it gone and neither retirement record can be saved", async () => {
    const stateDir = tempDir();
    let release;
    const answered = new Promise((r) => { release = r; });
    const transport = vi.fn(async () => { await answered; return { status: 410 }; });
    const svc = service({ stateDir, transport });
    const sub = { endpoint: "https://push.example.com/gone", keys: makeSubscriberKeys().keys };
    expect(svc.subscribe(sub).ok).toBe(true);
    const ledgers = ["push-retired.json", "push-retired-recovery.json"].map((n) => path.join(stateDir, n));
    for (const f of ledgers) fs.mkdirSync(f);
    const sends = [svc.sendTestPush(), svc.sendTestPush()];
    await vi.waitFor(() => expect(transport).toHaveBeenCalledTimes(2));
    release();
    await Promise.all(sends);
    expect(svc.getHealth().stateError).toBe(true);

    for (const f of ledgers) fs.rmdirSync(f);
    const after = service({ stateDir, transport: async () => ({ status: 410 }) });
    expect(after.getHealth().subscriptionCount).toBe(1);
    await after.sendTestPush();
    const final = service({ stateDir });
    expect(final.subscribe(sub)).toMatchObject({ ok: false, error: "retired_endpoint" });
  });

  it("keeps a retired endpoint retired through URL normalization and restart", async () => {
    const stateDir = tempDir();
    const svc = service({ stateDir, transport: async () => ({ status: 410 }) });
    const keys = makeSubscriberKeys().keys;
    expect(svc.subscribe({ endpoint: "https://PUSH.EXAMPLE.com:443/a", keys }).ok).toBe(true);
    await svc.sendTestPush();
    const after = service({ stateDir });
    expect(after.subscribe({ endpoint: "https://push.example.com/a", keys })).toMatchObject({ error: "retired_endpoint" });
    expect(after.subscribe({ endpoint: "https://push.example.com/a#alias", keys }).ok).toBe(false);
  });

  it("does not report a persisted change or use it after a failed state write", async () => {
    const stateDir = tempDir();
    const svc = service({ stateDir, transport: vi.fn() });
    fs.mkdirSync(path.join(stateDir, "push-config.json"));
    fs.mkdirSync(path.join(stateDir, "push-subscriptions.json"));
    expect(() => svc.setPrefs({ enabled: false })).toThrow();
    expect(svc.getPrefs().enabled).toBe(true);
    expect(() => svc.subscribe({ endpoint: "https://push.example.com/a", keys: makeSubscriberKeys().keys })).toThrow();
    expect(svc.getHealth().subscriptionCount).toBe(0);
    expect(fs.readdirSync(stateDir).filter((f) => f.includes(".tmp."))).toEqual([]);
  });

  it("refuses external third-party webhook destinations", () => {
    const transport = vi.fn(async () => ({ status: 201 }));
    const svc = service({ transport });
    expect(() => svc.setPrefs({ webhooks: [{ id: "one", kind: "telegram", url: "https://hooks.example/channel" }] })).toThrow("webhooks_not_supported");
    expect(() => svc.setPrefs({ webhooks: [{ id: "w", kind: "slack", url: "https://hooks.example/send" }] })).toThrow("webhooks_not_supported");
    expect(svc.getPrefs().webhooks).toEqual([]);
    expect(transport).not.toHaveBeenCalled();
  });

  it("sends nothing of a login card's site, words or command, even to a device that shows details", async () => {
    const sent = [];
    const { keys, privateKey, auth } = makeSubscriberKeys();
    const svc = service({ askDelayMs: 0, transport: async (_url, opts) => {
      sent.push(decryptWebPushPayload(opts.body, privateKey, auth).toString("utf8"));
      return { status: 201 };
    } });
    const sub = { endpoint: "https://push.example.com/secure", keys };
    expect(svc.subscribe(sub).ok).toBe(true);
    expect(svc.setDeviceDetails({ ...sub, ...svc.deviceStatus(sub), details: true }).ok).toBe(true);
    for (const kind of ["vault.save_login", "vault.code", "vault.unlock_prompt", "secret", "sudo"]) {
      svc.handleBridgeEvent({ event: "secure.request", bot: "kami", request_id: kind, kind, site: "SITE.example", title: "WORDS", command: "COMMAND --now", choices: ["once", "deny"] });
    }
    svc.handleBridgeEvent({ event: "approval.request", bot: "kami", request_id: "after", command: "ls", choices: ["once", "deny"] });
    await vi.waitFor(() => expect(sent.some((m) => m.includes('"ls"'))).toBe(true));
    expect(sent.join()).not.toMatch(/SITE|WORDS|COMMAND/);
  });

  it("does not copy remote errors or command text to diagnostics on webpush delivery", async () => {
    const transport = vi.fn(async () => { throw new Error("PRIVATE-REMOTE"); });
    const svc = service({ transport, askDelayMs: 0 });
    const keys = makeSubscriberKeys();
    expect(svc.subscribe({ endpoint: "https://push.example.com/sub-err", keys: keys.keys }).ok).toBe(true);
    svc.handleBridgeEvent({ event: "approval.request", bot: "kami", request_id: "r", command: "PRIVATE-COMMAND" });
    const result = await svc.sendTestPush();
    expect(transport).toHaveBeenCalled();
    expect(JSON.stringify([result, svc.getHealth()])).not.toContain("PRIVATE-");
  });

  it("ignores an older focus update after the tab went to the background", async () => {
    const transport = vi.fn(async () => ({ status: 201 }));
    const svc = service({ transport, askDelayMs: 0 });
    svc.subscribe({ endpoint: "https://push.example.com/a", keys: makeSubscriberKeys().keys });
    svc.updateFocus({ clientId: "a", sequence: 3, focused: false });
    svc.updateFocus({ clientId: "a", sequence: 2, focused: true, bot: "kami", session: "t" });
    svc.handleBridgeEvent({ event: "approval.request", bot: "kami", session: "t", request_id: "focus" });
    expect(transport).toHaveBeenCalledOnce();
  });

  it("checks preferences at delivery time, including the fallback after a focused prompt", async () => {
    vi.useFakeTimers();
    try {
      const transport = vi.fn(async () => ({ status: 201 }));
      const svc = service({ transport, askDelayMs: 10, unansweredFallbackMs: 100 });
      svc.subscribe({ endpoint: "https://push.example.com/a", keys: makeSubscriberKeys().keys });
      svc.updateFocus({ focused: true, bot: "kami" });
      svc.handleBridgeEvent({ event: "approval.request", bot: "kami", request_id: "a" });
      await vi.advanceTimersByTimeAsync(11);
      svc.handleBridgeEvent({ event: "approval.request", bot: "other", request_id: "b" });
      svc.setPrefs({ enabled: false });
      await vi.advanceTimersByTimeAsync(150);
      expect(transport.mock.calls.length).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });
});

it("observes only for enabled destinations and follows persistence, revocation and endpoint retirement", async () => {
  const svc = createPushService({
    stateDir: tempDir(),
    pushHosts: TEST_PUSH_HOSTS,
    transport: async () => ({ status: 410, headers: {}, body: "" }),
  });
  cleanup.push(() => svc.close());
  const changes = [];
  const remove = svc.onWatchChange(value => changes.push(value));
  expect(svc.watchEnabled()).toBe(false);
  expect(() => svc.setPrefs({ webhooks: [{ id: "fake", kind: "slack", url: "https://hooks.example.org/channel", enabled: false }] })).toThrow("webhooks_not_supported");
  expect(changes).toEqual([]);
  const endpoint = "https://push.example.com/one";
  expect(svc.subscribe({ endpoint, keys: makeSubscriberKeys().keys }).ok).toBe(true);
  svc.setPrefs({ kinds: { permission: false, question: false, done: false, error: false } });
  svc.setPrefs({ kinds: { question: true } });
  await svc.sendTestPush();
  expect(changes).toEqual([true, false, true, false]);
  expect(svc.watchEnabled()).toBe(false);
  remove();
  expect(svc.subscribe({ endpoint: "https://push.example.com/two", keys: makeSubscriberKeys().keys }).ok).toBe(true);
  expect(changes).toHaveLength(4);
});
