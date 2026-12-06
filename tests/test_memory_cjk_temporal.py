from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _local_package import load_local_package
from project_identity_fixture import memory_paths as resolve_paths

load_local_package()
from omh.plugin_bundle.omh.memory_recall_support import _recall_query_intent, point_in_time_cue  # noqa: E402
from omh.profiles.setup import write_setup_profile  # noqa: E402
from omh.workflows.memory import (  # noqa: E402
    build_project_memory_recall_pack,
    capture_project_memory_candidate,
)


def _rewrite_approved_at(paths, record_id: str, approved_at: str) -> None:
    record_path = paths.memory_dir / "records" / f"{record_id}.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["approved_at"] = approved_at
    record["updated_at"] = approved_at
    record_path.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")


class CjkTemporalQueryIntentTests(unittest.TestCase):
    def test_korean_temporal_cues_resolve_to_temporal(self) -> None:
        for query in (
            "어제 뭐 정했지",
            "어제도 배포 실패했나",
            "오늘 배포 일정 알려줘",
            "최근 배포 결정",
            "최근에 바뀐 설정",
            "지난주 회의 내용",
            "지난주에 정한 브랜치 전략",
            "이번주 릴리스 계획",
            "방금 수정한 설정",
            "아까 얘기한 API 스펙",
            "최신 아키텍처 결정",
            "마지막 배포 결과",
            "배포 언제 했지",
            "언제쯤 마이그레이션 했어",
            "며칠 전 바뀐 DB 설정",
            "바뀐 배포 규칙",
            "변경된 API 엔드포인트",
            "얼마 전 결정한 정책",
        ):
            with self.subTest(query=query):
                self.assertEqual(_recall_query_intent(query), "temporal")

    def test_japanese_temporal_cues_resolve_to_temporal(self) -> None:
        for query in (
            "昨日決めたデプロイ方針",
            "今日のリリース予定",
            "最近の変更点",
            "先週の障害対応",
            "今週のタスク計画",
            "最新のAPI仕様",
            "デプロイはいつ行われた",
            "設定が変更された理由",
        ):
            with self.subTest(query=query):
                self.assertEqual(_recall_query_intent(query), "temporal")

    def test_chinese_temporal_cues_resolve_to_temporal(self) -> None:
        for query in (
            "昨天决定的发布策略",
            "今天改了什么配置",
            "最近的架构变更",
            "上周的故障复盘",
            "本周上线计划",
            "最新的接口规范",
            "什么时候切换的数据库",
            "刚才讨论的缓存方案",
        ):
            with self.subTest(query=query):
                self.assertEqual(_recall_query_intent(query), "temporal")

    def test_non_temporal_cjk_queries_stay_default(self) -> None:
        for query in (
            "현재 배포 상태 어때",
            "배포 방식 알려줘",
            "데이터베이스 백업 규칙",
            "언제나 main에서 배포한다",
            "언제든 롤백할 수 있다",
            "언제든지 재실행 가능",
            "설정이 바뀐다",
            "요구사항이 바뀐다면 어떻게 해",
            "デプロイ手順を教えて",
            "こいつの設定はどこ",
            "いつも通りデプロイする",
            "いつでも実行できる",
            "いつかリファクタしたい",
            "いつまで待つのか",
            "おもいつくアイデア",
            "思いつく限り挙げて",
            "言いつつ進める",
            "数据库备份规范",
            "缓存失效策略",
        ):
            with self.subTest(query=query):
                self.assertEqual(_recall_query_intent(query), "default")

    def test_cjk_temporal_queries_boost_newer_peer_records_in_recall(self) -> None:
        cases = (
            (
                "ko",
                "배포 전략은 카나리 방식으로 운영한다",
                "배포 전략은 블루그린 방식으로 운영한다",
                "배포 전략",
                "최근 배포 전략",
            ),
            (
                "ja",
                "デプロイ方針はカナリア方式を採用する",
                "デプロイ方針はブルーグリーン方式を採用する",
                "デプロイ方針",
                "最近のデプロイ方針",
            ),
            (
                "zh",
                "部署策略采用金丝雀发布方式",
                "部署策略采用蓝绿发布方式",
                "部署策略",
                "最近的部署策略",
            ),
        )
        for lang, older_summary, newer_summary, plain_query, temporal_query in cases:
            with self.subTest(lang=lang), TemporaryDirectory() as tmp:
                paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
                write_setup_profile(paths, memory_mode="auto-safe")
                older = capture_project_memory_candidate(paths, older_summary)["record"]
                newer = capture_project_memory_candidate(paths, newer_summary)["record"]
                _rewrite_approved_at(paths, older["record_id"], "2026-01-10T00:00:00Z")
                _rewrite_approved_at(paths, newer["record_id"], "2026-10-20T00:00:00Z")

                plain_pack = build_project_memory_recall_pack(paths, plain_query)
                temporal_pack = build_project_memory_recall_pack(paths, temporal_query)

                self.assertEqual(plain_pack["query_intent"], "default")
                self.assertEqual(temporal_pack["query_intent"], "temporal")

                plain_by_id = {item["record_id"]: item for item in plain_pack["included_records"]}
                temporal_by_id = {item["record_id"]: item for item in temporal_pack["included_records"]}
                self.assertEqual(temporal_pack["included_records"][0]["record_id"], newer["record_id"])
                self.assertGreater(
                    temporal_by_id[newer["record_id"]]["ranking"]["rrf_score_micro"],
                    plain_by_id[newer["record_id"]]["ranking"]["rrf_score_micro"],
                )


class CjkPointInTimeSnapshotCueTests(unittest.TestCase):
    def test_cjk_point_in_time_snapshot_phrasings_match(self) -> None:
        for summary, record_type in (
            # Korean (qualified snapshot phrasings, never bare 현재)
            ("현재 상태는 베타 테스트 단계이다.", "fact"),
            ("현재 시점에서 배포는 수동 승인으로 진행한다.", "decision"),
            ("현재 기준 배포 브랜치는 main이다.", "fact"),
            ("현재 버전은 v0.1.7이다.", "fact"),
            ("현재 설정은 Redis 7을 사용한다.", "fact"),
            ("지금 기준 배포 브랜치는 release-v2이다.", "fact"),
            ("오늘 기준 팀은 Linear를 이슈 트래커로 쓴다.", "decision"),
            ("2026-10-30 기준으로 사이드바가 폴더 그룹핑을 지원한다.", "fact"),
            ("v0.2.0 기준으로 API 응답이 JSON으로 통일되었다.", "episode"),
            # Japanese (qualified snapshot phrasings, never bare 現在)
            ("現時点ではv2 APIのみ公開されている。", "decision"),
            ("現在の状態はベータテスト中。", "fact"),
            ("現在のバージョンはv0.1.7。", "fact"),
            ("現在の設定ではstaging環境を使用している。", "fact"),
            ("現在時点でアクティブユーザーは500名。", "fact"),
            ("2026年10月時点でアクティブユーザーは500名。", "fact"),
            ("v1.4時点の仕様ではサイドバーにフォルダ機能がある。", "episode"),
            # Chinese
            ("目前生产环境使用Redis 7作为缓存。", "fact"),
            ("截至2026年10月团队使用Linear管理需求。", "decision"),
            ("当前状态为灰度发布阶段。", "fact"),
        ):
            with self.subTest(summary=summary):
                self.assertTrue(point_in_time_cue(summary, record_type))

    def test_ordinary_cjk_technical_facts_and_constraints_do_not_false_positive(self) -> None:
        for summary, record_type in (
            ("배포는 블루그린 방식으로 적용한다.", "fact"),
            ("현재 디렉토리에서 pytest를 실행한다.", "fact"),
            ("현재 작업 브랜치 이름을 로그에 남긴다.", "fact"),
            ("UTC 기준으로 타임스탬프를 저장한다.", "fact"),
            ("알파벳 기준으로 키를 정렬한다.", "fact"),
            ("2026-10-30 기준 nanran은 영어/한국어 병렬 보기만 지원한다", "fact"),
            ("현재 버전은 반드시 Python 3.11 이상이 필요하다.", "fact"),
            ("현재 시점에서 main 브랜치 직접 푸시는 절대 금지한다.", "decision"),
            ("사용자는 Python v3.12 를 선호한다", "fact"),
            ("デプロイはmainブランチから行う。", "fact"),
            ("現在のディレクトリでテストを実行する。", "fact"),
            ("現在時刻をUTCで記録する。", "fact"),
            ("開始時点でロックを取得する。", "fact"),
            ("現在はTLS 1.3が必須である。", "fact"),
            ("生产环境使用Postgres 16数据库。", "fact"),
            ("目前版本必须保持Node 20兼容。", "fact"),
            # Lessons and procedures never trigger snapshot cue.
            ("현재 상태 체크리스트를 따른다.", "procedure"),
            ("目前发布前执行全量测试。", "lesson"),
            ("現時点のビルド手順。", "procedure"),
        ):
            with self.subTest(summary=summary, record_type=record_type):
                self.assertFalse(point_in_time_cue(summary, record_type))


if __name__ == "__main__":
    unittest.main()
