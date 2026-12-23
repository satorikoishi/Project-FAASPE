"""Runs only in the private J-KV directory on the second CloudLab node."""
import os
import subprocess
import sys
import time

with open("../server.log", "x") as log:
    server = subprocess.Popen(["./build/jkv_server"], stdout=log, stderr=log,
                              env=dict(os.environ, JKV_ISOLATION_MODE="none"))
    try:
        time.sleep(0.5)
        if server.poll() is not None:
            raise SystemExit("storage startup failed")
        print("ready", flush=True)
        sys.stdin.read()
    finally:
        server.terminate()
        server.wait(timeout=10)
