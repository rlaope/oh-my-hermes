/* Home page only: header tint, theme fan, download buttons, install tabs, films and snow. Words stay in the HTML. */
(function () {
  "use strict";
  const $ = (s, el) => (el || document).querySelector(s), $$ = (s, el) => [...(el || document).querySelectorAll(s)];
  const still = matchMedia("(prefers-reduced-motion: reduce)");

  /* ---- header: the colour of the section behind it, an underline for the product */
  const head = $("#head");
  const sectionStart = (parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 84) + 1;
  const PARTS = [["#omher", "her", "#ec8fba", "#2a0f2c"], ["#products", "", "#170c1c", "#ffd3e8"], ["#faces", "her", "#170c1c", "#ffd3e8"],
    ["#desktop", "desk", "", "#fbeaff"], ["#omh", "omh", "#e6bdf2", "#2a0f2c"], ["#workflows", "omh", "#f4c9ee", "#2a0f2c"], ["#skills", "omh", "#2a0f2c", "#e6bdf2"],
    ["#install", "omh", "#e6bdf2", "#2a0f2c"], ["#mobile", "mob", "#f4c9ee", "#2a0f2c"], ["#community", "", "#ec8fba", "#2a0f2c"], [".foot", "", "#170c1c", "#ffd3e8"]]
    .map(p => [$(p[0]), ...p.slice(1)]);
  const SKY = [[0, 23, 12, 28], [.3, 42, 15, 44], [.72, 92, 44, 99], [.88, 168, 107, 171], [1, 230, 189, 242]];
  function tint() {
    let part = PARTS[0];
    for (const p of PARTS) if (p[0].getBoundingClientRect().top <= sectionStart) part = p;
    let [el, product, back, text] = part;
    if (product === "desk") {
      const r = el.getBoundingClientRect(), v = Math.min(1, Math.max(0, (36 - r.top) / r.height));
      // Mid purple reads badly with light and with dark text, so the header steps over it.
      const u = v <= .84 ? Math.min(v, .74) : Math.max(v, .95);
      let i = 0; while (i < 3 && u > SKY[i + 1][0]) i++;
      const f = (u - SKY[i][0]) / (SKY[i + 1][0] - SKY[i][0]);
      back = "rgb(" + [1, 2, 3].map(n => Math.round(SKY[i][n] + (SKY[i + 1][n] - SKY[i][n]) * f)) + ")";
      if (u > .84) text = "#2a0f2c";
    }
    head.style.setProperty("--hb", back); head.style.setProperty("--hc", text);
    head.style.transitionDuration = product === "desk" ? "0s" : "";
    $$(".prod a", head).forEach(a => a.dataset.p === product ? a.setAttribute("aria-current", "true") : a.removeAttribute("aria-current"));
  }
  let queued = false;
  addEventListener("scroll", () => { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; tint(); }); } }, { passive: true });
  tint();

  /* ---- Download menu */
  const menu = $("#dl");
  addEventListener("click", e => { if (menu.open && (!menu.contains(e.target) || e.target.closest(".dl__m a"))) menu.open = false; });
  addEventListener("keydown", e => { if (e.key === "Escape" && menu.open) { menu.open = false; $("summary", menu).focus(); } });

  /* ---- downloads: newest omher release from the GitHub API, the visitor's system first, the releases page when the
     API fails. The Mac button copies the curl line instead: a dmg from a browser meets Gatekeeper, curl does not. */
  const row = $("[data-dl]"), main = $("[data-dl-main]"), btn = k => $('[data-dl-k="' + k + '"]', row);
  const uad = navigator.userAgentData, ua = navigator.userAgent, plat = (uad && uad.platform) || navigator.platform || "";
  let os = /win/i.test(plat) || /Windows/.test(ua) ? "win-exe" : /mac/i.test(plat) || /Macintosh/.test(ua) ? "mac" : /linux/i.test(plat) || /Linux|X11/.test(ua) ? "linux" : "";
  if (/iPhone|iPad|Android|Mobi/.test(ua) || (uad && uad.mobile) || (os === "mac" && navigator.maxTouchPoints > 1)) os = "";
  // Keep all Desktop architectures visible. Only omher uses release discovery below.
  if (os) $('[data-desk-os="' + os + '"]')?.classList.add("recommended");
  $$(".b", row).forEach(b => b.classList.remove("main"));
  if (os) { btn(os).classList.add("main"); row.prepend(btn(os)); }
  // A phone cannot run the Mac command: no system is the main one there, and Mac leads to the download page.
  else btn("mac").removeAttribute("data-mac-install");
  const syncMain = () => { if (os) { main.href = btn(os).getAttribute("href"); main.toggleAttribute("data-mac-install", os === "mac"); } };
  syncMain();
  const MAC = "curl -fsSL https://omher.app/omher | sh", dlg = $("[data-macdlg]"), state = $("[data-macdlg-state]");
  let back = null; // where the keyboard goes when the window closes: a menu that opened it has closed by then
  dlg.addEventListener("close", () => { if (back) back.focus(); });
  const put = () => (navigator.clipboard ? navigator.clipboard.writeText(MAC) : Promise.reject()).then(() => true, () => false);
  const mark = ok => { state.style.visibility = ok ? "visible" : "hidden"; };
  document.addEventListener("click", e => {
    const opener = e.target.closest("[data-mac-install]");
    if (!opener) return;
    e.preventDefault();
    back = opener.closest("#dl") ? $("summary", menu) : opener;
    if (!dlg.open) dlg.showModal();
    put().then(mark);
  });
  $("[data-macdlg-copy]").addEventListener("click", () => put().then(mark));
  $("[data-macdlg-close]").addEventListener("click", () => dlg.close());
  dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });
  const REL = "https://github.com/rlaope/oh-my-hermes/releases?q=omher";
  const key = t => { const m = /^omher-v(\d+)\.(\d+)\.(\d+)(-.+)?$/.exec(t) || []; return [+m[1] || 0, +m[2] || 0, +m[3] || 0, m[4] ? 0 : 1]; };
  const newer = (a, b) => { const x = key(a), y = key(b); for (let i = 0; i < 4; i++) if (x[i] !== y[i]) return x[i] > y[i]; return false; };
  fetch("https://api.github.com/repos/rlaope/oh-my-hermes/releases?per_page=100", { headers: { Accept: "application/vnd.github+json" } })
    .then(r => r.ok ? r.json() : null)
    .then(list => {
      const rel = (Array.isArray(list) ? list : []).filter(r => !r.draft && /^omher-v\d/.test(r.tag_name || "")).reduce((m, r) => !m || newer(r.tag_name, m.tag_name) ? r : m, null);
      if (!rel) return;
      const v = rel.tag_name.slice(7), file = { "win-exe": `omher-${v}-windows-x64-setup.exe`, "linux": `omher-${v}-linux-x64.AppImage` };
      for (const k in file) { const a = (rel.assets || []).find(x => x.name === file[k]); btn(k).href = a ? a.browser_download_url : (rel.html_url || REL); }
      row.dataset.version = v; syncMain();
    }).catch(() => {});

  /* ---- install tabs */
  const inst = $("#install [data-inst]"), tabs = $$("[role=tab]", inst);
  function pick(tab, focus) {
    tabs.forEach(t => { const on = t === tab; t.setAttribute("aria-selected", on); t.tabIndex = on ? 0 : -1; });
    $$("code[data-k]", inst).forEach(c => { c.hidden = c.dataset.k !== tab.dataset.k; });
    if (focus) tab.focus();
  }
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => pick(t));
    t.addEventListener("keydown", e => {
      const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (to !== undefined) { e.preventDefault(); pick(tabs[(to + tabs.length) % tabs.length], true); }
    });
  });
  if (os === "win-exe") pick(tabs.find(t => t.dataset.k === "ps1"));

  /* ---- themes */
  const pics = $$("[data-theme-pic]"), names = $$("[data-theme-name]"), n = names.length; let cur = 0;
  function show(i) {
    cur = i; const small = innerWidth <= 900;
    $("#tc").textContent = names[i].textContent;
    names.forEach((b, k) => b.setAttribute("aria-pressed", k === i));
    pics.forEach((w, k) => {
      let d = k - i; if (d > n / 2) d -= n; if (d < -n / 2) d += n;
      const a = Math.abs(d);
      w.style.zIndex = 9 - a; w.style.opacity = a > 2 ? 0 : 1; w.style.pointerEvents = a > 2 ? "none" : "";
      w.style.transform = d ? `translateX(${Math.sign(d) * (small ? 30 : 310 + (a - 1) * 170)}px) translateZ(${-260 * a}px) rotateY(${-Math.sign(d) * 34}deg)` : "none";
    });
  }
  names.forEach((b, i) => b.addEventListener("click", () => show(i)));
  pics.forEach((w, i) => w.addEventListener("click", () => show(i)));
  show(0);

  /* ---- the names of the skills, on three tapes */
  $$(".tape").forEach((tape, r) => { SKILLS.filter((_, i) => i % 3 === r).slice(0, 26).forEach(s => { const e = document.createElement("span"); e.textContent = s; tape.append(e); }); });

  /* ---- films: play only while on screen; a still picture under reduced motion */
  const again = $("[data-film-again]"), first = $("#omher [data-film]").cloneNode(true);
  first.removeAttribute("autoplay"); first.preload = "none"; again.append(first);
  $$("[data-film]").forEach(v => {
    let seen = false;
    const sync = () => { if (seen && !document.hidden && !still.matches) { const p = v.play(); if (p) p.catch(() => {}); } else v.pause(); };
    if (still.matches) v.removeAttribute("autoplay");
    new IntersectionObserver(es => { seen = es[0].isIntersecting; sync(); }, { threshold: .05 }).observe(v);
    document.addEventListener("visibilitychange", sync); still.addEventListener("change", sync);
  });

  /* ---- snow over OMH Desktop */
  const c = $("#snow"), x = c.getContext("2d"); let flakes = [], on = false;
  function size() {
    c.width = c.offsetWidth; c.height = c.offsetHeight;
    flakes = Array.from({ length: Math.min(190, c.width / 7) }, (_, i) => ({ x: (i * 137.5) % c.width, y: (i * 271.3) % c.height, r: 1 + (i % 5) * .8, v: .25 + (i % 7) * .09 }));
  }
  function snow() {
    x.clearRect(0, 0, c.width, c.height); x.fillStyle = "#fff";
    for (const f of flakes) {
      if (!still.matches) { f.y += f.v; f.x += Math.sin(f.y / 60) * .25; if (f.y > c.height) f.y = -6; }
      x.globalAlpha = .25 + f.r / 8; x.beginPath(); x.arc(f.x, f.y, f.r, 0, 7); x.fill();
    }
    if (on && !still.matches) requestAnimationFrame(snow);
  }
  size(); snow();
  new IntersectionObserver(es => { const v = es[0].isIntersecting; if (v && !on) { on = true; snow(); } else on = v; }).observe(c);
  let width = innerWidth;
  addEventListener("resize", () => { tint(); if (innerWidth !== width) { width = innerWidth; size(); if (!on || still.matches) snow(); show(cur); } });
})();
