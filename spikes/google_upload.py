"""Spike 1: prove Google Photos accepts our files via the appendonly scope.

    python google_upload.py auth              # one-time browser sign-in -> token.json
    python google_upload.py upload FILE...    # upload files into a "Layover-Pi spike" album
    python google_upload.py check             # refresh the token (run again after 7+ days)
"""
import json
import mimetypes
import sys
from pathlib import Path

from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/photoslibrary.appendonly"]
API = "https://photoslibrary.googleapis.com/v1"
# Secrets live outside the repo (and outside OneDrive) so they can never be committed.
SECRETS = Path.home() / ".layover-pi"
SECRETS.mkdir(mode=0o700, exist_ok=True)
TOKEN = SECRETS / "token.json"
CHUNK = 16 * 1024 * 1024  # Google requires chunks to be multiples of 256 KiB


def auth():
    flow = InstalledAppFlow.from_client_secrets_file(SECRETS / "client_secret.json", SCOPES)
    TOKEN.write_text(flow.run_local_server(port=0, access_type="offline", prompt="consent").to_json())
    TOKEN.chmod(0o600)
    print("Saved", TOKEN)


def session():
    creds = Credentials.from_authorized_user_file(TOKEN, SCOPES)
    creds.refresh(Request())  # fails loudly if the refresh token has expired
    TOKEN.write_text(creds.to_json())
    return AuthorizedSession(creds)


def upload_bytes(s, path):
    """Resumable upload in chunks; returns an upload token."""
    size = path.stat().st_size
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    r = s.post(f"{API}/uploads", headers={
        "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Content-Type": mime,
        "X-Goog-Upload-Raw-Size": str(size),
    })
    r.raise_for_status()
    url = r.headers["X-Goog-Upload-URL"]
    with path.open("rb") as f:
        offset = 0
        while True:
            chunk = f.read(CHUNK)
            last = offset + len(chunk) >= size
            r = s.post(url, data=chunk, headers={
                "X-Goog-Upload-Command": "upload, finalize" if last else "upload",
                "X-Goog-Upload-Offset": str(offset),
            })
            r.raise_for_status()
            offset += len(chunk)
            print(f"  {path.name}: {offset * 100 // max(size, 1)}%", end="\r")
            if last:
                print()
                return r.text


def upload(paths):
    s = session()
    album = s.post(f"{API}/albums", json={"album": {"title": "Layover-Pi spike"}}).json()["id"]
    items = [{"simpleMediaItem": {"uploadToken": upload_bytes(s, p), "fileName": p.name}} for p in paths]
    for i in range(0, len(items), 50):
        r = s.post(f"{API}/mediaItems:batchCreate", json={"albumId": album, "newMediaItems": items[i:i + 50]})
        r.raise_for_status()
        for res in r.json()["newMediaItemResults"]:
            print(res["status"].get("message"), res.get("mediaItem", {}).get("filename"))


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "auth":
        auth()
    elif cmd == "check":
        session()
        print("Token OK:", json.loads(TOKEN.read_text())["expiry"])
    elif cmd == "upload":
        upload([Path(a) for a in args])
