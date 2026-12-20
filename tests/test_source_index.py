"""Exercise the offline source workflow without model weights, a GPU or an archive."""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from tools import source_index as index
from tools import source_visual as visual


class SourceIndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name)
        self.root = self.archive / "_library"
        self.root.mkdir()
        self.enterContext(redirect_stdout(io.StringIO()))

    def file(self, name, data=b""):
        path = self.archive / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_discovery_and_path_fallback(self):
        for name in ["old/IMG_01.MOV", "archive/session/raw/IMG_02.MP4", "new/b/img_03.HEIC",
                     "_work/IMG_04.mp4", "_library/_sheets/img_05.jpg", "x/_hud_out/img_06.png",
                     "archive/session/_prev/img_07.png", "new/completed/img_08.mp4"]:
            self.file(name)
        found = list(index.search(self.root, [], ["img_"]))
        self.assertEqual(len(found), 4)
        self.assertIn("IMG_01.MOV", " ".join(found))
        self.assertEqual(index.role(Path("new/completed/img_08.mp4")), "export")
        self.assertEqual(index.archive_for(self.archive), self.archive)

    def test_incremental_rescan_and_notes(self):
        def fake_encode(items, text=False):
            if text:
                return np.eye(len(visual.LABELS), dtype=np.float16)
            return np.eye(len(visual.LABELS), dtype=np.float16)[:len(items)]
        self.enterContext(patch.object(visual, "encoder"))
        self.enterContext(patch.object(visual, "encode", side_effect=fake_encode))
        decode = self.enterContext(patch.object(visual, "decode", wraps=visual.decode))
        image = self.file("first/实拍.png")
        Image.new("RGB", (160, 100)).save(image)
        catalog = self.file("_library/catalog.csv", b"id,file\nhandpicked,clip.mp4\n")
        index.build(self.root, use_visual=True)
        out = self.root / "sources.csv"
        initial = out.stat().st_mtime_ns
        first = next(index.rows(out))
        self.assertIn("产品", first["tags"])
        uid = first["id"]
        index.annotate(self.root, uid, tags="自定义", desc="绿色零件")
        index.annotate(self.root, uid, video="demo")
        index.annotate(self.root, uid, video="demo")
        index.build(self.root, use_visual=True)
        self.assertEqual(out.stat().st_mtime_ns, initial)
        self.assertEqual(decode.call_count, 1)
        self.assertFalse(list(index.search(self.root, [], ["产品"])))
        self.assertFalse(list(index.search(self.root, [], ["绿色"], unused=True)))
        Image.new("RGB", (320, 200)).save(image)
        self.assertFalse(list(index.search(self.root, [], ["绿色"])))  # don't show stale matches
        other = self.file("second/实拍.png", image.read_bytes())
        index.build(self.root, use_visual=True)
        self.assertEqual(decode.call_count, 3)
        self.assertEqual(len({r["id"] for r in index.rows(out)}), 2)
        self.assertEqual(index.notes(self.root)[uid]["used_in"], "demo")
        self.assertIn("自定义", next(index.search(self.root, [], ["绿色"])))
        self.assertEqual(catalog.read_bytes(), b"id,file\nhandpicked,clip.mp4\n")
        other.unlink()
        index.build(self.root, use_visual=True)
        self.assertEqual(len(list(index.rows(out))), 1)
        self.assertEqual(decode.call_count, 3)

    def test_light_scan_and_search_precedence(self):
        raw = self.file("archive/raw/city.mp4")
        self.file("archive/raw/city.words.txt", "p0 3.00- 4.00 | 街道\n".encode())
        with patch.object(visual, "encoder", side_effect=AssertionError("must not load CLIP")):
            index.build(self.root)
        result, = index.search(self.root, [], ["街道"])
        self.assertIn("[3..4s]", result)
        self.assertIn("speech", result)
        curated = dict(id="picked", file=str(raw), kind="broll", tags="street", desc="up close",
                       start="3", end="4", used_in="demo", source="")
        self.assertTrue(next(index.search(self.root, [curated], ["街道"])).startswith("picked"))
        self.assertFalse(list(index.search(self.root, [curated], ["街道"], unused=True)))

    def test_transcript_and_subtitle_fallback(self):
        clip = self.file("old/take.mp4")
        self.file("old/take.srt", b"1\n00:01:02,200 --> 00:01:04,000\nsample\nsubtitle\n")
        first, = index.speech(clip)
        self.assertEqual((first["start"], first["speech"]), ("62.2", "sample subtitle"))
        self.file("old/take.words.txt", "p1    0.21-   1.35 | 电机\n".encode())
        preferred, = index.speech(clip)
        self.assertEqual(preferred["speech"], "电机")

    def test_moments_separate_feeds_and_keep_strongest_sample(self):
        hits = list(index.moments([0, 0, 5, 5, 10], ["cam", "screen", "cam", "screen", "cam"],
                                  [("a", "A", .2), ("c", "C", .3), ("a", "A", .4),
                                   ("c", "C", .2), ("b", "B", .3)], 12))
        self.assertEqual([(h["view"], h["start"], h["end"], h["sample"]) for h in hits],
                         [("cam", "0", "7.5", "5"), ("cam", "7.5", "12", "10"), ("screen", "0", "12", "0")])

    def test_failed_write_preserves_index(self):
        out = self.file("_library/sources.csv", b"previous version")
        with self.assertRaises(ValueError):
            index.write_csv(out, ["id"], [{"wrong": "column"}])
        self.assertEqual(out.read_bytes(), b"previous version")


if __name__ == "__main__":
    unittest.main()
