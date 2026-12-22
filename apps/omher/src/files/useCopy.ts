import { useEffect, useRef, useState } from "react";

type Result = { text: string; ok: boolean };

export function useCopy() {
  const [result, setResult] = useState<Result | null>(null);
  const last = useRef(0);

  useEffect(() => {
    if (!result?.ok) return;
    const timer = setTimeout(() => setResult(null), 1800);
    return () => clearTimeout(timer);
  }, [result]);

  const copy = async (text: string) => {
    const attempt = ++last.current;
    setResult(null);
    try {
      await navigator.clipboard.writeText(text);
      if (attempt === last.current) setResult({ text, ok: true });
    } catch {
      if (attempt === last.current) setResult({ text, ok: false });
    }
  };

  return { copy, result };
}
