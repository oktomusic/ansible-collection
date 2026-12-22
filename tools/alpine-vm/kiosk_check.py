"""Verify rendered kiosk output and persistent browser state without a real site."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
from threading import Thread
import time

FIRST_VISIT = "3a8b72"
RETURN_VISIT = "96572b"
COOKIE = "oktomusic_kiosk_test=visited"


COOKIE_ON_DISK = """\
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time

profile = Path("/var/lib/oktomusic-kiosk") / sys.argv[1] / "Default"
# Chromium batches cookie writes; allow a full flush interval plus VM overhead.
deadline = time.monotonic() + 60
while time.monotonic() < deadline:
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
                    ("10.0.2.2", "oktomusic_kiosk_test"),
                ).fetchone()
        if row:
            raise SystemExit(0)
    except (OSError, sqlite3.DatabaseError):
        pass
    time.sleep(1)
raise SystemExit("The browser did not write the test cookie to its profile.")
"""


class FixturePage(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/kiosk":
            self.send_error(404)
            return

        seen = COOKIE in self.headers.get("Cookie", "").split("; ")
        color = RETURN_VISIT if seen else FIRST_VISIT
        page = (
            '<!doctype html><meta charset="utf-8"><title>Kiosk check</title>'
            f'<body style="background:#{color}">Oktomusic kiosk check</body>'
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Set-Cookie", f"{COOKIE}; Max-Age=3600; Path=/kiosk")
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, *_):
        pass


@contextmanager
def fixture_url():
    with ThreadingHTTPServer(("127.0.0.1", 0), FixturePage) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            # QEMU user networking exposes the host loopback here.
            yield f"http://10.0.2.2:{server.server_port}/kiosk"
        finally:
            server.shutdown()
            thread.join()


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
