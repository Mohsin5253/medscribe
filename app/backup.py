"""Online backup of the MedScribe database, safe while the server is running.

    python -m app.backup                       # -> data/backups/medscribe-YYYYmmdd-HHMMSS.db
    python -m app.backup /path/to/copy.db
    python -m app.backup --keep 14             # also delete all but the 14 newest in data/backups

Schedule it daily (cron or a systemd timer) and copy the files off the server: the database holds
every patient transcript and note.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

from .config import get_settings
from .storage import Store


def main(argv: list[str] | None = None) -> Path:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("target", nargs="?", help="output file (default: data/backups/medscribe-<timestamp>.db)")
    parser.add_argument("--keep", type=int, default=0, help="keep only this many newest backups")
    args = parser.parse_args(argv)

    settings = get_settings()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backups = Path(settings.database_path).parent / "backups"  # inside the data volume in Docker
    target = Path(args.target) if args.target else backups / f"medscribe-{stamp}.db"
    Store(settings.database_path).backup(str(target))
    print(f"Backed up {settings.database_path} -> {target}")
    if args.keep > 0:
        for old in sorted(backups.glob("medscribe-*.db"), reverse=True)[args.keep :]:
            old.unlink()
            print(f"Removed old backup {old}")
    return target


if __name__ == "__main__":
    main()
