import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { showsActions, WithActions } from "./Media";
import type { MediaFile } from "../../lib/protocol";

const clip: MediaFile = { path: "/w/out/demo.mp4", name: "demo.mp4", mime: "video/mp4", size: 6_164_785 };

describe("a picture or video the bot sent", () => {
  it("gets a row under it in the desktop app: name, size, Open, Show in Finder, Copy path", () => {
    const html = renderToStaticMarkup(
      <WithActions file={clip} kind="video" desktop>
        <video className="media-video" />
      </WithActions>,
    );
    expect(html).toContain('data-testid="media-box"');
    expect(html).toContain('data-testid="media-actions"');
    expect(html).toContain("demo.mp4");
    expect(html).toContain('data-testid="media-open"');
    expect(html).toContain('data-testid="media-reveal"');
    expect(html).toContain('data-testid="media-copy"');
    // the row follows the tile, in one box
    expect(html.indexOf("media-video")).toBeLessThan(html.indexOf("media-actions"));
  });

  it("stays a bare tile where nothing can be opened: a browser, or a file on another computer", () => {
    const bare = (file: MediaFile, desktop: boolean) =>
      renderToStaticMarkup(
        <WithActions file={file} kind="image" desktop={desktop}>
          <img alt="" />
        </WithActions>,
      );
    expect(bare(clip, false)).toBe('<img alt=""/>');
    expect(bare({ ...clip, remote: true }, true)).toBe('<img alt=""/>');
    expect(showsActions(clip, true)).toBe(true);
    expect(showsActions({ ...clip, remote: true }, true)).toBe(false);
    expect(showsActions(clip, false)).toBe(false);
  });
});
