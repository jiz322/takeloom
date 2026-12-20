"""Start a video project and print its folder name for recording and editing."""
import argparse
from datetime import datetime
from itertools import count
from pathlib import Path

if __package__:
    from .settings import REPO, PROJECTS, ARCHIVE
else:
    from settings import REPO, PROJECTS, ARCHIVE

FORMAT = "%Y%m%d_%H%M"


def create_project(repo, archive, started):
    stamp = started.strftime(FORMAT)
    for number in count(1):
        name = stamp if number == 1 else f"{stamp}_{number:02d}"
        work, media = repo / name, archive / name
        if media.exists():
            continue
        try:
            work.mkdir()  # Reserve the name even if two starts race.
        except FileExistsError:
            continue
        try:
            media.mkdir()
        except OSError as error:
            work.rmdir()  # Only our newly created, still empty folder.
            if isinstance(error, FileExistsError):
                continue
            raise
        (work / "edits").mkdir()
        return name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--at", metavar="YYYYMMDD_HHmm", help="local start time (default: now)")
    args = parser.parse_args()
    try:
        started = datetime.strptime(args.at, FORMAT) if args.at is not None else datetime.now()
        if args.at and started.strftime(FORMAT) != args.at:
            raise ValueError
    except ValueError:
        parser.error("expected a local start time like 20261220_0930")
    if ARCHIVE == REPO / "media":
        ARCHIVE.mkdir(exist_ok=True)
    if not ARCHIVE.is_dir():
        parser.error(f"External archive not mounted or missing: {ARCHIVE}")
    PROJECTS.mkdir(parents=True, exist_ok=True)
    print(create_project(PROJECTS, ARCHIVE, started))
