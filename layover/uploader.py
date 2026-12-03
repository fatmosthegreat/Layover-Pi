"""Uploads copied photos and videos to Google Photos and/or Drive, only while on home Wi-Fi.

Runs as its own service. Files go up in chunks with Google's resumable protocol. Photos items are
created in batches of up to 50 in the trip's album; Drive files go into Layover-Pi/<trip>/.
Binned files are skipped. Failures are retried with growing waits; permanent ones are reported.
"""
import logging
import mimetypes
import socket
import subprocess
import time
from contextlib import closing
from pathlib import Path

import requests

from . import db, google

log = logging.getLogger("layover.upload")
CHUNK = 8 * 1024 * 1024  # a multiple of 256 KiB, as Google requires
PHOTOS = "https://photoslibrary.googleapis.com/v1"
DRIVE = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
MAX_TRIES = db.MAX_TRIES
http = requests.Session()


class Retry(Exception):
    """Temporary: rate limit, network or server trouble. Wait and try again."""


class Rejected(Exception):
    """Google refused this one file (e.g. a format it doesn't take). Don't retry."""


# ---- Home detection --------------------------------------------------------------------------------

def run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def wifi() -> tuple[str | None, str | None]:
    """The network the Pi has joined, and its router's hardware (MAC) address."""
    ssid = next((line.split("SSID: ", 1)[1] for line in run("/usr/sbin/iw", "dev", "wlan0", "link").splitlines()
                 if "SSID: " in line), None)
    route = run("ip", "-4", "route", "show", "default", "dev", "wlan0").split()
    gateway_ip = route[route.index("via") + 1] if "via" in route else None
    if not gateway_ip:
        return ssid, None
    for attempt in range(2):
        neigh = run("ip", "neigh", "show", gateway_ip, "dev", "wlan0").split()
        if "lladdr" in neigh:
            return ssid, neigh[neigh.index("lladdr") + 1]
        # The router's address had dropped out of the Pi's short-lived cache: send it one tiny packet
        # so the Pi asks for it again, then look once more.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(b"", (gateway_ip, 9))
        time.sleep(0.3)
    return ssid, None


def home(con) -> bool:
    """Home = a saved home network's name AND its router's address, so a hotel 'Home' Wi-Fi doesn't count."""
    ssid, gateway = wifi()
    homes = db.setting(con, "home") or []
    for h in homes:
        if h["ssid"] == ssid and gateway:
            if not h.get("gateway"):  # added by name before ever being there: remember the router now
                h["gateway"] = gateway
                db.set_setting(con, "home", homes)
            return h["gateway"] == gateway
    return False


# ---- Talking to Google -----------------------------------------------------------------------------

def api(method: str, url: str, ok=(200, 201), **kw) -> requests.Response:
    headers = {"Authorization": f"Bearer {google.access_token()}", **kw.pop("headers", {})}
    try:
        r = http.request(method, url, headers=headers, timeout=60, **kw)
    except requests.RequestException as e:
        raise Retry(f"network: {type(e).__name__}") from None
    if r.status_code in ok:
        return r
    if r.status_code == 429 or r.status_code >= 500:
        raise Retry(f"Google is busy ({r.status_code})")
    if r.status_code in (401, 403) and any(s in r.text for s in ("SERVICE_DISABLED", "accessNotConfigured", "has not been used")):
        # A setup problem (API switched off in Google Cloud), not this file's fault: pause, don't fail files.
        raise Retry(f"Google API not enabled: {r.json().get('error', {}).get('message', '')[:120]}")
    raise Rejected(f"{r.status_code}: {r.text[:200]}")


class Progress:
    """Bytes sent this session, written to the catalog about once a second for the board's speed and ETA."""
    def __init__(self):
        self.sent, self.since, self.saved = 0, time.time(), 0.0

    def add(self, con, n: int) -> None:
        self.sent += n
        if time.time() - self.saved > 1:
            db.set_setting(con, "progress", {"sent": self.sent, "since": self.since, "at": time.time()})
            self.saved = time.time()


def chunks(path: Path):
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            yield chunk


# ---- Google Photos ---------------------------------------------------------------------------------

def album(con, trip: int) -> str:
    t = con.execute("SELECT * FROM trips WHERE id=?", (trip,)).fetchone()
    if not t["album_id"]:
        album_id = api("POST", f"{PHOTOS}/albums", json={"album": {"title": t["name"]}}).json()["id"]
        con.execute("UPDATE trips SET album_id=? WHERE id=?", (album_id, trip))
        return album_id
    return t["album_id"]


def photos_bytes(con, path: Path, progress: Progress) -> str:
    """Sends the bytes; returns an upload token (valid for a day, used straight away)."""
    size = path.stat().st_size
    start = api("POST", f"{PHOTOS}/uploads", headers={
        "X-Goog-Upload-Command": "start", "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Content-Type": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
        "X-Goog-Upload-Raw-Size": str(size)})
    url, offset, r = start.headers["X-Goog-Upload-URL"], 0, None
    for chunk in chunks(path):
        last = offset + len(chunk) >= size
        r = api("POST", url, data=chunk, headers={"X-Goog-Upload-Command": "upload, finalize" if last else "upload",
                                                  "X-Goog-Upload-Offset": str(offset)})
        offset += len(chunk)
        progress.add(con, len(chunk))
    return r.text


def send_photos(con, items: list, progress: Progress) -> None:
    trip = items[0]["trip"]
    batch = [i for i in items if i["trip"] == trip][:50]  # one album per call, at most 50 items
    album_id, tokens = album(con, trip), {}
    for item in batch:
        mark(con, item, "uploading")
        try:
            tokens[photos_bytes(con, db.MEDIA / item["path"], progress)] = item
        except Rejected as e:
            mark(con, item, "failed", error=str(e), permanent=True)
    if not tokens:
        return
    try:
        results = api("POST", f"{PHOTOS}/mediaItems:batchCreate", json={"albumId": album_id, "newMediaItems": [
            {"simpleMediaItem": {"uploadToken": t, "fileName": Path(i["path"]).name}} for t, i in tokens.items()]})
    except Rejected as e:  # the whole batch was refused: try these again later
        for item in tokens.values():
            mark(con, item, "failed", error=str(e))
        return
    for res in results.json().get("newMediaItemResults", []):
        item = tokens[res["uploadToken"]]
        if res.get("mediaItem"):
            mark(con, item, "done", remote_id=res["mediaItem"]["id"])
        else:
            mark(con, item, "failed", error=res.get("status", {}).get("message", "rejected"), permanent=True)


# ---- Google Drive ----------------------------------------------------------------------------------

def make_folder(name: str, parent: str | None = None) -> str:
    meta = {"name": name, "mimeType": FOLDER, **({"parents": [parent]} if parent else {})}
    return api("POST", f"{DRIVE}?fields=id", json=meta).json()["id"]


def folder(con, trip: int) -> str:
    """Layover-Pi/<trip>/, made by the Pi. Moving it anywhere in Drive is fine: the Pi keeps access."""
    t = con.execute("SELECT * FROM trips WHERE id=?", (trip,)).fetchone()
    if t["folder_id"]:
        return t["folder_id"]
    root = db.setting(con, "drive_root") or make_folder("Layover-Pi")
    db.set_setting(con, "drive_root", root)
    try:
        folder_id = make_folder(t["name"], root)
    except Rejected:  # the Layover-Pi folder was deleted: make a new one
        db.set_setting(con, "drive_root", None)
        raise Retry("Layover-Pi folder was missing")
    con.execute("UPDATE trips SET folder_id=? WHERE id=?", (folder_id, trip))
    return folder_id


def send_drive(con, item, progress: Progress) -> None:
    path = db.MEDIA / item["path"]
    size, parent = path.stat().st_size, folder(con, item["trip"])
    mark(con, item, "uploading")
    try:
        start = api("POST", f"{DRIVE_UPLOAD}?uploadType=resumable&fields=id",
                    json={"name": path.name, "parents": [parent]}, headers={"X-Upload-Content-Length": str(size)})
    except Rejected as e:
        if e.args[0].startswith("404"):  # the trip folder was deleted: make it again next time
            con.execute("UPDATE trips SET folder_id=NULL WHERE id=?", (item["trip"],))
            raise Retry("trip folder was missing")
        raise
    url, offset, r = start.headers["Location"], 0, None
    for chunk in chunks(path):
        r = api("PUT", url, ok=(200, 201, 308), data=chunk,
                headers={"Content-Range": f"bytes {offset}-{offset + len(chunk) - 1}/{size}"})
        offset += len(chunk)
        progress.add(con, len(chunk))
    if r is None:  # an empty file: finish the upload with no bytes
        r = api("PUT", url, headers={"Content-Range": "bytes */0"})
    mark(con, item, "done", remote_id=r.json()["id"])


# ---- The queue -------------------------------------------------------------------------------------

def pending(con, target: str, limit: int) -> list:
    """Files still to send to one destination, oldest shot first; failed ones wait longer after each try."""
    return con.execute(f"""
        SELECT w.*, COALESCE(c.trip_id, :trip) AS trip FROM ({db.WANTED}) w JOIN cards c ON c.id = w.card_id
        WHERE w.target = :target AND (w.state IS NULL OR w.state = 'uploading'
              OR (w.state = 'failed' AND w.tries < :max AND w.updated < :now - 60 * (1 << w.tries)))
        ORDER BY w.taken LIMIT :limit""",
        {"dest": db.setting(con, "dest"), "trip": db.trip_id(con), "target": target,
         "max": MAX_TRIES, "now": time.time(), "limit": limit}).fetchall()


def mark(con, item, state: str, remote_id: str | None = None, error: str | None = None, permanent: bool = False) -> None:
    old = con.execute("SELECT tries FROM uploads WHERE file_id=? AND target=?", (item["file_id"], item["target"])).fetchone()
    tries = old["tries"] if old else 0
    if state == "failed":
        tries = MAX_TRIES if permanent else tries + 1
        log.warning("%s upload failed for %s: %s", item["target"], item["path"], error)
    con.execute("INSERT OR REPLACE INTO uploads (file_id, target, state, remote_id, error, updated, tries) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (item["file_id"], item["target"], state, remote_id, error, time.time(), tries))


def step(con, progress: Progress) -> bool:
    """Sends one batch. Returns False when there's nothing left to do."""
    if items := pending(con, "photos", 50):
        send_photos(con, items, progress)
        return True
    if items := pending(con, "drive", 1):
        try:
            send_drive(con, items[0], progress)
        except Rejected as e:
            mark(con, items[0], "failed", error=str(e))
        return True
    return False


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    progress, backoff = None, 30
    while True:
        wait = 30
        try:
            with closing(db.connect()) as con:
                if not google.status()["email"] or not home(con):
                    progress = None  # not signed in, or not home: nothing to do
                else:
                    progress = progress or Progress()
                    if step(con, progress):
                        wait, backoff = 0, 30
        except Retry as e:
            log.info("waiting %ss: %s", backoff, e)
            wait, backoff = backoff, min(backoff * 2, 900)
        except google.SignInError as e:
            log.warning("%s", e)
            wait = 300
        except Exception:
            log.exception("upload step crashed")
            wait = 60
        time.sleep(wait)


if __name__ == "__main__":
    main()
