"""Start the timetable app and open it in the browser:  python run.py"""

from __future__ import annotations

import os
import socket
import threading
import webbrowser

import uvicorn

HOST = os.environ.get("HOST", "127.0.0.1")
START_PORT = int(os.environ.get("PORT", "8000"))


def find_free_port(start: int, host: str = HOST) -> int:
    """Try ``start`` and the next ports so a busy 8000 does not block startup."""
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"No free port found from {start} to {start + 49}.")


def open_browser(url: str) -> None:
    webbrowser.open(url)


if __name__ == "__main__":
    port = find_free_port(START_PORT)
    url = f"http://{HOST}:{port}/"
    print(f"Timetable app: {url}")
    if port != START_PORT:
        print(f"Port {START_PORT} was busy, so the app is using {port}.")
    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(1.5, open_browser, args=(url,)).start()
    uvicorn.run("app.main:app", host=HOST, port=port, log_level="info")
