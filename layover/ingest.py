"""Copy photos and videos from a card (or any folder) onto the Pi, verifying every file.

    python -m layover.ingest /media/card --label SD-A7

Each file is copied to a temporary name, re-read and checked against the source's SHA-256,
then moved into MEDIA/<date shot>/. Files already on the Pi (same SHA-256) are skipped.
If the source disappears mid-copy, the card is marked "delayed"; running again carries on.
"""
import argparse
import hashlib
import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

from PIL import Image

from . import db

VIDEO_TYPES = {".mp4", ".mov", ".m4v", ".mts", ".m2ts", ".avi", ".3gp"}
RAW_TYPES = {".dng", ".arw", ".cr2", ".cr3", ".nef", ".nrw", ".raf", ".orf", ".rw2", ".pef", ".srw"}
MEDIA_TYPES = VIDEO_TYPES | RAW_TYPES | {".jpg", ".jpeg", ".heic", ".heif", ".png", ".tif", ".tiff", ".webp"}
CHUNK = 4 * 1024 * 1024


def shot_date(path: Path) -> str:
    """When it was shot: photo EXIF or video metadata, else the file time the camera wrote. Never the Pi's clock."""
    try:
        if path.suffix.lower() in VIDEO_TYPES:
            tags = json.loads(subprocess.run(
                ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_entries", "format_tags", str(path)],
                capture_output=True, text=True, timeout=20).stdout)["format"]["tags"]
            taken = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
            if taken:  # creationdate is local time with offset; creation_time is UTC
                when = datetime.fromisoformat(taken.replace("Z", "+00:00"))
                return (when if "com.apple.quicktime.creationdate" in tags else when.astimezone()).replace(tzinfo=None).isoformat(timespec="seconds")
        else:
            with Image.open(path) as im:
                taken = im.getexif().get_ifd(0x8769).get(0x9003)  # DateTimeOriginal
            if taken:
                return datetime.strptime(taken.strip(), "%Y:%m:%d %H:%M:%S").isoformat()
    except Exception:
        pass
    return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def copy_verified(src: Path, part: Path, progress) -> str:
    """Copy src to part, fsync, then re-read the copy; returns the SHA-256 if both match."""
    h = hashlib.sha256()
    with src.open("rb") as fin, part.open("wb") as fout:
        while chunk := fin.read(CHUNK):
            h.update(chunk)
            fout.write(chunk)
            progress(len(chunk))
        fout.flush()
        os.fsync(fout.fileno())
    digest = h.hexdigest()
    if sha256_of(part) != digest:
        raise OSError("copy doesn't match the original")
    return digest


def gone(root: Path) -> bool:
    try:
        return not any(root.iterdir())
    except OSError:
        return True


def ingest(root: Path, label: str) -> None:
    con = db.connect()
    db.INCOMING.mkdir(parents=True, exist_ok=True)
    db.recover(con)

    # The same card plugged in again reuses its row (finishing it if it was interrupted); otherwise a new row.
    row = con.execute("SELECT id FROM cards WHERE label=? AND state IN ('delayed', 'onboard') ORDER BY id DESC LIMIT 1",
                      (label,)).fetchone()
    card = row["id"] if row else con.execute("INSERT INTO cards (label, state, trip_id) VALUES (?, 'checkin', ?)",
                                             (label, db.trip_id(con))).lastrowid
    con.execute("UPDATE cards SET state='checkin', pid=?, error=NULL, started=? WHERE id=?", (os.getpid(), time.time(), card))

    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in MEDIA_TYPES and p.is_file() and not p.name.startswith("._"))
    con.execute("UPDATE cards SET state='boarding', files_total=?, bytes_total=?, files_done=0, bytes_done=0, duplicates=0 WHERE id=?",
                (len(files), sum(p.stat().st_size for p in files), card))

    done = dupes = copied = 0
    last_write = 0.0

    def progress(n: int) -> None:
        nonlocal copied, last_write
        copied += n
        if time.monotonic() - last_write > 0.5:  # keep database writes cheap
            con.execute("UPDATE cards SET bytes_done=? WHERE id=?", (copied, card))
            last_write = time.monotonic()

    try:
        for src in files:
            rel, size = str(src.relative_to(root)), src.stat().st_size
            # Already copied from this card on an earlier run (and still on disk): skip without re-reading.
            seen = con.execute("SELECT f.path FROM files f JOIN cards c ON c.id=f.card_id WHERE c.label=? AND f.source=? AND f.size=?",
                               (label, rel, size)).fetchone()
            if seen and (db.MEDIA / seen["path"]).exists():
                copied += size
            else:
                part = db.INCOMING / f"{card}-{done}.part"
                digest = copy_verified(src, part, progress)
                twin = con.execute("SELECT id, path FROM files WHERE sha256=?", (digest,)).fetchone()
                if twin and not (db.MEDIA / twin["path"]).exists():
                    con.execute("DELETE FROM files WHERE id=?", (twin["id"],))  # catalog said yes, disk said no
                    twin = None
                if twin:
                    part.unlink()
                    dupes += 1
                else:
                    taken = shot_date(src)
                    dest = db.MEDIA / taken[:10] / src.name
                    if dest.exists():  # same name from another card or camera
                        dest = dest.with_name(f"{dest.stem}-{digest[:8]}{dest.suffix}")
                    dest.parent.mkdir(exist_ok=True)
                    part.rename(dest)
                    con.execute("INSERT INTO files (card_id, source, path, sha256, size, taken) VALUES (?,?,?,?,?,?)",
                                (card, rel, str(dest.relative_to(db.MEDIA)), digest, size, taken))
            done += 1
            con.execute("UPDATE cards SET files_done=?, duplicates=?, bytes_done=? WHERE id=?", (done, dupes, copied, card))
    except OSError as e:
        reason = ("Card was removed. Plug it back in to finish." if gone(root)
                  else f"Couldn't read a file ({e.strerror or e}).")
        con.execute("UPDATE cards SET state='delayed', error=?, pid=NULL WHERE id=?", (reason, card))
        db.recover(con)
        raise SystemExit(reason)

    con.execute("UPDATE cards SET state='onboard', finished=?, pid=NULL WHERE id=?", (time.time(), card))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--label", help="name shown on the board (default: the folder's name)")
    args = ap.parse_args()
    ingest(args.folder, (args.label or args.folder.name).upper()[:8])
