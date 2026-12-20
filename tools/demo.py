"""Exercise real editing, encoding and delivery using only a test pattern and a tone."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp

from settings import REPO, CFG
import runtime


def tool(script, *args):
    print(f"Running {script} {' '.join(map(str, args))}", flush=True)
    subprocess.run([sys.executable, "-X", "utf8", str(REPO / "tools" / script), *map(str, args)],
                   cwd=REPO, check=True)


def main():
    import os
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cpu", action="store_true", help="force libx264 for a fallback test")
    ap.add_argument("--quick", action="store_true", help="use 360p at 24 fps")
    a = ap.parse_args()
    if a.cpu:
        CFG["encoder"] = "libx264"
    ff, probe, enc = runtime.suite()
    base = REPO / ".demo"
    base.mkdir(exist_ok=True)
    run = Path(mkdtemp(dir=base, prefix="run-"))
    project = "demo"
    folder, work = run / "media" / project, run / "projects" / project / "edits"
    folder.mkdir(parents=True)
    work.mkdir(parents=True)
    config = dict(CFG, archive=str(folder.parent), projects=str(work.parents[1]),
                  ffmpeg=ff, ffprobe=probe, encoder=enc, visual_index=False)
    if a.quick:
        config.update(short_edge=360, fps=24)
    settings = run / "config.local.json"
    settings.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    os.environ["TAKELOOM_CONFIG"] = str(settings)
    print(f"Testing {enc} at {config['short_edge']}p / {config['fps']} fps in {run}", flush=True)

    examples = REPO / "examples"
    for file in ("main.json", "finish.json"):
        shutil.copyfile(examples / file, work / file)
    edit = work / "main.json"
    subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "3.4",
                    *runtime.video_args(20), "-pix_fmt", "yuv420p", "-c:a", "aac", str(folder / "take.mp4")],
                   check=True)
    tool("words.py", folder, "--import-tokens", "take.mp4", examples / "tokens.json")
    tool("ingest.py", project)
    tool("typeset.py", edit, "--plan")
    tool("typeset.py", edit, "--burn")
    tool("finish.py", edit, "--spec", work / "finish.json")
    tool("export.py", edit)
    package = folder / "_work" / "release" / "main"
    for asp in "hv":
        subtitles = (package / f"main_{asp}_final.srt").read_text(encoding="utf-8")
        if "嗯" in subtitles or not all(part in subtitles for part in ("先看结果", "再看", "过程")):
            raise RuntimeError("Subtitles differ from the requested edit")
    print(f"Demo passed. Test pattern and tone only. Open {package}")


if __name__ == "__main__":
    main()
