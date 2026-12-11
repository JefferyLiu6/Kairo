"""Stopping the server: it lets go of its port at once and exits, even with connections open.

A deploy or a changed setting restarts the backend. The proxy in front holds requests that arrive
meanwhile, but only while nothing is listening ("connection refused"). A process that has been
asked to stop and still listens takes those requests and never answers them, and the person gets
an error. That is what a SystemExit raised from a signal handler in main.py used to cause.
"""
from __future__ import annotations

import http.client
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[2]
REPO = API_DIR.parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _answers(port: int) -> bool:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        conn.request("GET", "/health")
        ok = conn.getresponse().status == 200
        conn.close()
        return ok
    except OSError:
        return False


def _refuses(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def _wait(condition, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return condition()


@pytest.fixture
def server(tmp_path):
    port = _free_port()
    env = {**os.environ, "DATA_DIR": str(tmp_path), "LANGSMITH_TRACING": "false", "SENTRY_DSN": ""}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port),
         "--timeout-graceful-shutdown", "8"],
        cwd=API_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        assert _wait(lambda: _answers(port), 30), "the server did not start"
        yield proc, port
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_a_stop_frees_the_port_and_ends_the_process_while_requests_arrive(server):
    proc, port = server
    # What a proxy keeps to the backend between requests: connections that are open and idle.
    kept = []
    for _ in range(3):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/health", headers={"Connection": "keep-alive"})
        conn.getresponse().read()
        kept.append(conn)
    # And people using it: requests keep arriving while the stop is asked for.
    stop = threading.Event()

    def keep_asking() -> None:
        while not stop.is_set():
            _answers(port)

    askers = [threading.Thread(target=keep_asking, daemon=True) for _ in range(4)]
    for asker in askers:
        asker.start()
    try:
        time.sleep(0.3)
        proc.send_signal(signal.SIGTERM)
        assert _wait(lambda: _refuses(port), 3), "still listening three seconds after being asked to stop"
        assert _wait(lambda: proc.poll() is not None, 10), "still running ten seconds after being asked to stop"
        # uvicorn finishes its shutdown and then ends on the signal it was sent.
        assert proc.returncode in (0, -signal.SIGTERM)
    finally:
        stop.set()
        for conn in kept:
            conn.close()


def test_the_entry_module_leaves_stop_signals_to_uvicorn():
    source = (API_DIR / "main.py").read_text()
    assert "signal.signal" not in source


def test_the_image_gives_replies_in_flight_the_same_seconds_as_the_entry_module():
    in_code = int(re.search(r"^GRACEFUL_SHUTDOWN_SECONDS = (\d+)$", (API_DIR / "main.py").read_text(), re.M).group(1))
    in_image = int(re.search(r'"--timeout-graceful-shutdown", "(\d+)"', (REPO / "Dockerfile.agent-python").read_text()).group(1))
    assert in_image == in_code
    assert in_code < 10          # Docker kills the process ten seconds after asking it to stop


def test_the_proxy_is_not_told_to_keep_request_bodies():
    # With Caddy 2.10, request_buffers plus a retry sends later requests on with an empty body
    # or with another request's body. The web app resends a chat message itself instead.
    settings = [line.split("#")[0] for line in (REPO / "deploy/oracle/Caddyfile").read_text().splitlines()]
    assert not any("request_buffers" in line for line in settings)
