#!/usr/bin/env python3
"""Supervisor + landing wrapper for the live crowcall.khosrofar.me demo.

Starts and supervises:
  - hub.py on 127.0.0.1:45000
  - station ALPHA on 127.0.0.1:5061 (--modem --demo)
  - station BRAVO on 127.0.0.1:5062 (--modem --demo)

Serves the split-screen demo wrapper on 127.0.0.1:5058.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, send_from_directory
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "vendor"
HUB_PORT = int(os.environ.get("CROWCALL_HUB_PORT", "45000"))
ALPHA_PORT = int(os.environ.get("CROWCALL_ALPHA_PORT", "5061"))
BRAVO_PORT = int(os.environ.get("CROWCALL_BRAVO_PORT", "5062"))
WEB_PORT = int(os.environ.get("CROWCALL_WEB_PORT", "5058"))

SPECS = [
    ("hub", [sys.executable, str(ROOT / "hub.py"), "--port", str(HUB_PORT)]),
    ("alpha", [
        sys.executable, str(ROOT / "app.py"),
        "--call", "ALPHA",
        "--port", str(ALPHA_PORT),
        "--hub", f"127.0.0.1:{HUB_PORT}",
        "--modem",
        "--vendor", str(VENDOR),
        "--no-save",
        "--demo",
    ]),
    ("bravo", [
        sys.executable, str(ROOT / "app.py"),
        "--call", "BRAVO",
        "--port", str(BRAVO_PORT),
        "--hub", f"127.0.0.1:{HUB_PORT}",
        "--modem",
        "--vendor", str(VENDOR),
        "--no-save",
        "--demo",
    ]),
]

procs: dict[str, subprocess.Popen] = {}
stop_event = threading.Event()
lock = threading.Lock()


def start_child(name: str, cmd: list[str]) -> None:
    p = subprocess.Popen(cmd, cwd=str(ROOT))
    procs[name] = p
    print(f"[demo_runner] started {name} (pid={p.pid})", flush=True)


def stop_children() -> None:
    stop_event.set()
    with lock:
        items = list(procs.items())
    for name, p in items:
        if p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass
    deadline = time.time() + 5.0
    for name, p in items:
        rem = max(0.0, deadline - time.time())
        try:
            p.wait(timeout=rem)
        except subprocess.TimeoutExpired:
            try:
                p.kill()
            except OSError:
                pass


def supervisor_loop() -> None:
    with lock:
        if stop_event.is_set():
            return
        # Launch hub first so UDP listener is bound before stations announce
        start_child(SPECS[0][0], SPECS[0][1])
    if stop_event.wait(0.6):
        return
    with lock:
        for name, cmd in SPECS[1:]:
            if stop_event.is_set():
                break
            start_child(name, cmd)

    while not stop_event.wait(2.0):
        with lock:
            if stop_event.is_set():
                break
            for name, cmd in SPECS:
                if stop_event.is_set():
                    break
                p = procs.get(name)
                if p is None or p.poll() is not None:
                    rc = p.returncode if p else None
                    print(f"[demo_runner] {name} exited (rc={rc}), restarting", flush=True)
                    start_child(name, cmd)


app = Flask(__name__, static_folder="static")


@app.route("/")
def demo_index():
    return send_from_directory("static", "demo.html")


@app.route("/health")
def health():
    with lock:
        status = {name: (p.poll() is None) for name, p in procs.items()}
    ok = all(status.values()) and len(status) == len(SPECS)
    return jsonify({"ok": ok, "children": status}), (200 if ok else 503)


def main() -> int:
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_w, False)
    os.set_blocking(wake_r, False)

    def _handle_sig(signum, _frame):
        try:
            os.write(wake_w, bytes([signum & 0xFF]))
        except OSError:
            pass

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    server = None
    t_sup = None
    sig_num = None
    try:
        server = make_server("127.0.0.1", WEB_PORT, app, threaded=True)
        t_sup = threading.Thread(target=supervisor_loop, daemon=True)
        t_web = threading.Thread(target=server.serve_forever, daemon=True)
        t_sup.start()
        t_web.start()

        while t_web.is_alive():
            try:
                readable, _, _ = select.select([wake_r], [], [], 1.0)
            except InterruptedError:
                continue
            if readable:
                try:
                    data = os.read(wake_r, 64)
                except OSError:
                    data = b""
                if data:
                    sig_num = data[0]
                    break
    except KeyboardInterrupt:
        sig_num = signal.SIGINT
    finally:
        if sig_num is not None:
            print(f"[demo_runner] received signal {sig_num}, shutting down", flush=True)
        stop_event.set()
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if t_sup is not None:
            t_sup.join(timeout=3.0)
        stop_children()
        for fd in (wake_r, wake_w):
            try:
                os.close(fd)
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
