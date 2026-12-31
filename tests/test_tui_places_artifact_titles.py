from __future__ import annotations

import unittest

from test_tui_places_hub import OK, draw, snapshot

from omh.tui.places_hub import PlacesHub
from omh.tui.places_store import ArtifactEntry, ArtifactsProjection


class ArtifactTitlesTests(unittest.TestCase):
    def test_artifact_rows_are_named_by_file_or_first_line(self) -> None:
        rows = (ArtifactEntry("a", "tool_output", "terminal output", "s", 1_800_000_000.0, preview_text="\n{\nbuild failed"),
                ArtifactEntry("b", "tool_output", "write_file output", "s", None, reference_path=r"C:\x\reports\audit.md"))
        hub = PlacesHub("artifacts")
        hub.take(snapshot("artifacts", artifacts=ArtifactsProjection(rows, OK)))
        screen = draw(hub, 80, 24)
        self.assertIn("build failed · ", screen)
        self.assertIn("reports/audit.md", screen)
        self.assertNotIn("terminal output", screen)


if __name__ == "__main__":
    unittest.main()
