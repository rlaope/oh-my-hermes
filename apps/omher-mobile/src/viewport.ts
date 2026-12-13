import { useLayoutEffect, useRef } from "react";

const keyboardThreshold = 80;
const tabletLayout = "(min-width: 768px)";

export function useVisibleViewport() {
  useLayoutEffect(() => {
    const root = document.documentElement;
    const viewport = window.visualViewport;
    const android = /Android/i.test(navigator.userAgent);
    let width = root.clientWidth;
    let fullHeight = root.clientHeight;

    function sync() {
      if (viewport && Math.abs(viewport.scale - 1) > 0.01) return;
      const layoutHeight = root.clientHeight;
      const layoutWidth = root.clientWidth;
      const height = viewport?.height ?? layoutHeight;
      const overlap = layoutHeight - height;
      const focused = document.activeElement;
      const typing = focused instanceof HTMLElement && (focused.matches("textarea, input:not([type=button]):not([type=submit])") || focused.isContentEditable);
      if (layoutWidth !== width || !typing) fullHeight = layoutHeight;
      else fullHeight = Math.max(fullHeight, layoutHeight);
      width = layoutWidth;
      // In Android adjustResize the layout has already shrunk. The inset only
      // controls safe-area padding, and the visible height is used as-is.
      const resized = android && typing ? fullHeight - layoutHeight : 0;
      const keyboard = Math.max(overlap, resized);
      root.style.setProperty("--vvh", `${height}px`);
      root.style.setProperty("--vvt", `${viewport?.offsetTop ?? 0}px`);
      root.style.setProperty("--kb", `${keyboard >= keyboardThreshold ? keyboard : 0}px`);
      root.toggleAttribute("data-keyboard", keyboard >= keyboardThreshold);
    }

    sync();
    window.addEventListener("resize", sync);
    viewport?.addEventListener("resize", sync);
    viewport?.addEventListener("scroll", sync);
    return () => {
      window.removeEventListener("resize", sync);
      viewport?.removeEventListener("resize", sync);
      viewport?.removeEventListener("scroll", sync);
      root.style.removeProperty("--vvh");
      root.style.removeProperty("--vvt");
      root.style.removeProperty("--kb");
      root.removeAttribute("data-keyboard");
    };
  }, []);
}

export function useMobileChatHistory(showChat: boolean, onBack: () => void) {
  const current = useRef({ showChat, onBack });
  const syncHistory = useRef<() => void>(undefined);
  useLayoutEffect(() => {
    current.current = { showChat, onBack };
    syncHistory.current?.();
  }, [showChat, onBack]);

  useLayoutEffect(() => {
    const tablet = matchMedia(tabletLayout);
    let removingEntry = false;

    function sync() {
      if (removingEntry) return;
      const needsEntry = current.current.showChat && !tablet.matches;
      if (needsEntry && !history.state?.mobileChat) {
        history.pushState({ ...history.state, mobileChat: true }, "");
      } else if (!needsEntry && history.state?.mobileChat) {
        removingEntry = true;
        history.back();
      }
    }

    function pop(event: PopStateEvent) {
      if (removingEntry) {
        removingEntry = false;
        sync();
      } else if (!event.state?.mobileChat && !tablet.matches && current.current.showChat) {
        current.current.onBack();
      }
    }

    syncHistory.current = sync;
    sync();
    tablet.addEventListener("change", sync);
    window.addEventListener("popstate", pop);
    return () => {
      syncHistory.current = undefined;
      tablet.removeEventListener("change", sync);
      window.removeEventListener("popstate", pop);
    };
  }, []);
}
