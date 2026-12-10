"""A local web server for the deck and a headless Chromium to look at it.

Shared by check_deck.py and export_pdf.py. Standard library only.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import functools
import http.server
import json
import os
import select
import shutil
import subprocess
import tempfile
import threading
import time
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


class _Browser:
    """A headless Chromium driven over its DevTools pipe.

    Chromium reads commands on file descriptor 3 and answers on 4; each
    message is one JSON object followed by a zero byte.
    """

    def __init__(self, profile: str, *args: str):
        to_browser, self._send_fd = os.pipe()
        self._recv_fd, from_browser = os.pipe()
        # Park the child's ends above 4, so that moving them to 3 and 4 cannot
        # overwrite one with the other.
        child_in = fcntl.fcntl(to_browser, fcntl.F_DUPFD, 10)
        child_out = fcntl.fcntl(from_browser, fcntl.F_DUPFD, 10)

        def wire():
            os.dup2(child_in, 3)
            os.dup2(child_out, 4)

        self._proc = subprocess.Popen(
            [chromium(), "--headless=new", "--disable-gpu", "--no-first-run",
             "--hide-scrollbars", "--force-device-scale-factor=1",
             f"--user-data-dir={profile}",
             "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
             "--remote-debugging-pipe", *args],
            preexec_fn=wire, pass_fds=(3, 4),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for fd in (to_browser, from_browser, child_in, child_out):
            os.close(fd)
        self._buffer = b""
        self._next_id = 0

    def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 60) -> dict:
        self._next_id += 1
        message = {"id": self._next_id, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        os.write(self._send_fd, json.dumps(message).encode() + b"\0")
        deadline = time.monotonic() + timeout
        while True:
            while b"\0" not in self._buffer:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([self._recv_fd], [], [], left)[0]:
                    raise TimeoutError(f"Chromium did not answer {method}")
                chunk = os.read(self._recv_fd, 1 << 20)
                if not chunk:
                    raise RuntimeError("Chromium closed the DevTools pipe")
                self._buffer += chunk
            raw, self._buffer = self._buffer.split(b"\0", 1)
            answer = json.loads(raw)
            if answer.get("id") == self._next_id:   # everything else is an event
                if "error" in answer:
                    raise RuntimeError(f"{method}: {answer['error'].get('message')}")
                return answer["result"]

    def close(self) -> None:
        try:
            self.call("Browser.close", timeout=10)
        except (OSError, RuntimeError, TimeoutError):
            self._proc.kill()
        try:
            self._proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._proc.kill()
        os.close(self._send_fd)
        os.close(self._recv_fd)


def print_pdf(url: str, ready: str, timeout: float = 120) -> bytes:
    """Open `url`, wait until the JavaScript expression `ready` is true, and
    return the page printed to PDF.

    The page says when it is ready; nothing here guesses a waiting time.
    """
    with tempfile.TemporaryDirectory(prefix="deck-chromium-") as profile:
        browser = _Browser(profile, "--window-size=1600,900")
        try:
            target = browser.call("Target.createTarget", {"url": "about:blank"})["targetId"]
            session = browser.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
            browser.call("Page.enable", session=session)
            browser.call("Page.navigate", {"url": url}, session=session)
            deadline = time.monotonic() + timeout
            while True:
                value = browser.call(
                    "Runtime.evaluate", {"expression": ready, "returnByValue": True}, session=session,
                )["result"].get("value")
                if value is True:
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError(f"the page did not become ready within {timeout:.0f} s")
                time.sleep(0.2)
            pdf = browser.call(
                "Page.printToPDF",
                {"printBackground": True, "preferCSSPageSize": True, "displayHeaderFooter": False},
                session=session, timeout=timeout,
            )
            return base64.b64decode(pdf["data"])
        finally:
            browser.close()
