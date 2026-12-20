"""Report local capabilities. No installs, model downloads or media scanning."""
import argparse
from importlib.util import find_spec
import json
import os
import platform
import sys

from settings import ASR_PYTHON, ARCHIVE, PROJECTS, CFG, CONFIG, REPO, local, CANVAS
import runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--init", action="store_true", help="create a local settings file if absent")
    parser.add_argument("--json", action="store_true", help="emit one machine-readable report")
    args = parser.parse_args()
    if args.init and not CONFIG.exists():
        with CONFIG.open("x", encoding="utf-8") as file:
            json.dump(CFG, file, ensure_ascii=False, indent=2)
            file.write("\n")

    errors, warnings = [], []
    report = dict(system=f"{platform.system()} {platform.machine()}", python=platform.python_version(),
                  cpu_threads=os.cpu_count(), config=str(CONFIG) if CONFIG.exists() else "defaults",
                  archive=str(ARCHIVE), projects=str(PROJECTS), canvas=CANVAS,
                  fps=CFG["fps"], workers=CFG["workers"])
    if sys.version_info < (3, 11):
        errors.append("Use Python 3.11 or later")
    for key, path in (("archive", ARCHIVE), ("projects", PROJECTS)):
        if path.exists() and not path.is_dir():
            errors.append(f"{key} must be a directory")
        if path.is_relative_to(REPO) and path.relative_to(REPO).parts[0] not in ("media", "projects", ".demo"):
            warnings.append(f"Add your custom {key} directory to .git/info/exclude before using it")
    if ARCHIVE != REPO / "media" and not ARCHIVE.is_dir():
        errors.append("The configured archive directory must already exist")
    try:
        import numpy
        import PIL
        report.update(numpy=numpy.__version__, pillow=PIL.__version__)
    except ImportError as exc:
        errors.append(f"{exc}. Run python -m pip install -r requirements.txt")
    try:
        ffmpeg, ffprobe, enc = runtime.suite()
        report.update(ffmpeg=ffmpeg, ffprobe=ffprobe, encoder=enc)
    except SystemExit as exc:
        errors.append(str(exc))
    try:
        from PIL import ImageFont
        report["font"] = runtime.font_family()
        report["font_file"] = runtime.font_file()
        for style in ("", "bold_"):
            font = ImageFont.truetype(runtime.font_file(style), 24)
            if bytes(font.getmask("中")) == bytes(font.getmask("文")):
                warnings.append("Check Chinese glyphs or set font_file and bold_font_file to installed CJK fonts")
                break
    except (ImportError, OSError, SystemExit) as exc:
        errors.append(f"Font check failed: {exc}")
    report["optional_modules"] = {m: find_spec(m) is not None
                                  for m in ("torch", "torchaudio", "funasr", "pypinyin", "clip", "av")}
    report["asr_python"] = ASR_PYTHON
    if CFG["asr_python"]:
        if not os.path.isfile(ASR_PYTHON):
            warnings.append("asr_python is missing. Set it to the Python executable in your ASR environment.")
        else:
            report["asr_modules"] = runtime.output([ASR_PYTHON, "-c",
                "from importlib.util import find_spec; print([m for m in ('numpy','torch','torchaudio','funasr','pypinyin') if find_spec(m)])"]).strip()
    report["asr_device"] = CFG["asr_device"]
    report["clip_weights_found"] = local(CFG["clip_weights"]).is_file()
    if CFG["visual_index"] and not (report["clip_weights_found"] and
                                   all(report["optional_modules"][m] for m in ("torch", "av", "clip"))):
        errors.append("Install the visual extras and weights or set visual_index to false")
    report.update(warnings=warnings, errors=errors, ok=not errors)
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        for key, value in report.items():
            print(f"{key}: {value}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
