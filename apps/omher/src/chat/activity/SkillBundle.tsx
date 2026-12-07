import { useEffect, useId, useRef, useState } from "react";
import type { Skill } from "../../lib/protocol";
import { getStore } from "../../state/store";
import { t } from "../../i18n";
import { OmhBookIcon, Popover } from "../../ui";
import { skillDescription, skillName, usedSkillCatalog } from "./usedSkills";
import "./skillBundle.css";

/** One quiet count for the skills loaded in this turn, not a claim that any is executing now. */
export function SkillBundle({ bot, names }: { bot: string; names: string[] }) {
  const [open, setOpen] = useState(false);
  const [catalog, setCatalog] = useState<Skill[]>([]);
  const trigger = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const pinned = useRef(false);
  const skipFocus = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const id = useId();
  const cancel = () => clearTimeout(timer.current);
  const close = (why?: "escape" | "outside") => {
    cancel();
    pinned.current = false;
    setOpen(false);
    if (why === "escape" && document.activeElement !== trigger.current) {
      skipFocus.current = true;
      trigger.current?.focus();
    }
  };
  const show = () => { cancel(); setOpen(true); };
  const ownsFocus = () => trigger.current === document.activeElement || !!content.current?.contains(document.activeElement);
  const leave = () => {
    cancel();
    timer.current = setTimeout(() => {
      const hovered = trigger.current?.matches(":hover") || document.getElementById(id)?.matches(":hover");
      if (!pinned.current && !ownsFocus() && !hovered) close();
    }, 120);
  };
  const blur = () => {
    cancel();
    timer.current = setTimeout(() => { if (!ownsFocus()) close(); }, 0);
  };
  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => {
    if (!open) return;
    let current = true;
    usedSkillCatalog(getStore(), bot).then((skills) => { if (current) setCatalog(skills); });
    return () => { current = false; };
  }, [open, bot]);
  if (!names.length) return null;
  return (
    <span className="act-skills" onMouseEnter={show} onMouseLeave={leave} onBlur={blur}>
      <button
        ref={trigger} type="button" className="act-skills-count" data-testid="activity-skills"
        aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? id : undefined}
        onFocus={() => { if (skipFocus.current) skipFocus.current = false; else show(); }}
        onClick={() => { if (pinned.current) close(); else { pinned.current = true; show(); } }}
        onKeyDown={(e) => {
          if (e.key === "Tab" && !e.shiftKey && open) { e.preventDefault(); content.current?.focus(); }
        }}
      >
        <OmhBookIcon size={12} />{t("act.skillsCount", { n: names.length })}
      </button>
      <Popover open={open} onClose={close} anchor={trigger} id={id} align="left" side="top"
        width="min(360px, calc(100vw - 16px))" className="act-skills-pop" label={t("act.skillsUsed")}>
        <div ref={content} tabIndex={0} className="act-skills-content" data-testid="activity-skills-list"
          onMouseEnter={cancel} onMouseLeave={leave} onBlur={blur}
          onKeyDown={(e) => {
            // Portal events still bubble through the timeline in React. Keep native list scrolling, but do not
            // let End/Meta+Down/Alt+arrows invoke the chat's jump or message-navigation shortcuts.
            if (["End", "Home", "PageDown", "PageUp", "ArrowDown", "ArrowUp", " "].includes(e.key)) e.stopPropagation();
            if (e.key === "Tab") {
              e.preventDefault();
              close("escape");
              if (!e.shiftKey) {
                // Continue in the chat's own tab order, not from the body's portal at the end of the document.
                const next = Array.from(document.querySelectorAll<HTMLElement>("button:not(:disabled), textarea, input, [tabindex='0'], a[href]"))
                  .filter((el) => el.getClientRects().length && !content.current?.contains(el));
                next[next.indexOf(trigger.current!) + 1]?.focus();
              }
            }
          }}>
          <div className="act-skills-title">{t("act.skillsUsed")}</div>
          <ul>
            {names.map((name) => {
              const description = skillDescription(name, catalog);
              return <li key={name} data-testid="activity-skills-item">
                <code>{skillName(name)}</code>
                {description && <span>{description}</span>}
              </li>;
            })}
          </ul>
        </div>
      </Popover>
    </span>
  );
}
