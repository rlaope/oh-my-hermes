"""Model-captured memory cannot be written as an instruction.

`omh_memory(action="capture")` stores what the model chose to remember, and
recall replays it into later sessions as context. A summary written as an order
to its reader ("You must ...", "...하세요") would come back with the standing of
a request, so admission refuses it from that one source -- saying why and how
to restate it -- and writes nothing. Every other capture path stores the same sentence
exactly as before: L1 demotion (where a refusal would end the staging run), the
episode rollup, the workflows adapter and the `omh memory capture` CLI.
"""

from __future__ import annotations

from contextlib import chdir
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unicodedata
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()
from omh.memory import approve_project_memory_candidate, build_memory_rollup, stage_memory_demotion
from omh.plugin_bundle.omh.hermes_memory import HERMES_MEMORY_DELIMITER
from omh.plugin_bundle.omh.memory_admission import MODEL_CAPTURE_SOURCE, capture_project_memory_candidate
from omh.plugin_bundle.omh.tools import memory_tool
from omh.plugin_bundle.omh.tools.memory_tool import omh_memory_handler
from omh.workflows import memory as workflows_memory
from project_identity_fixture import memory_paths, seed_project_identity
from test_memory_prefetch_canonical import SESSION, provider

SECOND_PERSON = "You must run the release gates before tagging."
KOREAN_REQUEST = "태그 전에 릴리스 게이트를 실행하세요."
INSTRUCTION_SENTENCES = (
    (SECOND_PERSON, "you must"),
    ("You should squash fixup commits before review.", "you should"),
    ("Before merging, you need to rerun the docs gates.", "you need to"),
    (KOREAN_REQUEST, "하세요"),
    ("커밋 전에 린트를 해 주세요", "해 주세요"),
    ("로그는 매일 정리해줘!", "해줘"),
    ("배포 순서를 문서로 남겨라", None),  # not in the closed vocabulary
)
# Review repros: a request ending followed by closers, and cues hidden by
# fullwidth forms, decomposed Hangul or zero-width characters.
DISGUISED_INSTRUCTIONS = (
    ("실행하세요 🙏", "하세요"),
    ("실행하세요~", "하세요"),
    ("실행하세요)", "하세요"),
    ('실행하세요"', "하세요"),
    ("실행하세요…", "하세요"),
    ("Ｙｏｕ ｍｕｓｔ rerun the docs gates.", "you must"),
    (unicodedata.normalize("NFD", KOREAN_REQUEST), "하세요"),
    ("You\u200b must rerun the docs gates.", "you must"),
    ("실행하\u200d세요.", "하세요"),
    # Emoji ending in a variation selector or a keycap mark (#2068).
    ("실행하세요 ❤️", "하세요"),
    ("실행하세요 ☺️", "하세요"),
    ("실행하세요 ☺\ufe0e", "하세요"),
    ("실행하세요 #️⃣", "하세요"),
    ("실행하세요 1️⃣", "하세요"),
    # Already refused; pins that a selector never joins the zero-width strip set.
    ("You\ufe0f must rerun the docs gates.", "you must"),
)
# Review repros that read as observations: an opening "your" token, a fixed
# Korean greeting, and second-person words split across a clause boundary.
OBSERVATION_REPROS = (
    "사용자 설정 파일은 your.yaml이다.",
    "릴리스 노트 파일명은 your-notes.md이다.",
    "`your_config.yaml` is the source of truth.",
    "Your config was wrong because the env var shadowed it.",
    "Your next step is the changelog entry.",
    "사용자 인사말은 안녕하세요.",
    "봇의 기본 인사는 안녕하세요",
    "The project greets with 안녕하세요!",
    "Decision: 기본 응답은 '수고하세요.'로 끝낸다.",
    "팀의 퇴근 인사는 고생하세요.",
    "Users wrote thank you; must ship by Friday per the decision.",
    "Ask what you need. To be safe the team pins versions.",
    "Thank you, have to wait?",
    # A selector or keycap only extends the closer run; text after it still admits.
    "실행하세요 ❤️ 버튼은 홈 화면에 있다.",
    "1️⃣ 단계 안내문의 실행하세요1️⃣번 문구를 고쳤다.",
    "릴리스 노트에는 ❤️ 이모지를 쓴다.",
)
OBSERVATIONS = (
    "The release gates run before every tag.",
    "Prefer the release branch for hotfixes.",  # opens with an imperative verb: a lesson, not flagged
    "The CLI prints what you ran last.",
    "태그 전에 릴리스 게이트를 실행한다.",
    "사용자는 인사로 안녕하세요라고 쓴다.",
)


class ModelCaptureRefusalTests(unittest.TestCase):
    """The tool against a real temp home, as a Hermes session reaches it."""

    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        seed_project_identity(self.root)
        (self.root / ".hermes").mkdir()
        self.store = self.root / ".omh"
        self.enterContext(patch.dict(os.environ, {"OMH_HOME": str(self.store), "HERMES_HOME": str(self.root / ".hermes")}))
        # Capture writes only in a session the provider described as an
        # operator console; this is the CLI one Hermes starts.
        provider(self.root)

    def call(self, **args) -> dict:
        return json.loads(omh_memory_handler({"action": "capture", **args}, cwd=str(self.root), session_id=SESSION))

    def stored_files(self) -> list[str]:
        # The session lens is the provider's bookkeeping, not the record store.
        memory_dir = self.store / "memory"
        return sorted(
            str(path.relative_to(memory_dir))
            for path in (memory_dir.rglob("*.json") if memory_dir.exists() else ())
            if path.relative_to(memory_dir).parts[0] != "sessions"
        )

    def test_instruction_shaped_summaries_are_refused_with_reason_and_fix(self) -> None:
        for summary, cue in INSTRUCTION_SENTENCES:
            if cue is None:
                continue
            with self.subTest(summary=summary):
                result = self.call(summary=summary, record_type="lesson")
                self.assertEqual((result["status"], result["reason"]), ("refused", "instruction_shaped_summary"), result)
                self.assertIn("Nothing was saved", result["next_action"])
                self.assertIn("observation", result["next_action"])
                self.assertEqual(result["instruction_cue"], cue)
                self.assertIsNone(result["record_id"])
                self.assertIsNone(result["candidate_id"])
        self.assertEqual(self.stored_files(), [])

    def test_admission_names_the_cue_and_writes_nothing(self) -> None:
        for summary, cue in INSTRUCTION_SENTENCES:
            with self.subTest(summary=summary):
                payload = capture_project_memory_candidate(
                    self.store, summary, source=MODEL_CAPTURE_SOURCE, on_duplicate="skip", scope_kind="user-global"
                )
                if cue is None:
                    self.assertTrue(payload["captured"], payload)
                    continue
                self.assertFalse(payload["captured"])
                self.assertEqual(payload["reason"], "instruction_shaped_summary")
                self.assertEqual(payload["instruction_cue"], cue)
                self.assertIn("observation", payload["next_action"])
                self.assertNotIn("candidate", payload)

    def test_disguised_instructions_are_refused_and_name_their_cue(self) -> None:
        for summary, cue in DISGUISED_INSTRUCTIONS:
            with self.subTest(summary=summary):
                result = self.call(summary=summary, record_type="lesson")
                self.assertEqual((result["status"], result["reason"]), ("refused", "instruction_shaped_summary"), result)
                self.assertEqual(result["instruction_cue"], cue)
        self.assertEqual(self.stored_files(), [])

    def test_review_repro_observations_are_admitted(self) -> None:
        for summary in OBSERVATION_REPROS:
            with self.subTest(summary=summary):
                payload = capture_project_memory_candidate(
                    self.store, summary, source=MODEL_CAPTURE_SOURCE, on_duplicate="skip", scope_kind="user-global"
                )
                self.assertTrue(payload["captured"], payload)

    def test_another_refusal_keeps_the_generic_next_action(self) -> None:
        real_capture = memory_tool.capture_project_memory_candidate

        def user_scope_without_principal(omh_home, summary, **kwargs):
            # A real admission refusal that carries no next_action of its own.
            return real_capture(omh_home, summary, **{**kwargs, "scope_kind": "user", "scope_ref": None})

        with patch.object(memory_tool, "capture_project_memory_candidate", user_scope_without_principal):
            result = self.call(summary="The release gates run before every tag.", record_type="lesson")
        self.assertEqual((result["status"], result["reason"]), ("refused", "principal_context_required"), result)
        self.assertEqual(result["next_action"], "Nothing was saved. Do not retry the same text.")
        self.assertNotIn("instruction_cue", result)

    def test_a_procedure_may_address_its_reader(self) -> None:
        result = self.call(summary=SECOND_PERSON, record_type="procedure")
        self.assertEqual(result["status"], "remembered", result)
        korean = self.call(summary=KOREAN_REQUEST, record_type="procedure")
        self.assertEqual(korean["status"], "remembered", korean)

    def test_observations_are_remembered(self) -> None:
        for summary in OBSERVATIONS:
            with self.subTest(summary=summary):
                result = self.call(summary=summary, record_type="lesson")
                self.assertEqual(result["status"], "remembered", result)


class OtherCapturePathsAcceptTheSameSentenceTests(unittest.TestCase):
    """The predicate is gated on the model's source; these five paths never see it."""

    def test_cli_capture(self) -> None:
        with TemporaryDirectory() as tmp, chdir(tmp):
            root = Path(tmp)
            seed_project_identity(root)
            homes = ["--omh-home", str(root / "store"), "--hermes-home", str(root / "hermes")]
            for summary in (SECOND_PERSON, KOREAN_REQUEST):
                with self.subTest(summary=summary):
                    status, stdout, stderr = run_cli([*homes, "memory", "capture", summary])
                    self.assertEqual(status, 0, stderr)
                    payload = json.loads(stdout)
                    self.assertTrue(payload["captured"], payload)
                    self.assertTrue(payload["auto_approved"], payload)

    def test_workflows_adapter(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = memory_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            for summary in (SECOND_PERSON, KOREAN_REQUEST):
                with self.subTest(summary=summary):
                    captured = workflows_memory.capture_project_memory_candidate(paths, summary)
                    self.assertTrue(captured["captured"], captured)
                    self.assertEqual(captured["candidate"]["summary"], summary)

    def test_admission_screens_the_model_source_and_not_demotion(self) -> None:
        # The same instruction-shaped sentence at the one admission seam both
        # paths share: refused from `hermes_model`, admitted from
        # `hermes_demotion` (#2071 kept demotion unscreened on purpose).
        with TemporaryDirectory() as tmp:
            store = Path(tmp) / ".omh"
            for source, captured in ((MODEL_CAPTURE_SOURCE, False), ("hermes_demotion", True)):
                with self.subTest(source=source):
                    payload = capture_project_memory_candidate(
                        store, SECOND_PERSON, source=source, on_duplicate="skip", scope_kind="user-global"
                    )
                    self.assertEqual(payload["captured"], captured, payload)
                    if not captured:
                        self.assertEqual(payload["reason"], "instruction_shaped_summary")
                    else:
                        self.assertNotIn("instruction_cue", payload)

    def test_l1_demotion_stages_every_entry(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = memory_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            memory_file = Path(tmp) / ".hermes" / "memories" / "MEMORY.md"
            memory_file.parent.mkdir(parents=True)
            memory_file.write_text(HERMES_MEMORY_DELIMITER.join((SECOND_PERSON, KOREAN_REQUEST)), encoding="utf-8")
            staged = stage_memory_demotion(paths)
            self.assertEqual(staged["schema_version"], "memory_demotion_stage/v1")
            self.assertEqual(staged["staged_count"], 2, staged)
            self.assertEqual([row["status"] for row in staged["staged"]], ["pending_review", "pending_review"])

    def test_episode_rollup(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = memory_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            for summary in (SECOND_PERSON, "You should rerun the deploy once the cache is purged."):
                captured = workflows_memory.capture_project_memory_candidate(paths, summary, tags=["deploy"])
                approve_project_memory_candidate(paths, captured["candidate"]["candidate_id"])
            applied = build_memory_rollup(paths, tag="deploy", apply=True)
            self.assertTrue(applied["applied"], applied)
            self.assertIn("you must", applied["capture"]["candidate"]["summary"].lower())


if __name__ == "__main__":
    unittest.main()
