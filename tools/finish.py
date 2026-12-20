"""Agent-side finishing pass: B-roll, stickers, text cards, music and cover.

    python tools/finish.py <project>/edits/<name>.json --spec <spec.json> [--aspect h|v|hv] [--cover]

Bases are the CLEAN cuts from typeset (_work/cuts/<name>[_<aspect>].mp4); the subtitle layer
(_burn.ass / .srt, same style as typeset --burn) is applied LAST, above every overlay, so spoken
lines stay readable over full-mode cutaways. Timing anchors come from the fragment sheets
(_work/cuts/<name>[_<aspect>]_frags.json), so every overlay is placed by fragment id (f0..f1
inclusive), never by hand-typed seconds.

Spec (json):
  hard_cuts: true     optional, switch video inserts directly on the output fps fragment boundaries
                      so adjoining cutaways do not fade through the underlying camera
  music: {file, offset_db, fade_in, fade_out}   target mean relative to speech (default -16 dB)
          measured after looping, trimming and fades (default 1.2/2.2 s, 0 disables them)
  overlays: [ {kind, asset, f0, f1, mode, h:{x,y,w}, v:{x,y,w}, caption, cap:{h:..,v:..}, trim, style} ]
    kind   image | video | text | emoji | voice
    mode   pip (default, sized card) | full (cutaway over the voice; blur-padded when aspects differ)
    x,y    center of the overlay as fractions of the frame; w = width fraction
    text   style label (orange bar, white text) | big (yellow punchline on dark); w = card width
    caption  extra label card placed by cap (same position syntax), same span
    trim   [start, end] seconds into a video asset
    speed  playback rate after trimming (0.5 for half-speed replay, default 1)
    crop   [w, h, x, y] pixels cut from the asset before scaling (e.g. screen recordings whose
           top half is a telemetry terminal: keep only the camera region)
    voice  asset = wav spoken line; burned subtitle (style sub) + 「AI旁白」 chip over f0..f1,
           wav mixed at the span start (lead seconds in), music sidechain-ducked under it.
           text = the spoken line; chip/cap position overridable; h/v default to subtitle band.
  cover: {frame_t, image, image_box, big, title}   PIL composite at the configured resolution

This tool only composites, it never sources new footage.
"""
import argparse, json, math, re, subprocess, sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

TOOLS = Path(__file__).parent
sys.path.insert(0, str(TOOLS))
from media import FFMPEG  # noqa: E402
from typeset import SUB_STYLE  # noqa: E402  (same subtitle style as the typeset --burn deliverable)

from media import FFPROBE
from settings import load_edit, FPS, CANVAS
from runtime import video_args, font_file

FONT_B = font_file("bold_")
FONT_E = font_file("emoji_")
ORANGE = (255, 122, 26, 255)
YELLOW = (255, 216, 77, 255)
DARK = (15, 15, 18, 215)
FADE = 0.18


def run(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(map(str, cmd))[:300]}\n{r.stderr[-2000:]}")
    return r


def equiv(text):
    return sum(1.0 if ord(c) > 0x2E80 else 0.55 for c in text)


def rounded(im, rad):
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.size[0] - 1, im.size[1] - 1], rad, fill=255)
    out = im.convert("RGBA")
    out.putalpha(ImageChops.multiply(out.getchannel("A"), mask))
    return out


def text_card(text, w_px, style):
    eq = equiv(text)
    if style == "big":
        fs = int(w_px / (eq + 0.6))
        font = ImageFont.truetype(FONT_B, fs)
        tw = font.getlength(text)
        pad = int(fs * 0.35)
        cw, ch = int(tw + 2 * pad), int(fs * 1.75)
        im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, cw - 1, ch - 1], int(fs * 0.3), fill=DARK)
        d.text((pad, ch / 2), text, font=font, fill=YELLOW, anchor="lm",
               stroke_width=max(2, int(fs * 0.05)), stroke_fill=(0, 0, 0, 255))
        return im
    fs = int(w_px / (eq + 1.0))
    font = ImageFont.truetype(FONT_B, fs)
    tw = font.getlength(text)
    bar = int(fs * 0.22)
    pad = int(fs * 0.4)
    cw, ch = int(tw + bar + 2 * pad), int(fs * 1.8)
    im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, cw - 1, ch - 1], int(fs * 0.3), fill=DARK)
    d.rounded_rectangle([pad // 2, int(fs * 0.3), pad // 2 + bar, ch - int(fs * 0.3)], bar // 2, fill=ORANGE)
    d.text((pad + bar, ch / 2), text, font=font, fill=(255, 255, 255, 255), anchor="lm")
    return im


def emoji_png(ch, w_px):
    font = ImageFont.truetype(FONT_E, w_px)
    im = Image.new("RGBA", (w_px * 2, w_px * 2), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((w_px // 2, w_px // 2), ch, font=font, embedded_color=True)
    return im.crop(im.getbbox())


def prep_asset(kind, asset, w_px, style, work, mode="pip", W=0, H=0):
    """Return a RGBA png path for image/text/emoji overlays."""
    if kind == "image" and mode == "full":
        im = Image.open(asset).convert("RGBA")
        bg = im.copy()
        sa, ta = bg.width / bg.height, W / H
        if sa > ta:
            nw = int(bg.height * ta)
            bg = bg.crop(((bg.width - nw) // 2, 0, (bg.width + nw) // 2, bg.height))
        else:
            nh = int(bg.width / ta)
            bg = bg.crop((0, (bg.height - nh) // 2, bg.width, (bg.height + nh) // 2))
        bg = bg.resize((W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(24))
        fg = im.copy()
        fg.thumbnail((W, H), Image.LANCZOS)
        bg.alpha_composite(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
        p = work / f"ov_{abs(hash((kind, str(asset), W, H, 'full'))) % 10**10}.png"
        bg.save(p)
        return p, (W, H)
    if kind == "voice":
        fs = round(H * (0.052 if W > H else 0.048))
        font = ImageFont.truetype(FONT_B, fs)
        maxw = int(W * 0.92)
        lines, cur = [], ""
        for ch in asset:
            if cur and font.getlength(cur + ch) > maxw:
                lines.append(cur); cur = ch
            else:
                cur += ch
        lines.append(cur)
        lh = int(fs * 1.35)
        im = Image.new("RGBA", (W, lh * len(lines)), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for i, ln in enumerate(lines):
            d.text((W / 2, lh * i + lh / 2), ln, font=font, fill=(255, 255, 255, 255), anchor="mm",
                   stroke_width=max(3, fs // 14), stroke_fill=(0, 0, 0, 255))
        p = work / f"ov_{abs(hash((kind, asset, W, H))) % 10**10}.png"
        im.save(p)
        return p, im.size
    if kind == "text":
        im = text_card(asset, w_px, style or "label")
    elif kind == "emoji":
        im = emoji_png(asset, w_px)
    else:
        im = Image.open(asset).convert("RGBA")
        im = im.resize((w_px, max(1, round(im.height * w_px / im.width))), Image.LANCZOS)
        im = rounded(im, max(6, int(w_px * 0.035)))
    p = work / f"ov_{abs(hash((kind, str(asset), w_px, style))) % 10**10}.png"
    im.save(p)
    return p, im.size


def prep_video(asset, trim, t0, t1, mode, w_px, W, H, work, crop=None, speed=1):
    """Pre-render a B-roll insert at frame size (full) or card size (pip), silent, output fps."""
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError("Video playback speed must be positive")
    dur = (t1 - t0) * speed
    key = (str(asset), str(trim), mode, w_px, W, H, str(crop), speed, dur)
    out = work / f"bv_{abs(hash(key)) % 10**10}.mp4"
    a, b = (trim or [0, dur])
    pre = f"crop={crop[0]}:{crop[1]}:{crop[2]}:{crop[3]}," if crop else ""
    if speed != 1:
        pre += f"setpts=(PTS-STARTPTS)/{speed},fps={FPS},"
    if mode == "full":
        vf = (f"{pre}split=2[bg][fg];[bg]scale={W}:{H}:force_original_aspect_ratio=increase,"
              f"crop={W}:{H},boxblur=24:2[b];[fg]scale={W}:{H}:force_original_aspect_ratio=decrease[f];"
              f"[b][f]overlay=(W-w)/2:(H-h)/2")
    else:
        vf = f"{pre}scale={w_px}:-2"
    run([FFMPEG, "-v", "error", "-y", "-ss", str(a), "-t", str(min(b - a, dur)), "-i", str(asset),
         "-vf", vf, "-an", "-r", str(FPS), *video_args(18),
         "-pix_fmt", "yuv420p", str(out)])
    return out


def mean_db(inputs, audio="[0:a:0]anull"):
    r = run([FFMPEG, "-v", "info", *inputs, "-filter_complex", audio + ",volumedetect[level]",
             "-map", "[level]", "-f", "null", "-"])
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", r.stderr)
    if not m:
        raise ValueError(f"No measurable audio in {inputs[-1]}")
    return float(m.group(1))


def probe_dur(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                        "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return float(r.stdout.strip())


def music_bed(music, duration):
    """Use the same filter graph for measurement and mixing. Input 0 is the clean cut."""
    length = probe_dur(music["file"])
    if length <= 0:
        raise ValueError(f"Empty music track: {music['file']}")
    overlap = min(3.0, length / 2)
    copies = max(1, math.ceil((duration - overlap) / (length - overlap)))
    bed = "[1:a:0]"
    for k in range(2, copies + 1):
        bed += f"[{k}:a:0]acrossfade=d={overlap}:c1=tri:c2=tri[mx{k}];[mx{k}]"
    bed += f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS"
    fade_in = min(music.get("fade_in", 1.2), duration)
    fade_out = min(music.get("fade_out", 2.2), duration)
    if fade_in:
        bed += f",afade=t=in:d={fade_in}"
    if fade_out:
        bed += f",afade=t=out:st={duration - fade_out:.3f}:d={fade_out}"
    return ["-i", str(music["file"])] * copies, bed


def build_aspect(edit, spec, aspect, cuts, work):
    name = edit["name"]
    W, H = CANVAS[aspect]
    stem = name if edit.get("aspect", "v") == aspect else f"{name}_{aspect}"
    base = cuts / f"{stem}.mp4"
    subf = cuts / f"{stem}_burn.ass"
    if not subf.is_file():
        subf = cuts / f"{stem}.srt"
    if not subf.stat().st_size:
        subf = None
    frags = cuts / f"{stem}_frags.json"
    fr = json.loads(frags.read_text(encoding="utf-8"))
    T = fr[-1]["at"] + fr[-1]["dur"]

    def span(ov):
        if not (1 <= ov["f0"] <= ov["f1"] <= len(fr)):
            raise ValueError(f"Overlay must target existing fragments 1..{len(fr)}")
        return fr[ov["f0"] - 1]["at"], fr[ov["f1"] - 1]["at"] + fr[ov["f1"] - 1]["dur"]

    inputs, filters, chains = ["-i", str(base)], [], []
    music = spec.get("music")
    vm = mean_db(inputs) if music or any(o["kind"] == "voice" for o in spec["overlays"]) else 0.0
    if music:
        tracks, bed = music_bed(music, T)
        inputs += tracks
        gain = vm + music.get("offset_db", -16) - mean_db(inputs, bed)
        filters.append(f"{bed},volume={gain:.2f}dB[mu]")
    n = len(inputs) // 2  # each input is an -i, path pair so far
    prev = "[0:v]"
    rows = []
    voices = []
    for ov in spec["overlays"]:
        if ov["kind"] == "voice":
            t0, t1 = span(ov)
            vs = t0 + ov.get("lead", 0.3)
            ve = vs + probe_dur(ov["asset"])
            gain = vm - mean_db(["-i", str(ov["asset"])]) + ov.get("offset_db", 0)
            inputs += ["-i", str(ov["asset"])]
            ms = int(vs * 1000)
            filters.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,"
                           f"adelay={ms}|{ms},volume={gain:.2f}dB[vo{len(voices)}]")
            voices.append(f"[vo{len(voices)}]")
            n += 1
            sp = ov.get(aspect) or ({"x": 0.5, "y": 0.93, "w": 0.9} if aspect == "h"
                                    else {"x": 0.5, "y": 0.77, "w": 0.92})
            path, size = prep_asset("voice", ov["text"], int(sp["w"] * W), "sub", work, "pip", W, H)
            x = int(sp["x"] * W - size[0] / 2)
            y = int(sp["y"] * H - size[1] / 2)
            inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{ve - vs + 0.5:.3f}", "-i", str(path)]
            filters.append(f"[{n}:v]format=rgba,setpts=PTS-STARTPTS+{vs:.3f}/TB[ov{n}]")
            chains.append(f"{prev}[ov{n}]overlay=x={x}:y={y}:enable='between(t,{vs:.3f},{ve:.3f})'[v{n}]")
            prev = f"[v{n}]"; n += 1
            cp = (ov.get("cap") or {}).get(aspect) or ({"x": 0.07, "y": 0.06, "w": 0.11} if aspect == "h"
                                                       else {"x": 0.12, "y": 0.045, "w": 0.18})
            path, size = prep_asset("text", ov.get("chip", "AI旁白"), int(cp["w"] * W), "label", work)
            x = int(cp["x"] * W - size[0] / 2)
            y = int(cp["y"] * H - size[1] / 2)
            inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{ve - t0 + 0.5:.3f}", "-i", str(path)]
            filters.append(f"[{n}:v]format=rgba,setpts=PTS-STARTPTS+{t0:.3f}/TB,"
                           f"fade=t=in:st={t0:.3f}:d={FADE}:alpha=1,"
                           f"fade=t=out:st={ve - FADE:.3f}:d={FADE}:alpha=1[ov{n}]")
            chains.append(f"{prev}[ov{n}]overlay=x={x}:y={y}:enable='between(t,{t0:.3f},{ve:.3f})'[v{n}]")
            prev = f"[v{n}]"; n += 1
            rows.append((t0, ve, "voice", str(ov["asset"])[:40], aspect, x, y, size))
            continue
        pos = ov[aspect]
        t0, t1 = span(ov)
        w_px = int(pos["w"] * W)
        items = [(ov["kind"], ov["asset"], pos, ov.get("style"))]
        if ov.get("caption"):
            items.append(("text", ov["caption"], ov["cap"][aspect], "label"))
        mode = ov.get("mode", "pip")
        if isinstance(mode, dict):
            mode = mode[aspect]
        for idx, (kind, asset, p, style) in enumerate(items):
            wp = max(2, int(p["w"] * W) // 2 * 2)
            m = mode if idx == 0 else "pip"
            if kind == "video":
                path = prep_video(asset, ov.get("trim"), t0, t1, m, wp, W, H, work,
                                  ov.get("crop"), ov.get("speed", 1))
                size = None
            else:
                path, size = prep_asset(kind, asset, wp, style, work, m, W, H)
            if size is None:
                pr = subprocess.run([FFPROBE, "-v", "error", "-select_streams",
                                     "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0",
                                     str(path)], capture_output=True, text=True)
                size = tuple(int(x) for x in pr.stdout.strip().split(","))
            x = int(p["x"] * W - size[0] / 2)
            y = int(p["y"] * H - size[1] / 2)
            if m == "full":
                x = y = 0
            if kind == "video":
                inputs += ["-i", str(path)]
            else:
                inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{t1 - t0 + 0.5:.3f}", "-i", str(path)]
            if kind == "video" and spec.get("hard_cuts", False):
                first, stop = round(t0 * FPS), round(t1 * FPS)
                filters.append(f"[{n}:v]settb=expr=1/{FPS},setpts=PTS-STARTPTS+{first}[ov{n}]")
                # Chained overlays can have different local frame counters.
                # Half-frame boundaries keep the intervals disjoint on the master clock.
                enable = f"between(t,{(first - 0.5) / FPS:.8f},{(stop - 0.5) / FPS:.8f})"
            else:
                filters.append(f"[{n}:v]format=rgba,setpts=PTS-STARTPTS+{t0:.3f}/TB,"
                               f"fade=t=in:st={t0:.3f}:d={FADE}:alpha=1,"
                               f"fade=t=out:st={t1 - FADE:.3f}:d={FADE}:alpha=1[ov{n}]")
                enable = f"between(t,{t0:.3f},{t1:.3f})"
            chains.append(f"{prev}[ov{n}]overlay=x={x}:y={y}:enable='{enable}'[v{n}]")
            prev = f"[v{n}]"
            rows.append((t0, t1, kind, str(asset)[:40], aspect, x, y, size))
            n += 1
    filters += chains
    if subf:
        # subtitles go on LAST, above every cutaway/sticker/card, so the spoken line always reads
        sub = subf.name
        filters.append(f"{prev}subtitles='{sub}':force_style='{SUB_STYLE[aspect]}'[vsub]")
        prev = "[vsub]"
    if voices:
        if len(voices) > 1:
            filters.append("".join(voices) + f"amix=inputs={len(voices)}:normalize=0[vom]")
        else:
            filters.append(f"{voices[0]}anull[vom]")
        filters.append("[vom]asplit=2[vox][vomix]" if music else "[vom]anull[vomix]")
    if music:
        if voices:
            filters.append("[mu][vox]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[md]")
            filters.append("[0:a][md][vomix]amix=inputs=3:duration=first:normalize=0[aout]")
        else:
            filters.append("[0:a][mu]amix=inputs=2:duration=first:normalize=0[aout]")
        amap = ["-map", "[aout]"]
    elif voices:
        filters.append("[0:a][vomix]amix=inputs=2:duration=first:normalize=0[aout]")
        amap = ["-map", "[aout]"]
    else:
        amap = ["-map", "0:a"]
    if prev == "[0:v]":
        filters.append("[0:v]null[vout]")
        prev = "[vout]"
    out = cuts / f"{name}_{aspect}_final.mp4"
    cmd = [FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex", ";".join(filters), "-map", prev] + amap + [
        "-t", f"{T:.3f}",
        *video_args(19), "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    run(cmd, cwd=cuts)
    for r in sorted(rows):
        print(f"  {r[4]} {r[0]:7.2f}-{r[1]:7.2f} {r[2]:5s} {r[3]} at {r[5]},{r[6]} {r[7]}")
    print(f"wrote {out}")
    return out


def make_cover(edit, spec, cuts, project):
    c = spec["cover"]
    name = edit["name"]
    own = edit.get("aspect", "v")
    for aspect, (W, H) in CANVAS.items():
        if aspect not in own:
            continue  # this edit renders only some aspects
        clean = cuts / (f"{name}.mp4" if own == aspect else f"{name}_{aspect}.mp4")
        if not clean.exists():
            continue
        if c.get("frame_src"):
            clean = Path(c["frame_src"])  # optional external cover source (already at target aspect)
        frame = cuts / f"_cover_{aspect}.jpg"
        run([FFMPEG, "-v", "error", "-y", "-ss", str(c["frame_t"]), "-i", str(clean),
             "-frames:v", "1", str(frame)])
        im = Image.open(frame).convert("RGBA")
        if c.get("image") and aspect in c.get("image_box", {}):
            rb = Image.open(c["image"]).convert("RGBA")
            bx = c["image_box"][aspect]
            rw, rh = int(bx["w"] * W), int(bx["h"] * H)
            ta, sa = rw / rh, rb.width / rb.height
            if sa > ta:
                nw = int(rb.height * ta)
                rb = rb.crop(((rb.width - nw) // 2, 0, (rb.width + nw) // 2, rb.height))
            else:
                nh = int(rb.width / ta)
                y0 = int((rb.height - nh) * bx.get("cy", 0.5))
                rb = rb.crop((0, y0, rb.width, y0 + nh))
            rb = rb.resize((rw, rh), Image.LANCZOS)
            rb = rounded(rb, int(rw * 0.06))
            im.alpha_composite(rb, (int(bx["x"] * W - rw / 2), int(bx["y"] * H - rh / 2)))
        d = ImageDraw.Draw(im)
        grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd = ImageDraw.Draw(grad)
        gh = int(H * 0.30)
        for i in range(gh):
            gd.line([(0, H - 1 - i), (W, H - 1 - i)], fill=(0, 0, 0, int(170 * (1 - i / gh))))
        im.alpha_composite(grad)
        d = ImageDraw.Draw(im)
        fs = int(W * (0.088 if aspect == "h" else 0.115))
        font = ImageFont.truetype(FONT_B, fs)
        d.text((W / 2, H * (0.14 if aspect == "h" else 0.10)), c["big"], font=font, fill=YELLOW,
               anchor="mm", stroke_width=int(fs * 0.07), stroke_fill=(0, 0, 0, 255))
        fs2 = int(W * (0.033 if aspect == "h" else 0.048))
        d.text((W / 2, H * (0.90 if aspect == "h" else 0.93)), c["title"],
               font=ImageFont.truetype(FONT_B, fs2), fill=(255, 255, 255, 255), anchor="mm",
               stroke_width=int(fs2 * 0.08), stroke_fill=(0, 0, 0, 255))
        out = cuts / f"{name}_{aspect}_cover.png"
        im.convert("RGB").save(out)
        print(f"wrote {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("edit")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--aspect", default="")
    ap.add_argument("--cover", action="store_true", help="only build the covers")
    a = ap.parse_args()
    edit = load_edit(a.edit)
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    project = Path(edit["root"])
    cuts = edit["out"]
    spec.setdefault("overlays", [])
    for ov in spec["overlays"]:
        if ov["kind"] in ("video", "image", "voice"):
            ov["asset"] = str((project / ov["asset"]).resolve())
    if spec.get("music"):
        music = spec["music"]
        music["file"] = str((project / music["file"]).resolve())
    for field in ("image", "frame_src"):
        if spec.get("cover", {}).get(field):
            spec["cover"][field] = str((project / spec["cover"][field]).resolve())
    work = project / "_work" / "finish"
    work.mkdir(parents=True, exist_ok=True)
    aspects = list(a.aspect or edit.get("aspect", "v"))
    if not set(aspects) <= set(edit.get("aspect", "v")):
        ap.error("Requested aspect must be present in the edit")
    if a.cover:
        make_cover(edit, spec, cuts, project)
        return
    for asp in aspects:
        build_aspect(edit, spec, asp, cuts, work)
    if spec.get("cover"):
        make_cover(edit, spec, cuts, project)


if __name__ == "__main__":
    main()
