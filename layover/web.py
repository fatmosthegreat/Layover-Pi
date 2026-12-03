"""Layover-Pi web interface: the departure board. Served only on the hotspot (10.42.0.1), so no login."""
import asyncio
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from . import db, google, uploader
from .ingest import RAW_TYPES, VIDEO_TYPES

STATE = Path(os.environ.get("LAYOVER_STATE", "/var/lib/layover"))
MEDIA = Path(os.environ.get("LAYOVER_MEDIA", "/srv/layover"))
STATIC = Path(__file__).parent / "static"
HOTSPOT_PASSWORD = STATE / "secrets" / "hotspot-password"
HOSTS = ("layover.local", "10.42.0.1")
OWN_ORIGINS = {f"{scheme}://{host}" for scheme in ("http", "https") for host in HOSTS}
CA_CERT = STATE / "tls" / "ca.crt"

log = logging.getLogger("layover")
app =FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # Only answer requests addressed to the Pi by its own name. Stops "DNS rebinding": a website pointing
    # its own name at 10.42.0.1 so its scripts can read this page as if it were the same site.
    if request.headers.get("host", "").rsplit(":", 1)[0] not in HOSTS:
        return JSONResponse({"error": "Not allowed"}, status_code=421)
    # No login, so changes are only accepted from the Pi's own page (blocks other websites posting here).
    if request.method != "GET" and request.headers.get("origin") not in OWN_ORIGINS:
        return JSONResponse({"error": "Not allowed"}, status_code=403)
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"  # always check for a newer version (cheap 304 if unchanged)
    response.headers.update({
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        # connect-src: the plain-http page may check whether the secure page is trusted yet.
        "Content-Security-Policy": "default-src 'self'; connect-src 'self' " + " ".join(f"https://{h}" for h in HOSTS),
    })
    return response


@app.get("/api/ping")
def ping(request: Request):
    """Answered over https: if the http page can reach this, the phone trusts the certificate."""
    origin = request.headers.get("origin", "")
    headers = {"Access-Control-Allow-Origin": origin} if origin in OWN_ORIGINS else {}
    return JSONResponse({"ok": True}, headers=headers)


@app.get("/setup/layover-pi.crt")
def certificate():
    """The Pi's own certificate authority, for the one-time trust step on the phone."""
    return FileResponse(CA_CERT, media_type="application/x-x509-ca-cert", filename="layover-pi.crt")


def run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


class Hotspot(BaseModel):
    name: str = Field(min_length=1, max_length=32, pattern=r"^[^\x00-\x1f\x7f]+$")  # no control characters
    password: str = Field(min_length=8, max_length=63, pattern=r"^[\x20-\x7e]+$")  # WPA2 rules


@app.get("/api/hotspot")
def get_hotspot():
    return {"name": run("nmcli", "-g", "802-11-wireless.ssid", "con", "show", "layover-ap").strip(),
            "password": HOTSPOT_PASSWORD.read_text().strip()}


@app.post("/api/hotspot")
def set_hotspot(h: Hotspot, background: BackgroundTasks):
    if len(h.name.encode()) > 32:
        raise HTTPException(422, "Name is too long")
    done = subprocess.run(["nmcli", "con", "modify", "layover-ap", "802-11-wireless.ssid", h.name,
                           "wifi-sec.psk", h.password], capture_output=True, text=True, timeout=10)
    if done.returncode:
        log.error("hotspot change failed: %s", done.stderr.strip())
        raise HTTPException(500, "Couldn't change the hotspot")
    HOTSPOT_PASSWORD.write_text(h.password)
    background.add_task(restart_hotspot)  # after the reply, so the phone sees "saved" before it drops
    return {"ok": True}


def restart_hotspot():
    time.sleep(2)
    run("nmcli", "con", "up", "layover-ap")


@app.post("/api/poweroff")
def power_off(background: BackgroundTasks):
    """Shut the Pi down cleanly, so it's safe to unplug. Replies first, so the page can say so."""
    background.add_task(lambda: (time.sleep(2), run("systemctl", "poweroff")))
    return {"ok": True}


class Clock(BaseModel):
    now: float  # the phone's time, ms since 1970


@app.post("/api/clock")
def set_clock(c: Clock):
    """The Pi has no clock battery: off the internet it wakes at the time it was last switched off.
    Take the phone's time instead, but only forwards, and never over a time the internet has set."""
    phone = int(c.now / 1000)
    if Path("/run/systemd/timesync/synchronized").exists() or phone - time.time() < 60:
        return {"set": False}
    run("timedatectl", "set-ntp", "false")  # the clock can't be set by hand while internet time is on
    run("timedatectl", "set-time", f"@{phone}")
    run("timedatectl", "set-ntp", "true")
    return {"set": True}


def status() -> dict:
    with closing(db.connect()) as con:
        db.recover(con)  # cheap: notices a copy that crashed or lost power
        cards = [{k: c[k] for k in ("id", "label", "state", "detail", "trip", "dest")} for c in db.cards(con)]
        gate ={"home": uploader.home(con), "signed_in": bool(google.status()["email"]), **db.upload_summary(con)}
        progress = db.setting(con, "progress")
    # Upload speed from the worker's last report (stale after 15 s = not uploading right now).
    rate = progress["sent"] / max(progress["at"] - progress["since"], 1) if progress and time.time() - progress["at"] < 15 else 0
    left = gate.pop("waiting_bytes")
    gate.update(rate_mbps=round(rate / 1e6, 1), eta=db.eta(left / rate) if rate else None)
    disk = shutil.disk_usage(MEDIA)
    wifi = next((line.split(":", 1)[1] for line in run("nmcli", "-t", "-f", "DEVICE,CONNECTION", "device").splitlines()
                 if line.startswith("wlan0:")), "")
    return {
        "storage_free_gb": round(disk.free / 1e9, 1),
        "wifi": wifi if wifi and wifi != "--" else None,
        "phones": run("/usr/sbin/iw", "dev", "uap0", "station", "dump").count("Station "),
        "temp_c": int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) // 1000,
        "cards": cards,
        "gate": gate,
    }


# ---- Uploads: trip, destination, home Wi-Fi -----------------------------------------------------------

class Uploads(BaseModel):
    trip: str | None = Field(None, min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]+$")
    dest: Literal["photos", "drive", "both"] | None = None


@app.get("/api/uploads")
def upload_settings():
    ssid, _ = uploader.wifi()
    with closing(db.connect()) as con:
        return {"trip": db.setting(con, "trip"), "dest": db.setting(con, "dest"),
                "trips": [r["name"] for r in con.execute("SELECT name FROM trips ORDER BY id DESC LIMIT 8")],
                "home": [h["ssid"] for h in db.setting(con, "home") or []], "wifi": ssid, "at_home": uploader.home(con)}


@app.post("/api/uploads")
def set_uploads(u: Uploads):
    with closing(db.connect()) as con:
        if u.trip:
            db.set_setting(con, "trip", u.trip.strip())
        if u.dest:
            db.set_setting(con, "dest", u.dest)
    return upload_settings()


class Card(BaseModel):
    dest: Literal["photos", "drive", "both"] | None = None
    trip: str | None = Field(None, min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]+$")


@app.post("/api/card/{card_id}")
def set_card(card_id: int, c: Card):
    """Change one card's destination or trip. Files already uploaded stay where they are."""
    with closing(db.connect()) as con:
        if not con.execute("SELECT 1 FROM cards WHERE id=?", (card_id,)).fetchone():
            raise HTTPException(404)
        if c.dest:
            con.execute("UPDATE cards SET dest=? WHERE id=?", (c.dest, card_id))
        if c.trip:
            con.execute("UPDATE cards SET trip_id=? WHERE id=?", (db.trip_id(con, c.trip.strip()), card_id))
    return {"ok": True}


class NewHome(BaseModel):
    ssid: str = Field(min_length=1, max_length=32, pattern=r"^[^\x00-\x1f\x7f]+$")
    password: str = Field("", max_length=63, pattern=r"^([\x20-\x7e]{8,63})?$")  # empty = open network


@app.post("/api/home/new")
def add_home(h: NewHome):
    """Save a home Wi-Fi the Pi hasn't joined yet. Its router is remembered the first time the Pi connects."""
    if len(h.ssid.encode()) > 32:
        raise HTTPException(422, "Name is too long")
    security = ["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", h.password] if h.password else []
    existing = next((name for name, ssid in saved_wifi() if ssid == h.ssid), None)
    if existing:  # already saved on the Pi (e.g. your laptop hotspot): just update the password
        cmd = ["nmcli", "con", "modify", existing, "connection.autoconnect", "yes", *security]
    else:
        cmd = ["nmcli", "con", "add", "type", "wifi", "ifname", "wlan0", "con-name", f"home {h.ssid}",
               "ssid", h.ssid, "connection.autoconnect", "yes", *security]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if done.returncode:
        log.error("adding home Wi-Fi failed: %s", done.stderr.strip())
        raise HTTPException(500, "Couldn't save that Wi-Fi.")
    with closing(db.connect()) as con:
        homes = [x for x in db.setting(con, "home") or [] if x["ssid"] != h.ssid]
        db.set_setting(con, "home", homes + [{"ssid": h.ssid, "gateway": None}])
    return upload_settings()


def saved_wifi() -> list[tuple[str, str]]:
    """(connection name, SSID) of every saved Wi-Fi network except the hotspot itself."""
    out = []
    for line in run("nmcli", "-t", "-f", "NAME,TYPE", "con", "show").splitlines():
        name, _, kind = line.replace("\\:", "\0").rpartition(":")  # nmcli escapes ':' inside names
        name = name.replace("\0", ":")
        if kind == "802-11-wireless" and name != "layover-ap":
            out.append((name, run("nmcli", "-g", "802-11-wireless.ssid", "con", "show", name).strip()))
    return out


class Home(BaseModel):
    ssid: str = Field(min_length=1, max_length=32)
    add: bool


@app.post("/api/home")
def set_home(h: Home):
    """Add the Wi-Fi the Pi is on now as home (remembering its router), or remove one."""
    ssid, gateway = uploader.wifi()
    with closing(db.connect()) as con:
        homes = [x for x in db.setting(con, "home") or [] if x["ssid"] != h.ssid]
        if h.add:
            if h.ssid != ssid or not gateway:
                raise HTTPException(409, "Connect the Pi to that Wi-Fi first.")
            homes.append({"ssid": ssid, "gateway": gateway})
        db.set_setting(con, "home", homes)
    return upload_settings()


# ---- Arrivals: the gallery -------------------------------------------------------------------------

THUMBS = MEDIA / ".thumbs"      # small grid images, made on first view and kept
PREVIEWS = MEDIA / ".previews"  # full-size JPEGs taken out of RAW files
gate = threading.Semaphore(2)   # at most two thumbnails made at once, so the Pi stays responsive


def kind(path: str) -> str:
    ext = Path(path).suffix.lower()
    return "video" if ext in VIDEO_TYPES else "raw" if ext in RAW_TYPES else "photo"


def file_row(file_id: int) -> sqlite3.Row:
    with closing(db.connect()) as con:
        row = con.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
    if not row or not (MEDIA / row["path"]).exists():
        raise HTTPException(404)
    return row


@app.get("/api/photos")
def photos():
    with closing(db.connect()) as con:
        rows = con.execute("SELECT f.id, f.path, f.taken, f.binned, c.label FROM files f JOIN cards c ON c.id = f.card_id "
                           "ORDER BY f.taken DESC, f.id DESC").fetchall()
    return [{"id": r["id"], "day": r["taken"][:10], "card": r["label"], "kind": kind(r["path"]),
             "name": Path(r["path"]).name, "binned": r["binned"] is not None} for r in rows]


class BinChange(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=10000)
    binned: bool


@app.post("/api/bin")
def bin_files(change: BinChange):
    """Move files to the bin or restore them. Nothing is deleted: binned files just aren't uploaded."""
    when = time.time() if change.binned else None
    with closing(db.connect()) as con:
        con.executemany("UPDATE files SET binned=? WHERE id=?", [(when, i) for i in change.ids])
    return {"ok": True}


def raw_preview(row: sqlite3.Row) -> Path:
    """The full-size JPEG the camera embedded in a RAW file, with the RAW's metadata copied onto it."""
    out = PREVIEWS / f"{row['sha256']}.jpg"
    if not out.exists():
        src, tmp = MEDIA / row["path"], out.with_suffix(".tmp")
        out.parent.mkdir(exist_ok=True)
        for tag in ("-JpgFromRaw", "-PreviewImage"):
            data = subprocess.run(["exiftool", "-b", tag, str(src)], capture_output=True, timeout=30).stdout
            if data[:2] == b"\xff\xd8":
                break
        else:
            raise HTTPException(404)
        tmp.write_bytes(data)
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-TagsFromFile", str(src), "-all:all", str(tmp)], timeout=30)
        tmp.rename(out)
    return out


def make_thumb(row: sqlite3.Row, out: Path, size: int = 480) -> None:
    src, tmp = MEDIA / row["path"], out.with_name(out.stem + ".tmp.jpg")
    out.parent.mkdir(exist_ok=True)
    if kind(row["path"]) == "video":
        for seek in ("1", "0"):  # a frame one second in, or the first frame for very short clips
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", seek, "-i", str(src), "-frames:v", "1",
                            "-vf", f"scale={size}:-2", str(tmp)], timeout=30)
            if tmp.exists():
                break
    else:
        with Image.open(raw_preview(row) if kind(row["path"]) == "raw" else src) as im:
            im.draft("RGB", (size, size))  # JPEG decodes at a fraction of full size: fast on the Pi
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((size, size))
            im.save(tmp, quality=80)
    if not tmp.exists():
        raise HTTPException(404)
    tmp.rename(out)


@app.get("/thumb/{file_id}")
def thumb(file_id: int):
    row = file_row(file_id)
    out = THUMBS / f"{row['sha256']}.jpg"
    if not out.exists():
        with gate:
            try:
                if not out.exists():  # another request may have made it while we waited
                    make_thumb(row, out)
            except HTTPException:
                raise
            except Exception:
                log.exception("thumbnail failed for file %s", file_id)
                raise HTTPException(404)
    return FileResponse(out, headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/media/{file_id}")
def media(file_id: int, download: bool = False):
    """The original file, untouched (RAW files are shown as their embedded JPEG)."""
    row = file_row(file_id)
    path = raw_preview(row) if kind(row["path"]) == "raw" and not download else MEDIA / row["path"]
    if download:
        return FileResponse(path, filename=Path(row["path"]).name, content_disposition_type="attachment")
    return FileResponse(path)


# ---- Google sign-in ----------------------------------------------------------------------------------

@app.get("/api/google")
def google_status():
    return google.status()


@app.get("/oauth/start")
def google_start():
    return RedirectResponse(google.start(), status_code=303)


@app.get("/oauth/callback")
def google_callback(code: str = "", state: str = "", error: str = ""):
    """Google → GitHub Pages relay → here. The result is shown on the Settings page."""
    try:
        if error or not code:
            raise google.SignInError("Sign-in was cancelled." if error == "access_denied" else "Sign-in didn't finish. Please try again.")
        google.finish(code, state)
        message = "signed-in"
    except google.SignInError as e:
        message = str(e)
    return RedirectResponse(f"/#settings/{quote(message, safe='')}", status_code=303)


@app.post("/api/google/signout")
def google_signout():
    google.sign_out()
    return google.status()


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/events")
async def events():
    """Server-Sent Events: pushes the board's state every 2 seconds; the browser reconnects by itself."""
    async def stream():
        while True:
            yield f"data: {json.dumps(await asyncio.to_thread(status))}\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})
