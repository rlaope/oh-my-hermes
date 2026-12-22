import { useLayoutEffect, useRef } from "react";
import { BridgeClient } from "../lib/bridge";
import type { CheckResult } from "./host";

export function isEnter(e: React.KeyboardEvent) {
  return e.key === "Enter" && !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229;
}

// Each generation owns at most one link. Take it synchronously before closing or handing it off.
export function useCheck() {
  const pending = useRef(Promise.resolve());
  const release = useRef<(() => Promise<void>) | null>(null);
  const active = useRef<AbortController | null>(null);
  const invalidate = () => {
    active.current?.abort();
    active.current = null;
    const close = release.current;
    release.current = null;
    if (close) pending.current = close().catch(() => undefined);
  };
  useLayoutEffect(() => invalidate, []);

  function begin() {
    invalidate();
    const controller = new AbortController();
    active.current = controller;
    const { signal } = controller;
    return {
      signal,
      ready: pending.current,
      own(c: CheckResult, close: (id: string) => Promise<void>) {
        if (signal.aborted) {
          void close(c.check).catch(() => undefined);
          return false;
        }
        release.current = () => close(c.check);
        return true;
      },
    };
  }

  async function adopt<T>(save: () => Promise<T>) {
    const close = release.current;
    release.current = null;
    try {
      return await save();
    } catch (error) {
      if (close) pending.current = close().catch(() => undefined);
      throw error;
    }
  }
  return { begin, invalidate, adopt, current: () => active.current !== null };
}

// Bound both initial bridge retries and the bot lookup; cancellation stops retries immediately.
export async function probeBridge<T>(client: BridgeClient, read: () => Promise<T>, signal?: AbortSignal, ms = 15_000) {
  const stop = () => client.close();
  let timer: ReturnType<typeof setTimeout> | undefined;
  signal?.addEventListener("abort", stop);
  try {
    return await Promise.race([
      client.connect().then(read),
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject({ kind: "timeout", line: "" }), ms);
      }),
    ]);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", stop);
    if (!signal?.aborted) stop();
  }
}
