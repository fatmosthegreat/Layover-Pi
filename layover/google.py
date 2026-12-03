"""Sign in with Google on the Pi (OAuth 2 with PKCE).

The phone does the Google sign-in; Google sends it back through a static relay page on GitHub Pages
(Google won't redirect to layover.local), which forwards it to http://layover.local/oauth/callback.
The Pi then swaps the one-time code for tokens through the Layover sign-in helper (signin-helper/), which
adds the app's client secret so it never has to ship in the download. The code is useless without the
PKCE verifier, which never leaves the Pi. Tokens are kept in STATE/secrets, readable only by the layover user.

Forks with their own Google app set LAYOVER_GOOGLE_CLIENT_ID, LAYOVER_SIGNIN_HELPER and LAYOVER_RELAY.
"""
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing

from . import db

TOKEN = db.STATE / "secrets" / "google-token.json"
CLIENT_ID = os.environ.get("LAYOVER_GOOGLE_CLIENT_ID", "926874209066-svgu1nqo10m04vulp7die3nofnm2abrh.apps.googleusercontent.com")
HELPER = os.environ.get("LAYOVER_SIGNIN_HELPER", "https://layover-signin.fatmosthegreat.workers.dev/token")
RELAY = os.environ.get("LAYOVER_RELAY", "https://fatmosthegreat.github.io/Layover-Pi/oauth.html")
PHOTOS = "https://www.googleapis.com/auth/photoslibrary.appendonly"
DRIVE = "https://www.googleapis.com/auth/drive.file"
SCOPES = f"openid email {PHOTOS} {DRIVE}"


class SignInError(Exception):
    """Something the person can act on; the message is shown on the page."""


def _read():
    return json.loads(TOKEN.read_text()) if TOKEN.exists() else None


def _write(data) -> None:
    tmp = TOKEN.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, TOKEN)


def status() -> dict:
    granted = (_read() or {}).get("scope", "").split()
    return {"email": (_read() or {}).get("email"), "photos": PHOTOS in granted, "drive": DRIVE in granted}


def start() -> str:
    """The Google sign-in URL. The state and PKCE verifier are kept in the catalog for 10 minutes."""
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with closing(db.connect()) as con:
        con.execute("DELETE FROM oauth_pending WHERE created < ?", (time.time() - 600,))
        con.execute("INSERT INTO oauth_pending (state, verifier, created) VALUES (?, ?, ?)", (state, verifier, time.time()))
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID, "redirect_uri": RELAY, "response_type": "code", "scope": SCOPES,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "access_type": "offline", "prompt": "consent",
    })


def finish(code: str, state: str) -> None:
    with closing(db.connect()) as con:
        row = con.execute("DELETE FROM oauth_pending WHERE state = ? AND created > ? RETURNING verifier",
                          (state, time.time() - 600)).fetchone()
    if not row:
        raise SignInError("That sign-in took too long or was already used. Please try again.")
    token = _post({"grant_type": "authorization_code", "code": code, "code_verifier": row["verifier"]})
    if "refresh_token" not in token:
        raise SignInError("Google didn't allow offline access. Please try again.")
    claims = {}
    if "id_token" in token:  # came from Google over TLS (via the helper), so reading it without verifying is fine
        part = token["id_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    _write({"refresh_token": token["refresh_token"], "access_token": token["access_token"],
            "expires": time.time() + token["expires_in"] - 60, "scope": token.get("scope", ""),
            "email": claims.get("email")})


def access_token() -> str:
    """A valid access token for the upload workers, refreshed when it's about to expire."""
    token = _read()
    if not token:
        raise SignInError("Not signed in to Google.")
    if time.time() < token["expires"]:
        return token["access_token"]
    try:
        fresh = _post({"grant_type": "refresh_token", "refresh_token": token["refresh_token"]})
    except SignInError as e:
        if "invalid_grant" in str(e):  # revoked or expired: the person has to sign in again
            TOKEN.unlink(missing_ok=True)
        raise
    token.update(access_token=fresh["access_token"], expires=time.time() + fresh["expires_in"] - 60)
    _write(token)
    return token["access_token"]


def sign_out() -> None:
    token = _read()
    if token:
        try:  # tell Google too, so the access is really gone; fine if we're offline
            urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/revoke",
                                   data=urllib.parse.urlencode({"token": token["refresh_token"]}).encode()), timeout=10)
        except OSError:
            pass
    TOKEN.unlink(missing_ok=True)


def _post(fields: dict) -> dict:
    # A named User-Agent: Cloudflare blocks Python's default one (error 1010).
    req = urllib.request.Request(HELPER, data=urllib.parse.urlencode(fields).encode(), headers={"User-Agent": "Layover-Pi"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            error = json.load(e).get("error", "unknown")
        except ValueError:
            error = f"sign-in helper error {e.code}"
        raise SignInError(f"Google said no ({error}). Please try again.") from None
    except (OSError, ValueError):
        raise SignInError("The Pi couldn't reach Google. Sign in where it has internet (at home).") from None
