"""Attachment preflight, gateway staging, and incomplete-send behavior."""

from __future__ import annotations

import base64
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import attachments
from omh.tui.gateway import GatewayCallError
import protocol


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.png = (Path(__file__).resolve().parents[1] / "src-tauri/icons/32x32.png").read_bytes()
        self.text = self.create("notes with spaces.txt", "검토할 파일".encode())
        self.image = self.create("photo.png", self.png)

    def create(self, name, data):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)

    def test_native_document_refs_are_single_user_message_and_image_queue_is_separate(self):
        gateway = Mock(side_effect=[
            {"attached": True, "ref_path": "notes with spaces.txt", "ref_text": "@file:`notes with spaces.txt`"},
            {"path": "/queued/photo.png"},
            {"status": "started"},
        ])
        result = protocol.send(gateway, "live", "Review files", False, [self.text, self.image])
        self.assertEqual(result["status"], "started")
        self.assertEqual([call.args[0] for call in gateway.call_args_list],
                         ["file.attach", "image.attach", "prompt.submit"])
        self.assertEqual(gateway.call_args_list[0].args[1], {"session_id": "live", "path": self.text})
        self.assertEqual(gateway.call_args.args[1],
                         {"session_id": "live", "text": "Review files\n@file:`notes with spaces.txt`"})

    def test_pasted_image_is_copied_into_hermes_before_admission(self):
        pasted = self.create("omh-desktop-123/Pasted-1.png", self.png)
        gateway = Mock(side_effect=[{"path": "/gateway/a.png"}, {"status": "queued"}])
        protocol.send(gateway, "live", "Describe", False, [pasted])
        method, params = gateway.call_args_list[0].args
        self.assertEqual(method, "image.attach_bytes")
        self.assertEqual(base64.b64decode(params["content_base64"]), self.png)
        self.assertNotIn("path", params)

    def test_invalid_or_private_input_rejects_the_whole_batch_before_staging(self):
        linked = self.root / "link.md"
        linked.symlink_to(self.text)
        folder = self.root / "alias"
        folder.symlink_to(self.root, target_is_directory=True)
        for bad in (
            self.create("dog.png", b"not an image"), self.create("dog.pdf", b"not a PDF"),
            self.create("report.txt", b"data\0binary"), self.create("empty.txt", b""),
            self.create("secret.json", b"{}"), self.create(".env", b"do not share"),
            self.create("passwords.csv", b"data"), self.create("unknown.bin", b"binary"),
            self.create("notes.md", b"-----BEGIN PRIVATE KEY-----"),
            self.create("key.txt", b"X" * 65531 + b"-----BEGIN RSA PRIVATE KEY-----"),
            self.create("file\n@file:extra.txt", b"x"), self.create("$SECRET.txt", b"x"),
            "relative.md", str(linked), str(folder / "notes with spaces.txt"), self.text,
            str(self.root), {"path": self.image},
        ):
            with self.subTest(filename=bad):
                gateway = Mock()
                with self.assertRaises(ValueError):
                    protocol.send(gateway, "live", "Review", False, [self.text, bad])
                gateway.assert_not_called()

    def test_caps_count_per_file_and_combined_size(self):
        with self.assertRaisesRegex(ValueError, "12 files"):
            attachments.preflight([self.image] * 13)
        with patch.object(attachments, "MAX_FILE", 3):
            with self.assertRaisesRegex(ValueError, "20 MiB"):
                attachments.preflight([self.text])
        with patch.object(attachments, "MAX_TOTAL", len(self.png)):
            with self.assertRaisesRegex(ValueError, "40 MiB"):
                attachments.preflight([self.text, self.image])

    def test_recognized_documents_and_media_use_the_gateway_file_path(self):
        files = [self.create(name, data) for name, data in (
            ("notes.pdf", b"%PDF-1.4"), ("sheet.xlsx", b"PK\x03\x04"),
            ("transcript.csv", b"x,y\n1,2"), ("clip.mp4", b"\0\0\0 ftypisom"),
            ("speech.wav", b"RIFFffffWAVE"), ("main.py", b"print('ok')"),
        )]
        self.assertEqual(attachments.preflight(files), list(map(Path, files)))

    def test_refusal_or_invalid_reference_unstages_images_without_sending(self):
        for response in [
            GatewayCallError("file.attach", -32601, "not supported"),
            {"attached": True, "ref_path": "a", "ref_text": "@file:a\n@file:another"},
            {"attached": False},
        ]:
            gateway = Mock(side_effect=[{"path": "/queued/photo.png"}, response, {}])
            with self.assertRaises(ValueError):
                protocol.send(gateway, "live", "Read", False, [self.image, self.text])
            self.assertEqual(gateway.call_args.args, ("image.detach", {"session_id": "live", "path": "/queued/photo.png"}))
            self.assertNotIn("prompt.submit", [entry.args[0] for entry in gateway.call_args_list])
