// The Diff tab's ship row (BOUNDARY rule 93): a message field, the files a commit takes, and Commit, Push and Open PR,
// each enabled only when its step makes sense and each run only on its own press. The result line shows what git or
// gh said (the sha, the pushed branch, the pull request's address) or their error text verbatim. Every write is the
// bridge's (store actions shipCommit, shipPush, shipPr); the page sends a worktree the bot listed, never an argv.
// Remote-only mode (rule 47) keeps the row: the worktree is the server's, as panel.diff reads it there. A bot over SSH
// (bot.host) gets none: these ops are not forwarded over a peer link.
import { useEffect, useMemo, useRef, useState } from "react";
import type { Bot, ShipState, WorktreeDiff } from "../lib/protocol";
import { getStore, useStore } from "../state/store";
import { openExternal } from "../lib/openExternal";
import { t, type Key } from "../i18n";
import { aheadBehind, defaultMessage, MESSAGE_MAX, prBody, prTitle, shipFiles, shipView, type ShipStep } from "./ship";

type Said = { step: ShipStep; ok: boolean; text: string; url?: string };

const BLOCK: Record<NonNullable<ShipState["block"]>, Key> = {
  detached: "ship.blockDetached",
  protected: "ship.blockProtected",
  default: "ship.blockDefault",
  no_remote: "ship.blockRemote",
  branch: "ship.blockName",
};

export function DiffShip({ bot, path, diff, onChanged }: { bot: Bot; path: string; diff: WorktreeDiff; onChanged: () => void }) {
  const threads = useStore().threads[bot.name];
  const [st, setSt] = useState<ShipState | null>(null);
  const [stErr, setStErr] = useState<string | null>(null);
  const [n, setN] = useState(0);
  const files = useMemo(() => shipFiles(diff), [diff]);
  const [picked, setPicked] = useState<Set<string>>(() => new Set(files));
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<ShipStep | null>(null);
  const [said, setSaid] = useState<Said | null>(null);
  const [list, setList] = useState(false);
  const activeKey = `${bot.name}\0${path}`;
  const activeKeyRef = useRef(activeKey);
  activeKeyRef.current = activeKey;
  const mountedRef = useRef(true);
  const busyRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  useEffect(() => setPicked(new Set(files)), [files]);
  useEffect(() => {
    setSt(null);
    setStErr(null);
    setMsg(null);
    setSaid(null);
    setList(false);
  }, [bot.name, path]);
  useEffect(() => {
    let live = true;
    getStore()
      .actions.shipState(bot.name, path)
      .then(
        (s) => live && (setSt(s), setStErr(null)),
        (e) => live && (setSt(null), setStErr(String(e?.message ?? e))),
      );
    return () => {
      live = false;
    };
  }, [bot.name, path, diff, n]);

  const fallback = defaultMessage(threads, path, st?.branch ?? diff.branch ?? null);
  const message = msg !== null && (files.length > 0 || prTitle(msg).length > 0) ? msg : fallback;
  const view = shipView(st, files, picked, message, busy !== null);
  const all = files.length > 0 && files.every((f) => picked.has(f));

  const run = async (step: ShipStep, work: () => Promise<Said>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    const key = activeKeyRef.current;
    setBusy(step);
    setSaid(null);
    try {
      const res = await work();
      if (mountedRef.current && activeKeyRef.current === key) setSaid(res);
    } catch (e) {
      if (mountedRef.current && activeKeyRef.current === key) {
        setSaid({ step, ok: false, text: String((e as { message?: string })?.message ?? e) });
      }
    } finally {
      busyRef.current = false;
      if (mountedRef.current) {
        setBusy(null);
        if (activeKeyRef.current === key) setN((x) => x + 1);
      }
    }
  };
  const act = () => getStore().actions;
  const commit = () =>
    run("commit", async () => {
      const key = activeKeyRef.current;
      const sendFiles = all && !diff.truncated ? undefined : files.filter((f) => picked.has(f));
      const r = await act().shipCommit(bot.name, path, message, sendFiles);
      if (mountedRef.current && activeKeyRef.current === key) onChanged();
      return { step: "commit", ok: true, text: t("ship.committed", { sha: r.sha, subject: r.subject }) };
    });
  const push = () =>
    run("push", async () => {
      const r = await act().shipPush(bot.name, path);
      return { step: "push", ok: true, text: t("ship.pushed", { branch: r.branch, remote: r.remote }) };
    });
  const pr = () =>
    run("pr", async () => {
      const r = await act().shipPr(bot.name, path, prTitle(message), prBody(message));
      if (r.via === "browser") await openExternal(r.url);
      return { step: "pr", ok: true, text: r.via === "gh" ? t("ship.prMade") : t("ship.prOpened"), url: r.url };
    });

  if (stErr) return <div className="sh-row sh-bad" data-testid="diff-ship">{stErr}</div>;
  if (!st) return null;
  const ab = aheadBehind(st);
  const remoteName = st.remote ?? (st.upstream?.includes("/") ? st.upstream.split("/")[0] || "origin" : "origin");
  return (
    <div className="sh-row" data-testid="diff-ship">
      <div className="sh-head">
        <span className="sh-br mono" data-testid="diff-ship-branch" title={st.upstream ?? undefined}>
          {st.branch ?? t("ship.detached", { sha: st.commit ?? "?" })}
        </span>
        {ab && (
          <span className="sh-ab" data-testid="diff-ship-ab" title={st.upstream ? t("ship.abTip", { upstream: st.upstream }) : t("ship.newTip")}>
            {ab === "new" ? t("ship.new") : ab}
          </span>
        )}
        {files.length > 0 && (
          <button type="button" className="sh-files" aria-expanded={list} onClick={() => setList((o) => !o)} data-testid="diff-ship-files">
            {t("ship.files", { n: files.filter((f) => picked.has(f)).length, all: files.length })}
          </button>
        )}
      </div>
      {list && (
        <div className="sh-list" data-testid="diff-ship-list">
          {files.map((f) => (
            <label key={f} className="sh-file mono" title={f}>
              <input
                type="checkbox"
                checked={picked.has(f)}
                onChange={(e) =>
                  setPicked((p) => {
                    const next = new Set(p);
                    if (e.target.checked) next.add(f);
                    else next.delete(f);
                    return next;
                  })
                }
              />
              <span>{f}</span>
            </label>
          ))}
        </div>
      )}
      {files.length > 0 && (
        <textarea
          className="sh-msg"
          rows={2}
          maxLength={MESSAGE_MAX}
          value={message}
          onChange={(e) => setMsg(e.target.value)}
          aria-label={t("ship.message")}
          placeholder={t("ship.message")}
          data-testid="diff-ship-message"
        />
      )}
      <div className="sh-btns">
        <button type="button" className="sh-b" disabled={!view.commit} onClick={() => void commit()} data-testid="diff-ship-commit">
          {busy === "commit" ? t("ship.committing") : t("ship.commit")}
        </button>
        <button
          type="button"
          className="sh-b"
          disabled={!view.push}
          onClick={() => void push()}
          title={view.pushBlock ? t(BLOCK[view.pushBlock], { branch: st.branch ?? "", remote: remoteName }) : undefined}
          data-testid="diff-ship-push"
        >
          {busy === "push" ? t("ship.pushing") : st.remote ? t("ship.pushTo", { remote: st.remote }) : t("ship.push")}
        </button>
        {st.github && (
          <button type="button" className="sh-b" disabled={!view.pr} onClick={() => void pr()} data-testid="diff-ship-pr">
            {busy === "pr" ? t("ship.opening") : t("ship.pr")}
          </button>
        )}
      </div>
      {view.pushBlock && files.length === 0 && (
        <div className="sh-note" data-testid="diff-ship-block">
          {t(BLOCK[view.pushBlock], { branch: st.branch ?? "", remote: remoteName })}
        </div>
      )}
      {said && (
        <div className={`sh-said${said.ok ? "" : " sh-bad"}`} role="status" data-testid="diff-ship-result">
          <pre>{said.text}</pre>
          {said.url && (
            <button type="button" className="sh-url mono" onClick={() => void openExternal(said.url!)} data-testid="diff-ship-url">
              {said.url}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
