"""Locate a usable FFmpeg suite, test real encoder access and select local fonts."""
from functools import lru_cache
import os
from pathlib import Path
import platform
import shutil
import subprocess

if __package__:
    from .settings import CFG, local
else:
    from settings import CFG, local


def output(command):
    try:
        p = subprocess.run(command, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (p.stdout + p.stderr).decode("utf-8", "replace") if p.returncode == 0 else ""


def executable(value):
    if not value:
        return ""
    expanded = Path(value).expanduser()
    if expanded.is_absolute() or len(expanded.parts) > 1:
        return str(local(expanded))
    return shutil.which(value) or value


def ffmpeg_candidates():
    if CFG["ffmpeg"]:
        yield executable(CFG["ffmpeg"])
        return
    dirs = os.get_exec_path()
    if os.name == "nt":
        dirs.append(str(Path(os.environ.get("ProgramData", "C:/ProgramData")) / "chocolatey/bin"))
    elif platform.system() == "Darwin":
        dirs += ["/opt/homebrew/bin", "/usr/local/bin"]
    for folder in dict.fromkeys(dirs):
        if folder and Path(folder).is_absolute():
            binary = Path(folder) / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            if binary.is_file():
                yield str(binary)


@lru_cache(maxsize=1)
def suite():
    # Some Python environments put a feature-limited FFmpeg first on PATH.
    rejected = []
    for ff in ffmpeg_candidates():
        sibling = Path(ff).with_name("ffprobe" + Path(ff).suffix)
        probe = executable(CFG["ffprobe"]) or (str(sibling) if sibling.is_file() else shutil.which("ffprobe"))
        if not probe or not output([probe, "-version"]):
            rejected.append(f"{ff} (missing ffprobe)")
            continue
        if " subtitles " not in output([ff, "-hide_banner", "-filters"]):
            rejected.append(f"{ff} (missing subtitles/libass)")
            continue
        encoders = output([ff, "-hide_banner", "-encoders"])
        options = ["h264_videotoolbox"] if platform.system() == "Darwin" else ["h264_nvenc"]
        options.append("libx264")
        if CFG["encoder"] != "auto":
            options = [CFG["encoder"]]
        for enc in options:
            if f" {enc} " not in encoders:
                continue
            trial = [ff, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=size=640x360:rate=30",
                     "-frames:v", "2", *video_args(20, enc), "-pix_fmt", "yuv420p", "-f", "null", "-"]
            try:
                if subprocess.run(trial, capture_output=True, timeout=15).returncode == 0:
                    return ff, probe, enc
            except (OSError, subprocess.TimeoutExpired):
                pass
        rejected.append(f"{ff} (encoder test failed for {', '.join(options)})")
    raise SystemExit("Need FFmpeg with H.264, subtitles/libass and ffprobe. Set ffmpeg/ffprobe in "
                     "config.local.json or fix PATH.\n" + "\n".join(rejected))


def video_args(quality, encoder=None):
    enc = encoder or suite()[2]
    if enc == "h264_nvenc":
        return ["-c:v", enc, "-preset", "p5", "-rc", "vbr", "-cq", str(quality), "-b:v", "0"]
    if enc == "h264_videotoolbox":
        return ["-c:v", enc, "-q:v", str(100 - quality)]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(quality)]


@lru_cache(maxsize=None)
def font_file(style=""):
    override = CFG[style + "font_file"]
    if override:
        path = local(override)
        if not path.is_file():
            raise SystemExit(f"Missing {style}font_file: {path}")
        return str(path)
    if style and CFG["font_file"] and style != "emoji_":
        return font_file()
    win_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    mac_fonts = Path("/System/Library/Fonts")
    if style == "emoji_":
        candidates = [win_fonts / "seguiemj.ttf", mac_fonts / "Apple Color Emoji.ttc"]
    else:
        weight = "Bold" if style else "Regular"
        candidates = [win_fonts / ("msyhbd.ttc" if style else "msyh.ttc"), win_fonts / "simhei.ttf",
                      mac_fonts / "PingFang.ttc", mac_fonts / "STHeiti Light.ttc",
                      Path(f"/usr/share/fonts/opentype/noto/NotoSansCJK-{weight}.ttc")]
    for path in candidates:
        if path.is_file():
            return str(path)
    if style:
        return font_file()
    found = output(["fc-match", "-f", "%{file}", "sans-serif:lang=zh-cn"]).strip()
    if found and Path(found).is_file():
        return found
    for path in (win_fonts / "arial.ttf", Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")):
        if path.is_file():
            return str(path)
    raise SystemExit("No usable font. Set font_file to an installed TTF, OTF or TTC in config.local.json")


def font_family():
    from PIL import ImageFont
    return ImageFont.truetype(font_file(), 18).getname()[0]
