"""Start the local CodeGuard server and open it in a browser without internet."""

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8000/"
RESULTS_ASSET = URL.rstrip("/") + "/results.js?v=20261201"


def is_codeguard_page():
    try:
        with urllib.request.urlopen(URL, timeout=1) as response:
            page = response.read().decode("utf-8", errors="replace")
        return "Defect Risk Workbench</title>" in page and 'id="workflowPage"' in page
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def codeguard_is_running():
    """Only report ready when the matching result renderer is served too."""
    if not is_codeguard_page():
        return False
    try:
        with urllib.request.urlopen(RESULTS_ASSET, timeout=2) as response:
            renderer = response.read().decode("utf-8", errors="replace")
        return response.status == 200 and "window.CodeGuardResults" in renderer and "paintPractices" in renderer
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def port_is_in_use():
    import socket

    with socket.socket() as connection:
        return connection.connect_ex(("127.0.0.1", 8000)) == 0


def main():
    if codeguard_is_running():
        print("CodeGuard is already running. Opening it in your browser.")
        webbrowser.open(URL)
        return 0

    if port_is_in_use():
        if is_codeguard_page():
            print("An older CodeGuard server is still running and cannot serve the updated results screen.")
            print("In its server window, press Ctrl+C. Then double-click this launcher again.")
        else:
            print("Port 8000 is being used by another program.")
            print("Close that program, then double-click this launcher again.")
        return 1

    server_script = ROOT / "website.py"
    flags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
    process = subprocess.Popen(
        [sys.executable, str(server_script)],
        cwd=ROOT,
        creationflags=flags,
    )

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if codeguard_is_running():
            print("CodeGuard is ready. No internet connection is required.")
            webbrowser.open(URL)
            print("Keep the CodeGuard server window open during your demo.")
            return 0
        if process.poll() is not None:
            print("The CodeGuard server stopped before it was ready.")
            print("Check the CodeGuard server window for its error message.")
            return 1
        time.sleep(0.5)

    print("CodeGuard did not respond within 20 seconds.")
    print("Check the CodeGuard server window for its error message.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
