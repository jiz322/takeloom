"""Listen to a rendered cut and flag fragments whose cut points are wrong.

    python tools/verify.py <cut.mp4>

Re-transcribes the cut with the same verbatim ASR and aligns the whole heard text against the
whole intended text (from <name>_frags.json). The comparison is made on pinyin without tones,
so homophones the ASR writes differently (他/它, 炼/练) do not count, and on the whole text at
once, so drifting ASR timestamps cannot shift characters into the wrong fragment. English words
are skipped (the ASR spells them differently every time).

Differences are classified by where they sit:
  clip_start / clip_end   a fragment's first / last character is missing   -> cut point too late / early
  leak_start / leak_end   a character from the dropped neighbour is heard   -> cut point too early / late
  mid                     a difference inside a fragment (usually ASR noise; reported, not auto-fixed)
Writes <name>_verify.md (for people) and <name>_verify.json (for autofix.py).
Exits 2 if any edge problem is found.
"""
import difflib, json, os, re, subprocess, sys
from pathlib import Path

PUNCT = re.compile(r"[，。？！、,.?!；;：:\s]")
sys.path.insert(0, str(Path(__file__).parent))
from media import FFMPEG
from words import to_tokens, HOTWORDS, load_model  # noqa: E402
from pypinyin import lazy_pinyin  # noqa: E402

LATIN = re.compile(r"[A-Za-z0-9]")


def py(ch):
    return ch.lower() if LATIN.match(ch) else lazy_pinyin(ch)[0]


def chars(text):
    return [c for c in PUNCT.sub("", text)]


def main():
    src = Path(sys.argv[1])
    # <name>_a.wav (from typeset.py --audio) is verified as <name>
    mp4 = src.with_name(src.stem[:-2] + ".mp4") if src.suffix == ".wav" and src.stem.endswith("_a") else src
    frags = json.loads(mp4.with_name(mp4.stem + "_frags.json").read_text(encoding="utf-8"))
    wav = mp4.with_name(mp4.stem + "_verify16k.wav")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-ac", "1", "-ar", "16000", str(wav)], check=True)
    m = load_model()
    res = m.generate(input=str(wav), hotword=HOTWORDS, batch_size_s=300, sentence_timestamp=True)[0]
    wav.unlink(missing_ok=True)
    heard = "".join(t["c"] for t in to_tokens(res)) if res.get("text") else ""

    # intended text, one entry per character, remembering its fragment and position in it
    want, owner = [], []
    for k, f in enumerate(frags):
        if f["text"].startswith("["):  # raw action range: whatever is said there is unknown
            want.append("\u0000"); owner.append((k, 0, 1))
            continue
        cs = chars(f["text"])
        for j, ch in enumerate(cs):
            want.append(ch); owner.append((k, j, len(cs)))
    got = chars(heard)
    wp, gp = [py(c) for c in want], [py(c) for c in got]

    issues = {}  # frag index -> list of (kind, detail)

    def add(k, kind, detail):
        if not frags[k]["text"].startswith("["):
            issues.setdefault(k, []).append((kind, detail))

    sm = difflib.SequenceMatcher(None, wp, gp, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        w, g = "".join(want[i1:i2]), "".join(got[j1:j2])
        if (not w.strip("\u0000") or LATIN.search(w)) and (not g or LATIN.search(g) or not w.strip("\u0000")):
            continue  # English spelling noise, or text spoken inside a raw action range
        if op == "insert":
            # extra heard characters between want[i1-1] and want[i1]
            if i1 < len(owner) and owner[i1][1] == 0:  # at a fragment boundary
                k = owner[i1][0]
                prev = owner[i1 - 1][0] if i1 else None
                if prev is not None and frags[prev]["text"].startswith("["):
                    continue  # speech inside the raw action range before this fragment
                if py(g[-1]) == py(frags[k].get("pre", "")[-1:] or "\u0001"):
                    add(k, "leak_start", f"+{g}")
                elif prev is not None and py(g[0]) == py(frags[prev].get("post", "")[:1] or "\u0001"):
                    add(prev, "leak_end", f"+{g}")
                else:
                    add(k, "leak_start", f"+{g}")
            else:
                k = owner[min(i1, len(owner) - 1)][0]
                add(k, "mid", f"+{g}")
            continue
        # delete / replace over intended characters i1..i2, possibly spanning fragments
        by_frag = {}
        for i in range(i1, i2):
            by_frag.setdefault(owner[i][0], []).append(i)
        for k, idxs in by_frag.items():
            first_j, last_j, n = owner[idxs[0]][1], owner[idxs[-1]][1], owner[idxs[0]][2]
            part = "".join(want[i] for i in idxs)
            if first_j == 0 and last_j == n - 1 and n > 2:
                add(k, "mid", f"{part} -> {g or '(nothing)'}")
            elif first_j == 0:
                add(k, "clip_start" if op == "delete" else "leak_start", f"{part} -> {g or '(nothing)'}")
            elif last_j == n - 1:
                add(k, "clip_end" if op == "delete" else "leak_end", f"{part} -> {g or '(nothing)'}")
            else:
                add(k, "mid", f"{part} -> {g or '(nothing)'}")

    edge = {k: v for k, v in issues.items() if any(kind != "mid" for kind, _ in v)}
    total = sum(f["dur"] for f in frags)
    nchars = sum(len(chars(f["text"])) for f in frags if not f["text"].startswith("["))
    pm = mp4.with_name(mp4.stem + "_pauses.md")  # written by typeset.py from the source clips' voice masks
    pauses = [l[2:] for l in pm.read_text(encoding="utf-8").splitlines() if l.startswith("- ")] if pm.exists() else []
    md = [f"# verify {mp4.name}", "",
          f"- length {total:.1f} s, {len(frags)} fragments",
          f"- pace {nchars / total:.2f} chars/s",
          *[f"- pauses: {p}" for p in pauses],
          f"- cut problems: {len(edge)} fragments; inside-fragment differences (mostly ASR noise): "
          f"{len(issues) - len(edge)}", ""]
    rows = ["| # | problem | source | intended | detail |", "|---|---|---|---|---|"]
    for k in sorted(issues):
        f = frags[k]
        rows.append(f"| #{f['id']} | {', '.join(kind for kind, _ in issues[k])} | {f['src']} | {f['text']} | "
                    f"{'; '.join(d for _, d in issues[k])} |")
    md += rows + ["", "## Heard, whole cut", "", res.get("text", "")]
    mp4.with_name(mp4.stem + "_verify.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    mp4.with_name(mp4.stem + "_verify.json").write_text(json.dumps(
        [{"id": frags[k]["id"], "key": frags[k].get("key"), "kinds": sorted({kind for kind, _ in v if kind != "mid"}),
          "detail": [d for _, d in v]} for k, v in sorted(edge.items())], ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(md[:md.index("", 2)]))
    print("\n".join(r for r in rows[2:] if "mid" not in r.split("|")[2] or "_" in r.split("|")[2]))
    sys.exit(2 if edge else 0)


if __name__ == "__main__":
    main()
