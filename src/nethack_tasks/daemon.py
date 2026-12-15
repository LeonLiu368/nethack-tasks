"""Root game daemon for Harbor containers.

  python -m nethack_tasks.daemon serve    run in the foreground
  python -m nethack_tasks.daemon ensure   start it in the background if not running,
                                          then exit 0 once it answers (Harbor healthcheck)

Protocol: the client sends one JSON line {"args": [...]}, gets back one JSON line
{"code": int, "text": str}. Requests are handled one at a time.
"""

from __future__ import annotations

import json
import os
import socket
import socketserver
import subprocess
import sys
import time
from pathlib import Path

from .engine import run_command

SOCK = Path(os.environ.get("NH_SOCK", "/run/nh/nh.sock"))


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            req = json.loads(self.rfile.readline(65536))
            args = [str(a) for a in req.get("args", [])][:500]
            code, text = run_command(args)
        except Exception as e:  # never leak a traceback with paths/seed; keep it short
            code, text = 3, f"nh: internal error ({type(e).__name__})"
        self.wfile.write((json.dumps({"code": code, "text": text}) + "\n").encode())


def serve() -> None:
    SOCK.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(SOCK.parent, 0o755)
    if SOCK.exists():
        SOCK.unlink()
    with socketserver.UnixStreamServer(str(SOCK), Handler) as srv:
        os.chmod(SOCK, 0o666)  # any local user may play; only root can read game state
        srv.serve_forever()


def alive() -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(30)
            s.connect(str(SOCK))
            s.sendall(b'{"args": ["help"]}\n')
            return b'"code": 0' in s.makefile("rb").readline()
    except OSError:
        return False


def ensure() -> int:
    if alive():
        return 0
    subprocess.Popen(
        [sys.executable, "-I", "-m", "nethack_tasks.daemon", "serve"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(60):
        time.sleep(0.5)
        if alive():
            return 0
    return 1


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if cmd == "serve":
        serve()
    elif cmd == "ensure":
        raise SystemExit(ensure())
    else:
        raise SystemExit(f"usage: {sys.argv[0]} serve|ensure")
