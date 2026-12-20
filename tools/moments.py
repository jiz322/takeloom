"""Find the moments that have no words: so nobody has to narrate for the AI's benefit.

    python tools/moments.py <media-folder> [--force]

The transcript is the index of what was said. This is the index of what happened without being
said: an object falling, a hand doing something, the screen changing. For every recording it writes
  <clip>.moments.txt                 next to the clip, one line per event, in time order
  _work\\sheets\\moments\\<clip>.jpg   a camera frame at each sound and motion event
Kinds of event:
  sound    something as loud as speech where the transcript has no words (a bang, a motor, a laugh)
  motion   the camera picture changes much more than it usually does in this clip
  screen   the screen half changes (a window switch, a new page, a plot appearing)
  quiet    4 s or more without speech, with the sound and motion events that fall inside it:
           these are the silent actions, and the candidates for raw {"t": ...} ranges in an edit
Picture changes are measured twice a second on a small copy of the picture, so times are good to
half a second; look at the frame (contact_sheets.py <clip> --at T) before using one.
Run words.py first: where there is no .words.json the whole clip counts as without speech.
"""
import argparse, io, json, sys
from pathlib import Path
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
import media  # noqa: E402
from media import HOP  # noqa: E402
from contact_sheets import label, tile  # noqa: E402

SR = 16000


def merge(spans, gap):
    out = []
    for a, b in sorted(spans):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def picture_events(times, part, floor):
    """Spans where consecutive samples differ much more than usual."""
    if len(part) < 3:
        return []
    d = np.abs(np.diff(part.astype(np.int16), axis=0)).mean(axis=(1, 2))
    med = float(np.median(d)); mad = float(np.median(np.abs(d - med)))
    thr = max(3 * med, med + 6 * mad, floor)
    step = float(np.median(np.diff(times)))
    return [(a, b, round(float(d[(times[1:] >= a) & (times[1:] <= b)].max()) / max(med, 0.3), 1))
            for a, b in merge([(float(times[k]), float(times[k + 1])) for k in np.nonzero(d > thr)[0]], step * 1.5)]


def scan(clip):
    info = media.probe(clip)
    wj = clip.with_suffix(".words.json")
    toks = json.loads(wj.read_text(encoding="utf-8"))["tokens"] if wj.exists() else []
    speech = merge([(t["s"] - 0.2, t["e"] + 0.2) for t in toks], 0.0)
    ev = []  # (start, end, kind, detail)

    a = media.read_audio(clip, SR, 1)[:, 0]
    db = media.envelope(a, SR)
    live = db[db > -100]
    top = float(np.percentile(live, 95)) if len(live) else -20.0
    talk = np.zeros(len(db), bool)
    for s, e in speech:
        talk[max(int(s / HOP), 0):int(e / HOP) + 1] = True
    loud = merge([(i0 * HOP, i1 * HOP) for i0, i1 in media.runs((db >= top - 15) & ~talk) if i1 - i0 >= 8], 0.8)
    for s, e in loud:
        peak = float(db[int(s / HOP):int(e / HOP) + 1].max()) - top
        ev.append((s, e, "sound", f"{e - s:.1f} s, {peak:+.0f} dB against speech"))

    times, kf = media.samples(clip)
    stacked = "cam" in media.regions(info["w"], info["h"])
    cam = kf[:, 54:] if stacked else kf
    for s, e, x in picture_events(times, cam, 4.0):
        ev.append((s, e, "motion", f"{x}x the usual change"))
    if stacked and not clip.name.lower().startswith("camera"):
        for s, e, x in picture_events(times, kf[:, :54], 6.0):
            ev.append((s, e, "screen", f"{x}x the usual change"))

    edges = [0.0] + [x for s, e in speech for x in (s + 0.2, e - 0.2)] + [info["dur"]]
    for s, e in zip(edges[::2], edges[1::2]):
        if e - s >= 4.0:
            inside = [k for a0, a1, k, _ in ev if a0 < e and a1 > s and k in ("sound", "motion")]
            ev.append((s, e, "quiet", f"{e - s:.0f} s without speech; inside: {inside.count('sound')} sound, "
                                      f"{inside.count('motion')} motion"))
    return info, sorted(ev), stacked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--only", default="", help="substring filter on clip names")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    root = Path(a.folder)
    sheets = root / "_work" / "sheets" / "moments"; sheets.mkdir(parents=True, exist_ok=True)
    for clip in media.clips_in(root):
        out = clip.with_suffix(".moments.txt")
        if (a.only and a.only not in clip.name) or (out.exists() and not a.force):
            continue
        info, ev, stacked = scan(clip)
        lines = [f"# {clip.name}  {info['dur']:.1f} s", "# start-end | kind | detail", ""]
        lines += [f"{s:7.1f}-{e:7.1f} | {k:6s} | {d}" for s, e, k, d in ev]
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        region = media.regions(info["w"], info["h"]).get("cam")
        imgs = []
        for s, e, k, _ in [x for x in ev if x[2] in ("sound", "motion")][:20]:
            try:
                im = Image.open(io.BytesIO(media.grab(clip, (s + e) / 2, region, 480))).convert("RGB")
                imgs.append(label(im, f"{s:.0f}s {k}"))
            except Exception:
                pass
        if imgs:
            tile(imgs, 4).save(sheets / f"{clip.stem}.jpg", quality=80)
        n = {k: sum(1 for x in ev if x[2] == k) for k in ("sound", "motion", "screen", "quiet")}
        print(f"{clip.name}: " + ", ".join(f"{v} {k}" for k, v in n.items()))


if __name__ == "__main__":
    main()
