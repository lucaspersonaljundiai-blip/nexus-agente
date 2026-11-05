"""Consistent local SQLite backup; does not back up credentials."""
import sqlite3
import time
from pathlib import Path
from link_local.server import DB, DATA_DIR


def backup():
    if not DB.is_file():
        raise SystemExit('LINK database not initialized')
    dst_dir = DATA_DIR / 'backups'
    dst_dir.mkdir(parents=True,exist_ok=True)
    dst = dst_dir / ('link-' + time.strftime('%Y%m%d-%H%M%S') + '.sqlite3')
    with sqlite3.connect(DB) as origin, sqlite3.connect(dst) as dest:
        origin.backup(dest)
    # Never delete old backups automatically without explicit retention policy.
    print(str(dst))


if __name__ == '__main__':
    backup()
