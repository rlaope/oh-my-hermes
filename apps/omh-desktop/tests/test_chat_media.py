"""Image projection, preview authority and live/history parity across Desktop RPCs."""

from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from bridge import Connection
from chat_media import Media
from omh.tui.gateway import Event
import protocol

PNG = (Path(__file__).resolve().parents[1] / "src-tauri/icons/32x32.png").read_bytes()
ENCODED = base64.b64encode(PNG).decode("ascii")
URI = "data:image/png;base64," + ENCODED


class ChatMediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "workspace"
        self.folder.mkdir()
        self.home = self.root / ".hermes"
        self.home.mkdir()
        self.peer = Mock()
        self.events = []
        self.conn = Connection(self.peer, {"HERMES_HOME": str(self.home), "HOME": str(self.root)},
                               {"profile": "default"}, lambda *args: self.events.append(args))
        self.addCleanup(self.conn.close)
        self.peer.call.return_value = {"session_id": "live", "stored_session_id": "db"}
        self.conn.handle("session.create", {"cwd": str(self.folder), "project": "folder"})

    def preview(self, ref, **params):
        return self.conn.handle("media.read", {"session_id": "live", "ref": ref, **params})

    def history(self, rows, **extra):
        self.peer.call.return_value = {"messages": rows, **extra}
        return self.conn.handle("session.history", {"session_id": "live"})["history"]

    def photo(self, relative, data=PNG):
        p = self.folder / relative
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_small_preview_reads_its_size_and_rejects_mid_read_changes(self):
        path = self.photo("small.png")
        fdopen = os.fdopen
        sizes = []

        @contextmanager
        def reader(*args):
            with fdopen(*args) as stream:
                def read(size):
                    sizes.append(size)
                    data = stream.read(size)
                    if len(sizes) == 2:
                        with path.open("ab") as writer:
                            writer.write(b"changed")
                    return data

                yield Mock(wraps=stream, read=read)

        with patch("chat_media.os.fdopen", reader):
            self.assertEqual(self.preview(path.name)["src"], URI)
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.preview(path.name)
        self.assertEqual(sizes, [len(PNG) + 1, len(PNG) + 1])

    def test_display_name_is_separate_from_user_text_on_resume_and_documents(self):
        self.peer.call.return_value = {"status": "started"}
        response = self.conn.handle("prompt.submit", {"session_id": "live", "text": "Hello",
                                                      "display_name": "김희망"})
        sent = self.peer.call.call_args.args[1]["text"]
        self.assertEqual(sent, "Hello\n\n" + response["name_context"])
        self.assertIn("김희망", sent)
        flattened = " ".join(sent.split())
        self.peer.call.return_value = {"sessions": [{"id": "live", "title": sent, "preview": flattened[:50]}]}
        session, = protocol.session_list(self.peer.call, "default")["sessions"]
        self.assertEqual(session["title"], "Hello")
        self.assertEqual(session["preview"], "Hello")
        self.peer.poll.return_value = [Event("session.title", "live", {"title": flattened[:50]})]
        self.conn.poll()
        self.assertEqual(self.events[-1][1]["title"], "Hello")
        user, assistant, unchanged = self.history([
            {"role": "user", "content": sent + "\n@file:.hermes/attachments/report.pdf"},
            {"role": "assistant", "content": sent},
            {"role": "user", "content": sent + " more"},
        ])
        self.assertEqual(user["content"], "Hello")
        self.assertEqual(user["documents"], ["report.pdf"])
        self.assertEqual(user["omh_context"], response["name_context"])
        self.assertEqual(assistant["content"], sent)
        self.assertEqual(unchanged["content"], sent + " more")
        metadata = "\n\n" + protocol._CONTEXT + "\nadditional details\n</omh-context>"
        for prompt in [[{"type": "text", "text": sent + metadata}],
                       "```\n" + sent + metadata, sent + "\n@file:unrecognized"]:
            message, = self.history([{"role": "user", "content": prompt}])
            self.assertIn("Hello", message["content"])
            self.assertNotIn("김희망", message["content"])
            self.assertIn("김희망", message["omh_context"])

    def test_no_name_on_commands_and_reject_unusable_names_before_staging(self):
        self.peer.call.return_value = {"status": "started"}
        for body, queued in [("/dag check", False), ("pending", True)]:
            protocol.send(self.peer.call, "live", body, queued, [], display_name="Casey")
            self.assertEqual(self.peer.call.call_args.args[1]["text"], body)
        self.peer.call.reset_mock()
        for name in ["", "a" * 33, "A]\n/DAG", "A\u202e", ["x"]]:
            with self.assertRaises(ValueError):
                protocol.send(self.peer.call, "live", "hello", False, [], display_name=name)
        self.peer.call.assert_not_called()

    def test_live_upload_survives_native_release_and_is_scoped_to_the_session(self):
        source = self.photo("capture.png")
        target = self.photo(self.home / "cache/images/upload_nonce.png")
        self.peer.call.side_effect = [{"path": str(target)}, {"status": "started"}]
        response = self.conn.handle("prompt.submit", {"session_id": "live", "text": "Review",
                                                     "attachments": [str(source)]})
        source.unlink()
        self.assertNotIn(str(target), json.dumps(response))
        image, = response["images"]
        self.assertEqual(self.preview(image["ref"])["src"], URI)
        with self.assertRaises(ValueError):
            self.preview(str(target))
        self.conn.listed["remote"] = {"source": "telegram"}
        for sid in ("remote", "unlisted"):
            with self.assertRaises(ValueError):
                self.preview(image["ref"], session_id=sid)
        with self.assertRaises(ValueError):
            Media(self.home).read("live", image["ref"], str(self.folder))

    def test_persisted_attachment_quotes_unicode_repeated_markers_and_changed_hash(self):
        digest = hashlib.sha256(PNG).hexdigest()
        stored = self.photo(self.home / "cache/documents/native-inputs" / digest / "자료 1.png")
        other = self.photo("two.png")
        row, = self.history([{"role": "user", "text":
                             f"오늘\n@image:`{stored}`\n[Image attached at: {other}]\n[screenshot]\n[screenshot]"}])
        self.assertEqual(row["content"], "오늘")
        self.assertEqual([item["name"] for item in row["images"]], ["자료 1.png", "two.png"])
        self.assertEqual([self.preview(i["ref"])["src"] for i in row["images"]], [URI, URI])
        stored.write_bytes(PNG + b"changed")
        with self.assertRaises(ValueError):
            self.preview(row["images"][0]["ref"])

    def test_hermes_retained_hardlink_requires_session_reference_and_matching_digest(self):
        digest = hashlib.sha256(PNG).hexdigest()
        stored = self.photo(self.home / "cache/documents/native-inputs" / digest / "upload_one.png")
        friendly = stored.parents[2] / "files" / "friendly-name.png"
        friendly.parent.mkdir()
        os.link(stored, friendly)
        self.assertEqual(stored.stat().st_nlink, 2)
        row, = self.history([{"role": "user", "text": f"Review\n@image:{stored}"}])
        image, = row["images"]
        self.assertEqual(self.preview(image["ref"])["src"], URI)
        with self.assertRaises(ValueError):
            self.preview(str(stored))
        with self.assertRaises(ValueError):
            self.preview(image["ref"], session_id="other")
        offline = Media(self.home)
        reference, = offline.images("saved", [str(stored)])
        self.assertEqual(offline.read("saved", reference["ref"])["src"], URI)
        # A linked alias in the flat image cache has no content identity.
        flat = self.home / "cache/images/linked.png"
        flat.parent.mkdir()
        os.link(stored, flat)
        reference, = offline.images("saved", [str(flat)])
        with self.assertRaises(ValueError):
            offline.read("saved", reference["ref"])
        friendly.write_bytes(PNG + b"changed")
        with self.assertRaises(ValueError):
            self.preview(image["ref"])

    def test_embedded_only_answer_including_structured_base64_is_not_lost_or_inlined(self):
        rows = self.history([
            {"role": "assistant", "content": [
                {"type": "reasoning", "text": "hidden"},
                {"type": "image_url", "image_url": {"url": URI}}]},
            {"role": "assistant", "content": [{"type": "text", "text": "First"},
                                              {"type": "image", "source": {
                                                  "type": "base64", "media_type": "image/png", "data": ENCODED}}]},
            {"role": "assistant", "text": "Reply\n" + URI},
            {"role": "user", "content": [{"type": "text", "text": "see\n@image:/old/original.png"},
                                         {"type": "input_image", "image_url": URI}]},
        ])
        self.assertEqual([row["content"] for row in rows], ["", "First", "Reply", "see"])
        self.assertNotIn(ENCODED, json.dumps(rows))
        for row in rows:
            image, = row["images"]
            self.assertEqual(self.preview(image["ref"])["src"], URI)

    def test_named_tool_media_appears_once_and_failed_images_or_stdout_are_not_projected(self):
        path = str(self.photo("shot.png"))
        args = {"image_url": path}
        result = {"meta": {"screenshot_path": path},
                  "content": [{"type": "image_url", "image_url": {"url": URI}}]}
        self.peer.poll.return_value = [Event("tool.complete", "live", {
            "name": "vision_analyze", "args": args, "image_path": path, "result": result,
        })]
        self.conn.poll()
        _, payload = self.events[-1]
        image, = payload["images"]
        self.assertNotIn(ENCODED, json.dumps(payload))
        Path(path).unlink()
        self.assertEqual(self.preview(image["ref"])["src"], URI)
        rows = self.history([
            {"role": "tool", "name": "terminal", "content": "Created " + path},
            {"role": "tool", "name": "vision_analyze", "args": args, "content": '{"isError":true}'},
            {"role": "tool", "name": "view_image", "args": {"path": path}, "status": "failed"},
            {"role": "user", "text": "```\n@image:shot.png\n```"},
        ])
        for row in rows:
            self.assertNotIn("images", row)

    def test_compact_resume_recovers_only_unique_matching_tool_image_metadata(self):
        path = self.photo(self.home / "cache/generated/images/diagram.png")
        row = {"role": "tool", "name": "image_generate", "tool_call_id": "a"}
        saved = {"role": "tool", "tool_name": "image_generate", "tool_call_id": "a",
                 "content": json.dumps({"image": str(path), "note": "private result"})}
        result, = self.history([row], stored_messages=[saved])
        self.assertEqual(self.preview(result["images"][0]["ref"])["src"], URI)
        self.assertNotIn("private result", json.dumps(result))
        for display in self.history([row, row], stored_messages=[saved]):
            self.assertNotIn("images", display)
        for stored in ([saved, saved], [dict(saved, tool_name="other")], [dict(saved, tool_call_id="other")]):
            self.assertNotIn("images", self.history([row], stored_messages=stored)[0])

    def test_successful_scratch_view_is_bound_to_its_session_and_file(self):
        path = self.photo(self.home / "cache/scratch/dhm-motion.jpg")
        receipt = "Image loaded into your context — you can see it natively now.\n[screenshot]"
        row = {"role": "tool", "name": "vision_analyze", "tool_call_id": "view-1",
               "args": {"image_url": str(path)}}
        self.peer.poll.return_value = [Event("tool.complete", "live", {**row, "result": receipt})]
        self.conn.poll()
        live = self.events[-1][1]["images"][0]["ref"]
        self.assertEqual(self.preview(live)["src"], URI)
        saved = {"role": "tool", "tool_name": "vision_analyze", "tool_call_id": "view-1",
                 "content": receipt}
        display, = self.history([row], stored_messages=[saved])
        restored = display["images"][0]["ref"]
        self.assertEqual(self.preview(restored)["src"], URI)
        with self.assertRaises(ValueError):
            self.conn.media.read("other", restored)
        with self.assertRaises(ValueError):
            self.conn.media.read("live", restored, cache=False)
        with self.assertRaises(ValueError):
            self.preview(str(path))
        # The path may be reused by a later tool. Its old handle cannot show new bytes.
        path.write_bytes(PNG + b"replaced")
        for ref in (live, restored):
            with self.assertRaises(ValueError):
                self.preview(ref)

    def test_scratch_requires_observed_view_receipt_and_regular_local_image(self):
        path = self.photo(self.home / "cache/scratch/dhm-all.jpg")
        media = self.conn.media
        for row, content in (
            ({"role": "tool", "name": "vision_analyze", "args": {"image_url": str(path)}}, ""),
            ({"role": "tool", "name": "terminal", "args": {"path": str(path)}}, {"image_path": str(path), "success": True}),
            ({"role": "assistant"}, f"![Image]({path})"),
            ({"role": "user"}, f"@image:{path}"),
        ):
            images, _ = media.project("live", row, content)
            for image in images:
                with self.assertRaises(ValueError):
                    self.preview(image["ref"])
        for result in ({"success": False}, {"success": True, "error": "failed"}):
            images, _ = media.project("live", {"role": "tool", "name": "view_image", "args": {"path": str(path)}}, result)
            self.assertEqual(images, [])
        link = path.with_name("linked.jpg")
        link.symlink_to(path)
        for target in (link, self.photo(self.home / "cache/scratch/.hidden.jpg"),
                       self.photo(self.root / "outside.jpg")):
            images, _ = media.project("live", {"role": "tool", "name": "view_image",
                                             "args": {"path": str(target)}}, {"success": True})
            with self.assertRaises(ValueError):
                self.preview(images[0]["ref"])

    def test_staged_document_names_survive_resume_without_hiding_user_references(self):
        staged = self.home / "attachments/release notes.txt"
        image = self.photo(self.home / "images/photo.png")
        row, = self.history([{"role": "user", "text": (
            f"Compare\n@file:local.txt\n@file:`{staged}`\n@file:.hermes/attachments/table.csv\n@image:{image}")}])
        self.assertEqual(row["content"], "Compare\n@file:local.txt")
        self.assertEqual(row["documents"], ["release notes.txt", "table.csv"])
        self.assertEqual(row["images"][0]["name"], "photo.png")

    def test_expanded_documents_require_matching_staged_receipts_and_complete_blocks(self):
        first = f"@file:`{self.home}/attachments/release notes.txt`"
        second = "@file:.hermes/attachments/notes.md"
        photo = self.photo(self.home / "images/photo.png")
        marker = "\n\n--- Attached Context ---\n\n"
        body = f"📄 {first} (7 tokens)\n```\ndesktop-document-body-2890\n```"
        more = f"📄 {second} (2 tokens)\n```md\n# heading\n```"
        caption = "Check both attachments."
        raw = f"{caption}\n{first}\n{second}\n@image:{photo}{marker}{body}\n\n{more}\n\n[screenshot]"
        row, = self.history([{"role": "user", "text": raw}])
        self.assertEqual(row["content"], caption)
        self.assertEqual(row["documents"], ["release notes.txt", "notes.md"])
        self.assertEqual(self.preview(row["images"][0]["ref"])["src"], URI)
        for message in (
            f"{caption}\n{first}{marker}{more}", f"{caption}\n{first}{marker}{body}\nUser appendix",
            f"{caption}{marker}{body}", f"{caption}\n{first}{marker}{body[:-1]}",
            f"{caption}\n{first}\n{second}{marker}{body}", f"```text\n{first}",
            f"{caption}\n@file:notes.txt{marker}{body}", f"{caption}\n{first}{marker}ordinary context",
        ):
            with self.subTest(message=message):
                row, = self.history([{"role": "user", "text": message}])
                self.assertEqual(row["content"], message)
                self.assertNotIn("documents", row)

    def test_serialized_tool_media_and_untrusted_payload_are_scrubbed(self):
        result = json.dumps({"content": [{"type": "image", "source": {
            "type": "base64", "data": ENCODED, "media_type": "image/png"}}]})
        row, = self.history([{"role": "tool", "name": "computer_use", "content": result}])
        self.assertNotIn(ENCODED, json.dumps(row))
        self.assertEqual(self.preview(row["images"][0]["ref"])["src"], URI)
        row, = self.history([{"role": "assistant", "text": "data:image/png;base64,ZmFrZQ=="}])
        with self.assertRaisesRegex(ValueError, "PNG"):
            self.preview(row["images"][0]["ref"])

    def test_generated_image_links_remain_local_and_inline_markdown_has_no_payload(self):
        path = self.photo(self.home / "cache/generated/images/chart 한글 (v2).png")
        rows = self.history([{"role": "assistant", "text": f"Chart\n![Figure]({ref})"}
                             for ref in (str(path), quote(str(path)), f"<{path}>", URI)])
        for row in rows:
            self.assertEqual(row["content"], "Chart")
            self.assertEqual(self.preview(row["images"][0]["ref"])["src"], URI)
        self.assertNotIn(ENCODED, json.dumps(rows))

    def test_automatic_context_after_uploads_is_not_attributed_to_the_sender(self):
        note = protocol._CONTEXT + "\n\nDetails here.\n</omh-context>"
        photo = self.photo("capture.png")
        text = f"Review\n@image:{photo}\n[screenshot]\n{note}"
        row, = self.history([{"role": "user", "text": text}])
        self.assertEqual(row["content"], "Review")
        self.assertEqual(row["omh_context"], note)
        self.assertEqual(len(row["images"]), 1)
        for literal in ("Look at this example\n" + note + "\nContinue here",
                        "<omh-context>\nNotes\n</omh-context>", "```\n" + note):
            unchanged, = self.history([{"role": "user", "text": literal}])
            self.assertEqual(unchanged["content"], literal)
            self.assertNotIn("omh_context", unchanged)

    def test_compact_vision_requires_a_matching_observed_receipt_for_the_past_tense(self):
        row = {"role": "tool", "name": "vision_analyze", "tool_call_id": "a",
               "args": {"image_url": "test.png"}}
        saved = {"role": "tool", "tool_name": "vision_analyze", "tool_call_id": "a",
                 "content": "Image loaded into your context — you can see it natively now.\n[screenshot]"}
        confirmed, = self.history([row], stored_messages=[saved])
        self.assertTrue(confirmed["image_viewed"])
        for entries in ([], [saved, saved], [dict(saved, content="Error")]):
            unconfirmed, = self.history([row], stored_messages=entries)
            self.assertNotIn("image_viewed", unconfirmed)

    def test_no_preview_escape_or_override_and_binary_types_are_sniffed(self):
        path = self.photo("folder/그림.png")
        self.assertEqual(self.preview(str(path))["src"], URI)
        result = self.conn.handle("workspace.preview", {"session_id": "live", "path": "folder/그림.png"})
        self.assertEqual(result, {"name": "그림.png", "size": len(PNG), "src": URI, "path": "folder/그림.png"})
        outside = self.photo(self.root / "private.png")
        (self.folder / "file.png").symlink_to(outside)
        (self.folder / "linked").symlink_to(path.parent, target_is_directory=True)
        os.link(outside, self.folder / "alias.png")
        for ref in ("linked/그림.png", "file.png", "alias.png", "../private.png", str(outside),
                    str(self.photo(".hidden/path.png")), str(self.photo("credentials/photo.png")),
                    str(self.photo("token.png")), str(self.photo("text.png", b"plain text")),
                    str(self.photo("vector.svg")), "https://example.org/2.png", "file://" + str(path), URI):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                self.preview(ref, cwd=str(self.root))
        with patch("chat_media.MAX_FILE", len(PNG) - 1), self.assertRaisesRegex(ValueError, "20 MiB"):
            self.preview("folder/그림.png")

    def test_offline_refs_never_grant_a_workspace_and_remote_rows_never_read_local_files(self):
        local = self.photo("file.png")
        cache = self.photo(self.home / "images/upload.png")
        self.conn.listed["remote"] = {"source": "telegram", "cwd": str(self.folder)}
        self.peer.call.return_value = {"rows": [{"role": "user", "text": f"@image:{local}\n@image:{cache}"}]}
        result = self.conn.read("session.transcript", {"session_id": "remote"})
        for image in result["history"][0]["images"]:
            with self.assertRaises(ValueError):
                self.preview(image["ref"], session_id="remote")
        offline = Media(self.home)
        images = offline.images("handle", [str(cache), str(local)])
        self.assertEqual(offline.read("handle", images[0]["ref"])["src"], URI)
        with self.assertRaises(ValueError):
            offline.read("handle", images[1]["ref"])

    def test_gateway_ten_image_limit_is_checked_before_staging_any_files(self):
        gateway = Mock()
        images = [str(self.photo(f"{i}.png")) for i in range(11)]
        with self.assertRaisesRegex(ValueError, "10 images"):
            protocol.send(gateway, "live", "review", False, images)
        gateway.assert_not_called()

    def test_assistant_videos_and_deliverable_media_project_safely_and_enforce_boundaries(self):
        mp4_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
        webm_bytes = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81\x01"
        downloads = self.root / "Downloads/shorts"
        downloads.mkdir(parents=True)
        clip = downloads / "Dark-Sanctuary-쇼츠-v1.mp4"
        clip.write_bytes(mp4_bytes)
        desktop = self.root / "Desktop/preview"
        desktop.mkdir(parents=True)
        still = desktop / "reel-review.jpg"
        still.write_bytes(PNG)
        ws_clip = self.folder / "out/render.webm"
        ws_clip.parent.mkdir(parents=True)
        ws_clip.write_bytes(webm_bytes)
        fake_clip = downloads / "fake.mp4"
        fake_clip.write_bytes(b"not a real video file")

        with patch("chat_media._user_media_roots", return_value=(self.root / "Downloads", self.root / "Desktop")):
            rows = self.history([
                {"role": "assistant", "text": (
                    f"영상 파일\n\n`{clip}`\n\nMEDIA:{ws_clip}\n\n`{still}`\n\n`{fake_clip}`"
                )},
            ])
            row = rows[0]
            self.assertEqual([v["name"] for v in row["videos"]], ["Dark-Sanctuary-쇼츠-v1.mp4", "render.webm", "fake.mp4"])
            self.assertEqual([i["name"] for i in row["images"]], ["reel-review.jpg"])
            self.assertIn(f"`{clip}`", row["content"])
            self.assertNotIn("MEDIA:", row["content"])

            grant_mp4 = self.conn.handle("media.video", {"session_id": "live", "ref": row["videos"][0]["ref"]})
            self.assertEqual(grant_mp4["mime"], "video/mp4")
            self.assertEqual(grant_mp4["_video_grant"]["path"], str(clip))
            self.assertEqual(grant_mp4["_video_grant"]["size"], len(mp4_bytes))

            grant_webm = self.conn.handle("media.video", {"session_id": "live", "ref": row["videos"][1]["ref"]})
            self.assertEqual(grant_webm["mime"], "video/webm")

            self.assertEqual(self.preview(row["images"][0]["ref"])["src"], URI)

            with self.assertRaisesRegex(ValueError, "MP4, MOV, M4V or WebM"):
                self.conn.handle("media.video", {"session_id": "live", "ref": row["videos"][2]["ref"]})
            with self.assertRaises(ValueError):
                self.conn.handle("media.video", {"session_id": "live", "ref": str(clip)})
            self.conn.listed["remote"] = {"source": "telegram"}
            with self.assertRaises(ValueError):
                self.conn.handle("media.video", {"session_id": "remote", "ref": row["videos"][0]["ref"]})

            # Live message.complete also projects videos cleanly.
            self.peer.poll.return_value = [Event("message.complete", "live", {"text": f"Done\n\n`{clip}`"})]
            self.conn.poll()
            _, live_payload = self.events[-1]
            self.assertEqual(len(live_payload["videos"]), 1)
            live_grant = self.conn.handle("media.video", {"session_id": "live", "ref": live_payload["videos"][0]["ref"]})
            self.assertEqual(live_grant["mime"], "video/mp4")
