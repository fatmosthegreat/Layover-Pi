"""The catalog: one SQLite file that records every card (or imported folder) and every file copied from it."""
import json
import os
import sqlite3
import time
from pathlib import Path

STATE = Path(os.environ.get("LAYOVER_STATE", "/var/lib/layover"))
MEDIA = Path(os.environ.get("LAYOVER_MEDIA", "/srv/layover"))
INCOMING = MEDIA / ".incoming"  # half-copied files live here until verified

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
  id INTEGER PRIMARY KEY,
  label TEXT NOT NULL,
  state TEXT NOT NULL,              -- checkin | boarding | onboard | delayed | departed
  pid INTEGER,                      -- the process copying it, to spot crashed copies
  files_total INTEGER DEFAULT 0, files_done INTEGER DEFAULT 0, duplicates INTEGER DEFAULT 0,
  bytes_total INTEGER DEFAULT 0, bytes_done INTEGER DEFAULT 0,
  started REAL, finished REAL, error TEXT
);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  card_id INTEGER NOT NULL REFERENCES cards(id),
  source TEXT NOT NULL,             -- path on the card, relative to its root
  path TEXT NOT NULL,               -- path on the Pi, relative to MEDIA
  sha256 TEXT NOT NULL UNIQUE,
  size INTEGER NOT NULL,
  taken TEXT,                       -- when it was shot (EXIF), else the camera's file time
  binned REAL                       -- when it was moved to the bin (NULL = not binned); binned files aren't uploaded
);
CREATE TABLE IF NOT EXISTS oauth_pending (  -- Google sign-ins in progress (shared by the http and https servers)
  state TEXT PRIMARY KEY, verifier TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS trips (     -- one Photos album and one Drive folder per trip, made on first upload
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, album_id TEXT, folder_id TEXT
);
CREATE TABLE IF NOT EXISTS uploads (   -- one row per file per destination
  file_id INTEGER NOT NULL REFERENCES files(id),
  target TEXT NOT NULL,                -- photos | drive
  state TEXT NOT NULL,                 -- uploading | done | failed
  remote_id TEXT, tries INTEGER NOT NULL DEFAULT 0, error TEXT, updated REAL,
  PRIMARY KEY (file_id, target)
);
"""
# Columns added after the first release, so older catalogs are upgraded in place.
ADDED = [("files", "binned", "REAL"), ("cards", "trip_id", "INTEGER"), ("cards", "dest", "TEXT")]
DESTS = ("photos", "drive", "both")
MAX_TRIES = 6  # uploads give up after this many failed attempts
DEFAULTS = {"trip": "My trip", "dest": "photos"}


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(STATE / "layover.db", timeout=10, isolation_level=None)  # autocommit
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(SCHEMA)
    for table, column, kind in ADDED:
        if column not in {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    return con


def setting(con: sqlite3.Connection, key: str):
    row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else DEFAULTS.get(key)


def set_setting(con: sqlite3.Connection, key: str, value) -> None:
    con.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)))


def trip_id(con: sqlite3.Connection, name: str | None = None) -> int:
    """The trip's id, creating it if new. Without a name: the current trip."""
    name = name or setting(con, "trip")
    con.execute("INSERT OR IGNORE INTO trips (name) VALUES (?)", (name,))
    return con.execute("SELECT id FROM trips WHERE name=?", (name,)).fetchone()["id"]


# Every (file, destination) that should end up in Google: not binned, and wanted by its card's destination.
# Cards without their own choice follow the default destination at upload time.
WANTED = """
  SELECT f.id AS file_id, f.card_id, f.path, f.size, f.taken, t.target, u.state, u.tries, u.updated
  FROM files f
  JOIN cards c ON c.id = f.card_id
  JOIN (SELECT 'photos' AS target UNION ALL SELECT 'drive') t
  LEFT JOIN uploads u ON u.file_id = f.id AND u.target = t.target
  WHERE f.binned IS NULL AND COALESCE(c.dest, :dest) IN (t.target, 'both')
"""


def upload_summary(con: sqlite3.Connection) -> dict:
    """Totals for the board: how much is waiting, done, or stuck."""
    # Only files that have used up their retries count as "failed"; the rest are still waiting.
    rows = con.execute(f"SELECT CASE WHEN state = 'failed' AND tries < {MAX_TRIES} THEN 'retrying' ELSE state END AS state, "
                       f"COUNT(*) n, SUM(size) bytes FROM ({WANTED}) GROUP BY 1", {"dest": setting(con, "dest")}).fetchall()
    by = {r["state"]: (r["n"], r["bytes"] or 0) for r in rows}
    done, failed = by.get("done", (0, 0)), by.get("failed", (0, 0))
    total = sum(n for n, _ in by.values())
    return {"total": total, "done": done[0], "failed": failed[0],
            "waiting": total - done[0], "waiting_bytes": sum(b for s, (_, b) in by.items() if s != "done")}


def alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def recover(con: sqlite3.Connection) -> None:
    """After a crash or power cut: mark unfinished cards as delayed and drop their half-copied files."""
    live = set()
    for card in con.execute("SELECT id, pid FROM cards WHERE state IN ('checkin', 'boarding')").fetchall():
        if alive(card["pid"]):
            live.add(str(card["id"]))
        else:
            con.execute("UPDATE cards SET state='delayed', pid=NULL, error=? WHERE id=?",
                        ("Copy was interrupted. Plug the card back in to finish.", card["id"]))
    for part in INCOMING.glob("*.part") if INCOMING.exists() else []:
        if part.name.split("-")[0] not in live:  # parts are named <card id>-<n>.part
            part.unlink(missing_ok=True)


def cards(con: sqlite3.Connection, limit: int = 10) -> list[dict]:
    now = time.time()
    out = []
    # A copied card has "departed" once everything it should send to Google is there.
    waiting = {r["card_id"]: r["n"] for r in con.execute(
        f"SELECT card_id, COUNT(*) n FROM ({WANTED}) WHERE state IS NOT 'done' GROUP BY card_id", {"dest": setting(con, "dest")})}
    default_dest, current_trip = setting(con, "dest"), setting(con, "trip")
    for c in con.execute("SELECT c.*, t.name AS trip FROM cards c LEFT JOIN trips t ON t.id = c.trip_id "
                         "ORDER BY c.id DESC LIMIT ?", (limit,)):
        c = dict(c)
        c["trip"] = c["trip"] or current_trip     # cards from before trips existed follow the current trip
        c["dest"] = c["dest"] or default_dest     # cards without their own choice follow the default
        if c["state"] == "onboard" and c["files_done"] and not waiting.get(c["id"]):
            c["state"] = "departed"
        if c["state"] == "boarding" and c["started"]:
            speed = c["bytes_done"] / max(now - c["started"], 0.1)
            left = (c["bytes_total"] - c["bytes_done"]) / speed if speed else 0
            c["detail"] = f"{c['files_done']:,}/{c['files_total']:,} · {speed / 1e6:.0f} MB/s · {eta(left)}"
        elif c["state"] in ("onboard", "departed"):
            c["detail"] = f"{c['files_done']:,} files · {size(c['bytes_total'])}" + (
                f" · {c['duplicates']:,} already on board" if c["duplicates"] else "")
        elif c["state"] == "delayed":
            c["detail"] = c["error"]
        else:
            c["detail"] = "Looking for photos and videos…"
        out.append(c)
    return out


def size(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def eta(seconds: float) -> str:
    if seconds < 60:
        return "under a minute"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"
