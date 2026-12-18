import { createElement, useEffect, useRef } from "react";
import { COMPOSER_AREAS, THEMES_AREA, useTheme } from "@hermes/plugin-sdk";

const stars = {
  background: "#07071a", foreground: "#f2f2f2", card: "#131325", cardForeground: "#f2f2f2",
  muted: "#1c1c2a", mutedForeground: "#adaec4", popover: "#0d0d1e", popoverForeground: "#f2f2f2",
  primary: "#8585ff", primaryForeground: "#09091a", secondary: "#202032", secondaryForeground: "#f2f2f2",
  accent: "#262642", accentForeground: "#f2f2f2", border: "#303049", input: "#464662", ring: "#8585ff",
  destructive: "#f0949e", destructiveForeground: "#0e0e10", sidebarBackground: "#0a0a1a",
  sidebarBorder: "#1b1b34", userBubble: "#191931", userBubbleBorder: "#2d2d4a",
};
const sea = {
  ...stars, background: "#060f24", sidebarBackground: "#081429", card: "#10213e",
  popover: "#0d1c36", primary: "#92c5ff", ring: "#92c5ff", secondary: "#183455",
  accent: "#18385e", border: "#274568", input: "#425e85", sidebarBorder: "#1c3054",
  userBubble: "#122947", userBubbleBorder: "#223e65",
};
const clouds = {
  background: "#f2f2f2", foreground: "#171719", card: "#fafafa", cardForeground: "#171719",
  muted: "#e7ecf4", mutedForeground: "#546079", popover: "#fafafa", popoverForeground: "#171719",
  primary: "#0000f2", primaryForeground: "#ffffff", secondary: "#e2e8f2", secondaryForeground: "#303037",
  accent: "#e1e9f8", accentForeground: "#171719", border: "#ced6e4", input: "#acb8cc", ring: "#0000f2",
  destructive: "#b3293d", destructiveForeground: "#ffffff", sidebarBackground: "#eef1f6",
  sidebarBorder: "#d4dde9", userBubble: "#e3e9f2", userBubbleBorder: "#d4dde9",
};
const themes = [
  ["Elysium", "Starlight over the mountains", stars],
  ["Aegean", "Moonlight across the sea", sea],
  ["Olympus", "Morning above the clouds", clouds],
].map(([label, description, colors]) => ({
  name: "omh-" + label.toLowerCase(), label: "OMH · " + label, description, colors, darkColors: colors,
  // A lone hidden anchor must not open the empty strip's six-pixel padding.
  customCSS: '[data-slot="composer-dock"] div:has(> [data-omh-anchor]:only-child) { display: none; }',
}));

// The public underside slot belongs to one dock. On builds without a
// landing slot, restrict the compatibility adapter to that pane. Leave
// the native thread, drag handlers and input in their original layers.
function attach(anchor, mode) {
  const dock = anchor.closest('[data-slot="composer-dock"]');
  const chat = dock?.closest("[data-chat-surface]");
  const bounds = chat?.querySelector('[data-slot="composer-bounds"]');
  const bar = dock?.querySelector('[data-slot="composer-surface"]');
  if (!bounds || !bar) return;
  const layer = document.createElement("div");
  layer.setAttribute("aria-hidden", "true");
  layer.dataset.omhSky = themes[mode].name;
  layer.style.cssText = "position:absolute;inset:0;overflow:hidden;pointer-events:none;contain:strict;z-index:-1";
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let sky, frame = 0, rect;
  function clear() {
    sky?.destroy();
    sky = null;
    layer.remove();
  }
  function layout() {
    frame = 0;
    if (chat.dataset.chatLanding !== "true" || chat.hasAttribute("data-setup-chat") ||
        !chat.contains(dock) || dock.closest("[data-popped-out],[data-pane-hidden],[inert]") ||
        !bounds.clientWidth || !bounds.clientHeight || !bar.clientWidth) {
      clear();
      return;
    }
    rect = bounds.getBoundingClientRect();
    const box = bar.getBoundingClientRect();
    if (!sky) {
      bounds.prepend(layer);
      sky = createSky(layer, mode, motion.matches);
    }
    sky.resize(rect.width, rect.height, {
      left: box.left - rect.left, top: box.top - rect.top, width: box.width, height: box.height,
    });
  }
  const queue = () => { if (!frame) frame = requestAnimationFrame(layout); };
  const restart = () => { clear(); queue(); };
  const move = (e) => sky?.pointer(e.clientX - rect.left, e.clientY - rect.top);
  const press = (e) => {
    if (!sky || !e.isPrimary || e.button !== 0 || e.ctrlKey || e.metaKey || e.altKey) return;
    // Do not trigger a flourish when focusing, selecting text, or using native controls.
    if (e.target.closest('button, a, [role="button"], input, textarea, [contenteditable], [data-slot="composer-dock"]')) return;
    sky.press(e.clientX - rect.left, e.clientY - rect.top);
  };
  const leave = () => sky?.leave();
  const typing = () => sky?.input();
  const size = new ResizeObserver(queue);
  for (const el of [bounds, bar, dock]) size.observe(el);
  const state = new MutationObserver(queue);
  state.observe(chat, { attributes: true, attributeFilter: ["data-chat-landing", "data-setup-chat"] });
  const owner = dock.closest("[data-composer-owner]");
  if (owner) state.observe(owner, { attributes: true, attributeFilter: ["data-pane-hidden", "inert"] });
  chat.addEventListener("pointermove", move, { passive: true });
  chat.addEventListener("pointerdown", press, { passive: true });
  chat.addEventListener("pointerleave", leave);
  dock.addEventListener("input", typing, true);
  motion.addEventListener("change", restart);
  layout();
  return () => {
    cancelAnimationFrame(frame);
    size.disconnect();
    state.disconnect();
    chat.removeEventListener("pointermove", move);
    chat.removeEventListener("pointerdown", press);
    chat.removeEventListener("pointerleave", leave);
    dock.removeEventListener("input", typing, true);
    motion.removeEventListener("change", restart);
    clear();
  };
}

function Celestials() {
  // The palette previews a painted skin while themeName is still the saved
  // selection. Match the painted colors so the greeting stays readable.
  const { theme, themeName } = useTheme();
  const painted = (theme?.name ?? themeName).replace(/-(light|dark)$/, "");
  const mode = themes.findIndex(item => item.name === painted);
  const anchor = useRef(null);
  useEffect(() => {
    const element = anchor.current;
    const dock = element?.closest('[data-slot="composer-dock"]');
    if (mode < 0 || !dock) return;
    // The host reparents this dock without remounting the slot. A theme
    // selected while floating must be able to attach when it returns.
    let dispose = attach(element, mode);
    const moved = new MutationObserver(() => {
      dispose?.();
      dispose = attach(element, mode);
    });
    moved.observe(dock, { attributes: true, attributeFilter: ["data-popped-out"] });
    return () => {
      moved.disconnect();
      dispose?.();
    };
  }, [mode]);
  return mode < 0 ? null : createElement("span", { hidden: true, ref: anchor, "data-omh-anchor": "" });
}

export default {
  id: "omh-celestials",
  name: "OMH Celestials",
  description: "Three interactive skies for new chats in Hermes Desktop.",
  defaultEnabled: true,
  register(ctx) {
    ctx.registerMany([
      ...themes.map(data => ({ id: data.name, area: THEMES_AREA, data })),
      { id: "sky", area: COMPOSER_AREAS.underside, render: () => createElement(Celestials) },
    ]);
  },
};
