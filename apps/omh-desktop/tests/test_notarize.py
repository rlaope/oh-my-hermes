"""Verify default notarization and the explicit 0.1.27 ad hoc release path."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import notarize as apple
import release

TEAM = "ABCDEFGHI1"
SHA = "a" * 40
SUBMISSION = "f42bc495-3015-478b-b60f-d0a4673c3313"


class NotaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_dispatch_boundaries(self):
        workflow = (release.APP.parents[1] / ".github/workflows/omh-desktop-release.yml").read_text()
        before, rest = workflow.split("\n  notarize:\n")
        signing, publishing = rest.split("\n  publish:\n")
        for job in (signing, publishing):
            self.assertIn("github.event_name == 'workflow_dispatch'", job)
            self.assertIn("github.ref == 'refs/heads/main'", job)
            self.assertIn("github.repository == 'rlaope/oh-my-hermes'", job)
        self.assertIn("environment: omh-desktop-apple", signing)
        self.assertIn("needs: verify", signing)
        self.assertNotIn("contents: write", signing)
        self.assertIn("needs: [verify, notarize]", publishing)
        self.assertIn("!cancelled()", publishing)
        self.assertIn("needs.verify.result == 'success'", publishing)
        self.assertIn("inputs.publish && !inputs.notarize_only", publishing)
        self.assertIn("!inputs.adhoc_macos && needs.notarize.result == 'success'", publishing)
        self.assertIn("if: ${{ !inputs.adhoc_macos }}", publishing)
        self.assertIn("manifest --require-notarized", publishing)
        for key in apple.KEYS:
            self.assertIn("secrets." + key, signing)
            self.assertNotIn("secrets." + key, before + publishing)

    def test_ad_hoc_dispatch_is_explicit_and_version_limited(self):
        workflow = (release.APP.parents[1] / ".github/workflows/omh-desktop-release.yml").read_text()
        before, rest = workflow.split("\n  notarize:\n")
        signing, publishing = rest.split("\n  publish:\n")
        option = before.split("      adhoc_macos:\n")[1].split("\n\n")[0]
        self.assertIn("type: boolean", option)
        self.assertIn("default: false", option)
        self.assertIn("inputs.notarize_only || (inputs.publish && !inputs.adhoc_macos)", signing)
        self.assertIn("inputs.adhoc_macos && needs.notarize.result == 'skipped'", publishing)
        self.assertIn("inputs.adhoc_macos && 'omh-desktop-verified' || 'omh-desktop-notarized'", publishing)
        checks, upload = publishing.split("      - name: Publish the installers")
        self.assertIn("if: inputs.adhoc_macos", checks)
        self.assertIn('manifest --commit "$GITHUB_SHA" --output release-artifacts', checks)
        self.assertIn("""jq -e '.version == "0.1.27"' release-artifacts/desktop-latest.json""", checks)
        self.assertIn("have not been notarized by Apple", upload)
        self.assertIn("gh release edit", upload)

    def test_missing_secrets_stop_before_build_and_are_not_inherited(self):
        with patch.dict(os.environ, {"APPLE_ID": "private@example.org"}, clear=True):
            with self.assertRaisesRegex(ValueError, "APPLE_CERTIFICATE") as caught:
                apple.credentials()
            self.assertNotIn("private", str(caught.exception))
            self.assertNotIn("APPLE_ID", os.environ)

    def test_no_tool_arguments_or_output_in_errors(self):
        for outcome in (subprocess.CompletedProcess([], 2, "private", "private"),
                        subprocess.TimeoutExpired(["private"], 5)):
            with patch.object(subprocess, "run", side_effect=[outcome]):
                with self.assertRaises(RuntimeError) as caught:
                    apple.run("Import", "tool", "private")
                self.assertNotIn("private", str(caught.exception))

    def test_unexpected_intermediate_cleans_up_before_import(self):
        values = {"APPLE_CERTIFICATE": base64.b64encode(b"dummy"), "APPLE_TEAM_ID": TEAM}
        with patch.object(apple, "run") as run, patch.object(release, "digest", return_value="unexpected"):
            with self.assertRaisesRegex(ValueError, "intermediate"):
                with apple.signing_identity(self.root, values):
                    self.fail("Unverified CA accepted")
        self.assertEqual(run.call_args.args[2], "delete-keychain")
        self.assertNotIn("import", [c.args[2] for c in run.call_args_list])

    def test_identity_requires_all_four_properties(self):
        lines = ["Authority=Developer ID Application: Example (" + TEAM + ")", "TeamIdentifier=" + TEAM,
                 "Timestamp=Dec 30", "CodeDirectory flags=0x10000(runtime)"]
        with patch.object(apple, "run", return_value="\n".join(lines)):
            apple.verify_identity("app", TEAM)
            with self.assertRaises(ValueError):
                apple.verify_identity("app", "1234567890")
        for missing in lines:
            with patch.object(apple, "run", return_value="\n".join(x for x in lines if x != missing)):
                with self.assertRaises(ValueError):
                    apple.verify_identity("app", TEAM)

    def test_only_accepted_submissions_with_an_id_pass(self):
        for status in ("Invalid", "In Progress", "Rejected", "Accepted"):
            result = json.dumps({"status": status, "id": SUBMISSION})
            with patch.object(apple, "run", return_value=result) as run:
                if status == "Accepted":
                    self.assertEqual(apple.notarize("archive", "keychain"), SUBMISSION)
                else:
                    with self.assertRaisesRegex(ValueError, SUBMISSION):
                        apple.notarize("archive", "keychain")
                self.assertIn("--wait", run.call_args.args)
        with patch.object(apple, "run", return_value='{"status":"Accepted"}'):
            with self.assertRaises(ValueError):
                apple.notarize("archive", "keychain")

    def test_updater_verification_failure_leaves_original_untouched(self):
        archive = self.root / release.ASSETS["arm64"]
        archive.write_bytes(b"preview")
        work = self.root / "signing"
        def prepare(app, arch, staged, commit):
            staged.mkdir(parents=True)
            (staged / archive.name).write_bytes(b"signed")
            release.record(staged / archive.name, arch, release.app_version(), commit)
        with (patch.object(apple.installer, "_unpack", side_effect=["source", "updater"]),
              patch.object(apple.installer, "_validate"), patch.object(release, "inspect_app"),
              patch.object(apple, "verify_identity"), patch.object(apple, "run") as run,
              patch.object(apple, "notarize", return_value=SUBMISSION),
              patch.object(release, "prepare", side_effect=prepare),
              patch.object(apple, "check_ticket", side_effect=[None, None, ValueError("blocked")]) as verify):
            with self.assertRaisesRegex(ValueError, "blocked"):
                apple.sign_arch(self.root, work, "arm64", SHA, TEAM, "keychain", "identity")
        self.assertEqual([c.args[0] for c in verify.call_args_list],
                         ["source", work / "finder" / apple.installer.APP_NAME, "updater"])
        self.assertEqual([c.args[0] for c in run.call_args_list],
                         ["Developer ID signing", "Package for Apple", "Staple Apple ticket", "Extract distribution ZIP"])
        self.assertEqual(archive.read_bytes(), b"preview")
        self.assertFalse((self.root / "build-arm64.json").exists())

    def test_publish_binds_both_receipts_to_archives_and_one_team(self):
        for key, name in release.ASSETS.items():
            file = self.root / name
            file.write_bytes(key.encode())
            release.record(file, key, release.app_version(), SHA)
        preview = release.manifest(self.root, SHA)
        for arch in release.ARCHES:
            with self.assertRaisesRegex(ValueError, arch):
                release.manifest(self.root, SHA, require_notarized=True)
            metadata = self.root / f"build-{arch}.json"
            archive = self.root / release.ASSETS[arch]
            data = json.loads(metadata.read_text())
            receipt = dict(status="Accepted", team_id=TEAM, submission_id=SUBMISSION, sha256=release.digest(archive))
            data["notarization"] = receipt
            metadata.write_text(json.dumps(data))
        self.assertEqual(preview, release.manifest(self.root, SHA, require_notarized=True))
        for diff in (dict(status="Invalid"), dict(team_id="1234567890"), dict(submission_id="bad")):
            data["notarization"] = receipt | diff
            metadata.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "notarization"):
                release.manifest(self.root, SHA, require_notarized=True)
        data["notarization"] = receipt
        metadata.write_text(json.dumps(data))
        archive.write_bytes(b"changed")
        archive.with_name(archive.name + ".sha256").write_text(f"{release.digest(archive)}  {archive.name}\n")
        with self.assertRaisesRegex(ValueError, "notarization"):
            release.manifest(self.root, SHA, require_notarized=True)
