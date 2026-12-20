"""Check and package the local deliverables. Never posts or replaces a review document."""
import argparse
from fractions import Fraction
import io
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps
import media
from settings import CANVAS, FPS, load_edit


def verify(video, aspect, duration):
    raw = subprocess.check_output([media.FFPROBE, "-v", "error", "-show_streams", "-show_format",
                                   "-of", "json", str(video)])
    info = json.loads(raw)
    streams = {s["codec_type"]: s for s in info["streams"]}
    picture = streams.get("video", {})
    if "audio" not in streams or (picture.get("width"), picture.get("height")) != CANVAS[aspect]:
        raise ValueError(f"Missing audio or wrong video size: {video}")
    if Fraction(picture["avg_frame_rate"]) != FPS:
        raise ValueError(f"Unexpected frame rate: {video}")
    for stream in [info["format"], streams["audio"], picture]:
        if abs(float(stream["duration"]) - duration) > max(0.12, 2 / FPS):
            raise ValueError(f"Duration mismatch with edit ({duration:.3f}s): {video}")
    subprocess.run([media.FFMPEG, "-v", "error", "-xerror", "-i", str(video),
                    "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"], check=True)


def package(edit, dest, frame_t):
    cuts, name = edit["out"], edit["name"]
    own = edit.get("aspect", "v")
    for asp in own:
        stem = name if own == asp else f"{name}_{asp}"
        frags = json.loads((cuts / f"{stem}_frags.json").read_text(encoding="utf-8"))
        length = frags[-1]["at"] + frags[-1]["dur"]
        final = cuts / f"{name}_{asp}_final.mp4"
        srt = cuts / f"{stem}.srt"
        if final.stat().st_mtime_ns < max(p.stat().st_mtime_ns for p in (cuts / f"{stem}.mp4", srt)):
            raise ValueError(f"Stale finish for {asp}. Run finish.py again.")
        video = dest / final.name
        shutil.copyfile(final, video)
        verify(video, asp, length)
        if srt.stat().st_size:
            shutil.copyfile(srt, video.with_suffix(".srt"))
        t = frame_t if frame_t is not None else length * 0.4
        if not 0 <= t < length:
            raise ValueError(f"Cover time must be in [0, {length})")
        image = Image.open(io.BytesIO(media.grab(cuts / f"{stem}.mp4", t))).convert("RGB")
        for x, y in ([(9, 16), (3, 4), (4, 3)] if asp == "v" else [(16, 9)]):
            unit = min(image.width // x, image.height // y)
            ImageOps.fit(image, (unit * x, unit * y)).save(dest / f"cover_{x}x{y}.jpg", quality=95)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("edit", type=Path)
    ap.add_argument("--frame", type=float, help="cover time in seconds in the cleaned timeline")
    args = ap.parse_args()
    edit = load_edit(args.edit)
    parent = edit["root"] / "_work" / "release"
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=parent) as temp:
        package(edit, Path(temp), args.frame)
        dest = parent / edit["name"]
        n = 1
        while dest.exists():
            n += 1
            dest = parent / f"{edit['name']}_{n:02d}"
        Path(temp).rename(dest)
    print(f"Checked local package: {dest}")
    for item in sorted(dest.iterdir()):
        print(f"- [{item.name}]({item.as_uri()})")


if __name__ == "__main__":
    main()
