"""Start one transient non-root CPU worker in the private jkv directory."""
import contextlib
import os
from pathlib import Path
import subprocess
import sys


@contextlib.contextmanager
def worker(percent, log):
    if not 25 <= percent <= 100:
        raise ValueError(percent)
    cmd = ["sudo", "-n", "systemd-run", "--quiet", "--wait", "--pipe", "--collect",
           "--uid="+str(os.getuid()), "--working-directory="+str(Path("jkv").resolve()),
           "-p", "RuntimeMaxSec=2h", "-p", "CPUAccounting=yes", "-p", "CPUQuotaPeriodSec=4ms"]
    cmd += ["-p", f"CPUQuota={percent}%"]
    cmd += ["/usr/bin/python3", "-u", "../revision/cpu4.py", str(percent)]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        try:
            line = p.stdout.readline().decode().strip()
            if not line.startswith("ready "):
                raise RuntimeError("worker not ready: "+line)
            with Path(log).open("a") as f:
                print(percent, line, file=f)
            yield
        finally:
            p.stdin.close()
            if p.wait(timeout=15):
                raise RuntimeError("worker failed")


if __name__ == "__main__":
    with worker(int(sys.argv[1]), "workers.txt"):
        sys.exit(subprocess.call(["python3", "-u", "../revision/server.py"], cwd="jkv"))
