import { memo, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { facePicture } from "../addbot/faces";
import { useWakeAt } from "../elsewhere/useNow";
import { scene, type Pose } from "../state/avatarScene";
import { getStore, type Chat } from "../state/store";
import { Avatar, faceIdFor, POOL, useAvatar, type FaceId } from "./Avatar";
import { faceRig } from "./faceRig";
import { expire, moving, nextMotion, SETTLE_MS, still, SWAP_MS, type Motion } from "./faceMotion";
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
const Moving = memo(function Moving({ bot, size, className, motion }: Props & { motion: Motion }) {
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
  const settling = !motion.pose;
  // Every pose on screen is one layer keyed by its name: the current one on top, the ones it replaces fading out under
  // it. A pose that comes back mid-fade keeps its element and turns around from where it is (an opacity transition, not
  // a keyframe that restarts), so A → B → A never flashes B or starts A over. As the work ends the last pose settles
  // and the resting face fades in under it.
  const layers = [...motion.out, ...(motion.pose ? [motion.pose] : [])];
  const role = (p: Pose) => p === motion.pose ? "wp-cur" : settling && p === motion.out[motion.out.length - 1] ? "wp-cur wp-leave" : "wp-out";
  const picture = <img className="ui-av" data-own={own ? "1" : undefined} src={src} width={size} height={size} alt="" draggable={false} />;
  return <span ref={root} data-pose={motion.pose} data-settle={settling ? motion.out[motion.out.length - 1] : undefined}
    data-rig={rig ? id : undefined} aria-hidden="true" className={`wp ui-av ${className ?? ""}`} style={{ width: size, height: size }}>
    {rig ? <>
      {motion.rest && <span key="rest" className={`wp-rest ${motion.rest === "out" ? "wp-out" : "wp-in"}`}>{picture}</span>}
      {layers.map(p => <Fade key={p} className={role(p)} layer={p}><WorkPose pose={p} rig={rig} /></Fade>)}
    </> : <>
      {/* a personal picture never moves or doubles: only its corner icon hands over */}
      {picture}
      {layers.map(p => <Fade key={p} className={`${role(p)} wp-cn`} layer={p}><Corner pose={p} /></Fade>)}
    </>}
  </span>;
});

/** One layer of a face. It mounts invisible; its hidden style is computed once before it turns visible, so the browser
 *  runs the fade-in transition instead of drawing the layer straight at full opacity. */
function Fade({ className, layer, children }: { className: string; layer: Pose; children: ReactNode }) {
  const ref = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const node = ref.current!;
    void getComputedStyle(node).opacity;
    node.setAttribute("data-shown", "");
  }, []);
  return <span ref={ref} className={className} data-layer={layer}>{children}</span>;
}

/** The pose on screen through its hand-overs: a short cross-fade on every change, a settle when the work ends. */
function useMotion(pose: Pose | undefined): Motion {
  const [motion, setMotion] = useState<Motion>(() => still(pose));
  const next = nextMotion(motion, pose);
  if (next !== motion) setMotion(next);
  useEffect(() => {
    if (!moving(motion)) return;
    const n = motion.n;
    const timer = setTimeout(() => setMotion(m => expire(m, n)), motion.pose ? SWAP_MS : SETTLE_MS);
    return () => clearTimeout(timer);
  }, [motion]);
  return next;
}

export function LiveAvatar({ chat, ...props }: Props & { chat?: Chat }) {
  const { pose, wake } = scene(chat, Date.now());
  useWakeAt(wake ?? null);
  const motion = useMotion(pose);
  return motion.pose || motion.out.length ? <Moving {...props} motion={motion} /> : <Avatar {...props} />;
}

/** Live working-face avatar driven by an observed pose (used for Room member activity, active Board cards, and Workbenches). */
export function PoseAvatar({ pose, ...props }: Props & { pose?: Pose }) {
  const motion = useMotion(pose);
  return motion.pose || motion.out.length ? <Moving {...props} motion={motion} /> : <Avatar {...props} />;
}
