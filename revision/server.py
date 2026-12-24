"""Runs only in the private J-KV directory on the second CloudLab node."""
import os
import signal
import subprocess
import sys
import time


def disconnected(signum, frame):
    raise SystemExit(128 + signum)


# Ensure an SSH hangup goes through the same child cleanup as normal EOF.
signal.signal(signal.SIGHUP, disconnected)
signal.signal(signal.SIGTERM, disconnected)

with open("../server.log", "x" if "T4_RUN" not in os.environ else "a") as log:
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
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
