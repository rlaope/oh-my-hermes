"""Search registration parity, conservative families and schema-size boundaries."""
import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import register  # noqa: E402
from omh.plugin_bundle.omh.metadata import PROVIDED_TOOLS, TOOL_FILE_STEMS  # noqa: E402
from omh.plugin_bundle.omh.tools import BUILTIN_TOOL_NAMES, builtin_tool_schemas  # noqa: E402
from omh.capabilities.families import capability_family_projection  # noqa: E402
from _plugin_context import SearchContext  # noqa: E402


class PluginToolSurfaceTests(unittest.TestCase):
    def test_registered_builtin_metadata_and_manifest_tool_inventory_match(self):
        from pathlib import Path
        from omh.plugin_bundle import omh
        from omh.workflows.plugin_manifest_yaml import entry_values, read_plugin_manifest_entries

        ctx = SearchContext()
        register(ctx)
        self.assertEqual(set(ctx.tools), set(BUILTIN_TOOL_NAMES))
        self.assertEqual(set(ctx.tools), set(PROVIDED_TOOLS))
        self.assertEqual(set(ctx.tools), set(TOOL_FILE_STEMS))
        manifest = Path(omh.__file__).with_name("plugin.yaml").read_text(encoding="utf-8")
        self.assertEqual(set(ctx.tools), set(entry_values(read_plugin_manifest_entries(manifest), "provides_tools")[0].sequence))
        self.assertEqual([schema["name"] for schema in builtin_tool_schemas()], sorted(ctx.tools))
        for schema in builtin_tool_schemas():
            self.assertEqual(schema, ctx.tools[schema["name"]][0])

    def test_the_unused_tools_are_not_registered(self):
        ctx = SearchContext()
        register(ctx)
        self.assertEqual(len(ctx.tools), 18)
        for name in ("omh_search", "omh_interact", "omh_document_plan", "omh_source_trust", "omh_hud",
                     "omh_resume", "omh_team", "omh_recommend", "omh_capabilities", "omh_context",
                     "omh_probe", "omh_route_answer"):
            self.assertNotIn(name, ctx.tools)

    def test_learn_and_gather_family_names_optional_helper_without_retrieval_claim(self):
        family = next(row for row in capability_family_projection()["families"] if row["id"] == "learn_and_gather")
        # F7 retired `omh_search` (b64620583): the summary names the steps in the research skills instead,
        # and still makes no retrieval claim.
        self.assertNotIn("omh_search", family["route_summary"])
        self.assertIn("research skills", family["route_summary"])
        self.assertIn("not retrieval", family["route_summary"])


if __name__ == "__main__":
    unittest.main()
