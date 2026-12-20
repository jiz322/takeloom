"""Post-mortem ledger: which pulls are due, and merging pulls.

    python tools/stats.py due [--date YYYY-MM-DD]
    python tools/stats.py merge <project> <YYYY-MM-DD> <raw.json> [raw2.json ...]

`due` reads the posted table under a "## ... Posted" heading in each
<project>/release.md:

    | video | platform | id | posted (YYYY-MM-DD HH:MM) |

and the pulls saved in <project>/stats/*.json (entries carrying video,
platform and age_days). Milestones come from local settings.
A milestone counts as covered once a pull exists at or beyond that
age. Prints, per posted video, what is covered, what is due now, and the
calendar dates of the pulls still to come.

`merge` combines local JSON snapshots into
<project>/stats/<date>.json, replacing entries for the same
video+platform and keeping the rest.
"""
import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path

if __package__:
    from .settings import PROJECTS as ROOT, CFG, name
else:
    from settings import PROJECTS as ROOT, CFG, name

MILESTONES = CFG["milestones"]


def posted_rows():
    for rel in sorted(ROOT.glob("*/release.md")):
        project = rel.parent.name
        in_posted = False
        for line in rel.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                in_posted = "posted" in line.lower()
                continue
            if not in_posted or not line.strip().startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 4 or cells[0].lower() == "video" or set(cells[0]) <= {"-"}:
                continue
            try:
                posted = datetime.strptime(cells[3], "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            yield project, cells[0], cells[1], cells[2], posted


def pulls(project):
    out = []
    for f in sorted((ROOT / project / "stats").glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for e in data.get("entries", []):
            out.append((f.stem, e))
    return out


def merge(project, day, files):
    day = date.fromisoformat(day).isoformat()
    stats_dir = ROOT / name(project) / "stats"
    stats_dir.mkdir(parents=True, exist_ok=True)
    out_path = stats_dir / f"{day}.json"
    entries = []
    if out_path.exists():
        entries = json.loads(out_path.read_text(encoding="utf-8")).get("entries", [])
    for f in files:
        e = json.loads(Path(f).read_text(encoding="utf-8"))
        if isinstance(e, str):
            e = json.loads(e)
        if "error" in e:
            raise SystemExit(f"{f}: {e['error']}")
        if not e.get("video") or not e.get("platform") or type(e.get("age_days")) is not int:
            raise SystemExit(f"{f}: need video, platform and integer age_days")
        entries = [x for x in entries if (x.get("video"), x.get("platform")) != (e.get("video"), e.get("platform"))]
        entries.append(e)
    now = datetime.now()
    out = {"date": day, "pulled_at": f"{now:%Y-%m-%d %H:%M}", "entries": entries}
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out_path} with {len(entries)} entries")


def main():
    ap = argparse.ArgumentParser(description="Post-mortem ledger")
    ap.add_argument("cmd", choices=["due", "merge"])
    ap.add_argument("args", nargs="*", help="merge: <project> <YYYY-MM-DD> <raw.json>...")
    ap.add_argument("--date", help="due: pretend today is YYYY-MM-DD")
    args = ap.parse_args()
    if args.cmd == "merge":
        if len(args.args) < 3:
            raise SystemExit("usage: stats.py merge <project> <YYYY-MM-DD> <raw.json>...")
        merge(args.args[0], args.args[1], args.args[2:])
        return
    today = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else date.today()

    due_now = []
    for project, video, platform, vid, posted in posted_rows():
        age = (today - posted.date()).days
        mine = [(d, e) for d, e in pulls(project)
                if e.get("video") == video and e.get("platform") == platform]
        print(f"{project} {video} {platform} {vid}  posted {posted:%Y-%m-%d %H:%M}  age {age}d")
        for m in MILESTONES:
            cover = [(d, e) for d, e in mine if e.get("age_days", 0) >= m]
            when = posted.date() + timedelta(days=m)
            if cover:
                d, e = cover[0]
                print(f"  D+{m:<2} covered by {d} pull (age {e['age_days']})")
            elif age >= m:
                print(f"  D+{m:<2} DUE NOW (was due {when})")
                due_now.append(f"{project} {video} {platform} D+{m}")
            else:
                print(f"  D+{m:<2} due {when} (in {(when - today).days}d)")
    print()
    print("Due: " + "; ".join(due_now) if due_now else "Nothing due today.")


if __name__ == "__main__":
    main()
