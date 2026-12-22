// omher's service worker on a phone: it exists so the page can be installed, and keeps nothing.
// A page load goes to the network as the browser would send it, redirects included (Cloudflare Access's
// login redirect comes back to the page untouched); only when the network fails does the phone get a short
// "offline" page instead of the browser's error. Every other request, and the /relay and /bridge sockets
// (never fetch events), pass by without the worker. A new deploy's worker takes over at once.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

const CLICK_MESSAGE = "omher:notification-click";
const WORDS = {
  ko: { lang: "ko", text: "서버에 연결할 수 없어요.", again: "다시 시도" },
  ja: { lang: "ja", text: "サーバーに接続できません。", again: "再試行" },
  zh: { lang: "zh", text: "无法连接到服务器。", again: "重试" },
  en: { lang: "en", text: "omher can't reach the server.", again: "Try again" },
};
const offline = (accept) => {
  const w = WORDS[/^\s*(ko|ja|zh)\b/i.exec(accept || "")?.[1]?.toLowerCase()] || WORDS.en;
  // This page can receive a click before the app loads. Give Retry the same one-shot
  // launch parameters notifyClick.ts consumes, without persisting an action or replaying it.
  return `<!doctype html><html lang="${w.lang}"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><title>omher</title>
<script>
navigator.serviceWorker.addEventListener("message", ({ data }) => {
  if (data?.type !== "${CLICK_MESSAGE}") return;
  if (!data.bot && !data.session && !data.page && !data.unconfirmed) return;
  const params = new URLSearchParams();
  if (data.bot) params.set("omherBot", data.bot);
  if (data.session) params.set(data.bot ? "omherFolder" : "omherSession", data.session);
  if (data.page && !data.bot && !data.session) params.set("omherPage", data.page);
  if (data.unconfirmed || new URLSearchParams(location.search).get("omherAnswer") === "unknown") {
    params.set("omherAnswer", "unknown");
  }
  history.replaceState(null, "", "/?" + params);
});
</script>
<style>html{color-scheme:dark light}body{margin:0;box-sizing:border-box;min-height:100vh;min-height:100dvh;padding:24px;display:grid;place-content:center;gap:16px;text-align:center;font:15px system-ui,sans-serif;background:Canvas;color:CanvasText}button{font:inherit;min-height:44px;padding:10px 20px;border-radius:10px}</style>
<p>${w.text}</p><button onclick="location.reload()">${w.again}</button></html>`;
};

self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return;
  if (e.request.url && new URL(e.request.url).pathname.startsWith("/preview/")) return;
  // Pass navigate Request untouched (no non-empty RequestInit) so browsers never throw TypeError
  // and Cloudflare Access 302 redirects stay intact; server sends Cache-Control: no-store.
  e.respondWith(
    fetch(e.request).catch(() => new Response(offline(e.request.headers.get("Accept-Language")), { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } })),
  );
});

const updateBadge = async (count) => {
  try {
    if (typeof count !== "number" || !Number.isFinite(count)) return;
    if (count > 0 && self.navigator?.setAppBadge) await self.navigator.setAppBadge(Math.min(99, Math.floor(count)));
    else if (count <= 0 && self.navigator?.clearAppBadge) await self.navigator.clearAppBadge();
  } catch (err) {
    return err;
  }
};

self.addEventListener("push", (e) => {
  if (!self.registration?.showNotification) return;
  const data = { type: "notification", title: "omher", body: "", tag: "omher:push", url: "/", bot: "", session: "", promptKey: "", actionToken: "", actions: [], badgeCount: undefined };
  try {
    const parsed = e.data?.json();
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      if (typeof parsed.type === "string") data.type = parsed.type;
      if (typeof parsed.title === "string") data.title = parsed.title;
      if (typeof parsed.body === "string") data.body = parsed.body;
      if (typeof parsed.tag === "string") data.tag = parsed.tag;
      if (typeof parsed.url === "string") data.url = parsed.url;
      if (typeof parsed.bot === "string") data.bot = parsed.bot;
      if (typeof parsed.session === "string") data.session = parsed.session;
      if (typeof parsed.promptKey === "string") data.promptKey = parsed.promptKey;
      if (typeof parsed.actionToken === "string") data.actionToken = parsed.actionToken;
      if (typeof parsed.badgeCount === "number") data.badgeCount = parsed.badgeCount;
      if (Array.isArray(parsed.actions)) {
        data.actions = parsed.actions
          .filter((a) => a && typeof a.action === "string" && typeof a.title === "string")
          .slice(0, 2)
          .map((a) => ({ action: a.action, title: a.title }));
      }
    }
  } catch {
    const text = e.data?.text?.();
    if (text) data.body = text;
  }
  if (data.type === "close-notification") {
    e.waitUntil(
      (async () => {
        await updateBadge(data.badgeCount);
        if (!self.registration.getNotifications) return;
        const open = await self.registration.getNotifications(data.tag ? { tag: data.tag } : undefined);
        for (const n of open) n.close();
      })(),
    );
    return;
  }
  const opts = {
    body: data.body,
    tag: data.tag,
    data: {
      url: data.url,
      bot: data.bot,
      session: data.session,
      promptKey: data.promptKey,
      actionToken: data.actionToken,
    },
    ...(data.actions.length ? { actions: data.actions } : {}),
  };
  e.waitUntil(Promise.all([updateBadge(data.badgeCount), self.registration.showNotification(data.title, opts)]));
});

const safeTargetUrl = (raw) => {
  if (typeof raw !== "string" || !raw.trim()) return "/";
  try {
    const u = new URL(raw, self.location.origin);
    if (u.origin === self.location.origin && u.pathname === "/" && !u.username && !u.password) {
      return `${u.pathname}${u.search}${u.hash}` || "/";
    }
  } catch (err) {
    void err;
    return "/";
  }
  return "/";
};

// A click on a push or page notification: an open omher page is brought forward and, for one of the page's own
// (src/lib/notifyClick.ts `phoneNoteData`), told which it was, so it opens what that notification is about (the
// bot's chat, or whatever the page attached to it). With none open, a page opens at the validated same-origin
// `data.url`, which names the bot or terminal session. Action button taps answer via `/api/push/answer` directly.
self.addEventListener("notificationclick", (e) => {
  e.notification?.close();
  const data = e.notification?.data || {};
  const target = safeTargetUrl(data.url);
  const openPage = (unconfirmed = false) =>
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(async (list) => {
      const open = list.find((c) => {
        if (typeof c.focus !== "function" || c.frameType === "nested") return false;
        try {
          const u = new URL(c.url);
          return u.origin === self.location.origin && u.pathname === "/";
        } catch { return false; }
      });
      const page = new URL(target, self.location.origin).searchParams.get("omherPage");
      const said = {
        type: CLICK_MESSAGE,
        ...(page === "home" || page === "accounts" ? { page } : {}),
        unconfirmed,
        click: typeof data.click === "string" ? data.click : null,
        bot: typeof data.bot === "string" ? data.bot : "",
        session: typeof data.session === "string" ? data.session : "",
      };
      if (open) {
        try {
          await open.focus();
          if (said.click || said.bot || said.session || said.page || unconfirmed) open.postMessage(said);
          return;
        } catch {}
      }
      const url = new URL(target, self.location.origin);
      if (unconfirmed) url.searchParams.set("omherAnswer", "unknown");
      return self.clients.openWindow?.(url.pathname + url.search + url.hash);
    });

  if (typeof e.action === "string" && e.action && typeof data.promptKey === "string" && data.promptKey && typeof data.actionToken === "string" && data.actionToken) {
    e.waitUntil(
      (async () => {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 9000);
        try {
          const res = await fetch("/api/push/answer", {
            redirect: "error",
            signal: controller.signal,
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ promptKey: data.promptKey, action: e.action, actionToken: data.actionToken }),
          });
          if (res.status === 200 && !res.redirected && (await res.json())?.ok === true) return;
        } catch {
          // A lost response can follow a successful answer. Never send it twice.
        } finally {
          clearTimeout(timer);
        }
        await openPage(true);
      })(),
    );
    return;
  }
  e.waitUntil(openPage());
});
