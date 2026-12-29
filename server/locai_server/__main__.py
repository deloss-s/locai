"""Started by the window. The key comes in LOCAI_TOKEN, the chosen port goes out as one JSON line on stdout."""

import argparse
import json
import os
import socket
import sys
import threading
from pathlib import Path

import uvicorn

from .app import create_app


def stop_with_parent(server: uvicorn.Server) -> None:
    """The window holds our stdin open. End of file means it quit or crashed."""
    while sys.stdin.buffer.read(4096):
        pass
    server.should_exit = True


def main() -> None:
    parser = argparse.ArgumentParser(prog="locai_server")
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    token = os.environ.pop("LOCAI_TOKEN", "")  # popped, so engine processes do not inherit it
    if not token:
        parser.error("LOCAI_TOKEN is not set")

    app = create_app(token, args.data_dir)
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
