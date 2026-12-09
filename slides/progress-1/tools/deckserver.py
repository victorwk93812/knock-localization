"""A local web server for the deck and a headless Chromium to look at it.

Shared by check_deck.py and export_pdf.py. Standard library only.
"""

from __future__ import annotations

import contextlib
import functools
import http.server
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

DECK = Path(__file__).resolve().parents[1]
REPO = DECK.parents[1]
DECK_URL_PATH = "/" + DECK.relative_to(REPO).as_posix() + "/"


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # no request log on the terminal
        pass


@contextlib.contextmanager
def serve():
    """Serve the repository root on a free local port; yields the deck's URL."""
    handler = functools.partial(_Quiet, directory=str(REPO))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}{DECK_URL_PATH}"
    finally:
        server.shutdown()
        server.server_close()


def chromium() -> str:
    """Path of the Chromium binary ($CHROMIUM overrides the search)."""
    for name in (os.environ.get("CHROMIUM"), "chromium", "chromium-browser", "google-chrome"):
        if name and shutil.which(name):
            return shutil.which(name)
    raise SystemExit("error: no Chromium found; set CHROMIUM to its path")


def run_chromium(*args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    """Run headless Chromium with a throw-away profile and no network access
    beyond this machine (the deck must not need any)."""
    with tempfile.TemporaryDirectory(prefix="deck-chromium-") as profile:
        cmd = [
            chromium(), "--headless=new", "--disable-gpu", "--no-first-run",
            "--hide-scrollbars", "--force-device-scale-factor=1",
            f"--user-data-dir={profile}",
            # Anything that is not this machine resolves nowhere: a slide that
            # still asks a CDN for a file fails here, not at the venue.
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            *args,
        ]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
