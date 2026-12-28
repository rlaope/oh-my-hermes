// Settings › Connections › a bot's apps and their keys (BOUNDARY rule 127): an app is added by its address, and one that is
// there gets a key. The key itself never leaves its input but for the one call that saves it (useKeyList.ts).
import { useEffect, useState, type FormEvent } from "react";
import type { AppKey } from "../../lib/protocol";
import { t } from "../../i18n";
import { KEEP_OUT } from "../../chat/cards/SecureCard";
import { useStore } from "../../state/store";
import { rereadApps } from "../useConnections";
import { late, useLate } from "../vault/late";
import { looksLike } from "../vault/vault";
import { FormEnd, off, SecretField } from "../vault/VaultView";
import { appFailed, appSite, inNetwork, nameFits, WHY } from "./apps";
import { KeyFrame, Result } from "./KeyFrame";
import { keyFits, siteText } from "./keys";
import { useKeyList } from "./useKeyList";

const NONE = { name: "", address: "" };

export function AppKeysView({ bot, botName, onBack }: { bot: string; botName: string; onBack: () => void }) {
  const s = useStore();
  const [draft, setDraft] = useState(NONE);
  const list = useKeyList<AppKey>({
    bot,
    botName,
    about: "apps",
    load: async () => (await s.vault("apps.keys", { bot })).rows,
    drawn: (rows, id) => rows.some((r) => r.name === id && !r.why),
    more: !!(draft.name || draft.address),
    onClose: () => setDraft(NONE),
    onBack,
    reread: () => rereadApps(bot),
  });
  const { rows, open, has, busy, said, asking, blocked, field, close, leave, show } = list;
  // an app that was not added, told after this view had been left: its form again, with what was typed but the key
  const mine = useLate().items.find((x) => x.bot === bot && x.about === "apps" && x.form);
  useEffect(() => {
    if (!mine?.form || !rows || open || busy || blocked) return;
    late.drop(mine); // said in the form from here on
    show({ on: "set", id: "", isNew: true });
    setDraft({ name: mine.form.app ?? "", address: mine.form.address ?? "" });
    list.setSaid({ text: mine.text, bad: true });
  }, [mine, rows, open, busy]);
  /** The old key of an app whose header names another variable. */
  const leaves = (r: AppKey) => (r.old.length ? t("ak.leaves", { bot: botName, names: r.old.join(", ") }) : "");
  const site = appSite(draft.address);
  const lookalike = site && looksLike(draft.address, site.host);
  const leads = (x: NonNullable<AppKey["site"]>) => [t("ak.to", { site: siteText(x) }), inNetwork(x.origin) ? t("ak.local") : ""].filter(Boolean).join(" ");

  /** The key as typed, "" for none; undefined when it cannot be sent, which is said and leaves it in the field. */
  const typedKey = (): string | undefined => {
    const key = (field.current?.value ?? "").trim();
    if (key && !keyFits(key)) return void list.setSaid({ text: t("kv.badKey"), bad: true });
    return key;
  };
  const add = (e: FormEvent) => {
    e.preventDefault();
    const name = draft.name.trim();
    if (busy || asking || !name || !draft.address.trim()) return;
    if (!nameFits(name)) return list.setSaid({ text: t("ak.badName"), bad: true });
    if (!site) return list.setSaid({ text: t("ak.badAddress"), bad: true });
    const key = typedKey();
    if (key === undefined) return;
    list.empty();
    const names = { bot: botName, name };
    void list.act({
      work: () => s.vault("apps.add", { bot, name, address: draft.address.trim(), ...(key ? { key } : {}) }),
      done: t(key ? "ak.didAddKey" : "ak.didAdd", names),
      failed: (code) => {
        const { kind, text } = appFailed(code);
        return { kind, text: t(text, names) };
      },
      cleared: key ? t("kv.cleared") : "",
      form: { app: name, address: draft.address.trim(), cleared: "" },
      now: (fresh) => {
        const there = fresh.some((r) => r.name === name);
        return { close: there, text: t(there ? "ak.now.there" : "ak.now.not", names) };
      },
    });
  };
  const set = (e: FormEvent, r: AppKey) => {
    e.preventDefault();
    if (busy || asking) return;
    const key = typedKey();
    if (!key) return;
    list.empty();
    const names = { bot: botName, name: r.name };
    void list.act({
      work: () => s.vault("apps.key_set", { bot, name: r.name, key, seen: r.seen }),
      done: [t("ak.didSet", names), leaves(r)].filter(Boolean).join("\n"),
      failed: (code) => {
        const { kind, text } = appFailed(code);
        return { kind, text: t(text, names) };
      },
      cleared: t("kv.cleared"),
      now: (fresh, kind) => {
        const x = fresh.find((y) => y.name === r.name);
        return {
          close: !x || !!x.why,
          text:
            !x ? t("kv.gone")
            : x.why ? t(WHY[x.why])
            : kind === "changed" ? (x.site ? leads(x.site) : "")
            : t(!x.saved ? "kv.now.none" : r.saved ? "kv.now.either" : "kv.now.saved", names),
        };
      },
    });
  };

  const result = <Result said={said} />;
  const end = (primary: string, ready: boolean) => (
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
      <button type="button" className="st-btn" {...off(busy)} onClick={() => leave(close)} data-testid="ak-cancel">
        {t("page.cancel")}
      </button>
      <button type="submit" className="st-btn primary" disabled={!ready || !!blocked} {...off(busy)} data-testid="ak-save">
        {busy ? t("vl.saving") : primary}
      </button>
    </FormEnd>
  );
  const plain = { autoComplete: "off", readOnly: busy, dir: "ltr", ...KEEP_OUT } as const;

  return (
    <KeyFrame list={list} title={t("ak.title", { bot: botName })} reading={t("ak.reading")} unread={t("ak.unread")} testid="app-keys-view" onBack={onBack}>
      {!open && result}
      <div className="st-grp" data-testid="ak-rows">
        {(rows ?? []).map((r) => {
          const editing = open?.on === "set" && !open.isNew && open.id === r.name;
          return (
            <div key={r.name} className="vl-row" data-testid="ak-row">
              <span className="svc-name">
                <b>{r.name}</b>
                <span>{t(r.saved ? "kv.saved" : "ak.noKey")}</span>
                {r.site && !editing && <span>{leads(r.site)}</span>}
                {r.why && <span>{t(WHY[r.why])}</span>}
              </span>
              {editing ? (
                <form className="vl-form" onSubmit={(e) => set(e, r)} aria-label={t("ak.setFor", { name: r.name })} data-testid="ak-form">
                  <SecretField
                    input={field}
                    id="ak-key"
                    label={t("kv.key")}
                    hint={
                      <>
                        {r.site && (
                          <span className={inNetwork(r.site.origin) ? "vl-warn" : "vl-kept"} data-testid="ak-where">
                            {leads(r.site)}
                          </span>
                        )}
                        <span className="vl-kept" data-testid="ak-may">{t("kv.may")}</span>
                        {leaves(r) ? <span className="vl-warn" data-testid="ak-leaves">{leaves(r)}</span> : r.saved && <span>{t("kv.replaces")}</span>}
                      </>
                    }
                    disabled={busy}
                    onFill={list.setHas}
                  />
                  {end(t(r.old.length ? "kv.another" : r.saved ? "kv.replace" : "vl.save", { bot: botName }), has)}
                </form>
              ) : (
                !r.why && (
                  <button type="button" className="st-btn" {...off(busy)} disabled={!!blocked} aria-label={t("ak.setFor", { name: r.name })} onClick={() => show({ on: "set", id: r.name, isNew: false })} data-from={`set:${r.name}`} data-testid="ak-set">
                    {t(r.old.length ? "kv.another" : r.saved ? "kv.replace" : "ak.set")}
                  </button>
                )
              )}
            </div>
          );
        })}
        {!rows?.length && <p className="svc-none" data-testid="ak-none">{t("ak.none", { bot: botName })}</p>}
      </div>
      {open?.isNew ? (
        <form className="st-grp vl-form" onSubmit={add} aria-label={t("ak.add")} data-testid="ak-form">
          <div className="vl-field">
            <label htmlFor="ak-name">{t("ak.name")}</label>
            <input id="ak-name" value={draft.name} maxLength={64} onChange={(e) => setDraft({ ...draft, name: e.target.value })} aria-describedby="ak-name-hint" aria-invalid={(!!draft.name.trim() && !nameFits(draft.name.trim())) || undefined} data-testid="ak-name" {...plain} />
            <p id="ak-name-hint">{t("ak.nameHint")}</p>
          </div>
          <div className="vl-field">
            <label htmlFor="ak-address">{t("ak.address")}</label>
            <input id="ak-address" value={draft.address} maxLength={2048} inputMode="url" onChange={(e) => setDraft({ ...draft, address: e.target.value })} aria-describedby="ak-address-hint" aria-invalid={(!!draft.address.trim() && !site) || undefined} data-testid="ak-address" {...plain} />
            <p id="ak-address-hint" aria-live="polite" data-testid="ak-where">
              {site ? (
                <span className={lookalike || inNetwork(site.origin) ? "vl-warn" : "vl-kept"}>{leads({ ...site, ...(lookalike ? { reads_as: lookalike } : {}) })}</span>
              ) : (
                draft.address.trim() && <span className="vl-warn">{t("ak.badAddress")}</span>
              )}
              <span>{t("ak.addressHint")}</span>
            </p>
          </div>
          <SecretField input={field} id="ak-key" label={t("ak.key")} hint={<span className="vl-kept" data-testid="ak-may">{t("kv.may")}</span>} disabled={busy} onFill={list.setHas} />
          {end(t("ak.addFor", { bot: botName }), !!draft.name.trim() && !!draft.address.trim())}
        </form>
      ) : (
        <div className="vl-acts vl-add">
          <button type="button" className="st-btn" {...off(busy)} disabled={!!blocked} onClick={() => show({ on: "set", id: "", isNew: true })} data-from="set:" data-testid="ak-add">
            {t("ak.add")}
          </button>
        </div>
      )}
      <p className="st-note" data-testid="ak-about">{t("ak.about", { bot: botName })}</p>
      <p className="st-note">{t("ak.connects", { bot: botName })}</p>
      <p className="st-note">{t("ak.others")}</p>
      <div className="vl-acts vl-add">
        <button type="button" className="st-btn" onClick={() => leave(() => s.openApps(bot))} data-testid="ak-apps">
          {t("cn.go.apps")}
        </button>
      </div>
    </KeyFrame>
  );
}
