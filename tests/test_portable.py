"""Regression tests for portable settings, transcript interchange and local records."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import runtime, settings, stats, typeset, words

ROOT = settings.REPO


class PortableTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.config = self.folder / "config.json"
        self.env = dict(os.environ, TAKELOOM_CONFIG=str(self.config))
        self.enterContext(redirect_stdout(io.StringIO()))

    def command(self, script, *args):
        return subprocess.run([sys.executable, "-X", "utf8", ROOT / "tools" / script, *args],
                              env=self.env, cwd=self.folder, encoding="utf-8", capture_output=True)

    def test_project_roots_and_local_overrides(self):
        archive = self.folder / "媒体 with spaces"
        archive.mkdir()
        work = self.folder / "notes"
        config = dict(archive=str(archive), projects=str(work), workers=2, fps=25)
        self.config.write_text(json.dumps(config), encoding="utf-8-sig")
        before = self.config.read_bytes()
        result = self.command("new_project.py", "--at", "20250203_1212")
        self.assertEqual(result.returncode, 0, result.stderr)
        project = result.stdout.strip()
        self.assertEqual(project, "20250203_1212")
        self.assertTrue((work / project / "edits").is_dir())
        self.assertTrue((archive / project).is_dir())
        check = self.command("doctor.py", "--init", "--json")
        self.assertEqual(check.returncode, 0, check.stderr + check.stdout)
        self.assertEqual(json.loads(check.stdout)["fps"], 25)
        self.assertEqual(self.config.read_bytes(), before)

    def test_invalid_configuration_fails_before_writes(self):
        for value in ({"workers": 0}, {"fps": 27}, {"encoder": "missing"}, {"fps": True},
                      {"projects": "media"}, {"archive": "."}, {"typo": False}):
            self.config.write_text(json.dumps(value), encoding="utf-8")
            result = self.command("new_project.py")
            self.assertNotEqual(result.returncode, 0, value)

    def test_reject_path_components_in_names(self):
        for invalid in ("..", ".", "a/b", "", "a\\b", "/absolute", "name.", "x:y"):
            with self.assertRaises(ValueError):
                settings.name(invalid)

    def test_portable_edit(self):
        project = self.folder / "media" / "demo"
        project.mkdir(parents=True)
        source = self.folder / "notes" / "demo" / "edits" / "main.json"
        source.parent.mkdir(parents=True)
        source.write_text('{"name":"main","out":"custom"}', encoding="utf-8")
        with patch.object(settings, "ARCHIVE", project.parent):
            edit = settings.load_edit(source)
        self.assertEqual(edit["root"], project.resolve())
        self.assertEqual(edit["out"], (project / "custom").resolve())

    def test_fallback_after_failed_hardware_probe(self):
        self.addCleanup(runtime.suite.cache_clear)
        runtime.suite.cache_clear()
        outputs = ["version", " subtitles V->V ", " h264_nvenc H.264\n libx264 H.264 "]
        with patch.dict(runtime.CFG, encoder="auto", ffprobe="ffprobe"), \
                patch.object(runtime, "ffmpeg_candidates", return_value=["ffmpeg"]), \
                patch.object(runtime.platform, "system", return_value="Windows"), \
                patch.object(runtime, "output", side_effect=outputs), \
                patch.object(runtime.subprocess, "run", side_effect=[
                    subprocess.CompletedProcess([], 1), subprocess.CompletedProcess([], 0)]) as trial:
            self.assertEqual(runtime.suite()[2], "libx264")
            self.assertIn("h264_nvenc", trial.call_args_list[0].args[0])
            self.assertIn("libx264", runtime.video_args(20))

    def test_srt_preserves_whole_cues_and_spaces(self):
        srt = self.folder / "talk.srt"
        srt.write_text("1\n00:00:00,200 --> 00:00:01,200\nHello world\n\n"
                       "2\n00:00:02,200 --> 00:00:03,200\n第二句\n", encoding="utf-8-sig")
        words.write_transcript(self.folder / "talk.mp4", words.srt_tokens(srt))
        clip = typeset.Clip(self.folder, "talk.mp4")
        self.assertEqual(clip.phr[0]["text"], "Hello world")
        self.assertEqual(clip.toks[1]["s"], 2.2)
        self.assertEqual(typeset.resolve_text(clip, ["Hello world"], "test")[:2], (0, 0))
        with self.assertRaises(SystemExit):
            typeset.resolve_text(clip, ["world"], "test")

    def test_invalid_tokens_do_not_replace_a_transcript(self):
        clip = self.folder / "a.mp4"
        tokens = [{"c": "hi", "s": 1, "e": 2}]
        words.write_transcript(clip, tokens)
        out = clip.with_suffix(".words.json")
        before = out.read_bytes()
        for invalid in ({"c": "x", "s": 0, "e": 1}, {"c": "y", "s": 3, "e": 2}):
            with self.assertRaises(ValueError):
                words.write_transcript(clip, tokens + [invalid])
            self.assertEqual(out.read_bytes(), before)

    def test_edit_example_stitches_verbatim(self):
        tokens = json.loads((ROOT / "examples/tokens.json").read_text(encoding="utf-8"))
        words.write_transcript(self.folder / "take.mp4", tokens)
        clip = typeset.Clip(self.folder, "take.mp4")
        _, p0, p1, texts, pause, _ = typeset.parse_seg("A: 再看|过程 /", {"A": clip}, 0.12)
        spans = typeset.locate(clip, p0, p1, texts, "example")
        self.assertEqual([(a["c"], b["c"]) for a, b in spans], [("再", "看"), ("过", "程")])
        self.assertEqual(pause, 0.12)

    def test_stats_snapshot_replaces_only_matching_post(self):
        raw = self.folder / "raw.json"
        with patch.object(stats, "ROOT", self.folder):
            for platform, count in [("a", 3), ("b", 5), ("a", 7)]:
                raw.write_text(json.dumps(dict(platform=platform, video="main", age_days=1,
                                               plays=count)), encoding="utf-8")
                stats.merge("video", "2025-05-05", [raw])
            self.assertEqual({row["platform"]: row["plays"] for _, row in stats.pulls("video")},
                             {"a": 7, "b": 5})
