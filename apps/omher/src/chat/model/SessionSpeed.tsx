import { useEffect, useRef, useState } from "react";
import { t } from "../../i18n";
import type { OpMap } from "../../lib/protocol";
import { useStore } from "../../state/store";
import { Seg } from "./Seg";

type Offer = OpMap["chat.speed"]["result"];
const labels = new Map(Object.entries({ normal: "Normal", fast: "Fast", auto: "Auto", cold: "Cold", ultrafast: "Ultrafast" }));

function valid(o: Offer) {
  return typeof o?.ticket === "string" && !!o.ticket && Array.isArray(o.options) &&
    o.options.every((v) => labels.has(v)) && o.options.includes("fast") && o.options.includes("normal") &&
    new Set(o.options).size === o.options.length && labels.has(o.value);
}

// Mounted for one open menu, connection, chat and route. A late reply can only update that instance.
export function SessionSpeed({ bot, session, expected, model, provider }: OpMap["chat.speed"]["params"]) {
  const { speed } = useStore();
  const [offer, setOffer] = useState<Offer>();
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [unknown, setUnknown] = useState(false);
  useEffect(() => {
    let active = true;
    speed({ bot, session, expected, model, provider }).then((result) => {
      if (active && valid(result)) setOffer(result);
    }, () => {}); // Older bridges and unsupported routes have no control.
    return () => { active = false; };
  }, [speed, bot, session, expected, model, provider]);

  if (unknown) return <div role="status" className="mp-note">{t("mp.speedUnknown")}</div>;
  if (!offer) return null;
  const pick = async (value: string) => {
    if (savingRef.current || !offer.options.includes(value)) return;
    savingRef.current = true;
    setSaving(true);
    try {
      const next = await speed({ bot, session, expected, model, provider, value, ticket: offer.ticket });
      if (valid(next) && next.value === value && next.options.includes(value)) setOffer(next);
      else setUnknown(true);
    } catch {
      setUnknown(true);
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };
  return <>
    <div className="mp-h mp-h2">{t("mp.speed")} · {labels.get(offer.value)}</div>
    <Seg label={t("mp.speed")} value={offer.value} testId="speed-seg" disabled={saving}
      options={offer.options.map((value) => ({ value, label: labels.get(value)! }))} onChange={pick} />
    <div className="mp-note">{t("mp.speedCost")}</div>
  </>;
}
