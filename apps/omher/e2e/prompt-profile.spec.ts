import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

// Keep the fixture beside the spec logically (rather than in a second checkout file): the only
// application seam substituted is the Hermes gateway. Browser, desktop socket and bridge are real.
const fixture = String.raw`
import asyncio, contextlib, json, logging, os, subprocess, sys, tempfile, types
from pathlib import Path

async def run():
    with contextlib.nullcontext(sys.argv[2]) as scratch, contextlib.ExitStack() as clean:
        clean.callback(logging.shutdown)  # Hermes imports may open a log in HOME on Windows.
        for var in ('HERMES_HOME', 'HERMES_BASE_HOME', 'HERMES_MANAGED_DIR', 'HOME', 'USERPROFILE', 'OMH_HOME'):
            os.environ[var] = scratch
        for var in ('TMP', 'TEMP', 'TMPDIR'):
            os.environ[var] = scratch
        tempfile.tempdir = None
        sys.path.insert(0, str(Path('bridge/tests').resolve()))
        sys.path.insert(0, str(Path('bridge').resolve()))
        fault = sys.argv[1]
        if fault == 'baseline':
            ref = 'a5254bebd4941f220b0ab48f8fe612ed4e97849d'
            path = 'apps/omher/bridge/omher_bridge.py'
            source = subprocess.check_output(['git', 'show', ref + ':' + path])
            module = types.ModuleType('omher_bridge')
            module.__file__ = str(Path('bridge/omher_bridge.py').resolve())
            sys.modules[module.__name__] = module
            exec(compile(source, module.__file__, 'exec'), module.__dict__)
        from test_bridge import Env, Session, MAIN_RUNTIME
        from websockets.asyncio.client import connect
        async with Env() as env, connect(env.url(), proxy=None) as wire:
            env.bridge.local_desktop = True
            witness = Session(wire)
            client = None
            submits, predictions = [], []
            turns = {}
            sequence = 0
            barrier = 0
            effective = True
            send = env.bridge._send

            async def mutate(ws, frame, *, guard=None):
                if not isinstance(frame, dict) or frame.get('event') != 'prompt.suggestion':
                    return await send(ws, frame, guard=guard)
                if fault == 'discard':
                    return
                await send(ws, frame, guard=guard)
                if fault == 'duplicate':
                    await send(ws, frame, guard=guard)
                if fault == 'cross':
                    for other in tuple(env.bridge.clients):
                        if other is not ws:
                            await send(other, frame)
                if fault == 'extra-call':
                    await client.rpc('prompt.submit', session_id=MAIN_RUNTIME, text=frame['text'])

            def admission(params):
                key = f'adm-{len(submits) + 1}'
                submits.append((key, params['text']))
                return {'admission_id': key, 'status': 'started', 'execution_generation': 4}

            if fault in ('discard', 'duplicate', 'cross', 'extra-call'):
                env.bridge._send = mutate
            print(json.dumps({'url': env.url()}), flush=True)
            while (line := await asyncio.to_thread(sys.stdin.readline)):
                req = json.loads(line)
                op = req['op']
                if op == 'close':
                    break
                if op == 'bind':
                    client = env.clients['kami']
                    client.answers['prompt.submit'] = admission
                    result = True
                elif op == 'gateway-drop':
                    await env.bridge._drop(env.bridge.conns['kami'], emit=False)
                    result = True
                elif op == 'profile':
                    read = await witness.req('suggestion.profile.get', bot='kami')
                    if not read['ok']:
                        raise AssertionError(read['error']['code'])
                    reply = await witness.req('suggestion.profile.set', bot='kami', enabled=req['enabled'],
                                              expected=read['result']['revision'], confirmed=True)
                    if not reply['ok']:
                        raise AssertionError(reply['error']['code'])
                    effective = reply['result']['effective']
                    result = effective
                else:
                    turn = req.get('turn')
                    def push(kind, payload, *, stamped=True):
                        nonlocal sequence
                        sequence += 1
                        extra = {'admission_id': turns[turn], 'execution_generation': 4} if stamped else {}
                        client.push(kind, payload, sid=MAIN_RUNTIME, replay_epoch='fixture', seq=sequence, **extra)
                    if op == 'answer':
                        turns[turn] = submits[-1][0]
                        push('message.start', {'turn_id': turn})
                        if req.get('tool'):
                            push('tool.start', {'tool_id': turn + '-tool', 'name': 'terminal', 'args': {'command': 'fixture-only'}})
                            push('tool.complete', {'tool_id': turn + '-tool', 'name': 'terminal', 'duration_s': 0.1})
                        push('message.delta', {'text': req['answer'], 'turn_id': turn, 'segment': 0})
                        push('message.complete', {'text': req['answer'], 'status': 'complete'})
                    elif op == 'offer':
                        if effective and fault != 'block-all':
                            predictions.append(turn)
                            push('prompt.suggestion', {'text': req['text'], 'turn_id': turn}, stamped=False)
                    elif op == 'replay':
                        push('prompt.suggestion', {'text': req['text'], 'turn_id': turn}, stamped=False)
                    elif op != 'counts':
                        raise ValueError(op)
                    barrier += 1
                    marker = f'fixture-barrier-{barrier}'
                    client.push('status.update', {'text': marker})
                    await witness.until(lambda es: any(e.get('text') == marker for e in es))
                    result = {'marker': marker, 'submits': [text for _, text in submits], 'predictions': list(predictions)}
                print(json.dumps(result), flush=True)
            witness.task.cancel()

asyncio.run(run())
`;

type Frame = {
  id?: string; event?: string; op?: string; text?: string; ok?: boolean; tool?: string; name?: string; outcome?: string;
  result?: { revision?: string };
};
type Fault = "clean" | "baseline" | "block-all" | "discard" | "cross" | "duplicate" | "extra-call";
type Trace = { marker: string; submits: string[]; predictions: string[] };

async function bridge(fault: Fault) {
  const home = await mkdtemp(join(tmpdir(), "omher-profile-e2e-"));
  const child = spawn(process.env.OMHER_PROFILE_PYTHON || "python", ["-B", "-u", "-X", "utf8", "-c", fixture, fault, home], {
    stdio: ["pipe", "pipe", "pipe"], windowsHide: true,
  });
  child.stdin.on("error", () => {}); // The exit/line reader reports the actual child failure.
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr = (stderr + chunk).slice(-12000); });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const exit = once(child, "exit");
  await once(child, "spawn");
  const read = async () => {
    const next = await lines.next();
    if (next.done) throw new Error(`Fixture exited before replying: ${stderr}`);
    return JSON.parse(next.value);
  };
  return {
    async ready(): Promise<string> { return (await read()).url; },
    async send(op: string, params: object = {}): Promise<any> {
      child.stdin.write(JSON.stringify({ op, ...params }) + "\n");
      return read();
    },
    async close() {
      child.stdin.end(); // EOF closes the bridge and its disposable home.
      const killer = setTimeout(() => child.kill(), 5000);
      try {
        const [code, signal] = await exit;
        if (code !== 0) throw new Error(`Fixture exit ${code ?? signal}: ${stderr}`);
      } finally {
        clearTimeout(killer);
        await rm(home, { recursive: true, force: true, maxRetries: 5 });
      }
    },
  };
}

type Bridge = Awaited<ReturnType<typeof bridge>>;
async function windowAt(page: Page, url: string) {
  const received: Frame[] = [];
  const sent: Frame[] = [];
  await page.context().route("**/*", (route) => {
    const { hostname } = new URL(route.request().url());
    return hostname === "127.0.0.1" ? route.continue() : route.abort();
  });
  await page.addInitScript(({ bridgeUrl, mockPort }) => {
    // Compare only the user's prompt and official candidate, not the unrelated thread-split instruction.
    localStorage.setItem("omher.threadModeOff", '["kami"]');
    const Original = window.WebSocket;
    window.WebSocket = class extends Original {
      constructor(endpoint: string | URL, protocols?: string | string[]) {
        const local = new URL(String(endpoint));
        if (local.hostname !== "127.0.0.1") throw new Error("Non-loopback websocket denied in offline test");
        super(local.port === mockPort ? bridgeUrl : endpoint, protocols);
        if (local.port === mockPort) addEventListener("fixture-close-bridge", () => this.close(), { once: true });
      }
    };
  }, { bridgeUrl: url, mockPort: process.env.OMHER_MOCK_PORT || "5308" });
  const sockets: import("@playwright/test").WebSocket[] = [];
  page.on("websocket", (socket) => {
    if (socket.url() !== url) return;
    sockets.push(socket);
    socket.on("framesent", ({ payload }) => sent.push(JSON.parse(String(payload))));
    socket.on("framereceived", ({ payload }) => received.push(JSON.parse(String(payload))));
  });
  const composer = page.getByTestId("composer");
  const ghost = page.getByTestId("composer-suggestion");
  const timeline = page.getByTestId("timeline");
  const connects = () => received.filter(f => f.ok && sent.some(s => s.id === f.id && s.op === "chat.open")).length;
  const open = async () => {
    const before = connects();
    await page.goto("/");
    await expect.poll(connects, { message: "real bridge chat.open acknowledged" }).toBeGreaterThan(before);
    await expect(composer).toBeEditable();
  };
  await open();
  return { page, composer, ghost, timeline, open, received, sent, sockets };
}
type Window = Awaited<ReturnType<typeof windowAt>>;

const cards = (w: Window) => w.received.filter(f => f.event === "prompt.suggestion");
const CASES = [
  { input: "검사 결과를 알려 줘", answer: "검사를 마쳤습니다.", text: "검증 결과를 요약해 줘", tool: true },
  { input: "다음 단계를 설명해 줘", answer: "다음 단계는 결과를 비교하는 것입니다.", text: "비교 기준을 더 자세히 알려 줘", tool: false },
] as const;

async function drained(windows: Window[], trace: Trace) {
  for (const window of windows) {
    await expect.poll(() => window.received.some(frame => frame.text === trace.marker),
      { message: "browser drained gateway barrier" }).toBe(true);
  }
}

async function answer(b: Bridge, owner: Window, windows: Window[], turn: string, sample = CASES[0] as typeof CASES[number]) {
  const from = owner.received.length;
  const prior = owner.sent.length;
  const reply = owner.timeline.getByText(sample.answer, { exact: true });
  const previousReplies = await reply.count();
  await owner.composer.fill(sample.input);
  const start = performance.now();
  await owner.composer.press("Enter");
  await expect.poll(() => {
    const sent = owner.sent.slice(prior).find(f => f.op === "chat.send");
    return sent && owner.received.find(f => f.id === sent.id)?.ok;
  }, { message: "user submit acknowledged before prediction release" }).toBe(true);
  const ackMs = Math.round(performance.now() - start);
  await drained(windows, await b.send("answer", { turn, ...sample }));
  await expect(reply).toHaveCount(previousReplies + 1);
  await expect(reply.last()).toBeVisible();
  await expect(owner.page.getByTestId("composer-box")).not.toHaveClass(/\brunning\b/);
  const output = owner.received.slice(from)
    .filter(f => ["delta", "message", "tool.start", "tool.end", "turn.end"].includes(f.event!))
    .map(f => [f.event, f.text ?? f.tool ?? f.name ?? f.outcome ?? null]);
  return { output, ackMs };
}

async function deliver(b: Bridge, owner: Window, observer: Window) {
  await answer(b, owner, [owner, observer], "owned");
  await expect(owner.ghost).toHaveCount(0); // Completion before release is not a suggestion.
  const trace: Trace = await b.send("offer", { turn: "owned", text: CASES[0].text });
  await drained([owner, observer], trace);
  expect(trace.predictions, "predictor generated one candidate").toEqual(["owned"]);
  expect(cards(owner).length, "owner received an official candidate").toBeGreaterThan(0);
  expect(cards(observer), "observer received no official candidate").toEqual([]);
  expect(cards(owner).length, "owner received exactly one official frame").toBe(1);
  await expect(owner.ghost).toHaveText(CASES[0].text);
  await expect(observer.ghost).toHaveCount(0);
  await expect(owner.composer).toHaveValue("");
  await owner.composer.press("Tab");
  await expect(owner.composer).toHaveValue(CASES[0].text);
  await expect(owner.ghost).toHaveCount(0);
  const edited = CASES[0].text + " (한 문장으로)";
  await owner.composer.fill(edited);
  await expect(owner.composer).toHaveValue(edited);
  const settled: Trace = await b.send("counts");
  await drained([owner, observer], settled);
  expect(settled.submits, "receipt, acceptance and editing add no gateway submit").toEqual([CASES[0].input]);
  expect(owner.sent.filter(f => ["chat.send", "chat.steer", "chat.command", "chat.interrupt"].includes(f.op!)).map(f => f.op),
    "only the human send crosses the desktop socket").toEqual(["chat.send"]);
  await owner.composer.fill("");
  await drained([owner, observer], await b.send("replay", { turn: "owned", text: CASES[0].text }));
  expect(cards(owner), "replay after edit sends no second frame").toHaveLength(1);
  await expect(owner.ghost).toHaveCount(0);
  await owner.composer.press("Tab");
  await expect(owner.composer).toHaveValue("");
}

async function pair(page: Page, b: Bridge) {
  const url = await b.ready();
  const owner = await windowAt(page, url);
  const observer = await windowAt(await page.context().newPage(), url);
  await b.send("bind");
  return { owner, observer };
}

test("S8 real bridge sends the official result once; only the owner can edit it", async ({ page }) => {
  const b = await bridge("clean");
  try {
    const { owner, observer } = await pair(page, b);
    await deliver(b, owner, observer);
  } finally { await b.close(); }
});

const mutations = {
  "block-all": "predictor generated one candidate",
  discard: "owner received an official candidate",
  cross: "observer received no official candidate",
  duplicate: "owner received exactly one official frame",
  "extra-call": "receipt, acceptance and editing add no gateway submit",
} as const;
for (const [fault, intended] of Object.entries(mutations) as [keyof typeof mutations, string][]) {
  test(`S9 ${fault} fails at '${intended}'`, async ({ page }) => {
    const b = await bridge(fault);
    try {
      const { owner, observer } = await pair(page, b);
      // Same acceptance procedure as S8. Never accept a setup, timeout, or unrelated error.
      if ([fault, "all"].includes(process.env.OMHER_PROFILE_RAW_FAULT ?? "")) {
        await deliver(b, owner, observer);
        return;
      }
      await expect(deliver(b, owner, observer)).rejects.toMatchObject({
        message: expect.stringMatching(new RegExp(`^${intended}\\r?\\n`)),
        matcherResult: expect.objectContaining({ pass: false }),
      });
    } finally { await b.close(); }
  });
}

test("S8 a late turn, reconnect and observed off/on do not revive old candidates", async ({ page }) => {
  test.setTimeout(60_000);
  const b = await bridge("clean");
  try {
    const { owner, observer } = await pair(page, b);
    const windows = [owner, observer];
    const publish = async (op: string, turn: string, text: string) => drained(windows, await b.send(op, { turn, text }));
    const none = async (label: string, count = 0) => {
      expect(cards(owner), label).toHaveLength(count);
      expect(cards(observer), label).toHaveLength(0);
      await expect(owner.ghost, label).toHaveCount(0);
      await expect(observer.ghost, label).toHaveCount(0);
    };
    await answer(b, owner, windows, "late");
    await answer(b, owner, windows, "newer", CASES[1]);
    await publish("offer", "late", CASES[0].text);
    await none("delayed event from an older turn");
    await publish("offer", "newer", CASES[1].text);
    await expect(owner.ghost).toHaveText(CASES[1].text);

    await b.send("gateway-drop");
    const previous = owner.sockets.at(-1)!;
    await owner.page.evaluate(() => window.dispatchEvent(new Event("fixture-close-bridge")));
    await expect.poll(() => previous.isClosed(), { message: "the old desktop websocket closed" }).toBe(true);
    await owner.open();
    await b.send("bind");
    await publish("replay", "newer", CASES[1].text);
    await none("candidate from previous page and gateway connections", 1);
    await answer(b, owner, windows, "fresh");
    await publish("offer", "fresh", CASES[0].text);
    await expect(owner.ghost).toHaveText(CASES[0].text);

    expect(await b.send("profile", { enabled: false })).toBe(false);
    await expect(owner.ghost).toHaveCount(0);
    await answer(b, owner, windows, "while-off", CASES[1]);
    const off: Trace = await b.send("offer", { turn: "while-off", text: CASES[1].text });
    await drained(windows, off);
    expect(off.predictions).not.toContain("while-off");
    expect(await b.send("profile", { enabled: true })).toBe(true);
    await publish("replay", "fresh", CASES[0].text);
    await publish("replay", "while-off", CASES[1].text);
    await none("old candidates after observed disable and re-enable", 2);
    await answer(b, owner, windows, "reenabled");
    await publish("offer", "reenabled", CASES[0].text);
    await expect(owner.ghost).toHaveText(CASES[0].text);
    expect(cards(owner)).toHaveLength(3);
    expect(cards(observer)).toHaveLength(0);
  } finally { await b.close(); }
});

test("Settings cancels without writing, then confirms once and rereads without sending the draft", async ({ page }) => {
  test.setTimeout(60_000);
  const b = await bridge("clean");
  try {
    const owner = await windowAt(page, await b.ready());
    await b.send("bind");
    const draft = "아직 보내지 않은 초안";
    await owner.composer.fill(draft);
    await page.getByTestId("nav-settings").click();
    await page.getByTestId("settings-nav-bot-kami").click();
    const controls = page.getByTestId("suggestion-profile");
    const disable = controls.getByTestId("suggestion-profile-disable");
    const enable = controls.getByTestId("suggestion-profile-enable");
    const confirm = controls.getByTestId("suggestion-profile-confirm");
    const calls = () => owner.sent.filter(f => f.op?.startsWith("suggestion.profile."));
    const read = { id: expect.any(String), op: "suggestion.profile.get", bot: "kami" };
    const target = { host: "local", profile: "kami", writable: true, runtime_verified: false };
    const reply = (request: Frame | undefined) => request && owner.received.find(f => f.id === request.id);

    await expect(disable).toBeEnabled();
    await expect(enable).toBeEnabled();
    expect(calls()).toEqual([read]);
    const initial = reply(calls()[0]);
    expect(initial).toMatchObject({ ok: true, result: { ...target, configured: null, effective: true, revision: expect.any(String) } });
    const revision = initial?.result?.revision;

    await disable.click();
    await expect(confirm).toBeVisible();
    await controls.getByTestId("suggestion-profile-cancel").click();
    await expect(confirm).toHaveCount(0);
    expect(calls(), "cancel leaves the profile read-only").toEqual([read]);
    await expect(disable).toBeEnabled();
    await disable.click();
    await expect(confirm).toBeVisible();
    expect(calls(), "choosing a mode is not consent").toEqual([read]);
    await confirm.click();

    // A successful set reply alone is not the Settings readback. Require a separate browser request.
    const write = { id: expect.any(String), op: "suggestion.profile.set", bot: "kami", enabled: false, expected: revision, confirmed: true };
    const off = { ok: true, result: { ...target, configured: false, effective: false } };
    await expect(confirm).toHaveCount(0);
    await expect(enable).toBeEnabled();
    await expect(disable).toBeDisabled();
    expect(calls()).toEqual([read, write, read]);
    expect(reply(calls()[1])).toMatchObject(off);
    expect(reply(calls()[2])).toMatchObject(off);

    await controls.getByTestId("suggestion-profile-refresh").click();
    await expect.poll(() => reply(calls()[3]), { message: "manual refresh reads the saved profile" }).toMatchObject(off);
    await expect(enable).toBeEnabled();
    await expect(disable).toBeDisabled();
    await page.getByTestId("page-back").click();
    await expect(owner.composer).toHaveValue(draft);
    const trace: Trace = await b.send("counts");
    await drained([owner], trace);
    expect(calls()).toEqual([read, write, read, read]);
    expect(new Set(calls().map(f => f.id)).size).toBe(4);
    expect(owner.sent.filter(f => ["chat.send", "chat.steer", "chat.command", "chat.interrupt"].includes(f.op!))).toEqual([]);
    expect(trace.submits).toEqual([]);
  } finally { await b.close(); }
});

test("fixed Korean turns preserve pinned bridge baseline output and input acknowledgement", async ({ page }, info) => {
  test.setTimeout(60_000);
  const compare = async (mode: "baseline" | "clean") => {
    const b = await bridge(mode);
    // Each arm gets a fresh page, with no retained candidate state from the other arm.
    const pane = await page.context().newPage();
    try {
      const owner = await windowAt(pane, await b.ready());
      await b.send("bind");
      const observations = [];
      for (const [i, sample] of CASES.entries()) {
        const turn = `compare-${i}`;
        observations.push(await answer(b, owner, [owner], turn, sample));
        await drained([owner], await b.send("offer", { turn, text: sample.text }));
      }
      const counts: Trace = await b.send("counts");
      await drained([owner], counts);
      return { observations, submits: counts.submits, predictions: counts.predictions, delivered: cards(owner).length };
    } finally { await pane.close(); await b.close(); }
  };
  const baseline = await compare("baseline");
  const candidate = await compare("clean");
  expect(baseline.submits).toEqual(CASES.map(c => c.input));
  expect(candidate.submits).toEqual(baseline.submits);
  expect(candidate.predictions).toEqual(baseline.predictions);
  expect(baseline.predictions).toEqual(["compare-0", "compare-1"]);
  expect(baseline.delivered).toBe(0);
  expect(candidate.delivered).toBe(2);
  const output = (arm: typeof baseline) => arm.observations.map(o => o.output);
  expect(output(candidate)).toEqual(output(baseline));
  expect(output(candidate).map(events => events.filter(([kind]) => kind === "tool.start" || kind === "tool.end")
    .map(([kind]) => kind))).toEqual([["tool.start", "tool.end"], []]);
  expect(output(candidate).map(events => events.filter(([kind]) => kind === "message").map(([, text]) => text)))
    .toEqual(CASES.map(c => [c.answer]));
  const measurement = { baselineMs: baseline.observations.map(o => o.ackMs), candidateMs: candidate.observations.map(o => o.ackMs) };
  await info.attach("offline-submit-ack-ms", { body: JSON.stringify(measurement), contentType: "application/json" });
  console.log("Offline submit acknowledgement samples (ms; not a performance benchmark)", measurement);
});
