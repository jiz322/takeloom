"""Archive discovery and incremental indexing for library.py."""
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile
import csv
import hashlib
import os
import re
import sys

if __package__:
    from .speech_index import parse_words
else:
    from speech_index import parse_words

VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".gif", ".avi", ".m4v"}
AUDIO = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg"}
IMAGE = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".tiff", ".tif"}
SKIP = {"_work", "_scratch", "_sheets", "_hud_out", ".git", "_source_cache", "_prev", "__pycache__"}
MEDIA = VIDEO | AUDIO | IMAGE


def archive_for(root):
    return root.parent if root.name.casefold() == "_library" else root


def walk(archive, onerror=None):
    for folder, dirs, files in os.walk(archive, onerror=onerror):
        dirs[:] = sorted(d for d in dirs if d.casefold() not in SKIP)
        for name in sorted(files):
            path = Path(folder) / name
            ext = path.suffix.lower()
            if ext not in MEDIA:
                continue
            yield path, "video" if ext in VIDEO else "audio" if ext in AUDIO else "image"


def fingerprint(path):
    stat = path.stat()
    return f"{stat.st_size}-{stat.st_mtime_ns}"


def prepare(root, extract=None):
    archive = archive_for(root)
    if not archive.is_dir():
        raise FileNotFoundError(archive)
    cache = root / "_source_cache"
    cache.mkdir(parents=True, exist_ok=True)
    errors = []
    inventory, jobs = [], []
    # Include the feed layout so a setting change does not reuse the wrong frame crops.
    if __package__:
        from .settings import CFG
    else:
        from settings import CFG
    for path, kind in walk(archive, errors.append):
        stamp = fingerprint(path)
        key = f"v2:{CFG['stacked_obs']}:{path.relative_to(archive).as_posix()}:{stamp}"
        dest = cache / (hashlib.sha256(key.encode()).hexdigest() + ".npz")
        inventory.append((path, kind, stamp, dest))
        if extract and kind != "audio" and not dest.exists():
            jobs.append((path, kind, dest))
    if errors:
        raise errors[0]
    print(f"{len(inventory)} files, {len(jobs)} new/changed visuals", flush=True)
    if extract:
        extract(jobs)
    return inventory


COLUMNS = ["id", "file", "kind", "role", "duration", "size", "view", "start", "end", "sample", "similarity",
           "tags", "desc", "speech", "stamp"]
NOTES = ["id", "file", "tags", "desc", "used_in"]


def rows(path):
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)


def write_csv(path, fields, records):
    # A failed build (or a CSV open in Excel) must not damage the last good index.
    temp = NamedTemporaryFile(dir=path.parent, delete=False, mode="w", newline="", encoding="utf-8-sig")
    tmp = Path(temp.name)
    try:
        with temp as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(records)
        if not path.exists() or path.read_bytes() != tmp.read_bytes():
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def role(rel):
    folders = {part.casefold() for part in rel.parts[:-1]}
    if folders & {"completed", "jianying", "jianying_output", "whole_video", "最终稿"}:
        return "export"
    if folders & {"labelled", "labelled_v"}:
        return "labelled"
    if "trimmed" in folders:
        return "trimmed"
    if "_library" in folders:
        return "library"
    if "b" in folders:
        return "broll"
    if "raw" in folders or rel.name.lower().startswith(("dji_", "monitor_", "camera_", "camo studio")):
        return "raw"
    return "source"


def seconds(t):
    return f"{t:.3f}".rstrip("0").rstrip(".") or "0"


def speech(path):
    words = path.with_suffix(".words.txt")
    subtitles = path.with_suffix(".srt")
    if words.exists():
        for _, start, end, text in parse_words(words):
            if text:
                yield dict(view="speech", start=seconds(start), end=seconds(end), speech=text)
    elif subtitles.exists():
        def timestamp(value):
            h, m, s = value.replace(",", ".").split(":")
            return seconds(3600 * int(h) + 60 * int(m) + float(s))
        for cue in re.split(r"\n\s*\n", subtitles.read_text(encoding="utf-8-sig", errors="replace")):
            match = re.search(r"(\d+:\d+:\d+[,.]\d+)\s*-->\s*(\d+:\d+:\d+[,.]\d+).*\n", cue)
            if match:
                yield dict(view="subtitle", start=timestamp(match[1]), end=timestamp(match[2]),
                           speech=" ".join(cue[match.end():].split()))


def moments(times, views, labels, duration):
    """Group nearby matching samples within the same feed. Edges are estimates."""
    grouped = defaultdict(list)
    for t, view, label in zip(times, views, labels):
        grouped[str(view)].append((float(t), label))
    for view, samples in grouped.items():
        pending = None
        for i, (t, (tags, desc, similarity)) in enumerate(samples):
            start = (samples[i - 1][0] + t) / 2 if i else 0
            end = (t + samples[i + 1][0]) / 2 if i + 1 < len(samples) else duration
            if pending and tags == pending["tags"] and end - float(pending["start"]) <= 15:
                pending["end"] = seconds(end)
                if similarity > pending["similarity"]:
                    pending.update(sample=seconds(t), similarity=similarity)
                continue
            if pending:
                yield pending
            pending = dict(view=view, tags=tags, desc=desc, similarity=similarity)
            if duration:
                pending.update(start=seconds(start), end=seconds(end), sample=seconds(t))
        if pending:
            yield pending


def audio_metadata(path):
    import json
    import subprocess
    if __package__:
        from .runtime import suite
    else:
        from runtime import suite
    r = subprocess.run([suite()[1], "-v", "error", "-show_format", "-of", "json", str(path)],
                       capture_output=True, check=False)
    info = json.loads(r.stdout).get("format", {})
    tags = info.get("tags", {})
    metadata = [tags.get("title") or path.stem] + [tags[k] for k in ("artist", "album", "genre") if tags.get(k)]
    labels = "audio,音频" + (",music,音乐" if path.parent.name.casefold() == "music" else "")
    return dict(view="audio", duration=seconds(float(info.get("duration") or 0)),
                tags=labels, desc=" / ".join(metadata))


def build(root, use_visual=False):
    import numpy as np
    if use_visual:
        if __package__:
            from . import source_visual as visual
        else:
            import source_visual as visual
    inventory = prepare(root, visual.extract if use_visual else None)
    archive = archive_for(root)
    vocab = None
    records, failures = [], []
    out = root / "sources.csv"
    audio = {(r["file"], r["stamp"]): r for r in rows(out) if r["view"] == "audio" and r["duration"]}
    for path, kind, stamp, dest in inventory:
        rel = path.relative_to(archive)
        uid = "src_" + hashlib.sha256(rel.as_posix().encode()).hexdigest()[:12]
        base = dict(id=uid, file=rel.as_posix(), kind=kind, role=role(rel), stamp=stamp)
        entries = []
        if kind == "audio":
            try:
                data = audio.get((base["file"], stamp)) or audio_metadata(path)
                base["duration"] = data["duration"]
                entries.append({field: data[field] for field in ("view", "tags", "desc")})
            except (OSError, ValueError) as exc:
                print(f"WARNING {path}: {exc}")
        elif not use_visual:
            entries.append(dict(view="path"))
        elif dest.exists():
            if vocab is None:
                vocab = visual.vocabulary(root / "_source_cache")
            with np.load(dest, allow_pickle=False) as data:
                w, h, duration = data["info"]
                base.update(size=f"{int(w)}x{int(h)}", duration=seconds(duration) if duration else "")
                labels = visual.classify(data["vectors"], vocab)
                entries.extend(moments(data["times"], data["views"], labels, duration))
        if not entries:
            failures.append(path)
            entries.append(dict(view="unreadable"))
        if kind != "image":
            for r in speech(path):
                if base.get("duration"):
                    r["end"] = seconds(min(float(r["end"]), float(base["duration"])))
                if float(r["end"]) > float(r["start"]):
                    entries.append(r)
        if fingerprint(path) != stamp:
            raise RuntimeError(f"File changed during scan. Run again when recording finishes: {path}")
        records.extend(dict(base, **r) for r in entries)
    write_csv(out, COLUMNS, records)
    print(f"{out}: {len(inventory)} sources, {len(records)} rows, {len(failures)} unreadable")
    if failures:
        sys.exit("Unreadable sources retained by path. Run scan again to retry.")


def notes(root):
    return {r["id"]: r for r in rows(root / "source_notes.csv")}


def annotate(root, uid, *, tags=None, desc=None, video=None):
    """Keep human decisions separate from all regenerated files."""
    match = next((r for r in rows(root / "sources.csv") if r["id"] == uid), None)
    if match is None:
        sys.exit(f"Unknown source {uid}. Run library.py scan and find first.")
    data = notes(root)
    entry = data.setdefault(uid, dict(id=uid, file=match["file"], tags="", desc="", used_in=""))
    if tags is not None:
        entry["tags"] = tags
    if desc is not None:
        entry["desc"] = desc
    if video and video not in entry["used_in"].split():
        entry["used_in"] = (entry["used_in"] + " " + video).strip()
    write_csv(root / "source_notes.csv", NOTES, data.values())
    print(f"{uid}  {entry['file']}  {entry['tags']}  {entry['desc']}  used:{entry['used_in'] or '-'}")


CATALOG_ZH = {
    "music": "音乐", "closeup": "特写", "logo": "标志", "street": "街道",
    "landscape": "风景", "screen": "屏幕", "presenter": "口播",
}


def search(root, catalog, terms, *, unused=False, all_moments=False):
    """One best match per source by default. Search live paths even before the first scan."""
    archive = archive_for(root)
    notes_by_id = notes(root)
    used = defaultdict(set)
    for row in catalog:
        used[root / row["file"]].update(row["used_in"].split())
        original = Path(row["source"])
        if original.is_absolute():
            used[original].update(row["used_in"].split())
    for note in notes_by_id.values():
        used[archive / note["file"]].update(note["used_in"].split())

    def score(*parts):
        text = " ".join(parts).casefold()
        return sum(word in text for word in terms)

    def span(r):
        return f" [{r['start']}..{r['end']}s]" if float(r["end"] or 0) else ""

    shown = set()
    for row in catalog:
        path = root / row["file"]
        if unused and used[path]:
            continue
        aliases = " ".join(CATALOG_ZH.get(tag.strip().casefold(), "") for tag in row["tags"].split(","))
        if score(aliases, *(row[k] for k in ("id", "kind", "file", "tags", "desc", "source"))):
            yield f"{row['id']}  {path}{span(row)}  {row['desc']}  used:{row['used_in'] or '-'}"
            shown.add(path)

    live = {path: fingerprint(path) for path, _ in walk(archive)}
    hits = []
    seen = set()
    for r in rows(root / "sources.csv"):
        path = archive / r["file"]
        if live.get(path) != r["stamp"] or (unused and used[path]):
            continue
        uid = r["id"]
        note = notes_by_id.get(uid, {})
        if uid not in seen:
            seen.add(uid)
            manual = score(note.get("tags", ""), note.get("desc", ""))
            general = score(uid, r["file"], str(Path(r["file"])), r["kind"], r["role"])
            if manual or general:
                hits.append((0 if manual else 4, -(manual or general), path, r,
                             "manual" if manual else "path", f"{note.get('tags', '')} {note.get('desc', '')}".strip()))
        view = r["view"]
        if view in ("speech", "subtitle"):
            rank, label, text = 3, view, r["speech"]
        elif note.get("tags") or note.get("desc"):
            # An explicit source correction supersedes the visual guesses only.
            continue
        else:
            rank = 2
            label = f"visual? {view}" if view in ("cam", "screen", "full") else view
            text = f"{r['desc']}  {r['tags']}"
        count = score(text)
        if count:
            hits.append((rank, -count, path, r, label, text))

    def priority(hit):
        rank, count, _, r, _, _ = hit
        similarity = float(r.get("similarity") or 0) if rank == 2 else 0
        return rank, count, r["role"] in ("export", "labelled"), -similarity

    for rank, _, path, r, label, text in sorted(hits, key=priority):
        if path in shown and (not all_moments or rank == 4):
            continue
        timing = "" if rank in (0, 4) else span(r)
        if rank == 2 and r["sample"]:
            timing += f" @{r['sample']}s"
        history = " ".join(sorted(used[path])) or "-"
        yield f"{r['id']}  {path}{timing}  [{r['role']} {label}] {text}  used:{history}"
        shown.add(path)

    for path in live:
        if path not in shown and not (unused and used[path]) and score(str(path.relative_to(archive))):
            yield str(path)
