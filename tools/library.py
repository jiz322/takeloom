"""Shared B-roll / sticker / music library used by every video.

    python tools/library.py scan
    python tools/library.py find city 街道 --all-moments --limit 10
    python tools/library.py add <clip.mp4> --kind broll --id street --ref --start 2 --end 4
    python tools/library.py tag <src_id> --tags "street,街道" --desc "..."
    python tools/library.py used <id> <project>
    python tools/library.py list [--kind broll]
    python tools/library.py sheet
    python tools/library.py index

The library defaults to <archive>/_library. Use --root before the subcommand to override it.
`add` copies the file in (the original stays where it was). `--ref` records a time range of a
source clip instead of copying it, for reusable spoken lines and moments inside long takes.
All sources are searchable in place. Curate particularly useful clips via add --ref.
"""
import argparse, csv, json, shutil, subprocess, sys
from datetime import date
from itertools import islice
from pathlib import Path

from PIL import Image, ImageDraw

if __package__:
    from . import source_index
else:
    import source_index

if __package__:
    from .settings import ARCHIVE, CFG, name
    from .runtime import suite
else:
    from settings import ARCHIVE, CFG, name
    from runtime import suite

ROOT = ARCHIVE / "_library"
KINDS = ["brand", "stickers", "broll", "screens", "music", "aroll", "cards"]
COLS = ["id", "kind", "file", "start", "end", "dur", "size", "tags", "desc", "source", "added", "used_in"]
VIDEO = source_index.VIDEO
AUDIO = source_index.AUDIO


def load(root):
    p = root / "catalog.csv"
    if not p.exists():
        return []
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save(root, rows):
    with (root / "catalog.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)


def probe(path):
    out = subprocess.run([suite()[1], "-v", "error", "-show_entries", "format=duration:stream=width,height",
                          "-of", "json", str(path)], capture_output=True, text=True, encoding="utf-8", errors="ignore").stdout
    try:
        j = json.loads(out or "{}")
    except json.JSONDecodeError:
        j = {}
    dur = float(j.get("format", {}).get("duration") or 0)
    wh = next(((s["width"], s["height"]) for s in j.get("streams", []) if s.get("width")), None)
    return dur, wh


def thumb(path, t=None):
    """A PIL image for any asset, or None for audio."""
    ext = path.suffix.lower()
    if ext in AUDIO:
        return None
    if ext in VIDEO:
        dur, _ = probe(path)
        t = dur / 2 if t is None else t
        raw = subprocess.run([suite()[0], "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                              "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True).stdout
        if not raw:
            return None
        from io import BytesIO
        return Image.open(BytesIO(raw)).convert("RGB")
    try:
        return Image.open(path).convert("RGB")
    except Exception:
        return None


def add(a, root):
    name(a.id)
    src = Path(a.file)
    if not src.exists():
        sys.exit(f"not found: {src}")
    if a.kind not in KINDS:
        sys.exit(f"--kind must be one of {KINDS}")
    rows = load(root)
    if any(r["id"] == a.id for r in rows):
        sys.exit(f"id already in the catalog: {a.id}")
    dur, wh = probe(src) if src.suffix.lower() in VIDEO | AUDIO else (0.0, None)
    if wh is None and src.suffix.lower() not in VIDEO | AUDIO:
        try:
            wh = Image.open(src).size
        except Exception:
            wh = None
    if a.ref:
        file = str(src.resolve())
        dur = (a.end - a.start) if a.end else dur
    else:
        (root / a.kind).mkdir(parents=True, exist_ok=True)
        dst = root / a.kind / f"{a.id}{src.suffix.lower()}"
        if dst.exists():
            sys.exit(f"File already exists: {dst}")
        shutil.copy2(src, dst)
        file = f"{a.kind}/{dst.name}"
    rows.append({"id": a.id, "kind": a.kind, "file": file, "start": a.start if a.ref else "", "end": a.end if a.ref else "",
                 "dur": f"{dur:.1f}" if dur else "", "size": f"{wh[0]}x{wh[1]}" if wh else "", "tags": a.tags,
                 "desc": a.desc, "source": a.source or str(src), "added": date.today().isoformat(), "used_in": a.used or ""})
    save(root, rows)
    print(f"added {a.kind}/{a.id}  {file}")


def used(a, root):
    rows = load(root)
    for r in rows:
        if r["id"] == a.id:
            seen = [x for x in r["used_in"].split(" ") if x]
            if a.video not in seen:
                seen.append(a.video)
            r["used_in"] = " ".join(seen)
            save(root, rows)
            print(f"{a.id}: used in {r['used_in']}")
            return
    if a.id.startswith("src_"):
        return source_index.annotate(root, a.id, video=a.video)
    sys.exit(f"no such id: {a.id}")


def sheet(a, root):
    rows = load(root)
    out = root / "_sheets"
    out.mkdir(exist_ok=True)
    for kind in KINDS:
        items = [r for r in rows if r["kind"] == kind]
        if not items:
            continue
        tw, th, cols = 260, 300, 6
        n = len(items)
        img = Image.new("RGB", (cols * tw, ((n + cols - 1) // cols) * (th + 34)), "white")
        d = ImageDraw.Draw(img)
        for k, r in enumerate(items):
            x, y = (k % cols) * tw, (k // cols) * (th + 34)
            p = Path(r["file"]) if Path(r["file"]).is_absolute() else root / r["file"]
            t = (float(r["start"]) + float(r["end"])) / 2 if r["start"] and r["end"] else None
            im = thumb(p, t) if p.exists() else None
            if im:
                im.thumbnail((tw - 8, th))
                img.paste(im, (x + 4, y + 34))
            elif p.suffix.lower() in AUDIO:
                d.rectangle([x + 4, y + 34, x + tw - 4, y + 34 + th], fill="#eef0f6")
                tags = [t for t in r["tags"].split(",") if t and t not in ("music", "bgm")]
                flag = "instrumental" if "instrumental" in tags else ("vocal" if "vocal" in tags else "audio")
                mood = ", ".join(t for t in tags if t not in ("instrumental", "vocal", "wordless")) or "-"
                d.text((x + 8, y + 52), flag, fill="#445")
                d.text((x + 8, y + 74), mood[:30], fill="#333")
                d.text((x + 8, y + 96), "mood: ear-confirm", fill="#99a")
            else:
                d.text((x + 8, y + 60), "(missing)", fill="gray")
            d.text((x + 4, y + 2), r["id"][:38], fill="black")
            d.text((x + 4, y + 16), f"{r['dur'] + 's ' if r['dur'] else ''}{r['size']}  used:{r['used_in'] or '-'}", fill="gray")
        img.save(out / f"{kind}.jpg", quality=84)
        print(out / f"{kind}.jpg", n, "assets")


def ls(a, root):
    for r in load(root):
        if a.kind and r["kind"] != a.kind:
            continue
        print(f"{r['kind']:9s} {r['id']:28s} {r['dur']:>6s} {r['size']:>10s}  [{r['tags']}]  {r['desc']}  used:{r['used_in'] or '-'}")


def find(a, root):
    terms = [word.casefold() for word in a.terms]
    results = source_index.search(root, load(root), terms, unused=a.unused, all_moments=a.all_moments)
    for line in islice(results, a.limit):
        print(line)


def index(a, root):
    """Write INDEX.md: a browsable text index grouped by kind (music first, with mood)."""
    rows = load(root)
    by = {}
    for r in rows:
        by.setdefault(r["kind"], []).append(r)
    order = ["music"] + [k for k in KINDS if k != "music"]
    out = ["# Library index", "",
           f"Root: `{root}`  ·  {len(rows)} assets  ·  generated by `python tools/library.py index`",
           "",
           "Browse the curated picks in `_sheets/`. The full archive is indexed in [sources.csv](sources.csv).",
           "Run `python tools/library.py scan` after ingest. Search with `python tools/library.py find <词>`.",
           "Every spoken line (incl. cut material) is indexed separately: `speech.md` / `python tools/speech_index.py search <词>`.",
           ""]
    for kind in order:
        items = by.get(kind)
        if not items:
            continue
        out.append(f"## {kind}  ({len(items)})")
        out.append("")
        if kind == "music":
            out.append("| id | dur | flag | mood (ear-confirm) | used |")
            out.append("|---|---|---|---|---|")
            for r in items:
                tags = [t for t in r["tags"].split(",") if t and t not in ("music", "bgm")]
                flag = "instrumental" if "instrumental" in tags else ("vocal" if "vocal" in tags else "?")
                mood = ", ".join(t for t in tags if t not in ("instrumental", "vocal", "wordless")) or "-"
                out.append(f"| {r['id']} | {r['dur']}s | {flag} | {mood} | {r['used_in'] or '-'} |")
        else:
            out.append("| id | dims | dur | tags | used | desc |")
            out.append("|---|---|---|---|---|---|")
            for r in items:
                desc = r["desc"].replace("|", "/")
                out.append(f"| {r['id']} | {r['size'] or '-'} | {r['dur'] + 's' if r['dur'] else '-'} | {r['tags']} | {r['used_in'] or '-'} | {desc} |")
        out.append("")
    (root / "INDEX.md").write_text("\n".join(out), encoding="utf-8")
    print(root / "INDEX.md", f"({len(rows)} assets)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    p.add_argument("file"); p.add_argument("--kind", required=True); p.add_argument("--id", required=True)
    p.add_argument("--tags", default=""); p.add_argument("--desc", default=""); p.add_argument("--source", default="")
    p.add_argument("--used", default="", help="video(s) that already used it, e.g. demo")
    p.add_argument("--ref", action="store_true"); p.add_argument("--start", type=float, default=0.0); p.add_argument("--end", type=float, default=0.0)
    p = sub.add_parser("used"); p.add_argument("id"); p.add_argument("video")
    sub.add_parser("sheet")
    sub.add_parser("index")
    p = sub.add_parser("list"); p.add_argument("--kind", default="")
    scan = sub.add_parser("scan", help="index paths, metadata and speech in place")
    scan.add_argument("--visual", action=argparse.BooleanOptionalAction, default=CFG["visual_index"],
                      help="also label frames with local CLIP weights")
    p = sub.add_parser("tag", help="correct source-level visual tags or description")
    p.add_argument("id"); p.add_argument("--tags"); p.add_argument("--desc")
    p = sub.add_parser("find"); p.add_argument("terms", nargs="+")
    p.add_argument("--unused", action="store_true", help="exclude files with recorded usage")
    p.add_argument("--all-moments", action="store_true", help="show every matching range per file")
    p.add_argument("--limit", type=int, help="maximum number of results")
    a = ap.parse_args()
    root = Path(a.root)
    if a.cmd == "scan":
        return source_index.build(root, use_visual=a.visual)
    if a.cmd == "tag":
        if a.tags is None and a.desc is None:
            ap.error("tag requires --tags or --desc")
        return source_index.annotate(root, a.id, tags=a.tags, desc=a.desc)
    if a.cmd == "find":
        if a.limit is not None and a.limit < 0:
            ap.error("--limit must be nonnegative")
        return find(a, root)
    root.mkdir(parents=True, exist_ok=True)
    for k in KINDS + ["_inbox"]:
        (root / k).mkdir(exist_ok=True)
    {"add": add, "used": used, "sheet": sheet, "index": index, "list": ls}[a.cmd](a, root)


if __name__ == "__main__":
    main()
