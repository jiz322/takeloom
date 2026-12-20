"""Compare the human's final export with the AI cut it started from.

    python tools/compare_final.py <final.mp4> <cut.mp4> [--device cpu]

<ai_cut.mp4> is a typeset.py render with <name>_frags.json next to it. Both files are transcribed
with the same verbatim ASR and aligned character by character (toneless pinyin), which gives:

  1. per fragment: kept / trimmed / dropped by the human, and where it sits in the final
  2. words the final has that the AI cut did not (re-inserted or new material)
  3. pause changes at every join (final gap minus AI gap) and the overall pace
  4. where the picture differs from the AI cut (B-roll, stickers, punch-ins), by comparing
     small frames at matched times, with contact sheets of every covered stretch

Writes <root>/_work/final/<final>_vs_<cut>.md, .json and <final>_vs_<cut>_overlays/*.jpg.
Use --device cpu for a CPU-only comparison.
"""
import argparse, bisect, difflib, json, os, re, subprocess, sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parent))
from media import FFMPEG
from words import to_tokens, HOTWORDS, load_model  # noqa: E402
from pypinyin import lazy_pinyin  # noqa: E402

LATIN = re.compile(r"[A-Za-z0-9]")
W, H, FPS = 90, 160, 5  # comparison frames


def py(ch):
    return ch.lower() if LATIN.match(ch) else lazy_pinyin(ch)[0]


def transcribe(model, mp4, cache):
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    wav = cache.with_suffix(".wav")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(mp4), "-ac", "1", "-ar", "16000", str(wav)], check=True)
    res = model().generate(input=str(wav), hotword=HOTWORDS, batch_size_s=300, sentence_timestamp=True)[0]
    wav.unlink(missing_ok=True)
    toks = to_tokens(res) if res.get("text") else []
    cache.write_text(json.dumps(toks, ensure_ascii=False), encoding="utf-8")
    return toks


def frames(mp4, cache):
    """All frames at FPS, WxH gray, as uint8 array [n, H, W]."""
    if cache.exists():
        return np.load(cache)
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(mp4), "-vf", f"fps={FPS},scale={W}:{H},format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    arr = np.frombuffer(raw, np.uint8).reshape(-1, H, W)
    np.save(cache, arr)
    return arr


def grab(mp4, t, width=270):
    raw = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{t:.3f}", "-i", str(mp4), "-frames:v", "1",
                          "-vf", f"scale={width}:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                         capture_output=True).stdout
    from io import BytesIO
    return Image.open(BytesIO(raw)).convert("RGB") if raw else Image.new("RGB", (width, width * 16 // 9))


def fmt(t):
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("final")
    ap.add_argument("cut")
    ap.add_argument("--sub", default="", help="the burned-subtitle render the human actually imported (default <cut>_sub.mp4 if present)")
    ap.add_argument("--device", default=None)
    ap.add_argument("--thresh", type=float, default=18.0, help="mean abs gray difference above which the picture counts as replaced")
    a = ap.parse_args()
    final, cut = Path(a.final), Path(a.cut)
    frags = json.loads(cut.with_name(cut.stem + "_frags.json").read_text(encoding="utf-8"))
    root = cut.parent.parent.parent if cut.parent.name == "cuts" else final.parent
    out = root / "_work" / "final"
    out.mkdir(parents=True, exist_ok=True)
    tag = f"{final.stem}_vs_{cut.stem}"

    _m = []

    def model():
        if not _m:
            _m.append(load_model(a.device))
        return _m[0]

    ct = transcribe(model, cut, out / f"{cut.stem}.tokens.json")
    ft = transcribe(model, final, out / f"{final.stem}.tokens.json")

    # ---- 1. align cut tokens with final tokens
    sm = difflib.SequenceMatcher(None, [py(t["c"]) for t in ct], [py(t["c"]) for t in ft], autojunk=False)
    c2f = {}
    extra = []  # runs heard only in the final
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                c2f[i1 + k] = j1 + k
        elif op in ("insert", "replace") and j2 - j1 >= 3:
            extra.append((ft[j1]["s"], ft[j2 - 1]["e"], "".join(t["c"] for t in ft[j1:j2]),
                          "".join(t["c"] for t in ct[i1:i2])))

    # each cut token belongs to the fragment whose time range holds its midpoint
    starts = [f["at"] for f in frags]
    owner = [max(0, bisect.bisect_right(starts, (t["s"] + t["e"]) / 2) - 1) for t in ct]
    rows = []
    for k, f in enumerate(frags):
        idx = [i for i, o in enumerate(owner) if o == k]
        kept = [i for i in idx if i in c2f]
        action = f["text"].startswith("[")
        r = {"id": f["id"], "at": f["at"], "dur": f["dur"], "src": f["src"], "text": f["text"], "action": action,
             "n": len(idx), "kept": len(kept), "heard_kept": "".join(ct[i]["c"] for i in kept),
             "fs": ft[c2f[kept[0]]]["s"] if kept else None, "fe": ft[c2f[kept[-1]]]["e"] if kept else None,
             "cs": ct[kept[0]]["s"] if kept else None, "ce": ct[kept[-1]]["e"] if kept else None}
        ratio = len(kept) / len(idx) if idx else 0.0
        r["status"] = "kept" if ratio >= 0.8 else "trimmed" if ratio >= 0.3 else "dropped"
        rows.append(r)

    # action ranges carry little or no speech: judge them from the neighbours' positions in the final
    speech = [r for r in rows if not r["action"]]
    for k, r in enumerate(rows):
        if not r["action"]:
            continue
        prev = next((x for x in reversed(rows[:k]) if x["fe"] is not None and not x["action"]), None)
        nxt = next((x for x in rows[k + 1:] if x["fs"] is not None and not x["action"]), None)
        if prev and nxt:
            hole_cut = nxt["cs"] - prev["ce"]
            hole_fin = nxt["fs"] - prev["fe"]
            skipped = sum(x["dur"] for x in rows[rows.index(prev) + 1:rows.index(nxt)] if not x["action"])
            r["final_dur"] = round(max(0.0, hole_fin), 2)
            r["cut_hole"] = round(hole_cut - skipped, 2)
            r["status"] = ("kept" if hole_fin >= 0.8 * r["dur"] else "trimmed" if hole_fin >= 0.3 * r["dur"] else "dropped")
        else:
            r["status"] = "?"

    # ---- 2. pauses at joins between consecutive kept speech fragments
    joins = []
    keptrows = [r for r in rows if r["fs"] is not None and not r["action"]]
    for p, q in zip(keptrows, keptrows[1:]):
        if q["id"] - p["id"] == 1:
            joins.append((p["id"], q["id"], round(q["cs"] - p["ce"], 2), round(q["fs"] - p["fe"], 2)))
    # speed inside fragments (did the human change playback speed?)
    num = sum(r["fe"] - r["fs"] for r in keptrows if r["status"] == "kept")
    den = sum(r["ce"] - r["cs"] for r in keptrows if r["status"] == "kept")
    speed = den / num if num else 1.0

    # ---- 3. picture: compare frames at matched times
    subp = Path(a.sub) if a.sub else cut.with_name(cut.stem + "_sub.mp4")
    ref = subp if subp.exists() else cut
    fa = frames(final, out / f"{final.stem}.frames.npy").astype(np.int16)
    ca = frames(ref, out / f"{ref.stem}.frames.npy").astype(np.int16)
    anchors = sorted((ft[j]["s"], ct[i]["s"]) for i, j in c2f.items())
    at = [x[0] for x in anchors]
    cover = []  # (t_final, t_cut or None, diff)
    for n in range(len(fa)):
        t = n / FPS
        k = bisect.bisect_right(at, t)
        cands = []
        for q in (k - 1, k):
            if 0 <= q < len(anchors) and abs(anchors[q][0] - t) <= 12.0:
                cands.append(anchors[q][1] + (t - anchors[q][0]) * speed)
        best = None
        for tc in cands:
            m = int(round(tc * FPS))
            if 0 <= m < len(ca):
                # the bottom 22 % holds burned subtitles that B-roll may or may not cover: ignore it
                d = float(np.abs(fa[n, : int(H * 0.78)] - ca[m, : int(H * 0.78)]).mean())
                if best is None or d < best[1]:
                    best = (tc, d)
        cover.append((t, best[0] if best else None, best[1] if best else 255.0))
    replaced = [c[2] > a.thresh for c in cover]
    spans, s0 = [], None
    for n, flag in enumerate(replaced + [False]):
        if flag and s0 is None:
            s0 = n
        elif not flag and s0 is not None:
            if n - s0 >= 2:  # >= 0.4 s
                spans.append((s0 / FPS, n / FPS))
            s0 = None
    # merge spans separated by < 0.4 s
    merged = []
    for s, e in spans:
        if merged and s - merged[-1][1] < 0.4:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    covered = sum(e - s for s, e in merged)
    total_final = len(fa) / FPS

    def frag_at_final(t):
        best = None
        for r in rows:
            if r["fs"] is not None and r["fs"] - 0.3 <= t <= r["fe"] + 0.3:
                return r
            if r["fs"] is not None and (best is None or abs(r["fs"] - t) < abs(best["fs"] - t)):
                best = r
        return best

    odir = out / f"{tag}_overlays"
    odir.mkdir(exist_ok=True)
    for old in odir.glob("*.jpg"):
        old.unlink()
    span_rows = []
    for n, (s, e) in enumerate(merged):
        r0, r1 = frag_at_final(s + 0.1), frag_at_final(e - 0.1)
        said = "".join(t["c"] for t in ft if s - 0.1 <= t["s"] <= e)
        span_rows.append({"n": n, "s": round(s, 1), "e": round(e, 1), "from": r0["id"] if r0 else None,
                          "to": r1["id"] if r1 else None, "said": said})
        ts = [s + (e - s) * x for x in ((0.5,) if e - s < 1.5 else (0.15, 0.5, 0.85) if e - s < 6 else (0.1, 0.3, 0.5, 0.7, 0.9))]
        tiles = [grab(final, t) for t in ts]
        sheet = Image.new("RGB", (sum(i.width for i in tiles), tiles[0].height + 22), "black")
        x = 0
        d = ImageDraw.Draw(sheet)
        for t, im in zip(ts, tiles):
            sheet.paste(im, (x, 22)); d.text((x + 4, 4), fmt(t), fill="yellow"); x += im.width
        sheet.save(odir / f"{n:02d}_{s:05.1f}-{e:05.1f}.jpg", quality=82)

    # ---- report
    cut_total = sum(f["dur"] for f in frags)
    by = {s: [r for r in rows if r["status"] == s] for s in ("kept", "trimmed", "dropped", "?")}
    md = [f"# {final.name} vs {cut.name}", "",
          f"- AI cut {cut_total:.1f} s, {len(frags)} fragments -> final {total_final:.1f} s "
          f"({(1 - total_final / cut_total) * 100:.0f} % shorter)",
          f"- fragments: {len(by['kept'])} kept, {len(by['trimmed'])} trimmed, {len(by['dropped'])} dropped "
          f"({sum(r['dur'] for r in by['dropped']):.1f} s of the AI cut)",
          f"- playback speed inside kept fragments: x{speed:.3f}",
          f"- picture replaced or changed (B-roll, stickers, zooms): {covered:.1f} s = {covered / total_final * 100:.0f} % "
          f"of the final, in {len(merged)} stretches (contact sheets in `{odir.name}\\`)", ""]
    if joins:
        dg = [j[3] - j[2] for j in joins]
        md += [f"- joins between kept neighbours: {len(joins)}; pause change final minus AI: median "
               f"{np.median(dg):+.2f} s, tightened by > 0.1 s at {sum(x < -0.1 for x in dg)}, "
               f"loosened by > 0.1 s at {sum(x > 0.1 for x in dg)}", ""]
    md += ["## Dropped or trimmed by the human", "", "| # | AI at | dur | status | text | what survived |", "|---|---|---|---|---|---|"]
    for r in rows:
        if r["status"] in ("dropped", "trimmed"):
            extra_s = f"{r.get('final_dur', '')} s of {r['dur']:.1f}" if r["action"] else r["heard_kept"]
            md.append(f"| {r['id']} | {fmt(r['at'])} | {r['dur']:.1f} | {r['status']} | {r['text']} | {extra_s} |")
    md += ["", "## Heard in the final but not in the AI cut (3+ characters)", "", "| final at | final text | AI cut had |", "|---|---|---|"]
    for s, e, txt, was in extra:
        md.append(f"| {fmt(s)}-{fmt(e)} | {txt} | {was} |")
    md += ["", "## Pause changes over 0.15 s at joins the human kept", "", "| join | AI gap | final gap |", "|---|---|---|"]
    for p, q, gc, gf in joins:
        if abs(gf - gc) > 0.15:
            md.append(f"| #{p}→#{q} | {gc:.2f} | {gf:.2f} |")
    md += ["", "## Picture changed", "", "| # | final | len | fragments | said meanwhile |", "|---|---|---|---|---|"]
    for sr in span_rows:
        md.append(f"| {sr['n']} | {fmt(sr['s'])}-{fmt(sr['e'])} | {sr['e'] - sr['s']:.1f} | #{sr['from']}-#{sr['to']} | {sr['said']} |")
    md += ["", "## Every fragment", "", "| # | status | AI at | final at | text |", "|---|---|---|---|---|"]
    for r in rows:
        where = fmt(r["fs"]) if r["fs"] is not None else ""
        md.append(f"| {r['id']} | {r['status']} | {fmt(r['at'])} | {where} | {r['text']} |")
    (out / f"{tag}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (out / f"{tag}.json").write_text(json.dumps({"fragments": rows, "extra": extra, "joins": joins, "speed": speed,
                                                  "picture": span_rows, "cover": [[round(x, 2) if x is not None else None for x in c] for c in cover]},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(md[:8]))
    print(out / f"{tag}.md")


if __name__ == "__main__":
    main()
