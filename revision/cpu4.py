"""Private compute kernel worker. Only this process is subject to a CPU quota."""
import ctypes
import os
from pathlib import Path
import select
import socket
import sys
import time


def serve():
    group = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("::/")[1]
    quota, period = (group/"cpu.max").read_text().split()
    expected = int(sys.argv[1])
    if quota == "max" or int(quota)*100 != int(period)*expected:
        raise RuntimeError("unexpected worker quota")
    def counters():
        fields = dict(s.split() for s in (group/"cpu.stat").read_text().splitlines())
        return int(fields.get("nr_throttled", 0)), int(fields.get("throttled_usec", 0))
    fn = ctypes.CDLL("./t4_work.so").t4_work
    fn.argtypes = (ctypes.c_uint32, ctypes.c_uint32)
    fn.restype = ctypes.c_uint32
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        os.umask(0o077)
        sock.bind("t4.sock")
        sock.listen(64)
        print("ready", group, quota, period, os.getpid(), flush=True)
        try:
            while True:
                readers, _, _ = select.select([sock, 0], [], [], 180)
                if not readers or 0 in readers:
                    return
                with sock.accept()[0] as c:
                    c.settimeout(5)
                    count, seed = map(int, c.recv(128).split())
                    if not 0 < count <= 10_000_000:
                        raise ValueError(count)
                    n, us = counters()
                    start = time.perf_counter_ns()
                    cpu = time.thread_time_ns()
                    checksum = fn(count, seed)
                    cpu = time.thread_time_ns()-cpu
                    elapsed = time.perf_counter_ns()-start
                    after, delay = counters()
                    c.send(f"{checksum} {elapsed} {cpu} {after-n} {delay-us} {quota} {period}".encode())
        finally:
            Path("t4.sock").unlink(missing_ok=True)


if __name__ == "__main__":
    serve()
