// Connecting one app: start it, open its sign-in page, wait, and end in a tick
// or one short reason. Nothing here runs unless the person pressed Connect.
const follow = 2000
const signInFollow = 1000
// Hermes closes an unfinished connection after ten minutes.
const limit = 11 * 60 * 1000
const pause = (ms, owner) => new Promise((resolve) => {
  const timer = setTimeout(resolve, ms)
  owner.poke = () => { clearTimeout(timer); resolve() }
})

export function createConnect({ panel, alive, send, openPage, paint, connected, wait = pause }) {
  const ref = (slug) => "app." + slug
  const job = (slug) => panel.jobs.get(ref(slug))

  function fail(entry, slug, reason) {
    if (job(slug) !== entry) return
    panel.jobs.set(ref(slug), { phase: "failed", reason: reason || "failed" })
    paint()
  }

  function settle(entry, slug, answer) {
    if (answer.state === "connected") {
      panel.jobs.delete(ref(slug))
      connected(slug)
    } else if (answer.state === "skipped") {
      panel.jobs.delete(ref(slug))
      paint()
    } else fail(entry, slug, answer.state === "expired" ? "expired" : "failed")
  }

  async function open(entry, url) {
    entry.url = url
    entry.phase = "waiting"
    paint()
    entry.blocked = !(await openPage(url).catch(() => false))
    if (entry.blocked && job(entry.slug) === entry) paint()
  }

  async function watch(entry) {
    const { slug } = entry
    const mine = entry.watch = {}
    const now = () => alive() && job(slug) === entry && entry.watch === mine
    let missed = 0
    while (now()) {
      await wait(follow, entry)
      if (!now()) return
      if (Date.now() - entry.since > limit) return fail(entry, slug, "expired")
      let answer
      try {
        answer = await send("apps.status", { op: entry.op })
      } catch {
        answer = { ok: false }
      }
      if (!now()) return
      if (!answer.ok) {
        // One lost answer says nothing about the sign-in in the browser.
        if (answer.reason === "expired" || ++missed > 4) return fail(entry, slug, answer.reason)
        continue
      }
      missed = 0
      if (!["pending", "initiated"].includes(answer.state)) return settle(entry, slug, answer)
      if (answer.url && !entry.url) await open(entry, answer.url)
    }
  }

  async function connect(slug, { guest = false, account } = {}) {
    if (["starting", "waiting"].includes(job(slug)?.phase)) return
    const entry = { phase: "starting", slug, since: Date.now() }
    panel.jobs.set(ref(slug), entry)
    paint()
    let answer
    try {
      answer = await send("apps.connect", { slug, ...(guest && { guest: true }), ...(account && { account }) })
    } catch {
      answer = { ok: false, reason: "failed" }
    }
    if (job(slug) !== entry || !alive()) {
      // Cancelled while Hermes was still preparing the page.
      if (answer.op && entry.cancelled) void send("apps.cancel", { op: answer.op }).catch(() => {})
      else if (job(slug) === entry) answer.op ? Object.assign(entry, { op: answer.op, phase: "waiting" }) : panel.jobs.delete(ref(slug))
      return
    }
    if (answer.reason === "choose" || answer.reason === "sign_in") {
      panel.jobs.delete(ref(slug))
      panel.ask = { slug, phase: "ask" }
      return paint("ask")
    }
    if (!answer.ok) return fail(entry, slug, answer.reason)
    if (!["pending", "initiated"].includes(answer.state)) return settle(entry, slug, answer)
    entry.op = answer.op
    if (answer.url) await open(entry, answer.url)
    return watch(entry)
  }

  function cancel(slug) {
    const entry = job(slug)
    if (!entry) return
    entry.cancelled = true
    panel.jobs.delete(ref(slug))
    paint()
    if (entry.op) void send("apps.cancel", { op: entry.op }).catch(() => {})
  }

  async function watchSignIn(ask) {
    const mine = ask.watch = {}
    const now = () => alive() && panel.ask === ask && ask.watch === mine
    let missed = 0
    while (now()) {
      let answer
      try {
        answer = await send("nous.status", { id: ask.id })
        missed = 0
      } catch {
        answer = { state: ++missed > 4 ? "failed" : "" }
      }
      if (!now()) return
      if (answer.state === "code" && !ask.url) {
        Object.assign(ask, { url: answer.url, code: answer.code })
        paint()
        ask.blocked = !(await openPage(answer.url).catch(() => false))
        if (ask.blocked && now()) paint()
      } else if (["completed", "already_signed_in"].includes(answer.state)) {
        panel.ask = null
        return connect(ask.slug)
      } else if (["failed", "timed_out", "cancelled"].includes(answer.state)) {
        panel.ask = { slug: ask.slug, phase: "ask", reason: answer.state === "timed_out" ? "expired" : "failed" }
        return paint()
      }
      await wait(signInFollow, ask)
    }
  }

  async function signIn() {
    const { slug } = panel.ask
    const ask = panel.ask = { slug, phase: "waiting" }
    paint()
    try {
      ask.id = (await send("nous.start")).id
    } catch {
      if (panel.ask === ask) panel.ask = { slug, phase: "ask", reason: "failed" }
      return paint()
    }
    if (panel.ask !== ask) return void send("nous.cancel", { id: ask.id }).catch(() => {})
    return watchSignIn(ask)
  }

  function dismiss() {
    const ask = panel.ask
    panel.ask = null
    paint()
    if (ask?.id) void send("nous.cancel", { id: ask.id }).catch(() => {})
  }

  return {
    connect, cancel, signIn, dismiss,
    guest() {
      const { slug } = panel.ask
      panel.ask = null
      return connect(slug, { guest: true })
    },
    // Back on this page: pick up what was left waiting.
    resume() {
      for (const entry of panel.jobs.values()) if (entry.phase === "waiting" && entry.op) void watch(entry)
      if (panel.ask?.id && panel.ask.phase === "waiting") void watchSignIn(panel.ask)
    },
    // The window is in front again, most likely right after the browser finished.
    focus() {
      for (const entry of panel.jobs.values())
        if (entry.phase === "waiting" && entry.op)
          void send("apps.wake", { op: entry.op }).catch(() => {}).then(() => setTimeout(() => entry.poke?.(), 400))
      panel.ask?.poke?.()
    },
    reopen() {
      const entry = panel.ask?.url ? panel.ask : panel.jobs.get(panel.detail)
      if (entry?.url) return openPage(entry.url).catch(() => false)
    },
  }
}
