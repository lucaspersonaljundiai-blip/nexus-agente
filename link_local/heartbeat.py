"""LINK hourly local heartbeat, safe for Windows Task Scheduler.

Records only local health. It does not claim other agents are online.
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

DB = Path(os.environ.get("LINK_DB", str(Path(__file__).with_name("link-messages.sqlite3"))))

def main():
    if not DB.exists():
        print("LINK database not initialized; start server first", file=sys.stderr)
        return 2
    with sqlite3.connect(DB, timeout=5) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS heartbeat (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recorded_at INTEGER NOT NULL,
            status TEXT NOT NULL
        )""")
        conn.execute("INSERT INTO heartbeat(recorded_at,status) VALUES (?,?)",
                     (int(time.time()), "local_db_accessible"))
        conn.commit()
    print(json.dumps({"component":"LINK","status":"local_db_accessible"}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
