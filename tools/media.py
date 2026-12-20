"""Shared helpers for the video tools: clip geometry, frame grabbing, loudness and voice detection.

Stacked OBS recordings are typically 1920x2160: the computer monitor in the upper 1080p half,
the camera in the lower half. regions() names the halves "screen" and "cam"; any other size has
one region, "full".

Voice detection (voice_mask) is what decides where speech starts and stops, for cutting and for
the pause audit. It works on the loudness curve, 5 ms per frame:
  core   frames within CORE dB of the clip's loud end (95th percentile): certainly voice
  reach  each core run is extended while the level stays above the low threshold, but by at most
         EXT_ON before it (weak consonants: s, sh, f, h) and EXT_OFF after it (the decay)
Everything else is not voice: room noise, hiss, and breaths, which are quiet but far above the
noise floor and used to be kept as if they were speech.
"""
import json, re, subprocess
from pathlib import Path
import numpy as np

if __package__:
    from .runtime import suite
    from .settings import CFG
else:
    from runtime import suite
    from settings import CFG

FFMPEG, FFPROBE, _ = suite()
VIDEO_EXT = (".mkv", ".mp4", ".mov", ".webm", ".m4v")
HOP = 0.005                     # loudness frame, seconds
CORE, LOW = 20.0, 33.0          # dB under the loud end: certainly voice / lowest level voice can reach
EXT_ON, EXT_OFF = 0.14, 0.10    # how far a core run may reach back / forward, seconds


def clips_in(folder):
    """Recordings directly in a folder (not in b\\ or _work\\), in name order."""
    return sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT)


def probe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:stream_side_data=rotation:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore")
    j = json.loads(r.stdout or "{}")
    st = (j.get("streams") or [{}])[0]
    w, h = int(st.get("width", 0)), int(st.get("height", 0))
    rotation = next((v["rotation"] for v in st.get("side_data_list", []) if "rotation" in v), 0)
    if rotation % 180:
        w, h = h, w
    return {"w": w, "h": h,
            "dur": float(j.get("format", {}).get("duration", 0) or 0)}


def regions(w, h):
    """Named source rectangles (x, y, w, h). A stacked OBS recording has screen, cam and full."""
    if CFG["stacked_obs"] and w and w * 9 == h * 8:  # two 16:9 pictures stacked
        return {"screen": (0, 0, w, h // 2), "cam": (0, h // 2, w, h // 2), "full": (0, 0, w, h)}
    return {"full": (0, 0, w, h)}


def grab(path, t, region=None, width=None):
    """One frame at time t as JPEG bytes, optionally cropped to a region and scaled to a width."""
    vf = []
    if region:
        x, y, w, h = region
        vf.append(f"crop={w}:{h}:{x}:{y}")
    if width:
        vf.append(f"scale={width}:-2")
    cmd = [FFMPEG, "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", str(path), "-frames:v", "1"]
    if vf:
        cmd += ["-vf", ",".join(vf)]
    return subprocess.run(cmd + ["-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "3", "-"], capture_output=True).stdout


def samples(path, fps=2, w=96, h=108):
    """The whole clip as small grey pictures, fps per second. Returns (times, frames[n, h, w]).
    Used to find where the picture changes; decoding runs at roughly 15x real time."""
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-an", "-vf",
                          f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    n = len(raw) // (w * h)
    return np.arange(n) / fps, np.frombuffer(raw[:n * w * h], np.uint8).reshape(n, h, w)


def read_audio(path, sr=48000, ch=2):
    """First audio track as float32 [n, ch]. With OBS set to separate tracks, track 1 is the microphone."""
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-vn", "-map", "0:a:0", "-ac", str(ch),
                          "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, ch)


def envelope(mono, sr):
    """Loudness curve: RMS level in dB for every HOP."""
    n = int(HOP * sr)
    if len(mono) < n:
        return np.full(1, -120.0)
    rms = np.sqrt(np.add.reduceat(mono.astype(np.float64) ** 2, np.arange(0, len(mono), n)) / n + 1e-12)
    return 20 * np.log10(rms)


def runs(mask):
    """[(i0, i1)] index ranges where mask is True."""
    m = np.concatenate([[False], mask, [False]])
    d = np.flatnonzero(m[1:] != m[:-1])
    return list(zip(d[::2], d[1::2]))


def voice_mask(db):
    """(voice[bool per frame], levels). See the module docstring."""
    live = db[db > -100]  # some recorders write digital zeros in pauses; they say nothing about the room
    top = float(np.percentile(live, 95)) if len(live) else -20.0
    floor = float(np.percentile(live, 5)) if len(live) else -90.0
    hi = top - CORE
    lo = min(max(top - LOW, floor + 6), hi - 3)
    voice = np.zeros(len(db), bool)
    n_on, n_off = int(EXT_ON / HOP), int(EXT_OFF / HOP)
    for i0, i1 in runs(db >= hi):
        if i1 - i0 < 3:  # a click is not speech
            continue
        a = i0
        while a > 0 and i0 - a < n_on and db[a - 1] >= lo:
            a -= 1
        b = i1
        while b < len(db) and b - i1 < n_off and db[b] >= lo:
            b += 1
        voice[a:b] = True
    return voice, {"top": top, "hi": hi, "lo": lo, "floor": floor}


def room_tone(audio, db, voice, sr, win=0.4):
    """The quietest stretch of real room sound in a clip, to build pauses from. None if the clip has none
    (recorders that write digital silence), in which case a pause is plain silence."""
    n = int(win / HOP)
    ok = (~voice) & (db > -100)
    if len(db) <= n or ok.sum() < n:
        return None
    c = np.concatenate([[0], np.cumsum(ok)])
    whole = (c[n:] - c[:-n]) == n
    if not whole.any():
        return None
    s = np.concatenate([[0.0], np.cumsum(np.where(ok, db, 0.0))])
    mean = (s[n:] - s[:-n]) / n
    mean[~whole] = np.inf
    i = int(np.argmin(mean))
    return audio[int(i * HOP * sr):int((i + n) * HOP * sr)].copy()


def tone_fill(tone, nsamp, ch=2):
    """nsamp samples of room tone (played forward, backward, forward... so the loop has no step)."""
    if nsamp <= 0:
        return np.zeros((0, ch), np.float32)
    if tone is None or not len(tone):
        return np.zeros((nsamp, ch), np.float32)
    parts, k, have = [], 0, 0
    while have < nsamp:
        parts.append(tone if k % 2 == 0 else tone[::-1]); have += len(tone); k += 1
    return np.concatenate(parts)[:nsamp].astype(np.float32)


def pause_audit(voiced, total, frags, flag=0.25):
    """Measure the pauses of a cut. voiced: [(start, end)] stretches of voice in output time, taken
    from the voice masks of the source clips (a mask made from the mixed cut would misjudge clips
    recorded further from the microphone). frags: [{"id", "at", "dur", "text"}].
    Returns (summary dict, rows); each row is a stretch without voice of at least 0.05 s:
    {"id", "where", "at", "len"}, where is "after" (the break after fragment id) or "inside".
    Raw action ranges ("[...]" fragments) are left out."""
    gaps, t = [], 0.0
    for a, b in sorted(voiced):
        if a - t >= 0.05:
            gaps.append((t, a))
        t = max(t, b)
    if total - t >= 0.05:
        gaps.append((t, total))
    bounds = [(f["at"] + f["dur"], f) for f in frags[:-1]]
    rows, speech = [], sum(f["dur"] for f in frags if not f["text"].startswith("["))
    for a, b in gaps:
        f = next((f for end, f in bounds if a - 0.03 <= end <= b + 0.03), None)
        where = "after"
        if f is None:
            where, mid = "inside", (a + b) / 2
            f = next((f for f in frags if f["at"] <= mid < f["at"] + f["dur"]), None)
        if f is None or f["text"].startswith("["):
            continue
        nxt = next((g for g in frags if g["id"] == f["id"] + 1), None)
        if where == "after" and nxt and nxt["text"].startswith("["):
            continue  # the pause runs into a raw action range
        rows.append({"id": f["id"], "where": where, "at": round(a, 2), "len": round(b - a, 3), "text": f["text"]})
    lens = np.array([r["len"] for r in rows]) if rows else np.zeros(1)
    brk = np.array([r["len"] for r in rows if r["where"] == "after"] or [0.0])
    return ({"speech_s": round(speech, 1), "pause_s": round(float(lens.sum()), 1),
             "share": round(float(lens.sum()) / max(speech, 0.01), 3), "breaks": int((brk > 0).sum()),
             "break_median": round(float(np.median(brk)), 2), "flag": flag,
             "long": [r for r in rows if r["len"] >= flag]}, rows)


def audit_md(name, summary, rows):
    md = [f"# pauses in {name}", "",
          f"- stretches without voice (0.05 s and longer): {len(rows)}, {summary['pause_s']} s = "
          f"{summary['share'] * 100:.0f} % of the {summary['speech_s']} s of speech",
          f"- sentence breaks: {summary['breaks']}, median {summary['break_median']} s",
          f"- {summary['flag']} s and longer: {len(summary['long'])}", "",
          "| # | where | at | length | text |", "|---|---|---|---|---|"]
    md += [f"| #{r['id']} | {r['where']} | {r['at'] // 60:02.0f}:{r['at'] % 60:04.1f} | {r['len']:.2f} | {r['text'][:24]} |"
           for r in sorted(summary["long"], key=lambda r: -r["len"])]
    return "\n".join(md) + "\n"
