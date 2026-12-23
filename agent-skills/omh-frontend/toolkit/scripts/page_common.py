"""Shared parts of page_check.py, page_compare.py and page_extract.py; not a command.

Original OMH code; MIT, copyright 2026 OMH contributors. Path guards, the
browser launch and the tree reads come from phone_check.py. Images are decoded,
measured and laid out by the browser itself, so Playwright is the only dependency.
"""
from __future__ import annotations

import base64
from collections import Counter
import contextlib
import html
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import threading
from urllib.parse import urljoin, urlparse  # noqa: F401 - urljoin is used by page_check

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phone_check as phone  # noqa: E402

RunError = phone.RunError
VIEWPORTS = {
    "phone": {**phone.PHONE, "mobile": True, "touch": True, "user_agent": phone.PHONE_USER_AGENT},
    "tablet": {"width": 820, "height": 1180, "device_scale_factor": 2, "mobile": True, "touch": True,
               "user_agent": None},
    "desktop": {**phone.DESKTOP, "mobile": False, "touch": False, "user_agent": None},
}
DEFAULT_TIMEOUT_S, MAX_TIMEOUT_S = 300.0, 1800.0
MAX_SETTLE_MS = 30000

# With --offline the browser resolves no other machine, so redirects, WebSockets
# and workers are held as well; a proxy would resolve names on its own.
OFFLINE_ARGS = ["--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE localhost , "
                "EXCLUDE *.localhost , EXCLUDE 127.0.0.1 , EXCLUDE 0.0.0.0 , EXCLUDE ::1 , EXCLUDE [::1]"]

# On a phone a page with something too wide can be zoomed out. The browser then
# reports window sizes of the zoomed-out page and stops scrolling before its end.
# Holding the page at 1:1, from the moment its viewport tag is read, avoids both.
HOLD_ZOOM_JS = """new MutationObserver(() => {
  for (const meta of document.querySelectorAll('meta[name=viewport i]')) {
    if (!/device-width|initial-scale\\s*=\\s*1/i.test(meta.content) || /, minimum-scale=1$/.test(meta.content)) continue;
    meta.content = meta.content.replace(/[,;]?\\s*minimum-scale\\s*=\\s*[\\d.]+/gi, '') + ', minimum-scale=1';
  }
}).observe(document, {childList: true, subtree: true})"""

# WebRTC sends its own packets, past the resolver rule. Allowing only relays and
# giving it none leaves the page a connection object that never sends anything.
QUIET_WEBRTC_JS = """(() => {
  const Real = window.RTCPeerConnection;
  if (!Real) return;
  const quiet = (config) => {
    for (const server of (config && config.iceServers) || []) {
      for (const url of [].concat(server.urls || server.url || [])) window.__omhIceServer(String(url));
    }
    return {...config, iceServers: [], iceTransportPolicy: 'relay'};
  };
  window.RTCPeerConnection = window.webkitRTCPeerConnection = class RTCPeerConnection extends Real {
    constructor(config, ...rest) { super(quiet(config), ...rest); }
    setConfiguration(config) { super.setConfiguration(quiet(config)); }
  };
})()"""

# Ends finite animations and transitions and holds endless ones, so that several
# captures of one state show the same picture; `rest` returns endless ones to
# their unanimated state. An animation driven by scrolling has no clock: it
# already stands still where the scroll position puts it.
FREEZE_JS = """(rest) => {
  for (const a of document.getAnimations()) {
    if (!(a.timeline instanceof DocumentTimeline)) continue;
    try {
      const end = a.effect && a.effect.getComputedTiming().endTime;
      if (Number.isFinite(end)) a.finish(); else if (rest) a.cancel(); else a.pause();
    } catch (e) { /* an animation that cannot be finished stays as it is */ }
  }
}"""


# ---- arguments -----------------------------------------------------------------

def is_loopback(host):
    host = (host or "").rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    # 0.0.0.0 is what many dev servers print; connecting to it reaches this machine.
    return address.is_loopback or address.is_unspecified


def is_outside(url):
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https", "ws", "wss") and not is_loopback(parsed.hostname)


def resolve_page(value, allow_external=False):
    """phone_check's target rules, plus: a URL must be loopback unless allowed."""
    # A browser reads "\\" as "/" and drops control characters, so the host it
    # would open could differ from the one checked here.
    if "://" in value and re.search(r"[\\\x00-\x20]", value):
        raise ValueError("URL holds a backslash, a space or a control character")
    target, url = phone.resolve_target(value)
    if target["kind"] == "url" and not allow_external and not is_loopback(urlparse(url).hostname):
        raise ValueError("only loopback URLs and local files are opened by default; "
                         "pass --allow-external for a site you may load")
    return target, url


def parse_viewports(text):
    chosen = {}
    for item in text.split(","):
        name = item.strip()
        match = re.fullmatch(r"(\d+)x(\d+)(:touch)?", name)
        if name in VIEWPORTS:
            chosen[name] = VIEWPORTS[name]
        elif match:
            width, height, touch = int(match[1]), int(match[2]), bool(match[3])
            if not all(phone.MIN_SIDE_PX <= side <= phone.MAX_SIDE_PX for side in (width, height)):
                raise ValueError(f"viewport sides must be between {phone.MIN_SIDE_PX} and {phone.MAX_SIDE_PX}")
            chosen[name.replace(":", "-")] = {
                "width": width, "height": height, "device_scale_factor": 2 if touch else 1,
                "mobile": touch, "touch": touch, "user_agent": phone.PHONE_USER_AGENT if touch and width < 600 else None}
        else:
            raise ValueError(f"unknown viewport {name!r}; use {', '.join(VIEWPORTS)}, WxH or WxH:touch")
    return chosen


def parse_modes(text):
    modes = list(dict.fromkeys(part.strip() for part in text.split(",")))
    if not modes or any(mode not in ("light", "dark") for mode in modes):
        raise ValueError("--modes takes light, dark or light,dark")
    return modes


def check_out(value):
    out = phone.safe_path(value)
    if os.path.lexists(out):
        raise ValueError("--out must be a new directory; refusing an existing path")
    if not out.parent.is_dir():
        raise ValueError("--out parent directory must already exist")
    return out


def add_common_arguments(cli):
    cli.add_argument("--out", required=True, help="new directory for the images and JSON")
    cli.add_argument("--wait-for", help="CSS selector that must be visible before anything is measured")
    cli.add_argument("--settle", type=int, default=500, help="ms to wait after load (default 500)")
    cli.add_argument("--allow-external", action="store_true",
                     help="accept a page URL that is not on this machine")
    cli.add_argument("--offline", action="store_true",
                     help="let no request leave this machine, and list the hosts it asked for")
    cli.add_argument("--browser", help="Chromium executable to use instead of the Playwright one")
    cli.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S,
                     help=f"seconds for the whole run (default {DEFAULT_TIMEOUT_S:g})")


def check_common(args):
    if not 0 < args.timeout <= MAX_TIMEOUT_S:
        raise ValueError(f"--timeout must be above 0 and at most {MAX_TIMEOUT_S:g}")
    if not 0 <= args.settle <= MAX_SETTLE_MS:
        raise ValueError(f"--settle must be between 0 and {MAX_SETTLE_MS}")
    phone.check_browser(args.browser)
    return check_out(args.out)


# ---- browser -------------------------------------------------------------------

class Events:
    """Console errors and failed requests of one page, each cause listed once."""

    def __init__(self, page, offline=False):
        self.offline, self.left_for = offline, None
        self.pending = {}
        self.console, self.failed, self.aborted = [], [], []
        self.expected = set()      # URLs a replay case answers on purpose
        self.blocked = Counter()   # hosts --offline refused
        self.external = Counter()
        page.on("console", self._on_console)
        page.on("pageerror", lambda e: self.console.append({"source": "pageerror", "text": str(e)[:300]}))
        page.on("request", self._on_request)
        page.on("requestfailed", self._on_failed)
        page.on("requestfinished", lambda request: self.pending.pop(request, None))
        page.on("response", self._on_response)

    def _on_console(self, message):
        if message.type == "error":
            self.console.append({"source": "console", "text": message.text[:300],
                                 "url": (message.location or {}).get("url", "")})

    def note_ice_server(self, url):
        host = urlparse("//" + url.partition(":")[2]).hostname
        if host and not is_loopback(host):
            self.external[host] += 1

    def _on_request(self, request):
        self.pending[request] = request.url
        if is_outside(request.url):
            self.external[urlparse(request.url).hostname] += 1

    def _on_failed(self, request):
        self.pending.pop(request, None)
        if self.offline and is_outside(request.url):
            self.blocked[urlparse(request.url).hostname] += 1
            return
        if request.url in self.expected:
            return
        reason = request.failure or "failed"
        entry = {"url": request.url[:300], "type": request.resource_type, "reason": reason}
        # The page or the browser cancels these itself: a prefetch, a replaced image, a paused video.
        (self.aborted if "ERR_ABORTED" in reason else self.failed).append(entry)

    def _on_response(self, response):
        if response.status >= 400 and response.url not in self.expected:
            self.failed.append({"url": response.url[:300], "type": response.request.resource_type,
                                "reason": f"HTTP {response.status}"})

    def console_errors(self):
        """Drop Chromium's own echo of a request that is already listed or was expected to fail."""
        def is_echo(entry):
            if not entry["text"].startswith("Failed to load resource"):
                return False
            if self.offline and "ERR_NAME_NOT_RESOLVED" in entry["text"]:
                return True   # the address named can be the local one that redirected
            url = entry.get("url", "")
            return (any(url[:300] == item["url"] for item in self.failed + self.aborted)
                    or url in self.expected)
        return [entry for entry in self.console if not is_echo(entry)]

    def waiting_for(self):
        """The requests that never ended, for a message about a time limit."""
        urls = [url[:120] for url in list(self.pending.values())]
        return f"; still waiting for {', '.join(urls[:3])}" + (f" and {len(urls) - 3} more" if len(urls) > 3 else "") \
            if urls else ""


class Session:
    """One Chromium with a blank `lab` page that decodes and lays out images."""

    def __init__(self, pw, args, playwright_error):
        self.args, self.error = args, playwright_error
        self.millis = int(min(args.timeout, 60) * 1000)
        self.events = None
        self.browser = phone.launch_chromium(pw, args.browser, self.millis, playwright_error,
                                             OFFLINE_ARGS if args.offline else ())
        self.lab = self.browser.new_context(device_scale_factor=1).new_page()
        self.lab.set_default_timeout(self.millis)

    @contextlib.contextmanager
    def open(self, target, url, viewport, mode="light", reduced=False, prepare=None):
        context = self.browser.new_context(
            **phone.context_options(viewport), color_scheme=mode, service_workers="block",
            reduced_motion="reduce" if reduced else "no-preference")
        try:
            if viewport["mobile"]:
                context.add_init_script(HOLD_ZOOM_JS)
            page = context.new_page()
            page.set_default_timeout(self.millis)
            self.cdp, self.viewport = context.new_cdp_session(page), viewport
            events = self.events = Events(page, self.args.offline)
            if not self.args.allow_external:
                self._keep_on_this_machine(context, page, events)
            if self.args.offline:
                context.expose_binding("__omhIceServer", lambda _source, url: events.note_ice_server(url))
                context.add_init_script(QUIET_WEBRTC_JS)
            if prepare:
                prepare(page, events)
            try:
                response = page.goto(url, wait_until="load", timeout=self.millis)
            except self.error as exc:
                self._check_left(events)
                raise RunError(f"navigation failed: {str(exc).splitlines()[0]}{events.waiting_for()}") from exc
            if response is not None and response.status >= 400:
                raise RunError(f"navigation failed: HTTP {response.status}")
            if self.args.wait_for:
                try:
                    page.locator(self.args.wait_for).first.wait_for(state="visible")
                except self.error as exc:
                    raise RunError(f"--wait-for never became visible: {self.args.wait_for}") from exc
            with contextlib.suppress(self.error):
                page.evaluate("() => Promise.race([document.fonts.ready.then(() => 1),"
                              " new Promise((r) => setTimeout(r, 5000))])")
            page.wait_for_timeout(self.args.settle)
            self._check_left(events)
            yield page, events
        finally:
            context.close()

    def view(self):
        """Where the window is: `zoom` is below 1 on a page laid out wider than the phone, `width` and
        `height` are what it shows in page px, `origin` is how far page x 0 is from the page's left end."""
        metrics = self.cdp.send("Page.getLayoutMetrics")
        seen, layout = metrics["cssVisualViewport"], metrics["cssLayoutViewport"]
        left, top = layout["pageX"] + seen["offsetX"], layout["pageY"] + seen["offsetY"]
        return {"zoom": seen["scale"], "width": seen["clientWidth"], "height": seen["clientHeight"],
                "left": left, "top": top, "origin": round(left - seen["pageX"], 2)}

    def capture(self, page, clip=None, css=False):
        """The window, or `clip` of it in page px; one image px per device px, or per CSS px of the screen."""
        view = self.view()
        area = clip or {"x": 0, "y": 0, "width": view["width"], "height": view["height"]}
        size = {"width": area["width"] * view["zoom"], "height": area["height"] * view["zoom"]}
        if abs(view["origin"]) < 1:
            return page.screenshot(clip={**area, **size} if clip else None, scale="css" if css else "device")
        # Playwright photographs the wrong part of a page that scrolls to the left. A capture ends by
        # restoring its own session's device, so this session has to hold the same one.
        self.cdp.send("Emulation.setDeviceMetricsOverride", {
            "width": self.viewport["width"], "height": self.viewport["height"],
            "deviceScaleFactor": self.viewport["device_scale_factor"], "mobile": self.viewport["mobile"]})
        shot = self.cdp.send("Page.captureScreenshot", {"format": "png", "clip": {
            "x": view["left"] + area["x"], "y": view["top"] + area["y"], **size,
            "scale": 1 / self.viewport["device_scale_factor"] if css else 1}})
        return base64.b64decode(shot["data"])

    @staticmethod
    def _check_left(events):
        if events.left_for:
            raise RunError(f"the page tried to go to {events.left_for}, which is not on this machine; "
                           "pass --allow-external to follow it")

    @staticmethod
    def _keep_on_this_machine(context, page, events):
        """Stop the page itself from navigating to another host, before that host is asked.

        A Playwright route does not see the later hops of a redirect; the
        browser's own interception does. Frames inside the page are its content.
        """
        cdp = context.new_cdp_session(page)
        main = cdp.send("Page.getFrameTree")["frameTree"]["frame"]["id"]

        def decide(event):
            url = event["request"]["url"]
            if event["frameId"] == main and is_outside(url):
                events.left_for = urlparse(url).hostname
                cdp.send("Fetch.failRequest", {"requestId": event["requestId"], "errorReason": "Aborted"})
            else:
                cdp.send("Fetch.continueRequest", {"requestId": event["requestId"]})
        cdp.on("Fetch.requestPaused", decide)
        cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "resourceType": "Document"}]})

    def render(self, body, width):
        """Lay out an HTML fragment and return it as one PNG."""
        self.lab.set_viewport_size({"width": width, "height": 100})
        self.lab.set_content("<!doctype html><meta charset=utf-8><style>" + SHEET_CSS + "</style>" + body)
        self.lab.evaluate("() => Promise.all(Array.from(document.images, (i) => i.decode().catch(() => 0)))")
        return self.lab.screenshot(full_page=True)


SHEET_CSS = """
*{box-sizing:border-box} body{margin:0;padding:20px;background:#d9dade;color:#111;
font:14px/1.4 system-ui,"Apple SD Gothic Neo","Noto Sans CJK KR","Malgun Gothic",sans-serif}
h1{font-size:18px;margin:0 0 14px} .row{display:flex;flex-wrap:wrap;gap:16px;margin:0 0 20px;align-items:flex-start}
figure{margin:0} figcaption{font-weight:600;margin:0 0 4px} img{display:block;border:1px solid #777;max-width:none}
.item{display:grid;grid-template-columns:44px 420px 1fr;gap:14px;background:#fff;padding:12px;margin:0 0 10px}
.item b{font-size:20px} .item code{font:12px/1.4 ui-monospace,monospace;overflow-wrap:anywhere}
.item img{max-width:620px;max-height:360px} .item .shots{display:flex;gap:10px;flex-wrap:wrap}
"""


def data_url(png):
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def figure(png, caption, height=None, width=None):
    size = f"height:{height}px" if height else f"width:{width}px" if width else ""
    return (f"<figure><figcaption>{html.escape(caption)}</figcaption>"
            f'<img src="{data_url(png)}" style="{size}"></figure>')


def png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("not a PNG image")
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run_tool(name, argv, parser, plan, work):
    """Parse, refuse with exit 2, run `work` under a whole-run limit, print its summary."""
    args = parser().parse_args(argv)
    try:
        planned = plan(args)
    except ValueError as exc:
        print(f"{name} refused: {exc}", file=sys.stderr)
        return 2

    session = None

    def give_up():
        waiting = session.events.waiting_for() if session and session.events else ""
        print(f"{name} could not run: exceeded --timeout {args.timeout:g}s for the whole run{waiting}", file=sys.stderr)
        sys.stderr.flush()
        os._exit(2)

    watchdog = threading.Timer(args.timeout, give_up)
    watchdog.daemon = True
    watchdog.start()
    try:
        playwright_error, sync_playwright = phone.load_playwright()
        try:
            with sync_playwright() as pw:
                session = Session(pw, args, playwright_error)
                try:
                    summary = work(session, args, planned)
                finally:
                    session.browser.close()
        except playwright_error as exc:
            waiting = session.events.waiting_for() if session and session.events else ""
            raise RunError(f"browser error: {str(exc).splitlines()[0]}{waiting}") from exc
        except OSError as exc:
            raise RunError(f"output could not be written: {exc}") from exc
    except RunError as exc:
        print(f"{name} could not run: {exc}", file=sys.stderr)
        return 2
    finally:
        watchdog.cancel()
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0
