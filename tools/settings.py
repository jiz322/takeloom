"""Workstation settings. Reading them never creates projects or downloads models."""
import json
import os
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "config.example.json"


def local(path):
    return (REPO / Path(path).expanduser()).resolve()


CONFIG = local(os.environ.get("TAKELOOM_CONFIG", "config.local.json"))


def read_config():
    defaults = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    if CONFIG.exists() or "TAKELOOM_CONFIG" in os.environ:
        try:
            overrides = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
        except (ValueError, OSError) as exc:
            raise SystemExit(f"Cannot read {CONFIG}: {exc}") from exc
        if not isinstance(overrides, dict):
            raise SystemExit(f"{CONFIG} must contain a JSON object")
        for key, val in overrides.items():
            if key not in defaults or type(val) is not type(defaults[key]):
                raise SystemExit(f"Unknown setting or wrong type: {key}. See config.example.json")
        defaults.update(overrides)
    if defaults["fps"] not in (24, 25, 30, 50, 60) or defaults["short_edge"] not in (360, 540, 720, 1080, 1440, 2160):
        raise SystemExit("Use fps 24/25/30/50/60 and short_edge 360/540/720/1080/1440/2160")
    if defaults["encoder"] not in ("auto", "libx264", "h264_nvenc", "h264_videotoolbox"):
        raise SystemExit("Unknown encoder. Use auto, libx264, h264_nvenc or h264_videotoolbox")
    if not 1 <= defaults["workers"] <= 16:
        raise SystemExit("workers must be between 1 and 16")
    if not re.fullmatch(r"auto|cpu|cuda(?::\d+)?", defaults["asr_device"]):
        raise SystemExit("Use auto, cpu or cuda:N for asr_device")
    if not all(type(i) is int and i > 0 for i in defaults["milestones"]):
        raise SystemExit("milestones must be an array of positive day numbers")
    return defaults


CFG = read_config()
ARCHIVE, PROJECTS = local(CFG["archive"]), local(CFG["projects"])
if (ARCHIVE.is_relative_to(PROJECTS) or PROJECTS.is_relative_to(ARCHIVE)
        or REPO.is_relative_to(ARCHIVE) or REPO.is_relative_to(PROJECTS)):
    raise SystemExit("archive and projects must be separate folders and cannot contain the checkout")
# Preserve the venv symlink on Unix. Resolving it runs the global interpreter.
ASR_PYTHON = str(REPO / Path(CFG["asr_python"]).expanduser()) if CFG["asr_python"] else sys.executable
FPS = CFG["fps"]
SHORT = CFG["short_edge"]
LONG = SHORT * 16 // 9
CANVAS = {"h": (LONG, SHORT), "v": (SHORT, LONG)}


def name(value):
    """Project and render IDs also become filenames in filters and output folders."""
    if not isinstance(value, str) or not re.fullmatch(r"[\w-][\w .-]*", value) or value.endswith((" ", ".")):
        raise ValueError(f"Invalid name {value!r}. Use letters, digits, spaces, _ or -")
    return value


def project_paths(project):
    key = name(project)
    return PROJECTS / key, ARCHIVE / key


def load_edit(path):
    """An edit travels with its project. A relative root is archive-relative."""
    path = Path(path).resolve()
    edit = json.loads(path.read_text(encoding="utf-8-sig"))
    name(edit["name"])
    root = edit.get("root")
    if not root:
        if path.parent.name != "edits":
            raise ValueError("Put the edit in <project>/edits/ or set root in the edit")
        root = name(path.parent.parent.name)
    root = (ARCHIVE / Path(root).expanduser()).resolve()
    if not root.is_dir():
        raise FileNotFoundError(root)
    edit["root"] = root
    edit["out"] = (root / (edit.get("out") or "_work/cuts")).resolve()
    if edit.get("aspect", "v") not in ("v", "h", "hv"):
        raise ValueError("aspect must be h, v or hv")
    return edit


def device(preference=None):
    import torch
    pref = preference or CFG["asr_device"]
    if pref == "auto":
        return "cuda:0" if torch.cuda.is_available() else "cpu"
    return pref
