"""Started by the window. The key comes in LOCAI_TOKEN, the chosen port goes out as one JSON line on stdout.
If it cannot start, the line has the reason instead."""

import argparse
import fcntl
import json
import os
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

import uvicorn

from .app import create_app


def stop_with_parent(server: uvicorn.Server) -> None:
    """The window holds our stdin open. End of file means it quit or crashed."""
    while sys.stdin.buffer.read(4096):
        pass
    server.should_exit = True


def lock(data_dir: Path):
    """Two servers would spoil each other's downloads and history. The lock goes away with the process."""
    data_dir.mkdir(parents=True, exist_ok=True)
    file = (data_dir / "lock").open("w")
    # A server that has just been told to stop may need a moment.
    for _ in range(50):
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return file
        except BlockingIOError:
            time.sleep(0.1)
    raise RuntimeError("The app is already open")


def main() -> None:
    try:
        serve()
    except Exception as e:
        print(json.dumps({"error": str(e) or type(e).__name__}), flush=True)
        raise


def serve() -> None:
    parser = argparse.ArgumentParser(prog="locai_server")
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    token = os.environ.pop("LOCAI_TOKEN", "")  # popped, so engine processes do not inherit it
    if not token:
        parser.error("LOCAI_TOKEN is not set")

    held = lock(args.data_dir)  # noqa: F841
    try:
        app = create_app(token, args.data_dir)
    except sqlite3.DatabaseError as e:
        path = args.data_dir / "locai.db"
        raise RuntimeError(f"The file with chats and image history cannot be read ({e}): {path}") from e
    # Bind first: the port is known, and connections queue until uvicorn starts.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=2))
    threading.Thread(target=stop_with_parent, args=(server,), daemon=True).start()
    print(json.dumps({"port": sock.getsockname()[1]}), flush=True)
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
