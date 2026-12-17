/* Static locale URLs are canonical; no OS detection, storage redirect or fetch. */
(function () {
  "use strict";
  var paths = ["/", "/guide/", "/desktop/", "/features/", "/faq/", "/docs/memory/", "/docs/skill-router/", "/docs/plugin/", "/docs/tui/", "/docs/dag-ulw/"];
  function normalize(value) {
    value = String(value || "").toLowerCase();
    if (value === "zh-hans") value = "zh";
    return ["en", "ko", "ja", "zh"].indexOf(value) < 0 ? null : value;
  }
  function resolve(href) {
    var url = new URL(href);
    var prefix = /^\/(ko|ja|zh)(?=\/)/.exec(url.pathname);
    var lang = prefix ? prefix[1] : "en";
    var page = prefix ? url.pathname.slice(prefix[0].length) : url.pathname;
    var supported = paths.indexOf(page) >= 0;
    var explicit = normalize(url.searchParams.get("lang"));
    var destination = null;
    if (supported && explicit) {
      url.pathname = (explicit === "en" ? "" : "/" + explicit) + page;
      url.searchParams.delete("lang");
      destination = url.href;
    }
    return { lang: supported ? lang : "en", page: page, supported: supported, destination: destination };
  }
  var current = resolve(window.location.href);
  window.OMH_LOCALE = { resolve: resolve, current: current };
  if (current.destination && current.destination !== window.location.href) {
    window.location.replace(current.destination);
    return;
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-locale-picker]").forEach(function (root) {
      var button = root.querySelector("button");
      var menu = root.querySelector("ul");
      var links = Array.prototype.slice.call(menu.querySelectorAll("a"));
      var bases = links.map(function (link) { return link.getAttribute("href"); });
      function syncLinks() {
        var suffix = new URL(window.location.href);
        suffix.searchParams.delete("lang");
        links.forEach(function (link, i) {
          link.href = bases[i] + suffix.search + suffix.hash;
        });
      }
      syncLinks();
      window.addEventListener("hashchange", syncLinks);
      function close() { menu.hidden = true; button.setAttribute("aria-expanded", "false"); }
      function open(last) {
        menu.hidden = false;
        button.setAttribute("aria-expanded", "true");
        (last ? links[links.length - 1] : root.querySelector('[aria-current="page"]') || links[0]).focus();
      }
      button.hidden = false;
      close();
      button.addEventListener("click", function () { if (menu.hidden) open(false); else close(); });
      button.addEventListener("keydown", function (event) {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); event.stopPropagation(); open(event.key === "ArrowUp"); }
      });
      root.addEventListener("keydown", function (event) {
        if (event.key === "Escape") { event.preventDefault(); close(); button.focus(); return; }
        if (menu.hidden || links.indexOf(document.activeElement) < 0) return;
        var index = links.indexOf(document.activeElement);
        if (event.key === "ArrowDown") index = (index + 1) % links.length;
        else if (event.key === "ArrowUp") index = (index + links.length - 1) % links.length;
        else if (event.key === "Home") index = 0;
        else if (event.key === "End") index = links.length - 1;
        else return;
        event.preventDefault(); links[index].focus();
      });
      document.addEventListener("click", function (event) { if (!root.contains(event.target)) close(); });
      root.addEventListener("focusout", function (event) { if (!root.contains(event.relatedTarget)) close(); });
    });
  });
})();
