"""Look at a rendered cut before the human does: one frame per shot.

    python tools/cutsheet.py <cut.mp4>

verify.py listens to a cut; this is the tool for looking at it. It reads <name>_frags.json and
writes <name>_frames_NN.jpg: one frame for every run of fragments that share a source clip and a
layout (and at least one every 8 s), labelled with the fragment numbers and the layout.
The AI reads the sheets and checks, for every frame:
  - the subject is inside the crop (no cut-off head, no empty half)
  - text on the screen half is large enough to read at phone size
A frame that fails is fixed in the edit ("framing" or a "!" layout line) and rendered again.
For a closer look at one moment:  python tools\\contact_sheets.py <name>.mp4 --at 83.5
"""
import io, json, sys
from pathlib import Path
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
import media  # noqa: E402
from contact_sheets import label, tile  # noqa: E402


def main():
    mp4 = Path(sys.argv[1])
    base = mp4.stem[:-4] if mp4.stem.endswith("_sub") else mp4.stem
    frags = json.loads(mp4.with_name(base + "_frags.json").read_text(encoding="utf-8"))
    info = media.probe(mp4)
    wide = info["w"] > info["h"]
    shots = []  # (first id, last id, layout, time of the frame)
    run = None
    for f in frags:
        key = (f["src"].replace(":", " ").split()[0], f.get("lay", ""))
        if run and run["key"] == key and f["at"] - run["t0"] < 8.0:
            run["last"], run["t1"] = f["id"], f["at"] + f["dur"]
            continue
        if run:
            shots.append(run)
        run = {"key": key, "first": f["id"], "last": f["id"], "t0": f["at"], "t1": f["at"] + f["dur"]}
    if run:
        shots.append(run)
    imgs = []
    for s in shots:
        t = s["t0"] + (s["t1"] - s["t0"]) * 0.4
        try:
            im = Image.open(io.BytesIO(media.grab(mp4, t, None, 640 if wide else 360))).convert("RGB")
        except Exception:
            continue
        ids = f"#{s['first']}" + (f"-{s['last']}" if s["last"] != s["first"] else "")
        imgs.append(label(im, f"{ids} {s['key'][1]} {t:.0f}s"))
    cols, per = (3, 12) if wide else (5, 10)
    for old in mp4.parent.glob(f"{base}_frames_*.jpg"):
        old.unlink()
    for n in range(0, len(imgs), per):
        p = mp4.with_name(f"{base}_frames_{n // per:02d}.jpg")
        tile(imgs[n:n + per], cols).save(p, quality=85)
        print(p)
    print(f"{len(shots)} shots from {len(frags)} fragments")


if __name__ == "__main__":
    main()
