"""Take an online SQLite backup in the local application-data directory."""
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from .storage import data_root

def backup(source, directory):
    source, directory = Path(source), Path(directory)
    if not source.is_file():
        raise FileNotFoundError("There is no telemetry database to back up.")
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = directory / f"telemetry-{stamp}.sqlite3"
    fd, name = tempfile.mkstemp(dir=directory, suffix=".partial")
    os.close(fd)
    try:
        from contextlib import closing
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as src, closing(sqlite3.connect(name)) as target:
            src.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("Database backup did not pass the SQLite integrity check.")
        Path(name).replace(dest)
        return dest
    finally:
        Path(name).unlink(missing_ok=True)

if __name__ == "__main__":
    print(backup(data_root()/"telemetry.sqlite3", data_root()/"backups"))
