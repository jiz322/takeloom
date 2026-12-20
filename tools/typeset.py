"""Movable-type renderer: build a cut from text fragments picked out of verbatim transcripts.

    python tools/typeset.py projects/<project>/edits/<video>.json [--plan] [--review] [--burn] [--split] [--aspect h|v|hv]

Edit file (JSON):
{
  "name": "main",
  "root": "<project>",      # optional in <project>/edits/, relative to configured archive
  "out": "_work/cuts",      # optional, relative to the media project
  "aspect": "hv",           # h = landscape, v = portrait, hv = both (default v)
  "clips": {"M": "monitor.mkv", "C": "camera.mkv"},
  "framing": {             # where the subject is, per clip ("*" = every clip); read it off the framing sheets
    "M": {"cam": {"cx": 0.46, "cy": 0.40, "z": 1.2}, "layout": "h=cam v=split"}
  },
  "subs_fix": {"爱诶": "AI"},   # ASR spelling -> subtitle spelling (English terms)
  "mutes": [{"f0": 150, "f1": 150}],  # silence the voice of these fragments (picture and subtitle timing stay)
  "break": 0.10,           # a sentence break written as a bare "/": seconds from voice to voice
  "max_pause": 0.12,       # pauses inside a kept fragment longer than this are squeezed to it
  "join_pause": 0.05,      # voice-to-voice gap between fragments of one sentence
  "segments": [
    "# beat 1: the question",           # beat header: --plan prints a subtotal, --split cuts a file per beat
    "! split screen.z=1.4 screen.cx=0.3",   # layout for everything that follows, until the next "!" line
    "M: 先看结果",                      # alias: exact text to keep — typeset finds it in the transcript
    "M: 再看|过程",   # several pieces joined, matched in order (may span phrases)
    "M: 我们换个角度 /",      # "/" = sentence break after this fragment; "/0.2" sets its length
    "M: 看这个示例 @in+0.03",            # move the in-point 30 ms later (verify found a leak); @out-0.02 likewise
    "C:2 再试一次",                       # a repeated line: the second occurrence (default is the first)
    "M:p26 看这个示例",                 # the old alias:phrase form still works (phrase ids from .words.txt)
    {"t": "C 12.30-20.10", "note": "action, keep everything", "layout": "cam z=1"},
    {"t": "M 385.0-397.0", "voice": "C: exact text", "note": "silent picture, dubbed voice"}
      # "voice" dubs phrases of another clip over the raw picture; the picture runs as long
      # as the voice, and subtitles come from the voice.
  ]
}
Pieces are matched as exact substrings of the clip's verbatim transcript, in the tightest span of
phrases that contains them in recording order, so the AI writes what it wants said rather than
counting characters or phrase numbers. Pieces that never appear in recording order are each found
separately and stitched in written order — written order is what the cut says. A repeated line
resolves to its earliest such span — quote enough text to single out the take you want. The tool
refuses to cut inside an English word.

Layouts. A stacked OBS recording is 1920x2160: "screen" is the upper half, "cam" the lower half.
  cam      the camera fills the frame (a 9:16 window of it for a vertical video)
  screen   the screen fills the frame
  split    v: the screen across the top (top=0.317 of the height, the whole 16:9 screen) and the camera below;
           h: the screen fills the frame with the camera inset in a corner (corner=br|bl|tr|tl)
  full     the whole source frame (the only layout for footage that is not a stacked recording)
A camera_* recording has no screen, so screen and split fall back to cam for it.
A "!" line reads: a layout name for both aspects or "h=... v=...", then windows such as
"cam.cx=0.4 cam.cy=0.45 cam.z=1.3" (centre as a fraction of the region, z = zoom, 1 = widest).
A bare "cx= cy= z=" applies to the layout's own region. Anything a "!" line leaves out comes from "framing".
In a vertical video the camera window is 608 px of the source scaled to 1080, so z above 1 gets soft.

Cutting. Every fragment edge is first placed between the ASR tokens, then trimmed to the voice
(media.voice_mask: breath and room noise do not count as voice), keeping "lead" 40 ms before it and
"tail" 60 ms after. Joins get a 6 ms fade. Pauses are measured from voice to voice: at a join the
two quiet margins are trimmed to the pause asked for, and only what is missing is added. What is
added is not silence: the source simply runs on for that long while it stays quiet, and the rest
is filled with the clip's own room tone, so the background never drops out. The picture runs on.

Outputs in out/ (with "_h" / "_v" after the name when the edit asks for both aspects):
  <name>.mp4           the cut
  <name>.srt           subtitles from the kept tokens, exact to the cut, spellings fixed by subs_fix
  <name>_review.mp4    --review: subtitles burned in with the fragment number, for feedback by "#id"
  <name>_sub.mp4       --burn: the deliverable, clean subtitles burned in
  <name>_beats\\        --split: one file per beat (from _sub.mp4 with --burn, else with an .srt each)
  <name>_text.md       what the cut says, fragment by fragment, with durations
  <name>_frags.json    the same for verify.py, compare_final.py and cutsheet.py
  <name>_pauses.md     every pause of the cut that is 0.25 s or longer; --plan prints the summary
--audio writes only <name>_a.wav, <name>_frags.json and <name>_pauses.md: all that verify.py needs.
"""
import argparse, hashlib, json, re, subprocess, sys, wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
from PIL import ImageFont

sys.path.insert(0, str(Path(__file__).parent))
import media  # noqa: E402
from media import FFMPEG, HOP  # noqa: E402

from runtime import video_args, font_file, font_family
from settings import CFG, FPS, CANVAS, load_edit
from words import join as join_words

SR = 48000
FAMILY = font_family()
SUB_STYLE = {"v": f"FontName={FAMILY},FontSize=14,Outline=2,MarginV=60",
             "h": f"FontName={FAMILY},FontSize=15,Outline=1.5,MarginV=12"}
SUB_FS = {"v": 14, "h": 15}      # FontSize of SUB_STYLE, for the per-line width fit below
SUB_OUTL = {"v": 2, "h": 1.5}    # Outline of SUB_STYLE, in the same units
SUB_CHARS = {"v": 16, "h": 26}  # longest subtitle line
LAYOUTS = ("cam", "screen", "split", "full")
MIN_HEAD, MIN_TAIL = 0.035, 0.02  # quiet kept before / after the voice at a join, at least. The head is
                                  # longer: aspirated onsets (t, q, k, c) start below the voice threshold


def frame(t):
    return round(t * FPS) / FPS


_SUB_FONT = None


def _sub_font():
    global _SUB_FONT
    if _SUB_FONT is None:
        _SUB_FONT = ImageFont.truetype(font_file(), 14)
    return _SUB_FONT


class Clip:
    def __init__(self, root, name):
        self.name, self.path = name, Path(root) / name
        wj = self.path.with_suffix(".words.json")
        w = json.loads(wj.read_text(encoding="utf-8")) if wj.exists() else {"tokens": [], "phrases": []}
        self.toks, self.phr = w["tokens"], w["phrases"]
        self._audio = self._regions = None

    @property
    def regions(self):
        if self._regions is None:
            p = media.probe(self.path)
            self._regions = media.regions(p["w"], p["h"])
            if self.name.lower().startswith("camera"):  # the camera scene records no screen
                self._regions.pop("screen", None)
        return self._regions

    @property
    def audio(self):
        if self._audio is None:
            a = media.read_audio(self.path, SR)
            self.db = media.envelope(a.mean(1), SR)
            self.voice, self.lv = media.voice_mask(self.db)
            # the ASR says a character is here, the loudness curve says there is sound: that is voice too.
            # This keeps weak syllables (了, 的 at the end of a sentence) that are too quiet to be "core".
            for t in self.toks:
                i0, i1 = int(t["s"] / HOP), int(t["e"] / HOP) + 1
                self.voice[i0:i1] |= self.db[i0:i1] >= self.lv["lo"]
            self.tone = media.room_tone(a, self.db, self.voice, SR)
            self._audio = a
        return self._audio

    def silent(self, t):
        i = int(t / HOP)
        return 0 <= i < len(self.db) and not self.voice[i]

    def valley(self, t, lo, hi):
        """Energy minimum in [t+lo, t+hi]."""
        i0, i1 = max(int((t + lo) / HOP), 0), min(int((t + hi) / HOP), len(self.db) - 1)
        return (i0 + int(np.argmin(self.db[i0:i1 + 1]))) * HOP if i1 > i0 else t

    def start_cut(self, tok):
        """Cut point before token tok: never reach back into the previous spoken token."""
        self.audio
        t = tok["s"]
        prev = self.toks[tok["i"] - 1]["e"] if tok["i"] > 0 else 0.0
        floor = max(prev, t - 0.15)
        # walk back from the onset to the first frame without voice, else take the valley
        k = 0
        while t - k * HOP >= floor:
            if self.silent(t - k * HOP):
                return max(t - k * HOP - 0.02, prev)
            k += 1
        return self.valley(floor, 0, max(t + 0.02 - floor, 0.01))

    def end_cut(self, tok):
        """Cut point after token tok: never run into the next spoken token."""
        self.audio
        t = tok["e"]
        nxt = self.toks[tok["i"] + 1]["s"] if tok["i"] + 1 < len(self.toks) else t + 1.0
        ceil = min(nxt, t + 0.20)
        k = 0
        while t + k * HOP <= ceil:
            if self.silent(t + k * HOP):
                return min(t + k * HOP + 0.03, nxt)
            k += 1
        return self.valley(t - 0.02, 0, max(ceil - t + 0.02, 0.01))

    def tighten(self, a, b, lead, tail):
        """Shrink [a,b] to the voice inside it: ASR token times often sit in the pause, not on the voice."""
        i0, i1 = int(a / HOP), int(b / HOP)
        idx = np.nonzero(self.voice[i0:i1])[0]
        if not len(idx):
            return a, b
        on, off = a + idx[0] * HOP, a + (idx[-1] + 1) * HOP
        return max(a, on - lead), min(b, off + tail)

    def squeeze(self, a, b, max_pause):
        """Split [a,b] into pieces with the inner stretches without voice shortened to max_pause."""
        i0, i1 = int(a / HOP), int(b / HOP)
        sil = ~self.voice[i0:i1]
        pieces, cur, k = [], a, 0
        while k < len(sil):
            if sil[k]:
                j = k
                while j < len(sil) and sil[j]:
                    j += 1
                s0, s1 = a + k * HOP, a + j * HOP
                if s1 - s0 > max_pause and k > 0 and j < len(sil):
                    keep = max_pause / 2
                    pieces.append((cur, s0 + keep)); cur = s1 - keep
                k = j
            else:
                k += 1
        pieces.append((cur, b))
        return pieces

    def pause_after(self, b, gap):
        """Audio for a pause of gap seconds after source time b, and whether the picture can run on.
        The source runs on while it stays quiet (below the low voice threshold); the rest is room tone."""
        n = int(round(gap * SR))
        on = b + gap <= len(self.audio) / SR - 0.02
        nat = 0
        if on:
            i0 = int(b / HOP)
            loud = np.nonzero(self.db[i0:i0 + int(gap / HOP) + 1] >= self.lv["lo"])[0]
            quiet = (loud[0] - 2 if len(loud) else int(gap / HOP) + 1) * HOP  # stop 10 ms before any sound
            nat = min(max(int(quiet * SR), 0), n)
        s = int(b * SR)
        return np.concatenate([self.audio[s:s + nat], media.tone_fill(self.tone, n - nat)]).astype(np.float32), on


def parse_seg(s, clips, brk):
    s = s.strip()
    pause, trim = None, {"in": 0.0, "out": 0.0}
    while True:  # trailing options, any order: / or /0.3 (pause after)  @in+0.03 @out-0.02 (nudge the cut points)
        m = re.search(r"\s(?:/([\d.]*)|@(in|out)([+-][\d.]+))\s*$", s)
        if not m:
            break
        if m.group(1) is not None:
            pause = float(m.group(1)) if m.group(1) else brk
        else:
            trim[m.group(2)] = float(m.group(3))
        s = s[:m.start()]
    m = re.match(r"(\w+):p(\d+)(?:-p(\d+))?\s+(.+)$", s)
    if m:
        alias, p0, p1, text = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2)), m.group(4)
        if alias not in clips:
            sys.exit(f"unknown clip alias {alias!r} in {s!r}")
        return alias, p0, p1, [x.strip() for x in text.split("|")], pause, trim
    m = re.match(r"(\w+):(?:(\d+)\s+|\s*)(.+)$", s)  # text-only: words, not phrase numbers; ":2 " = second occurrence
    if not m:
        sys.exit(f"bad segment: {s!r}")
    alias, nth, text = m.group(1), int(m.group(2) or 1), m.group(3)
    if alias not in clips:
        sys.exit(f"unknown clip alias {alias!r} in {s!r}")
    clip = clips[alias]
    if not clip.phr:
        sys.exit(f"{alias} has no transcript (run words.py first): {s!r}")
    pieces = [x.strip() for x in text.split("|")]
    if not all(pieces) or nth < 1:
        sys.exit(f"Invalid segment: {s!r}")
    p0, p1, _ = resolve_text(clip, pieces, repr(s), nth)
    return alias, p0, p1, pieces, pause, trim


def _locate(clip, p0, p1, pieces):
    """Token runs for pieces matched in order inside phrases p0..p1, or (None, reason)."""
    toks = clip.toks[clip.phr[p0]["i0"]:clip.phr[p1]["i1"] + 1]
    flat, owner = "", []
    for t in toks:
        token = t["c"].replace(" ", "")
        flat += token; owner += [t] * len(token)
    runs, pos = [], 0
    for piece in pieces:
        key = piece.replace(" ", "")
        if not key:
            return None, "empty fragment"
        hits = [m.start() for m in re.finditer(re.escape(key), flat[pos:])]
        if not hits:
            return None, f"{piece!r} not found in p{p0}-p{p1} after pos {pos}: {flat!r}"
        for hit in hits:
            st = pos + hit
            first, last = owner[st], owner[st + len(key) - 1]
            if ((st == 0 or owner[st - 1] is not first) and
                    (st + len(key) == len(owner) or owner[st + len(key)] is not last)):
                break
        else:
            return None, f"{piece!r} cuts through an indivisible token in {flat!r}"
        runs.append((first, last))
        pos = st + len(key)
    return runs, None


def locate(clip, p0, p1, pieces, where):
    """Map text pieces to token runs inside phrases p0..p1. In recording order if possible;
    otherwise each piece is found separately and stitched in written order (each piece is cut
    and joined separately anyway, so written order is what the cut says)."""
    runs, err = _locate(clip, p0, p1, pieces)
    if err and len(pieces) > 1:
        runs = []
        for piece in pieces:
            r, e = _locate(clip, p0, p1, [piece])
            if r is None:
                sys.exit(f"{where}: {e}")
            runs.append(r[0])
        print(f"  note {where}: pieces not in recording order, stitched in written order", file=sys.stderr)
        err = None
    if err:
        sys.exit(f"{where}: {err}")
    if len(pieces) == 1:
        flat = "".join(t["c"].replace(" ", "") for t in clip.toks[clip.phr[p0]["i0"]:clip.phr[p1]["i1"] + 1])
        n = flat.count(pieces[0].replace(" ", ""))
        if n > 1:
            print(f"  note {where}: {pieces[0]!r} occurs {n}x in p{p0}-p{p1}, using the first", file=sys.stderr)
    return runs


def _ph_of(clip, i):
    return next(k for k, ph in enumerate(clip.phr) if ph["i0"] <= i <= ph["i1"])


def resolve_text(clip, pieces, where, nth=1):
    """Text-only fragment: the tightest phrase window where all pieces match in order.
    A repeated line takes the earliest window of that size; nth picks a later occurrence.
    If the pieces never appear in recording order, each is found separately and the cut
    stitches them in written order."""
    key0 = pieces[0].replace(" ", "")
    wins = []
    for i, ph in enumerate(clip.phr):
        flat = "".join(t["c"].replace(" ", "") for t in clip.toks[ph["i0"]:ph["i1"] + 1])
        if key0 not in flat:
            continue
        for j in range(i, len(clip.phr)):
            runs, _ = _locate(clip, i, j, pieces)
            if runs is not None:
                wins.append((j - i, i, j, runs))
                break
    if not wins:
        if len(pieces) == 1:
            sys.exit(f"{where}: {pieces[0]!r} not found in {clip.name}")
        runs = []
        for piece in pieces:
            r, e = _locate(clip, 0, len(clip.phr) - 1, [piece])
            if r is None:
                sys.exit(f"{where}: {e}")
            runs.append(r[0])
        lo = min(r[0]["i"] for r in runs)
        hi = max(r[1]["i"] for r in runs)
        print(f"  note {where}: pieces not in recording order, stitched in written order", file=sys.stderr)
        return _ph_of(clip, lo), _ph_of(clip, hi), runs
    wins.sort(key=lambda w: (w[0], w[1]))  # tightest span first, then earliest
    if nth > len(wins):
        sys.exit(f"{where}: {pieces[0]!r} has {len(wins)} occurrences in {clip.name}, asked for #{nth}")
    _, i, j, runs = wins[nth - 1]
    if len(pieces) == 1 and len(wins) > 1:
        print(f"  note {where}: {pieces[0]!r} occurs {len(wins)}x in {clip.name}, using p{i}", file=sys.stderr)
    return i, j, runs


# ---- layouts -------------------------------------------------------------------------------

def parse_layout(s, where="layout"):
    """"split screen.z=1.4 cam.cx=0.4" or "h=screen v=split top=0.5" -> dict."""
    d = {"h": None, "v": None, "cam": {}, "screen": {}, "full": {}, "top": None, "corner": None}
    bare = {}
    for tok in (s or "").split():
        if "=" not in tok:
            d["h"] = d["v"] = tok
            continue
        k, v = tok.split("=", 1)
        if k in ("h", "v"):
            d[k] = v
        elif k == "corner":
            d[k] = v
        elif k == "top":
            d[k] = float(v)
        elif "." in k and k.split(".")[0] in ("cam", "screen", "full") and k.split(".")[1] in ("cx", "cy", "z"):
            d[k.split(".")[0]][k.split(".")[1]] = float(v)
        elif k in ("cx", "cy", "z"):
            bare[k] = float(v)
        else:
            sys.exit(f"{where}: cannot read {tok!r}")
    for a in ("h", "v"):
        if d[a] and d[a] not in LAYOUTS:
            sys.exit(f"{where}: unknown layout {d[a]!r} (use {', '.join(LAYOUTS)})")
    if bare:
        name = d["h"] or d["v"]
        d[name if name in ("cam", "screen", "full") else "cam"].update(bare)
    return d


def resolve(clip, alias, directive, framing, asp):
    """The layout of one fragment for one aspect: (name, windows, top, corner)."""
    base = {}
    for key in ("*", alias):
        for k, v in (framing.get(key) or {}).items():
            base[k] = {**base.get(k, {}), **v} if isinstance(v, dict) else v
    bl = parse_layout(base.get("layout", ""), f"framing[{alias}]")
    d = directive or parse_layout("")
    name = d[asp] or bl[asp] or ("cam" if "cam" in clip.regions else "full")
    if name != "full" and "cam" not in clip.regions:
        name = "full"  # not a stacked recording: it has no halves
    elif name in ("screen", "split") and "screen" not in clip.regions:
        name = "cam"   # a camera_* recording has no screen to show
    win = {r: {**bl[r], **(base.get(r) or {}), **d[r]} for r in ("cam", "screen", "full")}
    return name, win, d["top"] or bl["top"], d["corner"] or bl["corner"] or "br"


def fill(region, win, dw, dh):
    """Crop a window of the output's shape out of a source region and scale it to dw x dh."""
    rx, ry, rw, rh = region
    asp = dw / dh
    ww, wh = (rh * asp, rh) if rw / rh > asp else (rw, rw / asp)
    z = max(win.get("z", 1.0), 1.0)
    ww, wh = int(ww / z) // 2 * 2, int(wh / z) // 2 * 2
    x = int(min(max(rx + win.get("cx", 0.5) * rw - ww / 2, rx), rx + rw - ww))
    y = int(min(max(ry + win.get("cy", 0.5) * rh - wh / 2, ry), ry + rh - wh))
    return f"crop={ww}:{wh}:{x}:{y},scale={dw}:{dh}:flags=lanczos"


def layout_filter(clip, lay, asp):
    name, win, top, corner = lay
    W, H = CANVAS[asp]
    R = clip.regions
    if name != "split":
        return fill(R[name], win[name], W, H)
    if asp == "v":  # the screen across the top, the camera below
        th = int(H * (top or 0.3167)) // 2 * 2
        return (f"split=2[s0][s1];[s0]{fill(R['screen'], win['screen'], W, th)}[p0];"
                f"[s1]{fill(R['cam'], win['cam'], W, H - th)}[p1];[p0][p1]vstack")
    iw, ih, m = (round(W * n / 3840) * 2 for n in (540, 404, 24))  # the screen full frame, the camera inset in a corner
    x = m if corner in ("bl", "tl") else W - iw - m
    y = m if corner in ("tl", "tr") else H - ih - m
    return (f"split=2[s0][s1];[s0]{fill(R['screen'], win['screen'], W, H)}[p0];"
            f"[s1]{fill(R['cam'], win['cam'], iw, ih)}[p1];[p0][p1]overlay={x}:{y}")


# ---- build ---------------------------------------------------------------------------------

def build(edit, review=False, plan=False, split=False, burn_subs=False, aspects=None, audio_only=False):
    root = edit["root"]
    out = Path(edit.get("out") or Path(root) / "_work" / "cuts"); out.mkdir(parents=True, exist_ok=True)
    name = edit["name"]
    own = [a for a in edit.get("aspect", "v") if a in CANVAS]
    aspects = [a for a in (aspects or own) if a in CANVAS]
    if not aspects or not set(aspects) <= set(own):
        sys.exit("Select only aspects included in the edit (h, v or hv)")
    clips = {k: Clip(root, v) for k, v in edit["clips"].items()}
    max_pause = edit.get("max_pause", 0.12)
    join_pause = edit.get("join_pause", 0.05)
    brk = edit.get("break", 0.10)
    lead, tail = edit.get("lead", 0.04), edit.get("tail", 0.06)
    min_head, min_tail = edit.get("min_head", MIN_HEAD), edit.get("min_tail", MIN_TAIL)
    pause_scale = edit.get("pause_scale", 1.0)
    mutes = edit.get("mutes", [])  # fragment-id ranges whose voice is replaced by silence in the cut
    framing = edit.get("framing", {})

    frags = []  # each: clip, alias, pieces [(a,b)], text, toks, pause, lay (directive)
    nudges = edit.get("nudges", {})
    beats, directive = [], None
    for n, seg in enumerate(edit["segments"]):
        where = f"segment {n}"
        if isinstance(seg, str) and seg.lstrip().startswith("#"):
            beats.append((len(frags), seg.strip().lstrip("#").strip()))  # beat header, for --plan subtotals
            continue
        if isinstance(seg, str) and seg.lstrip().startswith("!"):
            directive = parse_layout(seg.strip().lstrip("!"), where)
            continue
        if isinstance(seg, dict) and "t" in seg:
            alias, rng = seg["t"].split()
            a, b = map(float, rng.split("-"))
            c = clips[alias]; c.audio
            fr = dict(clip=c, alias=alias, pieces=[(a, b)], text=f"[{seg.get('note', 'action')}]", toks=[], raw=True,
                      fixed=(False, False), pause=seg.get("pause", 0.0), src=f"{alias} {a:.1f}-{b:.1f}",
                      lay=parse_layout(seg["layout"], where) if seg.get("layout") else directive)
            if seg.get("voice"):
                va, vp0, vp1, vtexts, vpause, _ = parse_seg(seg["voice"], clips, brk)
                vc = clips[va]; vc.audio
                runs = locate(vc, vp0, vp1, vtexts, where + " voice")
                first, last = runs[0][0], runs[-1][1]
                a2, b2 = vc.tighten(vc.start_cut(first), vc.end_cut(last), lead, tail)
                fr["aclip"], fr["apieces"] = vc, vc.squeeze(a2, b2, max_pause)
                kept = vc.toks[first["i"]:last["i"] + 1]
                fr["toks"], fr["text"] = kept, join_words(kept)
                fr["pieces"] = [(a, a + sum(y - x for x, y in fr["apieces"]))]
                fr["pause"] = seg.get("pause", vpause if vpause is not None else 0.0)
                fr["src"] += f" voice {va}:p{vp0}-p{vp1}"
            frags.append(fr)
            continue
        alias, p0, p1, texts, pause, trim = parse_seg(seg, clips, brk)
        c = clips[alias]
        runs = locate(c, p0, p1, texts, where)
        for k, (first, last) in enumerate(runs):
            key = f"{alias}:p{p0}:{texts[k]}"  # nudges written by autofix.py are keyed like this
            nd = nudges.get(key, {})
            a, b = c.tighten(c.start_cut(first), c.end_cut(last), lead, tail)
            n_in = (trim["in"] if k == 0 else 0) + nd.get("in", 0)
            n_out = (trim["out"] if k == len(runs) - 1 else 0) + nd.get("out", 0)
            a, b = a + n_in, b + n_out
            kept = c.toks[first["i"]:last["i"] + 1]
            frags.append(dict(clip=c, alias=alias, pieces=c.squeeze(a, b, max_pause), text=join_words(kept),
                              toks=kept, raw=False, fixed=(bool(n_in), bool(n_out)),  # a nudged edge is not trimmed again
                              pause=(pause * pause_scale if pause is not None and k == len(runs) - 1 else join_pause),
                              src=f"{alias}:p{p0}{'-p%d' % p1 if p1 != p0 else ''} {first['s']:.2f}-{last['e']:.2f}",
                              key=key, pre=c.toks[first["i"] - 1]["c"] if first["i"] else "",
                              post=c.toks[last["i"] + 1]["c"] if last["i"] + 1 < len(c.toks) else "", lay=directive))
    if not frags:
        sys.exit("Edit has no fragments")
    for f in frags:  # every layout is checked here, so --plan catches a bad "!" line
        f["lays"] = {a: resolve(f["clip"], f["alias"], f["lay"], framing, a) for a in set(aspects) | set(own)}

    # Pauses are voice to voice: "/0.1" means 0.1 s between the end of one voice and the start of the next.
    # Each fragment still carries quiet margins (lead, tail). Where the two margins at a join are longer
    # than the pause asked for, they are trimmed (never under MIN_HEAD / MIN_TAIL); where shorter, the rest is added.
    def margins(f):
        c, (a0, b0), (a1, b1) = f.get("aclip", f["clip"]), f.get("apieces", f["pieces"])[0], f.get("apieces", f["pieces"])[-1]
        h = np.nonzero(c.voice[int(a0 / HOP):int(b0 / HOP)])[0]
        t = np.nonzero(c.voice[int(a1 / HOP):int(b1 / HOP)])[0]
        return (max(h[0] * HOP, 0.0) if len(h) else 0.0,
                max(b1 - (int(a1 / HOP) + t[-1] + 1) * HOP, 0.0) if len(t) else 0.0)
    for f in frags:
        f["head"], f["tailq"] = (0.0, 0.0) if f["raw"] and not f.get("apieces") else margins(f)
    for k, f in enumerate(frags):
        nxt = frags[k + 1] if k + 1 < len(frags) else None
        f["gap"] = f["pause"]
        if (f["raw"] and not f.get("apieces")) or nxt is None or (nxt["raw"] and not nxt.get("apieces")):
            continue
        tq, hd = f["tailq"], nxt["head"]
        if tq + hd <= f["pause"]:
            f["gap"] = f["pause"] - tq - hd
            continue
        f["gap"], scale = 0.0, f["pause"] / (tq + hd)
        nt = tq if f["fixed"][1] else max(tq * scale, min(min_tail, tq))
        nh = hd if nxt["fixed"][0] else max(hd * scale, min(min_head, hd))
        fp, np_ = f.get("apieces", f["pieces"]), nxt.get("apieces", nxt["pieces"])
        (a, b), (a2, b2) = fp[-1], np_[0]
        fp[-1], np_[0] = (a, b - (tq - nt)), (a2 + (hd - nh), b2)
        for g, p in ((f, fp), (nxt, np_)):  # a dub's picture length follows its voice pieces
            if "apieces" in g:
                g["pieces"] = [(g["pieces"][0][0], g["pieces"][0][0] + sum(y - x for x, y in p))]

    # assemble audio + per-fragment frame ranges on the output frame grid
    fade = int(0.006 * SR)

    def faded(seg):
        seg = seg.copy()
        ramp = np.linspace(0, 1, min(fade, len(seg) // 2))[:, None]
        seg[:len(ramp)] *= ramp; seg[len(seg) - len(ramp):] *= ramp[::-1]
        return seg

    audio, timeline, srt, t_out, keys = [], [], [], 0.0, []
    vjobs, voiced = [], []  # voiced: stretches of voice in output time, for the pause audit
    for idx, f in enumerate(frags, 1):
        c, start_out = f["clip"], t_out
        ranges, placed = [], []  # placed: (a, b, output start) per piece
        ranges = [(frame(a), frame(b)) for a, b in f["pieces"] if frame(b) > frame(a)]
        if not ranges:
            sys.exit(f"Fragment #{idx} is shorter than one frame. Adjust the cut or raise fps.")
        ac = f.get("aclip", c)
        muted = any(m["f0"] <= idx <= m["f1"] for m in mutes)
        for a, b in f.get("apieces", f["pieces"]):
            a, b = frame(a), frame(b)
            if b <= a:
                continue
            if muted:
                audio.append(np.zeros((int(round((b - a) * SR)), 2), dtype=np.float32))
            else:
                audio.append(faded(ac.audio[int(a * SR):int(b * SR)]))
                i0 = int(a / HOP)
                voiced += [(t_out + max(i0 + r0, a / HOP) * HOP - a, t_out + min((i0 + r1) * HOP, b) - a)
                           for r0, r1 in media.runs(ac.voice[i0:int(b / HOP) + 1])]
            placed.append((a, b, t_out))
            t_out += b - a
        # map every kept token to output time. ASR starts often sit before the voice-trimmed cut,
        # so a token goes to the first piece it has not ended before, clamped into that piece.
        for t in f["toks"]:
            if not placed:
                break
            a, b, o = next((p for p in placed if t["s"] < p[1]), placed[-1])
            s = o + min(max(t["s"] - a, 0), b - a)
            srt.append((s, max(o + min(max(t["e"] - a, 0), b - a), s + 0.05), t["c"], idx, t.get("p", "")))
        gap = frame(f["gap"])
        if gap > 0 and placed:
            # a dub's placed pieces are in voice-clip time; the pause-after picture runs on in
            # picture time (for raw fragments without voice the two coincide)
            b = frame(f["pieces"][-1][1]) if f["raw"] else placed[-1][1]
            seg, runs_on = c.pause_after(b, gap)
            audio.append(faded(seg))
            ranges.append((b, b + gap) if runs_on else ("hold", gap))
            t_out += gap
        vjobs.append((c, ranges, idx, f["lays"]))
        timeline.append((idx, start_out, t_out - start_out, f["src"], f["text"]))
        keys.append((f.get("key"), f.get("pre", ""), f.get("post", ""), f["lays"][(aspects or own)[0]][0]))

    pcm = np.clip(np.concatenate(audio), -1, 1)
    fr_json = [{"id": i, "at": round(s, 3), "dur": round(d, 3), "src": src, "text": txt, "key": k, "pre": pr, "post": po,
                "lay": lay} for (i, s, d, src, txt), (k, pr, po, lay) in zip(timeline, keys)]
    summary, rows = media.pause_audit(voiced, t_out, fr_json)
    longest = ", ".join(f"#{r['id']} {r['len']:.2f}" for r in sorted(summary["long"], key=lambda r: -r["len"])[:12])
    pause_line = (f"pauses: {summary['share'] * 100:.0f} % of speech, sentence breaks median {summary['break_median']} s, "
                  f"{len(summary['long'])} of {summary['flag']} s or longer" + (f" ({longest})" if longest else ""))

    if plan:
        starts = {k: title for k, title in beats}
        bounds = [k for k, _ in beats] + [len(timeline)]
        for i, st, d, src, txt in timeline:
            if i - 1 in starts:
                nxt = min(b for b in bounds if b > i - 1)
                tot = sum(x[2] for x in timeline[i - 1:nxt])
                print(f"=== {starts[i - 1]}  [{tot:.1f} s]")
            print(f"#{i:<4d}{st // 60:02.0f}:{st % 60:04.1f} {d:4.1f}s  {txt}")
        print(f"plan: {t_out:.1f} s ({t_out / 60:.1f} min), {len(frags)} fragments")
        print(pause_line)
        return

    wav_path = out / f"{name}_a.wav"
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((pcm * 32767).astype(np.int16).tobytes())
    if audio_only:  # enough for verify.py: the sound of the cut and what each fragment should say
        (out / f"{name}_frags.json").write_text(json.dumps(fr_json, ensure_ascii=False, indent=0), encoding="utf-8")
        (out / f"{name}_pauses.md").write_text(media.audit_md(name, summary, rows), encoding="utf-8")
        print(f"wrote {wav_path} ({t_out:.1f} s, {len(frags)} fragments)")
        print(pause_line)
        return

    def ts(x):
        ms = int(round(x * 1000)); return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    def nchar(l):
        return len("".join(x[2] for x in l))

    fixes = edit.get("subs_fix", {})  # ASR spelling -> display spelling, e.g. {"爱诶": "AI"}

    def show(l, tag=False):
        # tokens arrive already rewritten by apply_fixes; re-applying fixes here would double
        # any replacement whose value contains its key (e.g. a prefix supplement)
        s = join_words({"c": x[2]} for x in l if x[2])
        return (f"#{l[0][3]} " + s) if tag else s

    def apply_fixes(l):
        # rewrite token texts so a fix spanning several tokens survives line splitting:
        # the replacement lands whole in the first matched token, never across a break
        if not fixes:
            return l
        texts = [x[2] for x in l]
        for k, v in fixes.items():
            if not k:
                sys.exit("subs_fix cannot contain an empty match")
            start = 0
            while True:
                s = "".join(texts)
                p = s.find(k, start)
                if p < 0:
                    break
                q = p + len(k)
                offs, acc = [], 0
                for t in texts:
                    offs.append((acc, acc + len(t))); acc += len(t)
                i = next(idx for idx, (a, b) in enumerate(offs) if a <= p < b)
                j = next(idx for idx, (a, b) in enumerate(offs) if a < q <= b)
                if i == j:
                    texts[i] = texts[i][:p - offs[i][0]] + v + texts[i][q - offs[i][0]:]
                else:
                    texts[i] = texts[i][:p - offs[i][0]] + v
                    for m in range(i + 1, j):
                        texts[m] = ""
                    texts[j] = texts[j][q - offs[j][0]:]
                start = p + len(v)
        out = []
        for x, t in zip(l, texts):
            y = list(x); y[2] = t; out.append(y)
        return out

    segdir = out / f"{name}_vseg"; segdir.mkdir(exist_ok=True)
    for asp in aspects:
        stem = name if own == [asp] else f"{name}_{asp}"
        W, H = CANVAS[asp]

        # video: one ffmpeg per fragment, frames selected on the output frame grid
        def encode(job):
            c, ranges, idx, lays = job
            cut = [r for r in ranges if r[0] != "hold"]
            hold = sum(r[1] for r in ranges if r[0] == "hold")
            s0 = cut[0][0]
            sel = "+".join(f"between(n,{round((a - s0) * FPS)},{round((b - s0) * FPS) - 1})" for a, b in cut)
            vf = (f"fps={FPS},select='{sel}',setpts=N/{FPS}/TB,{layout_filter(c, lays[asp], asp)},setsar=1"
                  + (f",tpad=stop_mode=clone:stop_duration={hold:.4f}" if hold else ""))
            # cached by content: a re-render after nudges only re-encodes the fragments that changed
            stat = c.path.stat()
            key = f"{c.path}|{stat.st_size}|{stat.st_mtime_ns}|{s0:.4f}|{vf}|{video_args(20)}"
            dst = segdir / (hashlib.sha256(key.encode()).hexdigest()[:20] + ".mp4")
            if not dst.exists():
                tmp = dst.with_suffix(f".{idx}.tmp.mp4")
                # -t caps the decode: without it, select drops the tail but ffmpeg still decodes
                # the whole source to EOF before exiting (minutes of waste per fragment)
                dur = cut[-1][1] - s0 + 0.1
                r = subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{s0:.4f}", "-t", f"{dur:.4f}", "-i", str(c.path), "-an",
                                    "-vf", vf, *video_args(20),
                                    "-pix_fmt", "yuv420p", "-r", str(FPS), str(tmp)], capture_output=True, text=True)
                if r.returncode:
                    raise RuntimeError(f"ffmpeg failed on fragment {idx}: {r.stderr[-600:]}")
                tmp.replace(dst)
            return f"file '{dst.name}'"
        with ThreadPoolExecutor(CFG["workers"]) as pool:
            lst = list(pool.map(encode, vjobs))
        (segdir / f"list_{asp}.txt").write_text("\n".join(lst), encoding="utf-8")
        final = out / f"{stem}.mp4"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(segdir / f"list_{asp}.txt"),
                        "-i", str(wav_path), "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
                        "-shortest", str(final)], check=True)

        # subtitles: one line per fragment; a long fragment is split after ASR punctuation, else at its
        # longest pause (never fewer than 4 chars on a side), so lines break between words, not inside them
        def split_line(l):
            if nchar(l) <= SUB_CHARS[asp] or len(l) < 2:
                return [l]
            n, best = nchar(l), None
            for k in range(1, len(l)):
                left = nchar(l[:k])
                if min(left, n - left) < 4:
                    continue
                # after ASR punctuation first, then the longest pause, then nearest the middle
                score = (1.0 if l[k - 1][4] else 0) + (l[k][0] - l[k - 1][1]) - 0.002 * abs(left - n / 2)
                if best is None or score > best[0]:
                    best = (score, k)
            if best is None:
                return [l]
            return split_line(l[:best[1]]) + split_line(l[best[1]:])
        lines, cur = [], []
        for item in srt:
            if cur and item[3] != cur[-1][3]:
                lines += split_line(apply_fixes(cur)); cur = []
            cur.append(item)
        if cur:
            lines += split_line(apply_fixes(cur))

        def write_srt(path, tag):
            path.write_text("\n".join(f"{k}\n{ts(l[0][0])} --> {ts(max(l[-1][1], l[0][0] + 0.3))}\n{show(l, tag)}\n"
                                      for k, l in enumerate(lines, 1)), encoding="utf-8")
        srt_path = out / f"{stem}.srt"
        write_srt(srt_path, False)
        (out / f"{stem}_burn.ass").unlink(missing_ok=True)

        def line_fs(s):
            # a 16-char line is ~1120 px at the fixed style size: wider than the 1080 canvas.
            # Shrink only the overflowing lines; the rest keep the approved size.
            scale = H / 384.0  # libass PlayResY for SRT: FontSize 14 -> 70 px on 1920
            w = _sub_font().getlength(s) / 14.0 * SUB_FS[asp] * scale + 2 * SUB_OUTL[asp] * scale
            return int(SUB_FS[asp] * (W - 40) / w) if w > W - 40 else 0
        fits = [line_fs(show(l)) for l in lines]
        md = [f"# {stem}", "", f"Total {t_out:.1f} s, {len(frags)} fragments", "", "| # | at | dur | source | text |", "|---|---|---|---|---|"]
        md += [f"| {i} | {s // 60:02.0f}:{s % 60:04.1f} | {d:.1f} | {src} | {txt} |" for i, s, d, src, txt in timeline]
        (out / f"{stem}_text.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        for k, f in enumerate(frags):
            fr_json[k]["lay"] = f["lays"][asp][0]
        (out / f"{stem}_frags.json").write_text(json.dumps(fr_json, ensure_ascii=False, indent=0), encoding="utf-8")
        (out / f"{stem}_pauses.md").write_text(media.audit_md(stem, summary, rows), encoding="utf-8")
        print(f"wrote {final} ({t_out:.1f} s, {len(frags)} fragments)")

        def burn(srt_file, dst, cq):
            sub = srt_file.name
            subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(final), "-vf",
                            f"subtitles='{sub}':force_style='{SUB_STYLE[asp]}'",
                            *video_args(cq),
                            "-c:a", "copy", str(dst)], check=True, cwd=out)
            print(f"wrote {dst}")

        src = final
        if burn_subs:
            # the deliverable: clean subtitles burned in (not proofread by hand)
            src = out / f"{stem}_sub.mp4"
            burn_file = srt_path
            if any(fits):
                # ffmpeg ignores inline {\fs} tags in SRT, so burn from ASS: same events and style,
                # with the per-line size override written into the Dialogue text.
                ass_path = out / f"{stem}_burn.ass"
                subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(srt_path), "-c:s", "ass", str(ass_path)], check=True)
                txt = ass_path.read_text(encoding="utf-8-sig").splitlines()
                k = 0
                for i, ln in enumerate(txt):
                    if ln.startswith("Dialogue:"):
                        if fits[k]:
                            parts = ln.split(",", 9)
                            txt[i] = ",".join(parts[:9]) + ",{\\fs%d}" % fits[k] + parts[9]
                        k += 1
                assert k == len(lines), (k, len(lines))
                ass_path.write_text("\n".join(txt) + "\n", encoding="utf-8")
                burn_file = ass_path
                print(f"subtitle fit: {sum(1 for f in fits if f)} lines shrunk to fs {sorted(set(f for f in fits if f))}")
            if lines:
                burn(burn_file, src, 20)
            else:
                from shutil import copyfile
                copyfile(final, src)

        if split:
            # Instead of a timeline: one mp4 (+ srt) per beat for manual finishing.
            # Drop them on the timeline in order; each beat stays a separate, trimmable clip.
            bdir = out / f"{stem}_beats"; bdir.mkdir(exist_ok=True)
            marks = [(timeline[k][1] if k < len(timeline) else t_out, title) for k, title in beats]
            if not marks or marks[0][0] > 0:
                marks.insert(0, (0.0, "intro"))
            for n, (t0, title) in enumerate(marks):
                t1 = marks[n + 1][0] if n + 1 < len(marks) else t_out
                if t1 - t0 < 0.05:
                    continue
                bstem = f"{n:02d}_" + re.sub(r'[\\/:*?"<>|\s]+', "_", title)[:40]
                subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{t0:.3f}", "-to", f"{t1:.3f}", "-i", str(src),
                                *video_args(20),
                                "-c:a", "aac", "-b:a", "192k", str(bdir / f"{bstem}.mp4")], check=True)
                if burn_subs:
                    continue  # subtitles are already in the picture
                part = [l for l in lines if t0 - 0.01 <= l[0][0] < t1]
                (bdir / f"{bstem}.srt").write_text("\n".join(
                    f"{k}\n{ts(l[0][0] - t0)} --> {ts(min(max(l[-1][1], l[0][0] + 0.3), t1) - t0)}\n{show(l)}\n"
                    for k, l in enumerate(part, 1)), encoding="utf-8")
            print(f"wrote {bdir} ({len(list(bdir.glob('*.mp4')))} beats)")

        if review and lines:
            rsrt = out / f"{stem}_review.srt"  # same captions, prefixed with the fragment number
            write_srt(rsrt, True)
            rfits = [line_fs(show(l, True)) for l in lines]
            rfile = rsrt
            if any(rfits):
                # same per-line shrink as the _sub burn, or long lines run off the canvas in review
                rass = out / f"{stem}_review.ass"
                subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(rsrt), "-c:s", "ass", str(rass)], check=True)
                txt = rass.read_text(encoding="utf-8-sig").splitlines()
                k = 0
                for i, ln in enumerate(txt):
                    if ln.startswith("Dialogue:"):
                        if rfits[k]:
                            parts = ln.split(",", 9)
                            txt[i] = ",".join(parts[:9]) + ",{\\fs%d}" % rfits[k] + parts[9]
                        k += 1
                assert k == len(lines), (k, len(lines))
                rass.write_text("\n".join(txt) + "\n", encoding="utf-8")
                rfile = rass
            burn(rfile, out / f"{stem}_review.mp4", 24)
    print(pause_line)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("edit")
    ap.add_argument("--review", action="store_true")
    ap.add_argument("--plan", action="store_true", help="check every fragment, print the text, lengths and pauses, no render")
    ap.add_argument("--split", action="store_true", help="also write one mp4 (+ srt unless --burn) per beat (for manual finishing)")
    ap.add_argument("--burn", action="store_true", help="write <name>_sub.mp4 with the subtitles burned in; --split cuts beats from it")
    ap.add_argument("--audio", action="store_true", help="write only <name>_a.wav and <name>_frags.json (what verify.py needs), no picture")
    ap.add_argument("--aspect", default="", help="h, v or hv: render only these (default: the edit's \"aspect\")")
    a = ap.parse_args()
    build(load_edit(a.edit), a.review, a.plan, a.split, a.burn, list(a.aspect), a.audio)
