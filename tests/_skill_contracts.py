"""Look up the current skill catalog and rendered package for contract tests."""

from __future__ import annotations

from unittest import TestCase

from omh.skills.catalog import SkillDefinition, builtin_definitions
from omh.skills.packaging import builtin_skill_reference_templates, builtin_skill_templates


def definition(name: str) -> SkillDefinition:
    return next(definition for definition in builtin_definitions() if definition.name == name)


def body(skill: str) -> str:
    return next(template.content for template in builtin_skill_templates() if template.name == skill)


def reference(skill: str, path: str) -> str:
    return next(
        template.content
        for template in builtin_skill_reference_templates()
        if template.skill_name == skill and template.relative_path == path
    )


def assert_one_expectation_per_output(case: TestCase, mine: SkillDefinition) -> None:
    for schema in mine.expected_outputs:
        with case.subTest(schema=schema):
            case.assertEqual(len([line for line in mine.artifact_expectations if line.startswith(schema)]), 1)
