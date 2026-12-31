(function () {
  if (typeof window === "undefined" || window.__OMH_PREVIEW_ACTIVE__) return;
  var cfg = typeof __OMH_CFG__ === "object" && __OMH_CFG__ ? __OMH_CFG__ : null;
  if (!cfg || typeof cfg.token !== "string" || !cfg.token) return;
  window.__OMH_PREVIEW_ACTIVE__ = true;

  var TOKEN = cfg.token;
  var TARGET_ORIGIN = String(cfg.targetOrigin || "");
  var PROXY_ORIGIN = String(cfg.proxyOrigin || window.location.origin || "");
  var OVERLAY_ATTR = "data-omh-preview-overlay";
  var pickerOn = false;
  var overlayBox = null;
  var overlayTip = null;
  var flashTimer = null;

  function post(type, payload) {
    if (!window.parent || window.parent === window) return;
    try {
      var msg = Object.assign({ type: type, token: TOKEN }, payload || {});
      window.parent.postMessage(msg, "*");
    } catch (_) {
      // Ignore postMessage failures when parent is closing.
    }
  }

  function logicalUrl(raw) {
    try {
      var u = new URL(raw || window.location.href, window.location.href);
      if (TARGET_ORIGIN && (u.origin === PROXY_ORIGIN || u.origin === window.location.origin)) {
        return TARGET_ORIGIN + u.pathname + u.search + u.hash;
      }
      return u.href;
    } catch (_) {
      return String(raw || window.location.href || "");
    }
  }

  function sanitizeUrl(raw) {
    try {
      var u = new URL(raw, window.location.href);
      var out = logicalUrl(u.href);
      var parsed = new URL(out);
      var sensitive = /(?:token|key|secret|pass|auth|signature|sig|cookie|session)/i;
      var changed = false;
      parsed.searchParams.forEach(function (_v, k) {
        if (sensitive.test(k)) {
          parsed.searchParams.set(k, "[REDACTED]");
          changed = true;
        }
      });
      return changed ? parsed.href : out;
    } catch (_) {
      return String(raw || "").slice(0, 240);
    }
  }

  function safeStr(val, limit) {
    var max = limit || 400;
    if (typeof val === "string") return val.slice(0, max);
    if (val instanceof Error) {
      return String(val.stack || val.message || val.name || "Error").slice(0, max);
    }
    try {
      if (val && typeof val === "object") {
        return JSON.stringify(val).slice(0, max);
      }
      return String(val).slice(0, max);
    } catch (_) {
      return Object.prototype.toString.call(val).slice(0, max);
    }
  }

  function reportNav() {
    post("omh:nav", {
      url: logicalUrl(window.location.href),
      path: (window.location.pathname || "/") + (window.location.search || "") + (window.location.hash || ""),
      title: String(document.title || "").slice(0, 140),
      width: window.innerWidth || 0,
      height: window.innerHeight || 0,
    });
  }

  // Track SPA history transitions cleanly.
  ["pushState", "replaceState"].forEach(function (fn) {
    var orig = window.history && window.history[fn];
    if (typeof orig !== "function") return;
    window.history[fn] = function () {
      var res = orig.apply(this, arguments);
      setTimeout(reportNav, 0);
      return res;
    };
  });
  window.addEventListener("popstate", reportNav);
  window.addEventListener("hashchange", reportNav);
  window.addEventListener("load", reportNav);
  if (document.readyState === "complete" || document.readyState === "interactive") {
    setTimeout(reportNav, 0);
  }

  // Hook console and uncaught runtime errors without disrupting page code.
  ["error", "warn", "log"].forEach(function (level) {
    var orig = console[level];
    if (typeof orig !== "function") return;
    console[level] = function () {
      try {
        var parts = [];
        for (var i = 0; i < arguments.length && i < 8; i++) {
          parts.push(safeStr(arguments[i], 300));
        }
        post("omh:console", {
          level: level,
          text: parts.join(" ").slice(0, 600),
          source: "",
          line: 0,
          ts: Date.now(),
        });
      } catch (_) { /* ignore */ }
      return orig.apply(this, arguments);
    };
  });

  window.addEventListener("error", function (ev) {
    post("omh:console", {
      level: "error",
      text: safeStr(ev.error || ev.message || "Uncaught error", 600),
      source: sanitizeUrl(ev.filename || ""),
      line: Number(ev.lineno) || 0,
      ts: Date.now(),
    });
  });

  window.addEventListener("unhandledrejection", function (ev) {
    post("omh:console", {
      level: "error",
      text: "Unhandled rejection: " + safeStr(ev.reason, 550),
      source: "",
      line: 0,
      ts: Date.now(),
    });
  });

  // Hook fetch and XMLHttpRequest to observe status codes & latency (never bodies/headers).
  if (typeof window.fetch === "function") {
    var origFetch = window.fetch;
    window.fetch = function (input, init) {
      var method = String((init && init.method) || (input && typeof input === "object" && input.method) || "GET").toUpperCase();
      var reqUrl = typeof input === "string" ? input : (input && input.url) || "";
      var started = Date.now();
      return origFetch.apply(this, arguments).then(
        function (res) {
          post("omh:network", {
            method: method,
            url: sanitizeUrl(reqUrl),
            status: res.status || 0,
            ok: !!res.ok,
            durationMs: Math.max(0, Date.now() - started),
            error: res.ok ? "" : String(res.statusText || "HTTP " + res.status).slice(0, 120),
            ts: Date.now(),
          });
          return res;
        },
        function (err) {
          post("omh:network", {
            method: method,
            url: sanitizeUrl(reqUrl),
            status: 0,
            ok: false,
            durationMs: Math.max(0, Date.now() - started),
            error: safeStr(err && err.message ? err.message : err, 160),
            ts: Date.now(),
          });
          throw err;
        }
      );
    };
  }

  if (typeof window.XMLHttpRequest === "function") {
    var xhrOpen = XMLHttpRequest.prototype.open;
    var xhrSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (method, url) {
      this.__omhReq = { method: String(method || "GET").toUpperCase(), url: String(url || "") };
      return xhrOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function () {
      var meta = this.__omhReq;
      if (meta) {
        var started = Date.now();
        var done = false;
        var emit = function (status, err) {
          if (done) return;
          done = true;
          var ok = status >= 200 && status < 400;
          post("omh:network", {
            method: meta.method,
            url: sanitizeUrl(meta.url),
            status: status,
            ok: ok,
            durationMs: Math.max(0, Date.now() - started),
            error: ok ? "" : String(err || ("HTTP " + status)).slice(0, 120),
            ts: Date.now(),
          });
        };
        this.addEventListener("load", function () { emit(this.status || 0, this.statusText); });
        this.addEventListener("error", function () { emit(0, "Network error"); });
        this.addEventListener("timeout", function () { emit(0, "Request timeout"); });
      }
      return xhrSend.apply(this, arguments);
    };
  }

  function cssEscape(value) {
    if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
      return CSS.escape(value);
    }
    return String(value).replace(/([^\w-])/g, "\\$1");
  }

  function selectorFor(el) {
    if (!el || el.nodeType !== 1) return "";
    if (el.id) {
      var byId = "#" + cssEscape(el.id);
      try {
        if (document.querySelectorAll(byId).length === 1) return byId;
      } catch (_) { /* continue */ }
    }
    var parts = [];
    var cur = el;
    var guard = 0;
    while (cur && cur.nodeType === 1 && cur !== document.documentElement && guard < 6) {
      guard++;
      var seg = cur.tagName.toLowerCase();
      if (cur.id) {
        parts.unshift("#" + cssEscape(cur.id));
        break;
      }
      var cls = typeof cur.className === "string"
        ? cur.className.trim().split(/\s+/).filter(Boolean).slice(0, 2)
        : [];
      if (cls.length) seg += "." + cls.map(cssEscape).join(".");
      var parent = cur.parentElement;
      if (parent) {
        var siblings = Array.prototype.filter.call(parent.children, function (c) {
          return c.tagName === cur.tagName;
        });
        if (siblings.length > 1) {
          seg += ":nth-of-type(" + (siblings.indexOf(cur) + 1) + ")";
        }
      }
      parts.unshift(seg);
      var candidate = parts.join(" > ");
      try {
        if (document.querySelectorAll(candidate).length === 1) return candidate;
      } catch (_) { /* continue */ }
      cur = parent;
    }
    return parts.join(" > ") || el.tagName.toLowerCase();
  }

  function isOverlay(el) {
    return !!(el && el.closest && el.closest("[" + OVERLAY_ATTR + "]"));
  }

  function isVisible(el) {
    if (!el || el.nodeType !== 1 || isOverlay(el)) return false;
    var rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    var st = window.getComputedStyle(el);
    return st.display !== "none" && st.visibility !== "hidden" && st.opacity !== "0";
  }

  function describeElement(el) {
    var rect = el.getBoundingClientRect();
    var st = window.getComputedStyle(el);
    var classes = typeof el.className === "string"
      ? el.className.trim().split(/\s+/).filter(Boolean).slice(0, 8)
      : [];
    var isPass = el.tagName === "INPUT" && String(el.type || "").toLowerCase() === "password";
    var rawText = isPass ? "" : String(el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
    var html = isPass ? "<input type=\"password\">" : String(el.outerHTML || "").replace(/\s+/g, " ").slice(0, 600);
    return {
      selector: selectorFor(el),
      tag: el.tagName.toLowerCase(),
      id: String(el.id || "").slice(0, 80),
      classes: classes,
      role: String(el.getAttribute("role") || "").slice(0, 40),
      ariaLabel: String(el.getAttribute("aria-label") || "").slice(0, 120),
      text: rawText.slice(0, 200),
      rect: {
        x: Math.round(rect.left),
        y: Math.round(rect.top),
        width: Math.round(rect.width),
        height: Math.round(rect.height),
      },
      styles: {
        display: st.display,
        color: st.color,
        backgroundColor: st.backgroundColor,
        fontSize: st.fontSize,
        fontFamily: String(st.fontFamily || "").slice(0, 80),
        padding: st.padding,
        margin: st.margin,
        borderRadius: st.borderRadius,
      },
      html: html,
      url: logicalUrl(window.location.href),
      viewport: { width: window.innerWidth || 0, height: window.innerHeight || 0 },
    };
  }

  function ensureOverlay() {
    if (!overlayBox) {
      overlayBox = document.createElement("div");
      overlayBox.setAttribute(OVERLAY_ATTR, "1");
      overlayBox.style.cssText =
        "position:fixed;pointer-events:none;z-index:2147483646;border:2px solid #f472b6;" +
        "background:rgba(244,114,182,0.14);border-radius:3px;box-sizing:border-box;display:none;";
      document.documentElement.appendChild(overlayBox);
    }
    if (!overlayTip) {
      overlayTip = document.createElement("div");
      overlayTip.setAttribute(OVERLAY_ATTR, "1");
      overlayTip.style.cssText =
        "position:fixed;pointer-events:none;z-index:2147483647;background:#14151a;color:#f4f4f6;" +
        "border:1px solid rgba(244,114,182,0.65);border-radius:4px;padding:2px 7px;" +
        "font:600 11px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:nowrap;" +
        "box-shadow:0 4px 12px rgba(0,0,0,0.4);display:none;";
      document.documentElement.appendChild(overlayTip);
    }
  }

  function hideOverlay() {
    if (overlayBox) overlayBox.style.display = "none";
    if (overlayTip) overlayTip.style.display = "none";
  }

  function paintOverlay(el) {
    if (!el || !isVisible(el)) {
      hideOverlay();
      return;
    }
    ensureOverlay();
    var r = el.getBoundingClientRect();
    overlayBox.style.display = "block";
    overlayBox.style.left = r.left + "px";
    overlayBox.style.top = r.top + "px";
    overlayBox.style.width = r.width + "px";
    overlayBox.style.height = r.height + "px";
    var cls = typeof el.className === "string" && el.className.trim()
      ? "." + el.className.trim().split(/\s+/).slice(0, 2).join(".")
      : "";
    var label = el.tagName.toLowerCase() + (el.id ? "#" + el.id : cls) +
      " · " + Math.round(r.width) + "×" + Math.round(r.height);
    overlayTip.textContent = label.slice(0, 80);
    overlayTip.style.display = "block";
    var tipTop = r.top >= 26 ? r.top - 24 : Math.min(window.innerHeight - 24, r.bottom + 4);
    overlayTip.style.left = Math.max(4, Math.min(window.innerWidth - 200, r.left)) + "px";
    overlayTip.style.top = Math.max(4, tipTop) + "px";
  }

  function onPickerMove(ev) {
    if (!pickerOn) return;
    var el = document.elementFromPoint(ev.clientX, ev.clientY);
    if (el && !isOverlay(el)) paintOverlay(el);
  }

  function onPickerClick(ev) {
    if (!pickerOn) return;
    ev.preventDefault();
    ev.stopPropagation();
    ev.stopImmediatePropagation();
    var el = document.elementFromPoint(ev.clientX, ev.clientY);
    setPicker(false);
    if (el && !isOverlay(el)) {
      post("omh:picked", { element: describeElement(el) });
    }
  }

  function onPickerKey(ev) {
    if (!pickerOn) return;
    if (ev.key === "Escape") {
      ev.preventDefault();
      setPicker(false);
      post("omh:pickerState", { enabled: false });
    }
  }

  function setPicker(enabled) {
    pickerOn = !!enabled;
    if (pickerOn) {
      document.addEventListener("mousemove", onPickerMove, true);
      document.addEventListener("click", onPickerClick, true);
      document.addEventListener("keydown", onPickerKey, true);
      if (document.documentElement) document.documentElement.style.cursor = "crosshair";
    } else {
      document.removeEventListener("mousemove", onPickerMove, true);
      document.removeEventListener("click", onPickerClick, true);
      document.removeEventListener("keydown", onPickerKey, true);
      if (document.documentElement) document.documentElement.style.cursor = "";
      hideOverlay();
    }
  }

  function collectSnapshot() {
    var nodes = document.querySelectorAll(
      "a[href],button,input,textarea,select,[role=button],[role=link],[role=tab],[contenteditable=true]"
    );
    var items = [];
    for (var i = 0; i < nodes.length && items.length < 60; i++) {
      var el = nodes[i];
      if (!isVisible(el)) continue;
      var tag = el.tagName.toLowerCase();
      var type = tag === "input" ? String(el.type || "text").toLowerCase() : "";
      var isPass = tag === "input" && type === "password";
      var label = String(
        el.getAttribute("aria-label") ||
        el.getAttribute("placeholder") ||
        el.innerText ||
        el.textContent ||
        el.getAttribute("name") ||
        el.id ||
        ""
      ).replace(/\s+/g, " ").trim().slice(0, 80);
      var value = isPass
        ? (el.value ? "••••" : "")
        : (tag === "input" || tag === "textarea" || tag === "select")
          ? String(el.value || "").slice(0, 120)
          : "";
      var rect = el.getBoundingClientRect();
      items.push({
        index: items.length + 1,
        selector: selectorFor(el),
        tag: tag,
        type: type,
        label: label,
        value: value,
        disabled: !!el.disabled,
        rect: { x: Math.round(rect.left), y: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) },
      });
    }
    var headings = [];
    var hNodes = document.querySelectorAll("h1,h2,h3");
    for (var h = 0; h < hNodes.length && headings.length < 15; h++) {
      if (!isVisible(hNodes[h])) continue;
      var text = String(hNodes[h].innerText || hNodes[h].textContent || "").replace(/\s+/g, " ").trim().slice(0, 100);
      if (text) headings.push(hNodes[h].tagName.toLowerCase() + ": " + text);
    }
    return {
      url: logicalUrl(window.location.href),
      title: String(document.title || "").slice(0, 140),
      viewport: { width: window.innerWidth || 0, height: window.innerHeight || 0 },
      scroll: { x: Math.round(window.scrollX || 0), y: Math.round(window.scrollY || 0) },
      headings: headings,
      elements: items,
    };
  }

  function setNativeValue(el, value) {
    var proto = el instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : el instanceof HTMLSelectElement
        ? HTMLSelectElement.prototype
        : HTMLInputElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && typeof desc.set === "function") {
      desc.set.call(el, value);
    } else {
      el.value = value;
    }
  }

  function runDomAction(cmd) {
    var action = String(cmd.action || "");
    var selector = String(cmd.selector || "").trim();
    var reqId = cmd.reqId || "";
    try {
      if (action === "scroll") {
        if (selector) {
          var target = document.querySelector(selector);
          if (!target) return post("omh:actionResult", { reqId: reqId, ok: false, action: action, selector: selector, detail: "Element not found." });
          target.scrollIntoView({ behavior: "smooth", block: "center" });
          return post("omh:actionResult", { reqId: reqId, ok: true, action: action, selector: selector, detail: "Scrolled element into view." });
        }
        var dir = String(cmd.direction || "down");
        if (dir === "top") window.scrollTo(0, 0);
        else if (dir === "bottom") window.scrollTo(0, document.documentElement.scrollHeight || 0);
        else if (dir === "up") window.scrollBy(0, -Math.round((window.innerHeight || 600) * 0.7));
        else window.scrollBy(0, Math.round((window.innerHeight || 600) * 0.7));
        return post("omh:actionResult", {
          reqId: reqId,
          ok: true,
          action: action,
          selector: dir,
          detail: "Scrolled to (" + Math.round(window.scrollX) + ", " + Math.round(window.scrollY) + ").",
        });
      }
      if (!selector) {
        return post("omh:actionResult", { reqId: reqId, ok: false, action: action, selector: "", detail: "Enter a CSS selector." });
      }
      if (action === "query") {
        var found = document.querySelectorAll(selector);
        var list = [];
        for (var i = 0; i < found.length && list.length < 20; i++) {
          var n = found[i];
          if (isOverlay(n)) continue;
          list.push({
            selector: selectorFor(n),
            tag: n.tagName.toLowerCase(),
            text: String(n.innerText || n.textContent || "").replace(/\s+/g, " ").trim().slice(0, 100),
            visible: isVisible(n),
          });
        }
        return post("omh:actionResult", {
          reqId: reqId,
          ok: true,
          action: action,
          selector: selector,
          detail: found.length + " match" + (found.length === 1 ? "" : "es"),
          matches: list,
        });
      }
      var el = document.querySelector(selector);
      if (!el || isOverlay(el)) {
        return post("omh:actionResult", { reqId: reqId, ok: false, action: action, selector: selector, detail: "Element not found." });
      }
      if (action === "highlight") {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        paintOverlay(el);
        clearTimeout(flashTimer);
        flashTimer = setTimeout(function () { if (!pickerOn) hideOverlay(); }, 1800);
        return post("omh:actionResult", { reqId: reqId, ok: true, action: action, selector: selector, detail: "Highlighted <" + el.tagName.toLowerCase() + ">." });
      }
      if (action === "click") {
        el.scrollIntoView({ behavior: "instant", block: "center" });
        if (typeof el.focus === "function") el.focus();
        el.click();
        setTimeout(reportNav, 50);
        return post("omh:actionResult", {
          reqId: reqId,
          ok: true,
          action: action,
          selector: selector,
          detail: "Clicked <" + el.tagName.toLowerCase() + "> " + String(el.innerText || el.textContent || "").trim().slice(0, 60),
        });
      }
      if (action === "fill") {
        var val = String(cmd.value ?? "");
        var isPass = el.tagName === "INPUT" && String(el.type || "").toLowerCase() === "password";
        el.scrollIntoView({ behavior: "instant", block: "center" });
        if (typeof el.focus === "function") el.focus();
        if (el.isContentEditable) {
          el.textContent = val;
        } else if ("value" in el) {
          setNativeValue(el, val);
        } else {
          return post("omh:actionResult", { reqId: reqId, ok: false, action: action, selector: selector, detail: "Element is not editable." });
        }
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        return post("omh:actionResult", {
          reqId: reqId,
          ok: true,
          action: action,
          selector: selector,
          detail: "Filled <" + el.tagName.toLowerCase() + "> with " + (isPass ? "[password]" : JSON.stringify(val.slice(0, 60))),
        });
      }
      return post("omh:actionResult", { reqId: reqId, ok: false, action: action, selector: selector, detail: "Unsupported action." });
    } catch (err) {
      return post("omh:actionResult", { reqId: reqId, ok: false, action: action, selector: selector, detail: safeStr(err, 200) });
    }
  }

  window.addEventListener("message", function (ev) {
    if (ev.source !== window.parent) return;
    var data = ev.data;
    if (!data || typeof data !== "object" || data.token !== TOKEN) return;
    if (data.type === "omh:picker") {
      setPicker(!!data.enabled);
      post("omh:pickerState", { enabled: pickerOn });
    } else if (data.type === "omh:navCmd") {
      if (data.cmd === "back") window.history.back();
      else if (data.cmd === "forward") window.history.forward();
      else if (data.cmd === "reload") window.location.reload();
    } else if (data.type === "omh:snapshot") {
      post("omh:snapshotResult", { reqId: data.reqId || "", snapshot: collectSnapshot() });
    } else if (data.type === "omh:domAction") {
      runDomAction(data);
    }
  });
})();
