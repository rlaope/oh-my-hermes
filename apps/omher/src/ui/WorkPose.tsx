import type { Pose } from "../state/avatarScene";
import type { Rig } from "./faceRig";

function Wings() {
  const feather = "M-1.1 7.8Q-5.8 8.3 -9.1 4.4L-5.3 4.7Q-12 3.6 -14.2 -.8L-6.7 .8Q-14.8 -1 -17.7 -8Q-13.7 -6 -7 -5C-1.8 -4.1 -1 -1.6 -1.1 7.8Z";
  return <g fill="#f6f8ff"><path d={feather} /><path d={feather} transform="scale(-1 1)" /></g>;
}

function Dots() {
  return <g fill="currentColor">{[-1, 0, 1].map(i =>
    <circle key={i} cx={i * 13} r="3.6" className="wp-dot" style={{ animationDelay: `${i * .16}s` }} />,
  )}</g>;
}

const Alert = () => <>
  <circle r="18" fill="#f0a53a" stroke="#fff6e4" strokeWidth="3" /><path d="M0 -9V2" stroke="#3b2608" strokeWidth="5" /><circle cy="9.5" r="2.9" fill="#3b2608" />
</>;
const Check = () => <>
  <circle r="18" fill="#2fa56f" stroke="#effff7" strokeWidth="3" /><path d="M-8 .5L-2.5 6.5L8.5 -5.5" fill="none" stroke="white" strokeWidth="5" strokeLinejoin="round" />
</>;

// A personal picture keeps its own crop, scale and pixels; only the corner moves.
export function Corner({ pose }: { pose: Pose }) {
  return <svg className="wp-corner" viewBox="-23 -23 46 46" aria-hidden="true" strokeLinecap="round">
    {pose === "stuck" ? <Alert /> : pose === "done" ? <Check /> : pose === "hello" ? null : pose === "run" ? <>
      <path d="M-16 -13H16L14 9H-14Z" fill="#62718d" stroke="#c8d1e0" strokeWidth="2" />
      <path d="M-19 11H19" stroke="#d3dfef" strokeWidth="4" /><g transform="scale(.59)"><Wings /></g>
    </> : pose === "write" ? <>
      <path d="M-14 15L-11 4L10 -17L18 -9L-3 12Z" fill="#f5c065" />
      <path d="M8 -15L12 -19L20 -11L16 -7Z" fill="#ef8076" /><path d="M-14 15L-11 4L-3 12Z" fill="#ffebd9" />
    </> : pose === "read" ? <>
      <path d="M-19 -10Q-8 -14 0 -7Q9 -14 19 -10V11Q7 9 0 14Q-7 9 -19 11Z" fill="#fff0d1" />
      <path d="M0 -7V13" stroke="#ac9075" strokeWidth="2.5" /><path d="M9 -11V2L13 -1L15 0V-11Z" fill="#dd8060" />
    </> : pose === "search" ? <>
      <path d="M4 5L15 16" stroke="#dcb180" strokeWidth="8" />
      <circle cx="-4" cy="-4" r="12" fill="#4d6b7d" stroke="#c7e8fa" strokeWidth="4" />
      <path d="M-10 -6L-6 -10" stroke="white" strokeWidth="3" />
    </> : <g color="#394563">
      {pose === "reply" ? <path d="M-19 -14H19V10H-4L-13 18V10H-19Z" fill="#f3f5ff" /> : <ellipse rx="21" ry="13" fill="#bbc8e4" />}
      <Dots />
    </g>}
  </svg>;
}

function Laptop({ skin, shadow }: Rig) {
  return <>
    <path d="M36 81L61 74L98 79L74 90Z" fill="#c5cee0" />
    <path d="M35 81L74 87L99 79Q99 83 95 85L75 92L39 86Q35 85 35 81" fill="#74809b" />
    <path d="M44 80l22 3M49 78l22 3M54 76l22 3" stroke="#586479" />
    <ellipse className="wp-tap far" cx="65" cy="75" rx="7" ry="5" fill={skin} />
    <g transform="translate(42 77) rotate(13)"><g className="wp-tap">
      <ellipse cx="-1" cy="1" rx="11" ry="6.7" fill={shadow} /><ellipse rx="10.6" ry="6.3" fill={skin} />
    </g></g>
    <path d="M63 86L72 53Q73 49 77 48L101 44Q104 44 103 48L96 81Q95 83 92 84L70 90Z" fill="#afbed2" />
    <path d="M66 86L74 54Q75 51 78 50L102 46Q105 46 104 49L97 81Q96 84 93 85L71 90Q65 91 66 86Z" fill="#46516a" />
    <g transform="matrix(.61 -.116 -.13 .67 85 67)"><Wings /></g>
  </>;
}

function Book() {
  return <>
    <path d="M8 73L38 67L49 74L78 64L98 85L61 99L17 93Z" fill="#92624c" />
    <path d="M9 72L33 68L50 75L78 63L96 82L96 86L61 97L18 91Z" fill="#c4a994" />
    <path d="M8 71Q29 64 48 74L61 96Q44 86 18 88Z" fill="#fff5df" />
    <path d="M48 74Q58 65 78 63L95 83Q73 84 61 96Z" fill="#f6e5cc" />
    <path d="M48 74L61 95M27 74Q36 74 43 77M30 79Q39 79 46 82M61 74L76 70M65 79L80 75" fill="none" stroke="#b39c8d" strokeWidth="1.8" />
    <g transform="translate(48 74) rotate(-30)"><path className="wp-page" d="M0 0Q14 -2 31 6L32 32Q15 24 0 25Z" fill="#fff6e7" stroke="#d4ba9e" /></g>
    <path d="M34 87L36 96L39 93L43 95L41 88Z" fill="#e57353" />
  </>;
}

export function WorkPose({ rig, pose }: { rig: Rig; pose: Pose }) {
  const { skin, shadow, adjust, x, y } = rig;
  const hand = (cx: number, cy: number, angle: number) => <g transform={`translate(${cx} ${cy}) rotate(${angle})`}>
    <ellipse cx="-.7" cy="1.1" rx="9" ry="6.6" fill={shadow} /><ellipse rx="9" ry="6.5" fill={skin} />
  </g>;
  // Body pivot and gaze target are independent: the eyes track the page, not the head bob.
  const [transform, gx, gy, width] = ({
    focus: ["translate(48 52) rotate(-7) scale(.96 .95)", 55, y - 4, .94],
    run: ["translate(37 81) rotate(13) scale(.86 .85) translate(0 -40)", 60, 56 + adjust, .84],
    read: ["translate(46 39) rotate(-9) scale(.82 .79)", 54, 60 + adjust * .48, .95],
    write: ["translate(34 42) rotate(8) scale(.83)", 54, 55 + adjust * .55, .94],
    search: ["translate(36 45) rotate(6) scale(.83)", 57, 57 + adjust, .95],
    stuck: ["translate(47 56) rotate(-7) scale(.94 .88)", 46, y + 3, .94],
    done: ["translate(50 50) scale(.96)", 50, y, 1],
    hello: ["translate(47 52) rotate(-5) scale(.96)", 52, y - 1, .98],
    reply: ["translate(39 59) rotate(-9) scale(.83 .82)", 56, y - 2, .91],
  } as const)[pose];
  return <svg viewBox="-10 -10 120 120" width="100%" height="100%" aria-hidden="true" strokeLinecap="round">
    <g className="wp-body"><g transform={`${transform} translate(-50 -50)`}>
      <image href={rig.body} width="100" height="100" />
      <g transform={`translate(${gx + .45 * (x - 50)} ${Math.min(gy, y + 6)}) scale(${width} 1)`}>
        <g className="wp-gaze"><g className={rig.curved || pose === "done" ? undefined : "wp-blink"}>
          {pose === "done" ? [-1, 1].map(i => <path key={i} d={`M${i * rig.gap / 2 - 6} 2.5q6 -9.5 12 0`} fill="none" stroke="#14151c" strokeWidth="4.2" />)
            : <image href={rig.eyes} x={-x} y={-y} width="100" height="100" />}
        </g></g>
        {/* inner ends up: worried, and still so when nothing moves */}
        {pose === "stuck" && [-1, 1].map(i => <path key={i} d={`M${i * (rig.gap / 2 + 6)} -11L${i * (rig.gap / 2 - 5)} -17`} stroke="#14151c" strokeWidth="3.4" />)}
      </g>
    </g></g>
    {pose === "run" && <Laptop {...rig} />}
    {pose === "read" && <Book />}
    {pose === "focus" && <>
      {hand(52, 74 + adjust, -33)}<g transform="translate(84 17) rotate(-20) scale(.8)" color="#b3acd4"><Dots /></g>
    </>}
    {pose === "write" && <>
      <path d="M16 77L71 69L94 91L35 102Z" fill="#baa28c" /><path d="M15 75L71 67L93 89L35 99Z" fill="#fff4de" />
      <path className="wp-ink" d="M48 80l14 -2M51 85l14 -2M54 90l14 -2" stroke="#807a79" strokeWidth="2" />
      {hand(26, 78, 17)}<g className="wp-pen">
        <g transform="translate(48 80) rotate(32)">
          <path d="M0 0L-5 -12V-51H5V-12Z" fill="#fabd56" /><path d="M0 0L-5 -12H5Z" fill="#dcc4a6" />
          <path d="M-2 -4L0 0L2 -4Z" fill="#393535" /><path d="M-5 -51V-58H5V-51Z" fill="#ec7975" />
          <path d="M-5 -51H5V-47H-5Z" fill="#b0b3c0" />
        </g>{hand(60, 67, 20)}
      </g>
    </>}
    {pose === "search" && <g className="wp-lens">
      <path d="M65 72l14 16" stroke="#c48e57" strokeWidth="9" />
      <circle cx="54" cy="58" r="19" fill="#395669" stroke="#b6d5e9" strokeWidth="3.3" />
      <circle cx="54" cy="58" r="15.5" fill="#5983a2" />
      <path d="M43 56q2 -8 9 -9" stroke="#d1eff8" strokeWidth="3" fill="none" />
      {rig.curved ? <path d="M50 57Q54 62 60 57" stroke="#151828" fill="none" strokeWidth="4" /> : <>
        <ellipse cx="55" cy="59" rx="6" ry="8" fill="#181a27" /><circle cx="57" cy="56" r="2" fill="white" />
      </>}{hand(70, 78, -32)}
    </g>}
    {pose === "stuck" && <>
      <path className="wp-drop" d="M17 26Q25 37 17 41Q8 39 17 26Z" fill="#8fd0f5" stroke="#e4f6ff" strokeWidth="1.6" />
      <g transform="translate(91 87) scale(.9)"><Alert /></g>
    </>}
    {pose === "done" && <g transform="translate(91 87) scale(.9)"><Check /></g>}
    {pose === "hello" && <g className="wp-wave">{hand(85, 53, -52)}</g>}
    {pose === "reply" && <>
      <g className="wp-wave">{hand(74, 67, -48)}</g>
      <path d="M42 16Q42 4 54 4H89Q101 4 101 16V23Q101 35 89 35H67Q61 41 52 42L54 35Q42 34 42 23Z" fill="#e1e6f3" />
      <g transform="translate(71 20)" color="#48516a"><Dots /></g>
    </>}
  </svg>;
}
