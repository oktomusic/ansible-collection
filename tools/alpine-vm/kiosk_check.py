"""Verify kiosk page loads and persistent browser state."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
from struct import pack
import time
import zlib

FIRST_VISIT = "3a8b72"
RETURN_VISIT = "96572b"
COOKIE = "oktomusic_kiosk_test=visited"
FIXTURE_HOST = "127.0.0.1"
FIXTURE_PORT = 8765
FIXTURE_URL = f"http://{FIXTURE_HOST}:{FIXTURE_PORT}/kiosk"
CHECK_COOKIE = Path("/run/oktomusic-fixture-check-cookie")
PWA_MANIFEST_ID = "/oktomusic-test-app"


PAGE_IN_HISTORY = """\
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time

history = Path("/var/lib/oktomusic-kiosk") / sys.argv[1] / "Default" / "History"
deadline = time.monotonic() + 120
while time.monotonic() < deadline:
    try:
        # A fresh kiosk profile should record the page (or its redirect target).
        # Error pages and the policy's background navigations aren't visible visits.
        # Chromium locks its live history database, so use a disposable copy.
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / history.name
            shutil.copyfile(history, snapshot)
            for suffix in ("-journal", "-wal"):
                sidecar = history.with_name(history.name + suffix)
                if sidecar.exists():
                    shutil.copyfile(sidecar, Path(folder) / sidecar.name)
            with closing(sqlite3.connect(snapshot)) as db:
                visit = db.execute(
                    "SELECT 1 FROM urls WHERE hidden = 0 AND visit_count > 0 "
                    "AND (url LIKE 'http://%' OR url LIKE 'https://%') LIMIT 1"
                ).fetchone()
        if visit:
            raise SystemExit(0)
    except (OSError, sqlite3.DatabaseError):
        pass  # The browser may not have created or flushed the database yet.
    time.sleep(1)
raise SystemExit("The kiosk browser did not record a successful web page load.")
"""


PROFILE_ON_DISK = """\
import hashlib
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time
from urllib.parse import urlsplit

profile = Path("/var/lib/oktomusic-kiosk") / sys.argv[1] / "Default"
manifest_id = sys.argv[2]
expect_pwa = sys.argv[3] == "true"
# Chromium derives its app ID by hashing the manifest ID twice, then encoding
# the first 16 bytes with letters a-p. A placeholder uses the install URL.
digest = hashlib.sha256(hashlib.sha256(manifest_id.encode()).digest()).hexdigest()
app_id = digest[:32].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
resources = profile / "Web Applications" / "Manifest Resources"

# Chromium batches cookie writes and installs managed PWAs asynchronously.
deadline = time.monotonic() + 60
cookie_written = False
while time.monotonic() < deadline:
    if cookie_written:
        if not expect_pwa or any((resources / app_id).rglob("*.png")):
            raise SystemExit(0)
        time.sleep(1)
        continue
    database = profile / "Cookies"
    if not database.exists():
        database = profile / "Network" / "Cookies"
    wal = database.with_name(database.name + "-wal")
    try:
        # Inspect a disposable copy, not the browser's live database.
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / database.name
            shutil.copyfile(database, snapshot)
            if wal.exists():
                shutil.copyfile(wal, Path(folder) / wal.name)
            with sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True) as db:
                row = db.execute(
                    "SELECT 1 FROM cookies WHERE host_key = ? AND name = ?",
                    (urlsplit(manifest_id).hostname, "oktomusic_kiosk_test"),
                ).fetchone()
        cookie_written = bool(row)
    except (OSError, sqlite3.DatabaseError):
        pass
    time.sleep(1)
if not cookie_written:
    raise SystemExit("The browser did not write the test cookie to its profile.")
installed = sorted(path.name for path in resources.iterdir()) if resources.is_dir() else []
raise SystemExit(f"Missing PWA {manifest_id} ({app_id}). App resources found: {installed}.")
"""


def fixture_icon(size):
    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", zlib.crc32(kind + data))

    row = b"\0" + bytes.fromhex(FIRST_VISIT) * size
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * size))
        + chunk(b"IEND", b"")
    )


FIXTURE_FILES = {
    "/manifest.webmanifest": (
        "application/manifest+json",
        json.dumps(
            {
                "id": PWA_MANIFEST_ID,
                "name": "Oktomusic kiosk check",
                "start_url": "/kiosk",
                "scope": "/",
                "display": "standalone",
                "icons": [
                    {"src": f"/icon-{size}.png", "sizes": f"{size}x{size}", "type": "image/png"}
                    for size in (192, 512)
                ],
            }
        ).encode(),
    ),
    "/icon-192.png": ("image/png", fixture_icon(192)),
    "/icon-512.png": ("image/png", fixture_icon(512)),
}


class FixturePage(BaseHTTPRequestHandler):
    def do_GET(self):
        set_cookie = False
        if self.path == "/kiosk":
            # The policy can visit this URL too. Only check the incoming cookie
            # after provisioning, and never issue a new one in that phase.
            set_cookie = not CHECK_COOKIE.is_file()
            has_cookie = COOKIE in self.headers.get("Cookie", "").split("; ")
            color = RETURN_VISIT if not set_cookie and has_cookie else FIRST_VISIT
            content_type = "text/html; charset=utf-8"
            body = (
                '<!doctype html><meta charset="utf-8"><title>Kiosk check</title>'
                '<link rel="manifest" href="/manifest.webmanifest">'
                f'<body style="background:#{color}">Oktomusic kiosk check</body>'
            ).encode()
        elif self.path in FIXTURE_FILES:
            content_type, body = FIXTURE_FILES[self.path]
        else:
            self.send_error(404)
            return

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if set_cookie:
            self.send_header("Set-Cookie", f"{COOKIE}; Max-Age=3600; Path=/kiosk")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def screenshot(state):
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(5)
        connection.connect(str(state / "qmp.sock"))
        with connection.makefile("rwb") as stream:
            json.loads(stream.readline())  # QMP greeting
            for command in (
                {"execute": "qmp_capabilities"},
                {"execute": "screendump", "arguments": {"filename": "screen.ppm"}},
            ):
                stream.write(json.dumps(command).encode() + b"\n")
                stream.flush()
                for line in stream:
                    reply = json.loads(line)
                    if "return" in reply:
                        break
                    if "error" in reply:
                        raise RuntimeError(
                            f"QEMU {command['execute']} failed: {reply['error']}"
                        )
                else:
                    raise RuntimeError("QEMU closed its monitor unexpectedly.")
    return (state / "screen.ppm").read_bytes()


def await_page(state, guest, color):
    expected = bytes.fromhex(color)
    deadline = time.monotonic() + 120
    while guest.poll() is None and time.monotonic() < deadline:
        frame = screenshot(state)
        # QEMU writes P6 PPM with width, height, and maximum sample value.
        magic, size, maximum, pixels = frame.split(b"\n", 3)
        if magic != b"P6" or maximum != b"255":
            raise RuntimeError("Unexpected QEMU screendump format.")
        width, height = map(int, size.split())
        # Check near the top and bottom as well as the center to catch browser chrome.
        samples = (
            3 * ((height * row // 20) * width + width // 3) for row in (1, 10, 19)
        )
        if all(pixels[offset : offset + 3] == expected for offset in samples):
            if width < 1280 or height < 720:
                raise RuntimeError(
                    f"Kiosk rendered at {width}x{height}; expected at least 1280x720."
                )
            return
        time.sleep(2)
    raise RuntimeError(f"Kiosk did not render the expected test page (#{color}).")


if __name__ == "__main__":
    # Loopback is a secure context for the test manifest, with no browser overrides.
    with ThreadingHTTPServer((FIXTURE_HOST, FIXTURE_PORT), FixturePage) as server:
        server.serve_forever()
