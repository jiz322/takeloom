"""Verbatim, character-timed transcripts for movable-type editing.

    python tools/words.py <media-folder> [--device auto|cpu|cuda:0] [--only part-of-name]
    python tools/words.py <media-folder> --import-tokens take.mp4 tokens.json
    python tools/words.py <media-folder> --import-srt take.mp4 take.srt

For every recording (.mkv, .mp4, .mov) in the folder (not in b/ or _work/) writes next to it, from the
first audio track (the microphone, when OBS records separate tracks). Clips that already have a
.words.json are skipped (a missing .text.txt is still backfilled from it), so run it again after
every round of shooting:
    <name>.words.json   tokens [{"i", "c", "s", "e", "p"}] (c = char or English word, s/e seconds,
                        p = punctuation that follows), plus phrases — for the tools, not the cut session
    <name>.words.txt    one phrase per line with its id and time, split at pauses >= 0.25 s —
                        for speech_index.py and the tools, not the cut session
    <name>.text.txt     the sheet the cut session reads: one phrase per line, verbatim text only,
                        no ids, no times. Fillers and repeats are real.

Paraformer provides timestamps for Chinese speech. For other ASR engines, supply an
ordered array of {"c": "word", "s": start_seconds, "e": end_seconds, "p": ""} objects.
"""
import argparse, json, re, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import media  # noqa: E402
from media import FFMPEG  # noqa: E402

from settings import CFG, device

HOTWORDS = CFG["hotwords"]
PUNCT = "，。？！、,.?!；;：:"
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.'\-]*|[^\sA-Za-z0-9]")
PHRASE_GAP = 0.25


def tokenize(text):
    """Split ASR text into (token, trailing_punct) pairs aligned with Paraformer's timestamps."""
    out = []
    for t in TOKEN.findall(text):
        if t in PUNCT:
            if out:
                out[-1][1] += t
        else:
            out.append([t, ""])
    return out


def to_tokens(res):
    toks = []
    for sent in res.get("sentence_info") or [res]:
        pairs = tokenize(sent["text"])
        ts = sent["timestamp"]
        if pairs and not ts:
            raise ValueError("ASR returned text without timestamps")
        if len(pairs) != len(ts):
            # fall back: spread the sentence evenly (rare; flagged so the sheet shows it)
            print(f"  warn: {len(pairs)} tokens vs {len(ts)} stamps in: {sent['text'][:40]}", file=sys.stderr)
            a, b = ts[0][0], ts[-1][1]
            step = (b - a) / max(len(pairs), 1)
            ts = [[a + k * step, a + (k + 1) * step] for k in range(len(pairs))]
        for (c, p), (a, b) in zip(pairs, ts):
            toks.append({"i": len(toks), "c": c, "s": round(a / 1000, 3), "e": round(b / 1000, 3), "p": p})
    return toks


def phrases(toks):
    out, cur = [], []
    for t in toks:
        if cur and t["s"] - cur[-1]["e"] >= PHRASE_GAP:
            out.append(cur); cur = []
        cur.append(t)
    if cur:
        out.append(cur)
    return [{"id": k, "s": ph[0]["s"], "e": ph[-1]["e"], "i0": ph[0]["i"], "i1": ph[-1]["i"],
             "text": join(ph)} for k, ph in enumerate(out)]


def join(toks):
    s = ""
    for t in toks:
        if s and re.match(r"[A-Za-z0-9]", t["c"]) and re.match(r"[A-Za-z0-9]", s[-1]):
            s += " "
        s += t["c"]
    return s


def sheet(clip, toks, phs):
    lines = [f"# {clip}", f"# p<id> start-end | gap before | text (verbatim; fillers and repeats are real)", ""]
    prev = None
    for ph in phs:
        gap = "" if prev is None else f"+{ph['s'] - prev:.1f}s"
        lines.append(f"p{ph['id']:<3d} {ph['s']:7.2f}-{ph['e']:7.2f} {gap:>7s} | {ph['text']}")
        prev = ph["e"]
    return "\n".join(lines) + "\n"


def plain(phs):
    """The cut session's sheet: the recorded phrases, one per line, text only."""
    return "\n".join(ph["text"] for ph in phs) + "\n"


def load_model(preference=None):
    from funasr import AutoModel
    return AutoModel(model=CFG["asr_model"], vad_model=CFG["vad_model"],
                     punc_model=CFG["punctuation_model"], disable_update=True, device=device(preference))


def srt_tokens(path):
    """One indivisible token per subtitle. Do not infer word boundaries."""
    def seconds(stamp):
        h, m, s = stamp.replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    tokens = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        lines = block.strip().splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        if len(lines) < 2 or "-->" not in lines[0]:
            raise ValueError(f"Malformed SRT cue {len(tokens) + 1}")
        start, end = lines[0].split("-->")
        tokens.append(dict(c=" ".join(lines[1:]), s=seconds(start.strip()), e=seconds(end.split()[0])))
    return tokens


def write_transcript(clip, tokens):
    import math
    if not isinstance(tokens, list):
        raise ValueError("Expected an array of timed tokens")
    cleaned = []
    for i, token in enumerate(tokens):
        c, s, e = token["c"].strip(), float(token["s"]), float(token["e"])
        if not c or not (math.isfinite(e) and 0 <= s < e) or (i and s < cleaned[-1]["s"]):
            raise ValueError(f"Invalid token or unordered timestamp at token {i}")
        cleaned.append(dict(i=i, c=c, s=s, e=e, p=token.get("p", "")))
    phs = phrases(cleaned)
    data = {"clip": clip.name, "tokens": cleaned, "phrases": phs}
    clip.with_suffix(".words.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    clip.with_suffix(".words.txt").write_text(sheet(clip.name, cleaned, phs), encoding="utf-8")
    clip.with_suffix(".text.txt").write_text(plain(phs), encoding="utf-8")
    print(f"{clip.name}: {len(cleaned)} tokens, {len(phs)} phrases")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--device", help="auto, cpu or cuda:0")
    ap.add_argument("--only", default="", help="substring filter on clip names")
    ap.add_argument("--force", action="store_true")
    source = ap.add_mutually_exclusive_group()
    source.add_argument("--import-tokens", nargs=2, metavar=("CLIP", "JSON"))
    source.add_argument("--import-srt", nargs=2, metavar=("CLIP", "SRT"))
    a = ap.parse_args()
    root = a.folder
    clips = media.clips_in(root)
    if len({p.stem.casefold() for p in clips}) < len(clips):
        ap.error("Use unique basenames for recordings in the same folder")
    if a.import_tokens or a.import_srt:
        filename, src = a.import_tokens or a.import_srt
        clip = root / filename
        if clip not in clips:
            ap.error("CLIP must name a recording in the folder")
        if clip.with_suffix(".words.json").exists() and not a.force:
            ap.error("Transcript exists. Use --force to replace it.")
        tokens = srt_tokens(Path(src)) if a.import_srt else json.loads(Path(src).read_text(encoding="utf-8-sig"))
        write_transcript(clip, tokens)
        return
    todo = []
    for clip in clips:
        if a.only and a.only not in clip.name:
            continue
        out = clip.with_suffix(".words.json")
        if out.exists() and not a.force:
            if not all(clip.with_suffix(ext).exists() for ext in (".text.txt", ".words.txt")):
                write_transcript(clip, json.loads(out.read_text(encoding="utf-8"))["tokens"])
            continue
        todo.append(clip)
    if not todo:
        return
    try:
        model = load_model(a.device)
    except ImportError as exc:
        ap.error(f"Install requirements-asr.txt or import timed tokens. {exc}")
    wavdir = root / "_work" / "wav16k"
    wavdir.mkdir(parents=True, exist_ok=True)
    for clip in todo:
        wav = wavdir / (clip.stem + ".wav")
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(clip), "-vn", "-map", "0:a:0", "-ac", "1",
                        "-ar", "16000", str(wav)], check=True)
        res = model.generate(input=str(wav), hotword=HOTWORDS, batch_size_s=60, sentence_timestamp=True)[0]
        write_transcript(clip, to_tokens(res) if res.get("text") else [])


if __name__ == "__main__":
    main()
