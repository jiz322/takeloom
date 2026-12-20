"""Exercise project creation without the real archive or camera."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from tools.new_project import create_project
from tools.speech_index import norm_project


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / "repo"
        self.media = Path(temp.name) / "archive"
        self.repo.mkdir()
        self.media.mkdir()

    def test_same_day_and_same_minute(self):
        for hour, expected in [(9, "20261220_0905"), (16, "20261220_1605"), (9, "20261220_0905_02")]:
            name = create_project(self.repo, self.media, datetime(2026, 12, 20, hour, 5, 59))
            self.assertEqual(name, expected)
            self.assertTrue((self.repo / name / "edits").is_dir())
            self.assertTrue((self.media / name).is_dir())
            self.assertEqual(norm_project(name), name)
        self.assertEqual(norm_project("20261219"), "20261219")

    def test_respects_names_taken_on_either_drive(self):
        (self.repo / "20261220_0930").mkdir()
        (self.media / "20261220_0930_02").mkdir()
        name = create_project(self.repo, self.media, datetime(2026, 12, 20, 9, 30))
        self.assertEqual(name, "20261220_0930_03")
        self.assertFalse((self.media / "20261220_0930").exists())
        self.assertFalse((self.repo / "20261220_0930_02").exists())

    def test_missing_archive_leaves_no_project(self):
        with self.assertRaises(FileNotFoundError):
            create_project(self.repo, self.media / "offline", datetime.now())
        self.assertEqual(list(self.repo.iterdir()), [])
