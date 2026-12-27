from __future__ import annotations

import time
import unittest
from fnmatch import fnmatchcase

from _local_package import load_local_package

load_local_package()

from omh.routing.localization import normalized_phrase
from omh.routing.path_signal import matching_path_glob, path_mentions
from omh.routing.recommend import recommend_skills
from omh.skills.catalog import builtin_definitions
from omh.wrapper.contract import build_chat_interaction_payload

IAC = "iac-change"


def _route(message: str) -> dict[str, object]:
    return build_chat_interaction_payload(message, source="discord")["route"]


def _matched(message: str, skill: str) -> tuple[str, ...]:
    row = next((row for row in recommend_skills(message, limit=10) if row["skill"] == skill), None)
    return tuple(row["matched"]) if row else ()


class PathGlobMatchingTests(unittest.TestCase):
    """#1716: a glob matches a named path or any tail of it."""

    def test_mentions_are_words_with_a_slash_or_an_extension(self) -> None:
        self.assertEqual(
            path_mentions(normalized_phrase("review `infra/main.tf`, then values.yaml and the plan.")),
            ("infra/main.tf", "values.yaml"),
        )

    def test_a_glob_matches_the_path_or_a_tail_after_a_slash(self) -> None:
        globs = ("*.tf", "charts/**", "k8s/**")
        for message, expected in (
            ("change infra/network/main.tf", "*.tf"),
            ("change deploy/charts/api/values.yaml", "charts/**"),
            ("change k8s/base/deployment.yaml", "k8s/**"),
            ("change mycharts/values.yaml", ""),
            ("change main.tfstate.backup", ""),
            ("change the chart", ""),
        ):
            with self.subTest(message=message):
                self.assertEqual(matching_path_glob(normalized_phrase(message), globs), expected)

    def test_leading_dots_are_preserved_and_trailing_periods_stripped(self) -> None:
        self.assertEqual(
            path_mentions(normalized_phrase("check `.env` and edit main.tf. wait ... .")),
            (".env", "main.tf"),
        )
        self.assertEqual(
            path_mentions(normalized_phrase("edit `main.tf`.")),
            ("main.tf",),
        )
        self.assertEqual(
            matching_path_glob(
                normalized_phrase("update .github/workflows/ci.yml"),
                (".github/**",),
            ),
            ".github/**",
        )

    def test_windows_backslashes_are_normalized_for_glob_matching(self) -> None:
        self.assertEqual(
            path_mentions(normalized_phrase(r"fix deploy\charts\api\values.yaml")),
            ("deploy/charts/api/values.yaml",),
        )
        self.assertEqual(
            matching_path_glob(
                normalized_phrase(r"fix deploy\charts\api\values.yaml"),
                ("charts/**",),
            ),
            "charts/**",
        )

    def test_the_declared_globs_match_what_every_tail_tried_in_turn_did(self) -> None:
        declared = [definition.path_globs for definition in builtin_definitions() if definition.path_globs]
        self.assertTrue(declared)
        paths = (
            # short, nested, home, Windows, UNC
            "main.tf", "./main.tf", "/main.tf", "~/infra/prod.tfvars", "a/b/c/main.tofu", "charts/", "charts/api", "deploy/charts/api/values.yaml",
            "charts/charts", "k8s/base/k8s/x.yaml", "apps/kustomization.yaml", "kustomization.yaml", "pulumi.dev.yaml", "infra/pulumi.dev.eu.yaml",
            "pulumi.old/pulumi.dev.yaml", "pulumi.a/b.yaml", r"c:\infra\main.tf", r"deploy\charts\api", r"\\server\share\k8s\base.yaml", "//server/share/main.tf",
            # near misses
            "charts", "mycharts/api", "charts2/api", "deploy/charts", "xk8s/a.yaml", "k8s", "main.tfstate", "main.tf/readme", "main.tf.bak", "tf",
            "mykustomization.yaml", "kustomization.yaml/x", "kustomization.yml", "pulumi.yaml", "xpulumi.dev.yaml", "pulumi.dev.yaml.bak",
            "pulumi.dev.yml", r"\\server\share\readme.md", "/", "//", "a//b", "../..", "src/app.ts",
        )
        matched = 0
        for globs in declared:
            self.assertFalse([glob for glob in globs if set(glob) & set("?[")], "`*` is the only wildcard")
            for path in paths:
                parts = path.replace("\\", "/").split("/")
                tails = ["/".join(parts[index:]) for index in range(len(parts))]
                for glob in globs:
                    with self.subTest(path=path, glob=glob):
                        expected = any(fnmatchcase(tail, glob) for tail in tails)
                        matched += expected
                        self.assertEqual(matching_path_glob(path, (glob,)), glob if expected else "")
        self.assertGreater(matched, 15)

    def test_a_word_of_many_slashes_is_read_once(self) -> None:
        # with each of its tails compared with each glob, the slowest of these took 40 seconds
        globs = tuple(glob for definition in builtin_definitions() for glob in definition.path_globs)
        for run in ("/", "\\", "./", "a/", "pulumi.a/"):
            with self.subTest(run=run):
                began = time.perf_counter()
                self.assertEqual(matching_path_glob(run * (120_000 // len(run)) + "x", globs), "")
                self.assertLess(time.perf_counter() - began, 1)


class PathSignalRoutingTests(unittest.TestCase):
    def test_literal_escapes_are_not_edit_targets(self) -> None:
        for token in (r"\n", r"\t", r"\r\n", r"\d+", r"\s+"):
            with self.subTest(token=token):
                message = f"clean up the ai slop emails in my inbox containing {token}"
                self.assertEqual(path_mentions(normalized_phrase(message)), ())
                self.assertEqual(_route(message)["action"], "clarify")

    def test_a_terraform_path_reaches_iac_change_without_the_word(self) -> None:
        for message in (
            "review the change to infra/network/main.tf before we apply it",
            "apply the change in charts/payments/values.yaml to staging first",
        ):
            with self.subTest(message=message):
                self.assertNotIn("terraform", message)
                route = _route(message)
                self.assertEqual(route["action"], "dispatch")
                self.assertEqual(route["selected_skill"], IAC)
                self.assertTrue(any(label.startswith("path:") for label in _matched(message, IAC)))

    def test_a_path_mentioned_in_passing_adds_nothing(self) -> None:
        for message in (
            "I saved my grocery list as main.tf, what should I cook tonight",
            "why is my laptop fan loud while main.tf is open in the editor",
        ):
            with self.subTest(message=message):
                self.assertNotEqual(_route(message)["selected_skill"], IAC)
                self.assertFalse(any(label.startswith("path:") for label in _matched(message, IAC)))

    def test_only_iac_change_declares_globs(self) -> None:
        """Additive: every other skill routes exactly as it did."""

        declared = {definition.name for definition in builtin_definitions() if definition.path_globs}
        self.assertEqual(declared, {IAC})


if __name__ == "__main__":
    unittest.main()
