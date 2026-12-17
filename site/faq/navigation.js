// All links and answers remain available without scripting.
(function () {
  "use strict";
  const toc = document.querySelector(".faq-page__toc");
  const toggle = toc.querySelector("button");
  const topics = document.getElementById("faq-topics");
  const links = Array.from(topics.querySelectorAll("a"));
  const compact = window.matchMedia("(max-width: 900px)");

  function expand(open) {
    topics.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
  }
  function resize() {
    toggle.hidden = !compact.matches;
    expand(!compact.matches);
  }
  function active() {
    links.forEach(function (link) {
      if (link.hash === window.location.hash) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
    // Keep the current question in view without moving the answer pane.
    const current = topics.querySelector("[aria-current]");
    if (compact.matches || !current) return;
    const item = current.getBoundingClientRect();
    const bounds = toc.getBoundingClientRect();
    if (item.top < bounds.top + 48) toc.scrollTop += item.top - bounds.top - 48;
    else if (item.bottom > bounds.bottom - 48) toc.scrollTop += item.bottom - bounds.bottom + 48;
  }
  toggle.addEventListener("click", function () { expand(topics.hidden); });
  toc.addEventListener("click", function (event) {
    if (compact.matches && event.target.closest("a") && !event.metaKey && !event.ctrlKey) expand(false);
  });
  toc.addEventListener("keydown", function (event) {
    if (compact.matches && event.key === "Escape" && !topics.hidden) {
      expand(false);
      toggle.focus();
    }
  });
  window.addEventListener("hashchange", active);
  compact.addEventListener("change", function () { resize(); active(); });
  resize();
  active();
})();
