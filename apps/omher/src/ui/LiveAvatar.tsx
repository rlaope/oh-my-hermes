import { memo, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { facePicture } from "../addbot/faces";
import { useWakeAt } from "../elsewhere/useNow";
import { scene, type Pose } from "../state/avatarScene";
import { getStore, type Chat } from "../state/store";
import { Avatar, faceIdFor, POOL, useAvatar, type FaceId } from "./Avatar";
import { faceRig } from "./faceRig";
import { Corner, WorkPose } from "./WorkPose";
import "./liveAvatar.css";

// The transcript deliberately ignores incomplete lines. Its single live face still
// needs heartbeats from the actual chat, without re-rendering the transcript.
export function ConversationAvatar({ chatKey, ...props }: Props & { chatKey: string }) {
  const store = getStore();
  const chat = useSyncExternalStore(store.subscribeView, () => store.getState().chats[chatKey]);
  return <LiveAvatar {...props} chat={chat} />;
}

// Older manually selected built-ins were saved as PNGs. Only an exact match with a
// locally drawn asset qualifies. Never decode, upload or sample the person's image.
let pictures: Promise<Map<string, FaceId>> | undefined;
function builtins() {
  return pictures ??= Promise.all(POOL.map(async id => [await facePicture(id), id] as const))
    .then(entries => new Map(entries)).catch(() => new Map<string, FaceId>());
}

interface Props { bot: string; size: number; className?: string }
const Moving = memo(function Moving({ bot, size, className, pose }: Props & { pose: Pose }) {
  const { src, own } = useAvatar(bot);
  const [pool, setPool] = useState<Map<string, FaceId>>();
  const root = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!own || !src.startsWith("data:image/png;")) return;
    let live = true;
    void builtins().then(map => { if (live) setPool(map); });
    return () => { live = false; };
  }, [src, own]);
  useEffect(() => {
    const node = root.current!;
    let visible = true;
    const update = () => node.toggleAttribute("data-paused", !visible || document.hidden);
    const observer = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; update(); });
    observer.observe(node);
    document.addEventListener("visibilitychange", update);
    update();
    return () => { observer.disconnect(); document.removeEventListener("visibilitychange", update); };
  }, []);
  const id = own ? pool?.get(src) : faceIdFor(bot);
  const rig = id && faceRig(id);
  return <span ref={root} data-pose={pose} data-rig={rig ? id : undefined} aria-hidden="true"
    className={`wp ui-av ${className ?? ""}`} style={{ width: size, height: size }}>
    {rig ? <WorkPose pose={pose} rig={rig} /> : <>
      <img className="ui-av" data-own={own ? "1" : undefined} src={src} width={size} height={size} alt="" draggable={false} />
      <Corner pose={pose} />
    </>}
  </span>;
});

export function LiveAvatar({ chat, ...props }: Props & { chat?: Chat }) {
  const { pose, wake } = scene(chat, Date.now());
  useWakeAt(wake ?? null);
  return pose ? <Moving {...props} pose={pose} /> : <Avatar {...props} />;
}
