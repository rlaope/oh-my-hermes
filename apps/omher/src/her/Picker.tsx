// The character picker: a search field over the characters (the shipped ones and the person's own VRM files), the
// list with the current one checked, and a line that adds a VRM file. The search field keeps the focus: the arrow
// keys move through the list, Enter picks and Escape closes. A pick switches the drawing at once (the dock loads it).
import { useEffect, useMemo, useRef, useState } from "react";
import { t, type Key } from "../i18n";
import { CloseIcon, PlusIcon } from "../ui";
import { filterCharacters, ownKey, type Character } from "./characters";
import { addOwn, NotVrm } from "./own";

export function Picker({
  list,
  current,
  onPick,
  onRemove,
  onClose,
}: {
  list: readonly Character[];
  current: string | null;
  onPick: (id: string) => void;
  onRemove: (id: string) => Promise<void>;
  onClose: (restoreFocus?: boolean) => void;
}) {
  const [query, setQuery] = useState("");
  const shown = useMemo(() => filterCharacters(list, query), [list, query]);
  const [active, setActive] = useState(() => Math.max(0, list.findIndex((c) => c.id === current)));
  const [err, setErr] = useState<Key | null>(null);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const items = useRef<HTMLUListElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const at = Math.min(active, shown.length - 1);

  useEffect(() => {
    items.current?.querySelector<HTMLElement>(`[data-index="${at}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [at]);

  // a press outside the picker closes it (the dock's own button toggles it by itself)
  useEffect(() => {
    const away = (e: PointerEvent) => {
      const el = e.target as HTMLElement | null;
      if (box.current?.contains(el) || el?.closest?.('[data-testid="her-pick"]')) return;
      onClose(false);
    };
    document.addEventListener("pointerdown", away, true);
    return () => document.removeEventListener("pointerdown", away, true);
  }, [onClose]);

  const add = async (f: File | undefined) => {
    if (!f) return;
    setErr(null);
    setBusy(true);
    try {
      onPick(await addOwn(f));
    } catch (e) {
      if (!(e instanceof NotVrm)) console.warn("oh-my-her: file not kept:", e);
      setErr(e instanceof NotVrm ? "her.pickBad" : "her.pickNotKept");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="her-pick"
      ref={box}
      role="dialog"
      aria-label={t("her.pick")}
      data-testid="her-pick-panel"
      onKeyDown={(e) => {
        if (e.key !== "Escape" || e.nativeEvent.isComposing) return;
        e.preventDefault();
        e.stopPropagation();
        onClose(true);
      }}
    >
      <input
        type="search"
        className="her-pick-search"
        autoFocus
        value={query}
        placeholder={t("her.pickSearch")}
        aria-label={t("her.pickSearch")}
        role="combobox"
        aria-expanded="true"
        aria-controls="her-pick-list"
        aria-activedescendant={at >= 0 ? `her-pick-${at}` : undefined}
        data-testid="her-pick-search"
        onChange={(e) => {
          setQuery(e.target.value);
          setActive(0);
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            if (!shown.length) return;
            setActive((Math.max(0, at) + (e.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length);
          } else if (e.key === "Enter") {
            e.preventDefault();
            if (at >= 0) onPick(shown[at].id);
          } else if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            onClose(true);
          }
        }}
      />
      <ul className="her-pick-list" id="her-pick-list" ref={items} role="listbox" aria-label={t("her.pickList")} data-testid="her-pick-list">
        {shown.map((c, i) => {
          const own = ownKey(c.id) !== null;
          return (
            <li
              key={c.id}
              id={`her-pick-${i}`}
              role="option"
              aria-selected={c.id === current}
              className={i === at ? "on" : undefined}
              data-index={i}
              data-id={c.id}
              data-testid="her-pick-item"
              onPointerMove={() => i !== at && setActive(i)}
              onClick={() => onPick(c.id)}
            >
              <i aria-hidden="true">{c.id === current ? "✓" : ""}</i>
              <span className="her-pick-name">{c.name}</span>
              {own && <span className="her-pick-tag">{t("her.pickOwn")}</span>}
              {own && (
                <button
                  type="button"
                  className="ui-ib"
                  aria-label={t("her.pickRemove", { name: c.name })}
                  title={t("her.pickRemove", { name: c.name })}
                  data-testid="her-pick-remove"
                  onClick={(e) => {
                    e.stopPropagation();
                    void onRemove(c.id).catch((x) => {
                      console.warn("oh-my-her: file not removed:", x);
                      setErr("her.pickNotRemoved");
                    });
                  }}
                >
                  <CloseIcon />
                </button>
              )}
            </li>
          );
        })}
        {!shown.length && (
          <li className="her-pick-none" role="presentation" data-testid="her-pick-none">
            {t("her.pickNone")}
          </li>
        )}
      </ul>
      <button type="button" className="her-pick-add" disabled={busy} onClick={() => file.current?.click()} data-testid="her-pick-add">
        <PlusIcon size={12} />
        {t("her.pickAdd")}
      </button>
      <input
        ref={file}
        type="file"
        accept=".vrm"
        hidden
        data-testid="her-pick-file"
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          void add(f);
        }}
      />
      {err && (
        <div className="her-pick-err" role="alert" data-testid="her-pick-error">
          {t(err)}
        </div>
      )}
    </div>
  );
}
