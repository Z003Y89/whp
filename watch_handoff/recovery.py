"""Create an online backup or seal a backup for review before restarting a tenant."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile

from .store import Store


def copy_database(source, target, *, seal):
    source, target = Path(source).resolve(), Path(target).absolute()
    fd, name = tempfile.mkstemp(prefix=".whp-copy-", dir=target.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(tmp)) as dest:
                src.backup(dest)
                if dest.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("backup failed integrity check")
                if dest.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("backup failed foreign key check")
                ids = [r[0] for r in dest.execute("SELECT id FROM watches")]
        if seal:
            with closing(Store(tmp)) as st:
                for ident in ids:
                    st.cancel(ident)
        with closing(sqlite3.connect(tmp)) as dest:
            # Publish a standalone file so no companion WAL has to travel.
            if dest.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise ValueError("could not consolidate WAL")
            if seal and dest.execute("SELECT count(*) FROM watches WHERE cancelled=0").fetchone()[0]:
                raise ValueError("unsealed watch")
        with tmp.open("rb") as finished:
            os.fsync(finished.fileno())
        os.link(tmp, target)  # atomically publish only to an unused name
        parent_fd = os.open(target.parent, os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore-sealed"))
    parser.add_argument("source")
    parser.add_argument("destination")
    opts = parser.parse_args()
    copy_database(opts.source, opts.destination, seal=opts.operation == "restore-sealed")


if __name__ == "__main__":
    main()
