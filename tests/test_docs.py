"""Keep cross-references in the workflow navigable for agents."""
from pathlib import Path
import re
import unittest


class DocTests(unittest.TestCase):
    def test_links(self):
        root = Path(__file__).resolve().parents[1]
        for folder in (root, root / "stages", root / "shoot", root / "examples"):
            for file in folder.glob("*.md"):
                text = file.read_text(encoding="utf-8")
                for link in re.findall(r"\[[^\]\n]*\]\(([^)\n]+)\)", text):
                    if not link.startswith(("http://", "https://", "#")):
                        with self.subTest(file=file, link=link):
                            self.assertTrue((folder / link.split("#")[0]).exists())
