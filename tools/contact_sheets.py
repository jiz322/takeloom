"""Contact sheets: what every recording looks like, without opening it.

    python tools/contact_sheets.py <media-folder>

A stacked OBS recording is 1920x2160 (screen on top, camera below); the two halves are sheeted
separately. Writes into <project>\\_work\\sheets\\:
  overview_NN.jpg       every clip (and everything in b\\): 5 camera frames across its length
  screen\\<clip>_N.jpg   the screen half, 960 px wide, one frame each time the screen changes
                        (monitor_* recordings only; at most 24 per clip)
  framing\\<clip>.jpg    3 camera frames with a grid, to read off where the subject is:
                        the cx / cy for "framing" in the edit (see typeset.py)
  feeds.md              halves that are black or flat for the whole clip (a dead feed)
Per-clip sheets are kept; run it again after every round of shooting and only new clips are done.
To look at one moment at full size:  python tools\\contact_sheets.py <clip> --at 83.5 [--half screen|cam]
writes <project>\\_work\\sheets\\frame_<clip>_<t>.jpg.
"""
import argparse, io, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).parent))
import media  # noqa: E402

from runtime import font_file

FONT = font_file()


def font(size):
    return ImageFont.truetype(FONT, size) if Path(FONT).exists() else ImageFont.load_default()


def shot(path, t, region, width):
    try:
        return Image.open(io.BytesIO(media.grab(path, t, region, width))).convert("RGB")
    except Exception:
        return None


def label(img, text, size=18):
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 12 + size * 0.62 * len(text), size + 10], fill="black")
    d.text((6, 3), text, fill="yellow", font=font(size))
    return img


def tile(imgs, cols, pad=8):
    w, h = max(i.width for i in imgs), max(i.height for i in imgs)
    rows = (len(imgs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (w + pad) + pad, rows * (h + pad) + pad), "white")
    for k, im in enumerate(imgs):
        sheet.paste(im, (pad + (k % cols) * (w + pad), pad + (k // cols) * (h + pad)))
    return sheet


def changes(times, frames, limit=24):
    """Times at which the picture differs from the last one picked."""
    if not len(times):
        return []
    f = frames.astype(np.int16)
    thr = 6.0
    while True:
        picked, last = [0], f[0]
        for k in range(1, len(f)):
            if np.abs(f[k] - last).mean() > thr:
                picked.append(k); last = f[k]
        if len(picked) <= limit:
            return [float(times[k]) for k in picked]
        thr *= 1.5


def one_frame(clip, t, half):
    p = Path(clip)
    R = media.regions(*[media.probe(p)[k] for k in ("w", "h")])
    out = p.parent / "_work" / "sheets"; out.mkdir(parents=True, exist_ok=True)
    dst = out / f"frame_{p.stem}_{t:.1f}{'_' + half if half else ''}.jpg"
    dst.write_bytes(media.grab(p, t, R.get(half) if half else None))
    print(dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", help="the project folder, or one clip with --at")
    ap.add_argument("--at", type=float, help="write one full-size frame of this clip at this time")
    ap.add_argument("--half", default="", help="with --at: screen or cam")
    a = ap.parse_args()
    if a.at is not None:
        return one_frame(a.folder, a.at, a.half)
    root = Path(a.folder)
    out = root / "_work" / "sheets"
    for d in ("screen", "framing", "thumbs"):
        (out / d).mkdir(parents=True, exist_ok=True)
    extra = sorted(p for p in (root / "b").glob("*") if p.suffix.lower() in media.VIDEO_EXT) if (root / "b").exists() else []
    rows, dead = [], []
    for v in media.clips_in(root) + extra:
        info = media.probe(v)
        if not info["w"]:
            continue
        R = media.regions(info["w"], info["h"])
        stacked, has_screen = "cam" in R, "cam" in R and not v.name.lower().startswith("camera")
        cam = R.get("cam", R["full"])
        thumbs = []
        for i in range(5):  # overview strip, cached per clip
            t = info["dur"] * (i + 0.5) / 5
            dst = out / "thumbs" / f"{v.stem}_{i}.jpg"
            if not dst.exists():
                im = shot(v, t, cam, 480)
                if im:
                    label(im, f"{t:.0f}s").save(dst, quality=80)
            if dst.exists():
                thumbs.append(Image.open(dst))
        rows.append((str(v.relative_to(root)), info["dur"], thumbs))
        if not stacked or (out / "framing" / f"{v.stem}.jpg").exists():
            continue
        times, kf = media.samples(v)
        for name, part in (("screen", kf[:, :54]), ("camera", kf[:, 54:])):
            if name == "screen" and not has_screen:
                continue
            if len(part) and part.std(axis=(1, 2)).max() < 4:
                dead.append(f"- `{v.name}`: the {name} half is flat for the whole clip (dead feed?)")
        if has_screen:
            pick = changes(times, kf[:, :54])
            imgs = [label(im, f"{t:.0f}s", 22) for t in pick if (im := shot(v, t + 0.1, R["screen"], 960))]
            for n in range(0, len(imgs), 6):
                tile(imgs[n:n + 6], 2).save(out / "screen" / f"{v.stem}_{n // 6}.jpg", quality=82)
        grid = []
        for frac in (0.1, 0.5, 0.9):
            im = shot(v, info["dur"] * frac, cam, 960)
            if not im:
                continue
            d = ImageDraw.Draw(im)
            for k in range(1, 10):
                x, y = im.width * k / 10, im.height * k / 10
                d.line([x, 0, x, im.height], fill=(255, 255, 0), width=1)
                d.line([0, y, im.width, y], fill=(255, 255, 0), width=1)
                d.text((x + 3, 2), f".{k}", fill="yellow", font=font(16))
                d.text((3, y + 2), f".{k}", fill="yellow", font=font(16))
            grid.append(im)
        if grid:
            tile(grid, 3).save(out / "framing" / f"{v.stem}.jpg", quality=82)
        print(f"{v.name}: screen frames {len(pick) if has_screen else 0}")

    f18 = font(18)
    for old in out.glob("overview_*.jpg"):
        old.unlink()
    for n in range(0, len(rows), 8):
        chunk = rows[n:n + 8]
        th = max((im.height for r in chunk for im in r[2]), default=270)
        w = max((sum(im.width + 8 for im in r[2]) for r in chunk), default=400) + 16
        sheet = Image.new("RGB", (w, len(chunk) * (th + 36) + 8), "white"); d = ImageDraw.Draw(sheet)
        y = 6
        for rel, dur, thumbs in chunk:
            d.text((8, y), f"{rel}   {dur:.1f}s", fill="black", font=f18); y += 26
            x = 8
            for im in thumbs:
                sheet.paste(im, (x, y)); x += im.width + 8
            y += th + 10
        p = out / f"overview_{n // 8:02d}.jpg"; sheet.save(p, quality=80); print(p)
    if dead:
        prev = (out / "feeds.md").read_text(encoding="utf-8").splitlines() if (out / "feeds.md").exists() else []
        (out / "feeds.md").write_text("\n".join(dict.fromkeys(prev + dead)) + "\n", encoding="utf-8")
        print("\n".join(dead))


if __name__ == "__main__":
    main()
