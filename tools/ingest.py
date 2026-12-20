"""Prepare one media project for story review, with optional local ASR."""
import argparse
from pathlib import Path
import subprocess
import sys

import media
from settings import ASR_PYTHON, CFG, ARCHIVE, project_paths
import source_index
import speech_index


def run(tool, folder):
    python = ASR_PYTHON if tool == "words.py" else sys.executable
    subprocess.run([python, "-X", "utf8", str(Path(__file__).with_name(tool)), str(folder)], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("project")
    ap.add_argument("--asr", action="store_true", help="run FunASR on recordings without timed tokens")
    ap.add_argument("--skip-previews", action="store_true")
    ap.add_argument("--visual", action=argparse.BooleanOptionalAction, default=CFG["visual_index"])
    args = ap.parse_args()
    work, folder = project_paths(args.project)
    if not folder.is_dir():
        ap.error(f"Missing media folder: {folder}")
    clips = media.clips_in(folder)
    if not clips:
        ap.error(f"No recordings in {folder}. Put non-speaking footage under b/ and use library.py scan.")
    if len({p.stem.casefold() for p in clips}) < len(clips):
        ap.error("Two clips share the same basename. Give them unique names before transcription.")
    (work / "edits").mkdir(parents=True, exist_ok=True)
    if args.asr:
        run("words.py", folder)
    missing = []
    lines = [f"# {args.project}", ""]
    for clip in clips:
        text = clip.with_suffix(".text.txt")
        if not text.is_file() or not clip.with_suffix(".words.json").is_file():
            missing.append(clip.name)
            continue
        lines += [f"## {clip.name}", "", text.read_text(encoding="utf-8").strip(), ""]
    if not args.skip_previews:
        run("moments.py", folder)
        run("contact_sheets.py", folder)
    speech_index.build()
    source_index.build(ARCHIVE / "_library", use_visual=args.visual)
    if missing:
        ap.error(f"Missing transcripts for {missing}. Use --asr or words.py --import-tokens. "
                 "Previous transcripts.md left unchanged.")
    transcript = work / "transcripts.md"
    transcript.write_text("\n".join(lines), encoding="utf-8")
    print(f"Story source: {transcript}")


if __name__ == "__main__":
    main()
