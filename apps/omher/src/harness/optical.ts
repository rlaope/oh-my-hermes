// Optical size of each mark file in src/assets/agents. Vendors draw their marks to different weights inside the same
// square (OmO's cat face and pi's blocks paint three fifths of their box, Roo Code's kangaroo a fifth), so at one box
// size some read as blocks and others as specks. Each value scales the drawing inside its box (the box never changes,
// so no row moves): measured as the share of the box a mark paints at 256px, then scaled toward 36% painted, never
// below 0.8 and never past the box's edge. A mark that already spans its box edge to edge (Roo Code, Windsurf, Grok,
// Kimi, Gemini CLI's frame) cannot grow without spilling into the text beside it, so it stays at 1 and the heavy
// marks come down to meet it instead. A file not listed draws at 1.
const SCALE: Record<string, number> = {
  "amp-color.svg": 0.95,
  "claudecode-color.svg": 0.9,
  "cline.svg": 0.8,
  "cursor.svg": 0.85,
  "gemini-color.svg": 1.05,
  "goose.svg": 0.95,
  "grokbot.svg": 0.8,
  "hermes-agent.svg": 0.8,
  "junie.svg": 0.85,
  "kilocode.svg": 0.95,
  "omh.png": 0.85,
  "omh.svg": 0.95,
  "omo.svg": 0.8,
  "omp.svg": 0.95,
  "opencode.svg": 0.95,
  "pi.svg": 0.8,
  "qwen.svg": 0.85,
  "trae.svg": 0.9,
};

/** How much to scale the drawing in `file` inside its box (1 = as published). */
export function opticalScale(file: string): number {
  return SCALE[file] ?? 1;
}

/** Every file with its own scale (for the asset test). */
export const OPTICAL_FILES: readonly string[] = Object.keys(SCALE);
