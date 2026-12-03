"""Spike 2: does the phone's browser hand over original files unchanged?

    python phone_upload.py          # then open the printed URL on the phone (same Wi-Fi)

Each upload is streamed to ./received/ and reported back with its size, real format and SHA-256.
"""
import hashlib
import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

OUT = Path(__file__).parent / "received"
CHUNK = 1024 * 1024

PAGE = b"""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Upload test</title>
<style>body{font:16px system-ui;margin:1.5rem}label{display:block;margin:1rem 0}pre{white-space:pre-wrap}</style>
<h2>Phone upload test</h2>
<label>A) Photos &amp; videos <input name="A" type="file" accept="image/*,video/*" multiple></label>
<label>B) Any file (try "Choose File" / Files app) <input name="B" type="file" multiple></label>
<label>C) HEIC-aware <input name="C" type="file" accept="image/heic,image/heif,image/jpeg,video/quicktime,video/mp4" multiple></label>
<pre id="log"></pre>
<script>
const log = s => document.getElementById('log').textContent += s + '\\n';
for (const input of document.querySelectorAll('input')) input.onchange = async () => {
  for (const f of input.files) {
    log(`[${input.name}] browser: ${f.name}  ${f.size} B  ${f.type || '?'}`);
    const r = await fetch('/upload', {method: 'PUT', body: f, headers: {'X-Name': encodeURIComponent(f.name)}});
    const j = await r.json();
    log(`pi:      ${j.name}  ${j.size} B  ${j.kind}\\n         sha256 ${j.sha256}\\n`);
  }
};
</script>"""

# File signatures: what the bytes really are, whatever the name says.
KINDS = [(b"\xff\xd8\xff", 0, "JPEG"), (b"\x89PNG", 0, "PNG"), (b"heic", 8, "HEIC"), (b"heix", 8, "HEIC"),
         (b"mif1", 8, "HEIF"), (b"qt  ", 8, "MOV"), (b"isom", 8, "MP4"), (b"mp42", 8, "MP4")]


def kind(head):
    return next((k for sig, at, k in KINDS if head[at:at + len(sig)] == sig), "unknown")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE)

    def do_PUT(self):
        name = Path(unquote(self.headers.get("X-Name", "upload"))).name  # strip any path parts
        left = int(self.headers["Content-Length"])
        h, head = hashlib.sha256(), b""
        with (OUT / name).open("wb") as f:
            while left:
                chunk = self.rfile.read(min(CHUNK, left))
                if not chunk:
                    break
                left -= len(chunk)
                head = head or chunk[:16]
                h.update(chunk)
                f.write(chunk)
        result = {"name": name, "size": (OUT / name).stat().st_size, "kind": kind(head), "sha256": h.hexdigest()}
        print(result)
        body = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))  # no packet is sent; just picks the LAN interface
        return s.getsockname()[0]


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    print(f"Open http://{lan_ip()}:8000 on your phone (same Wi-Fi). Ctrl+C to stop.")
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
