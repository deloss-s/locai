"""Runs a program and kills it when our stdin closes. For programs that would outlive a crashed server."""

import os
import subprocess
import sys
import threading

child = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL)


def watch() -> None:
    while os.read(0, 4096):
        pass
    child.kill()


threading.Thread(target=watch, daemon=True).start()
code = child.wait()
os._exit(code if code >= 0 else 128 - code)
