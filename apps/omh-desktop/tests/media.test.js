import test from "node:test"
import assert from "node:assert/strict"
import { draftFiles, gallery, imageList, imageMarkdown, videoGallery, videoList, videoMarkdown } from "../ui/media.js"
import { readPhoto, readVideo } from "../ui/mediaPreview.js"
import { conversation, observe } from "../ui/state.js"
import { transcript } from "../ui/render.js"

const images = Array.from({length: 6}, (_, i) => ({ name: "화면 " + i + ".png", ref: "media-" + i }))
const tiles = html => (html.match(/class="photoTile"/g) || []).length

test("restoring an image-only message preserves each image, attached documents and adjacent context", () => {
  const c = conversation({ history: [
    { role: "user", images, content: [{ type: "image_url" }], documents: ["메모.txt"], omh_context: "<native>" },
    { role: "assistant", content: "", images: [images[1]] },
  ] })
  const html = transcript(c)
  assert.equal(tiles(html), 7)
  assert.match(html, /sent-0.*메모.txt.*omhContext.*OMH context.*&lt;native&gt;.*answer-1/s)
  assert.doesNotMatch(html, /\[Image\]|data-selection|class="user"|<native>|copy:1/)
  assert.equal(c.messages[0].images[5].ref, "media-5")
})

test("admitted image events replace provisional text and never grant file selection", () => {
  const c = conversation()
  observe(c, "message.start", { turn_id: "turn" })
  observe(c, "message.delta", { text: "![rendering…]" })
  observe(c, "message.interim", { text: "", images: [images[1]], already_streamed: true })
  observe(c, "tool.start", { name: "vision_analyze", tool_id: "one" })
  observe(c, "tool.complete", { name: "vision_analyze", tool_id: "one", images, result: {success:true} })
  observe(c, "message.delta", { text: "old" })
  assert.equal(observe(c, "message.complete", { turn_id: "stale", images }), false)
  observe(c, "message.complete", { text: "", images: [{ ...images[0], selection: true }] })
  const html = transcript(c)
  assert.equal(tiles(html), 8)
  assert.match(html, /Viewed 6 images/)
  assert.doesNotMatch(html, /rendering|old|data-selection/)
  const mediaOnly = conversation()
  observe(mediaOnly, "message.complete", { images })
  assert.equal(tiles(transcript(mediaOnly)), 6)
})

test("Markdown captions, remote links and code remain distinct from local previews", () => {
  const code = String.fromCharCode(96)
  const story = "새 화면 ![두 번째](folder/a%20(2).png) ![diagram](<out/한 글.jpg>)\n" +
    code + "![sample](a.png)" + code + "\n![Remote](https://example.org/a.png)\n" +
    code.repeat(3) + "md\n![code](code.png)\n" + code.repeat(3)
  const html = transcript(conversation({ history: [{role:"assistant", text:story}] }))
  assert.equal(tiles(html), 2)
  assert.match(html, /data-photo="folder\/a \(2\).png"/)
  assert.match(html, /data-photo="out\/한 글.jpg"/)
  assert.match(html, /data-action="url" data-url="https:\/\/example.org\/a.png"/)
  assert.doesNotMatch(html, /src="https:|data-photo="(?:a|code).png"/)
  assert.equal(imageMarkdown("![a](bad%zz.png)").images.length, 0)
})

test("preview control and removal are separate and labels are escaped", () => {
  const draft = draftFiles({ files: ['/p/a".png', "/p/report.pdf", "/p/한글.gif"] })
  assert.equal(tiles(draft), 2)
  assert.match(draft, /data-selection="true".*?<\/button><button .*?data-action="remove:0"/)
  assert.match(draft, /a&quot;.png/)
  assert.match(draft, /report.pdf.*remove:1.*한글.gif.*remove:2/)
  const html = gallery([{ name: '" onclick="x', ref: 'a" data-selection="true' }], "x", "Expanded")
  assert.doesNotMatch(html, /onclick="x| data-selection="true/)
  assert.equal(imageList(["https://example.org/a.png", "//remote/p.png", "file:///b.png",
    "javascript:alert(1)", "data:image/png;base64,abc"].map(ref => ({ ref }))).length, 0)
})

test("an ungranted selection and an unsupported response cannot be used as thumbnail sources", async () => {
  await assert.rejects(readPhoto({ files:[] }, { ref: "/p/old.png", selection: true }, null), /removed/)
  await assert.rejects(readPhoto({}, { ref: "out.png" }, null), /conversation/)
  await assert.rejects(readPhoto(conversation(), { ref: "out.png", workspace: true },
    { path: "out.png", src: "https://example.org/a.png" }), /Unsupported/)
})

test("assistant videos render inline video cards and reject unsafe video refs or streams", async () => {
  const clip = { name: "Dark-Sanctuary-쇼츠-v1.mp4", ref: "video-abc123" }
  const c = conversation({ history: [
    { role: "assistant", content: "`/Users/me/Downloads/shorts/Dark-Sanctuary-쇼츠-v1.mp4`", videos: [clip] },
  ] })
  const html = transcript(c)
  assert.match(html, /class="videoGroup"/)
  assert.match(html, /data-video="video-abc123"/)
  assert.match(html, /<video class="chatVideo" controls playsinline preload="metadata" hidden><\/video>/)
  assert.match(html, /Dark-Sanctuary-쇼츠-v1\.mp4/)
  assert.match(html, /data-action="videoExpand"/)

  const live = conversation()
  observe(live, "message.start", { turn_id: "v1" })
  observe(live, "message.complete", { text: "Done", videos: [clip] })
  assert.match(transcript(live), /data-video="video-abc123"/)

  const md = videoMarkdown("Watch ![Demo](out/demo%20clip.mp4) and ![Web](https://example.org/v.mp4) and `![Code](a.mp4)`")
  assert.equal(md.videos.length, 1)
  assert.equal(md.videos[0].ref, "out/demo clip.mp4")
  assert.match(md.text, /\[Web\]\(https:\/\/example\.org\/v\.mp4\)/)
  assert.match(md.text, /`!\[Code\]\(a\.mp4\)`/)

  assert.equal(videoList(["https://example.org/a.mp4", "file:///a.mp4", "javascript:x"].map(ref => ({ ref }))).length, 0)
  await assert.rejects(readVideo({}, "video-abc123"), /conversation/)
})
