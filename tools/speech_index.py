"""Cross-project index of EVERY spoken line (A-roll), including the parts that were cut.

The video edit only keeps a fraction of what was said. The rest is not unusable — it is just
not in this video. This tool indexes every phrase from every project's words.txt so a later
flow session can re-mine cut material and past projects instead of starting from v1's picks.

    python tools\\speech_index.py build                 scan all projects -> _library/speech.csv + speech.md
    python tools\\speech_index.py search 开场          keyword -> matching lines (project/clip + used/cut, text only)
    python tools\\speech_index.py search 风景 --cut-only only lines NO video has used (the re-mine pool)
    python tools\\speech_index.py search 示例 --project demo
    python tools\\speech_index.py stats                 coverage summary

Output lives in the archive library: speech.csv (machine/search) and
speech.md (browse by project/clip). A phrase is tagged used_in with the project label(s) whose
edit kept it (segments resolved through typeset, both the text-only and the old ALIAS:pA-pB form);
everything else is cut material. Search output is plain text — no phrase ids, no times: the cut
session addresses speech by quoting it, and typeset resolves the timing.
"""
import argparse, csv, io, json, re, sys
from contextlib import redirect_stderr
from pathlib import Path

if __package__:
    from .settings import ARCHIVE as ROOT, PROJECTS as WORK, load_edit
else:
    from settings import ARCHIVE as ROOT, PROJECTS as WORK, load_edit
LIB = ROOT / "_library"
COLS = ["project", "clip", "pid", "start", "end", "text", "used_in"]
LINE = re.compile(r"^(p\d+)\s+([\d.]+)-\s*([\d.]+)\s*(?:\+[\d.]+s)?\s*\|\s*(.*)$")


def norm_project(name):
    return name


def project_dirs():
    out = []
    for d in sorted(ROOT.iterdir()):
        if not d.is_dir() or d.name.startswith("_") or d.name in ("b", "_work"):
            continue
        if list(d.glob("*.words.txt")):
            out.append(d)
    return out


def parse_words(path):
    rows = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        m = LINE.match(ln.strip())
        if m:
            pid, s, e, text = m.groups()
            rows.append((pid, float(s), float(e), text.strip()))
    return rows


def used_phrases(proj_name):
    """{(clip_stem, pid_int)} kept by any edit in this project. Segments are resolved through
    typeset (text-only or the old p-id form), so the tag follows what the cut actually says."""
    used = set()
    edits = WORK / proj_name / "edits"
    if not edits.exists():
        return used
    if __package__:
        from . import typeset
    else:
        import typeset
    for jf in edits.glob("*.json"):
        try:
            j = load_edit(jf)
        except (OSError, KeyError, ValueError):
            continue
        try:
            clips = {a: typeset.Clip(j["root"], f) for a, f in (j.get("clips") or {}).items()}
        except Exception:
            continue
        alias_to_stem = {a: Path(f).stem for a, f in (j.get("clips") or {}).items()}
        segs = []
        for seg in j.get("segments") or []:
            if isinstance(seg, str):
                segs.append(seg)
            elif isinstance(seg, dict) and seg.get("voice"):
                segs.append(seg["voice"])
        for s in segs:
            if s.lstrip().startswith(("#", "!")):
                continue
            try:
                with redirect_stderr(io.StringIO()):  # resolution notes are for the cut session, not the build
                    alias, p0, p1, _, _, _ = typeset.parse_seg(s, clips, j.get("break", 0.1))
            except SystemExit:
                continue
            stem = alias_to_stem.get(alias)
            if stem:
                for pid in range(p0, p1 + 1):
                    used.add((stem, pid))
    return used


def build():
    rows = []
    for proj in project_dirs():
        label = norm_project(proj.name)
        used = used_phrases(proj.name)
        for wf in sorted(proj.glob("*.words.txt")):
            stem = wf.name[:-len(".words.txt")]
            for pid, s, e, text in parse_words(wf):
                if not text:
                    continue
                u = label if (stem, int(pid[1:])) in used else ""
                rows.append({"project": label, "clip": stem, "pid": pid,
                             "start": f"{s:.2f}", "end": f"{e:.2f}", "text": text, "used_in": u})
    LIB.mkdir(parents=True, exist_ok=True)
    with (LIB / "speech.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)
    write_md(rows)
    n_used = sum(1 for r in rows if r["used_in"])
    print(f"indexed {len(rows)} phrases from {len(project_dirs())} projects; "
          f"{n_used} used, {len(rows) - n_used} cut (re-mineable)")
    print(LIB / "speech.csv")
    print(LIB / "speech.md")


def write_md(rows):
    by_proj = {}
    for r in rows:
        by_proj.setdefault(r["project"], {}).setdefault(r["clip"], []).append(r)
    out = ["# A-roll speech index — every spoken line, including cut material",
           "",
           "Generated by `tools/speech_index.py build`. Search: `python tools/speech_index.py search <词> [--cut-only]`.",
           "A line marked `used:<project>` was kept in that video's edit; unmarked lines are cut material available to re-mine.",
           ""]
    for proj in sorted(by_proj):
        clips = by_proj[proj]
        n = sum(len(v) for v in clips.values())
        out.append(f"## {proj}  ({len(clips)} clips, {n} phrases)")
        out.append("")
        for clip in sorted(clips):
            out.append(f"### {clip}")
            out.append("")
            for r in clips[clip]:
                tag = f"  `used:{r['used_in']}`" if r["used_in"] else ""
                out.append(f"- {r['text']}{tag}")
            out.append("")
    (LIB / "speech.md").write_text("\n".join(out), encoding="utf-8")


def load():
    p = LIB / "speech.csv"
    if not p.exists():
        sys.exit("no speech.csv — run `python tools/speech_index.py build` first")
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def search(a):
    rows = load()
    kw = a.keyword
    hits = [r for r in rows if kw in r["text"]]
    if a.project:
        hits = [r for r in hits if r["project"] == norm_project(a.project)]
    if a.cut_only:
        hits = [r for r in hits if not r["used_in"]]
    if not hits:
        print(f"no lines match {kw!r}" + (" (cut only)" if a.cut_only else ""))
        return
    for r in hits:
        state = f"used:{r['used_in']}" if r["used_in"] else "CUT"
        print(f"{r['project']}/{r['clip']} [{state}] {r['text']}")
    print(f"\n{len(hits)} lines" + (" (cut only)" if a.cut_only else ""))


def stats(a):
    rows = load()
    by = {}
    for r in rows:
        d = by.setdefault(r["project"], {"clips": set(), "n": 0, "used": 0})
        d["clips"].add(r["clip"])
        d["n"] += 1
        d["used"] += 1 if r["used_in"] else 0
    for proj in sorted(by):
        d = by[proj]
        print(f"{proj}: {len(d['clips'])} clips, {d['n']} phrases, {d['used']} used, {d['n'] - d['used']} cut")
    print(f"total: {len(rows)} phrases, {sum(1 for r in rows if r['used_in'])} used")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    p = sub.add_parser("search")
    p.add_argument("keyword")
    p.add_argument("--project", default="")
    p.add_argument("--cut-only", action="store_true")
    sub.add_parser("stats")
    a = ap.parse_args()
    {"build": lambda: build(), "search": lambda: search(a), "stats": lambda: stats(a)}[a.cmd]()


if __name__ == "__main__":
    main()
