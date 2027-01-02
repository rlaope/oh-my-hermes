import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { POOL } from "./Avatar";
import { faceRig } from "./faceRig";
import { Corner, WorkPose } from "./WorkPose";

const draw = (id: (typeof POOL)[number], pose: "stuck" | "done" | "hello") => renderToStaticMarkup(<WorkPose rig={faceRig(id)!} pose={pose} />);

it("draws every built-in face stopped, finished and greeting with no broken number", () => {
  for (const id of POOL) {
    for (const pose of ["stuck", "done", "hello"] as const) expect(draw(id, pose), `${id} ${pose}`).not.toMatch(/NaN|undefined/);
    // the state is in the drawing itself, so it reads with motion off
    expect(draw(id, "stuck")).toContain("#f0a53a");
    expect(draw(id, "done")).toContain("#2fa56f");
  }
});

it("marks a personal picture's corner, and leaves it alone for a greeting", () => {
  expect(renderToStaticMarkup(<Corner pose="stuck" />)).toContain("#f0a53a");
  expect(renderToStaticMarkup(<Corner pose="done" />)).toContain("#2fa56f");
  expect(renderToStaticMarkup(<Corner pose="hello" />)).not.toContain("<path");
});
