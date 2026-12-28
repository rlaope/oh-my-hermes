// Settings › Connections › a bot's model keys (BOUNDARY rule 126). The key itself never leaves its input but for the one
// call that saves it (useKeyList.ts).
import type { FormEvent } from "react";
import type { KeyProvider } from "../../lib/protocol";
import { t } from "../../i18n";
import { useStore } from "../../state/store";
import { rereadModels } from "../useConnections";
import { FormEnd, off, SecretField } from "../vault/VaultView";
import { KeyFrame, Result } from "./KeyFrame";
import { goesText, hasKey, keyFailed, keyFits, leftText, plainWay, seenOf, staysText, wayText } from "./keys";
import { useKeyList } from "./useKeyList";

export function KeysView({ bot, botName, onBack }: { bot: string; botName: string; onBack: () => void }) {
  const s = useStore();
  const list = useKeyList<KeyProvider>({
    bot,
    botName,
    about: "keys",
    load: async () => (await s.vault("keys.models", { bot })).rows,
    drawn: (rows, id) => rows.some((r) => hasKey(r) && r.id === id),
    onBack,
    reread: () => rereadModels(bot),
  });
  const { rows, open, has, busy, said, asking, blocked, field, close, leave, show } = list;

  const change = (r: KeyProvider, removing: boolean, work: () => Promise<unknown>) => {
    const names = { bot: botName, name: r.name };
    void list.act({
      work,
      done: (fresh) => {
        const x = fresh?.find((y) => y.id === r.id) ?? (fresh && removing ? undefined : r);
        const then = removing ? [leftText(r), fresh && x && hasKey(x) ? t("kv.now.saved", names) : ""].filter(Boolean).join("\n") : staysText(x ?? r);
        return [t(removing ? "kv.didRemove" : "kv.didSave", names), then].filter(Boolean).join("\n");
      },
      failed: (code) => {
        const { kind, text } = keyFailed(code);
        return { kind, text: t(text, names) };
      },
      cleared: removing ? "" : t("kv.cleared"),
      now: (fresh, kind) => {
        const x = fresh.find((y) => y.id === r.id);
        return {
          close: !open?.isNew && !(x && hasKey(x)), // its row is gone, and the form with it
          text:
            !x ? t("kv.gone")
            : kind === "changed" ? (removing ? "" : goesText(x, botName))
            : t(!hasKey(x) ? "kv.now.none" : removing || !hasKey(r) ? "kv.now.saved" : "kv.now.either", names),
        };
      },
    });
  };
  const save = (e: FormEvent, r: KeyProvider | undefined) => {
    e.preventDefault();
    const key = (field.current?.value ?? "").trim();
    if (!r || busy || asking || !key || r.unclear) return;
    if (!keyFits(key)) return list.setSaid({ text: t("kv.badKey"), bad: true }); // it stays in the field, to be looked at
    list.empty();
    change(r, false, () => s.vault("keys.model_set", { bot, provider: r.id, key, seen: seenOf(r) }));
  };

  const mine = (rows ?? []).filter(hasKey);
  /** "Replace" only where the new key takes the place of the one in use. */
  const label = (r: KeyProvider, of?: true): string => t(staysText(r) ? (of ? "kv.anotherFor" : "kv.another") : of ? "kv.replaceFor" : "kv.replace", { name: r.name });
  const editing = (r: KeyProvider) => open?.on === "set" && !open.isNew && open.id === r.id;
  const free = (rows ?? []).filter((r) => !hasKey(r) && !r.locked).sort((a, b) => a.name.localeCompare(b.name));
  const result = <Result said={said} />;
  const form = (r: KeyProvider | undefined, isNew: boolean) => (
    <form className={isNew ? "st-grp vl-form" : "vl-form"} onSubmit={(e) => save(e, r)} aria-label={isNew || !r ? t("kv.add") : label(r, true)} data-testid="kv-form">
      {isNew && (
        <div className="vl-field">
          <label htmlFor="kv-provider">{t("kv.provider")}</label>
          <select id="kv-provider" className="svc-bot" value={r?.id ?? ""} disabled={busy} onChange={(e) => list.setOpen({ on: "set", id: e.target.value, isNew: true })} data-testid="kv-provider">
            <option value="" disabled>
              {t("kv.pick")}
            </option>
            {(r && !free.includes(r) ? [r, ...free] : free).map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </div>
      )}
      <SecretField
        input={field}
        id="kv-key"
        label={t("kv.key")}
        hint={
          r && (
            <>
              <span className={plainWay(r) ? "vl-kept" : "vl-warn"} data-testid="kv-where">
                {goesText(r, botName)}
              </span>
              <span className="vl-kept" data-testid="kv-may">{t("kv.may")}</span>
              {r.unclear && <span className="vl-kept" data-testid="kv-way">{wayText(r, bot)}</span>}
              {staysText(r) ? (
                <span className="vl-warn" data-testid="kv-stays">{staysText(r)}</span>
              ) : (
                !isNew && <span>{t("kv.replaces")} </span>
              )}
              {r.shared.length > 0 && <span>{t("kv.shared", { names: r.shared.join(", ") })}</span>}
            </>
          )
        }
        disabled={busy}
        onFill={list.setHas}
      />
      <FormEnd
        result={result}
        asking={!!asking}
        onKeep={() => list.setAsking(null)}
        onDrop={() => {
          const then = asking;
          close();
          then?.();
        }}
      >
        <button type="button" className="st-btn" {...off(busy)} onClick={() => leave(close)} data-testid="kv-cancel">
          {t("page.cancel")}
        </button>
        <button type="submit" className="st-btn primary" disabled={!r || !has || !!blocked || !!r.unclear} {...off(busy)} data-testid="kv-save">
          {busy ? t("vl.saving") : isNew || !r ? t("vl.save", { bot: botName }) : label(r)}
        </button>
      </FormEnd>
    </form>
  );

  return (
    <KeyFrame list={list} title={t("kv.title", { bot: botName })} reading={t("kv.reading")} unread={t("kv.unread")} testid="keys-view" onBack={onBack}>
      {!open && result}
      <div className="st-grp" data-testid="kv-rows">
        {mine.map((r) => (
          <div key={r.id} className="vl-row" data-testid="kv-row">
            <span className="svc-name">
              <b>{r.name}</b>
              <span>{t(r.locked ? "kv.locked" : r.saved ? "kv.saved" : "kv.inStore")}</span>
              {!plainWay(r) && !editing(r) && <span>{goesText(r, botName)}</span>}
            </span>
            {editing(r) ? (
              form(r, false)
            ) : open?.on === "remove" && open.id === r.id ? (
              <div className="acc-confirm" role="alertdialog" aria-label={t("kv.removeAsk", { name: r.name, bot: botName })} data-testid="kv-confirm">
                <span>
                  {[t("kv.removeAsk", { name: r.name, bot: botName }), r.shared.length ? t("kv.removeShared", { names: r.shared.join(", ") }) : "", leftText(r)].filter(Boolean).join(" ")}
                </span>
                {result}
                <button type="button" className="st-btn" {...off(busy)} onClick={() => !busy && close()} data-testid="kv-remove-cancel">
                  {t("page.cancel")}
                </button>
                <button type="button" className="st-btn danger" {...off(busy)} onClick={() => change(r, true, () => s.vault("keys.model_remove", { bot, provider: r.id }))} data-testid="kv-remove-yes">
                  {t(busy ? "kv.removing" : "vl.remove")}
                </button>
              </div>
            ) : (
              !r.locked && (
                <span className="vl-acts">
                  <button type="button" className="st-btn" {...off(busy)} disabled={!!blocked} aria-label={label(r, true)} onClick={() => show({ on: "set", id: r.id, isNew: false })} data-from={`set:${r.id}`} data-testid="kv-replace">
                    {label(r)}
                  </button>
                  <button type="button" className="st-btn" {...off(busy)} aria-label={t("kv.removeFor", { name: r.name })} onClick={() => show({ on: "remove", id: r.id, isNew: false })} data-from={`remove:${r.id}`} data-testid="kv-remove">
                    {t("vl.remove")}
                  </button>
                </span>
              )
            )}
          </div>
        ))}
        {!mine.length && <p className="svc-none" data-testid="kv-none">{t("kv.none", { bot: botName })}</p>}
      </div>
      {open?.on === "set" && open.isNew ? (
        form(rows?.find((r) => r.id === open.id), true)
      ) : (
        <div className="vl-acts vl-add">
          <button type="button" className="st-btn" {...off(busy)} disabled={!!blocked} onClick={() => show({ on: "set", id: "", isNew: true })} data-from="set:" data-testid="kv-add">
            {t("kv.add")}
          </button>
        </div>
      )}
      <p className="st-note" data-testid="kv-about">{t("kv.about", { bot: botName })}</p>
      <p className="st-note">{t("kv.kept", { bot: botName })}</p>
      <p className="st-note">{t("kv.others")}</p>
      <div className="vl-acts vl-add">
        <button type="button" className="st-btn" onClick={() => leave(() => s.openSettings("providers"))} data-testid="kv-providers">
          {t("cn.go.providers")}
        </button>
      </div>
    </KeyFrame>
  );
}
