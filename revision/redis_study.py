"""Two-node Redis access-pattern control. Invoked by redis_cloud.py only."""
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import random
import select
import socket
import statistics
import subprocess
import sys
import time

OUT = Path("output")
HOST = "10.10.1.2"
PORT = 54242
COPY = b"return redis.call('SET',KEYS[2],redis.call('GET',KEYS[1]))"
WALK = b"local x=KEYS[1] for i=1,tonumber(ARGV[1]) do x=redis.call('GET',x) end return x"


def frame(*args):
    return b"*%d\r\n"%len(args)+b"".join(b"$%d\r\n"%len(x)+x+b"\r\n" for x in args)


def reply(f):
    line = f.readline()
    if not line.endswith(b"\r\n"):
        raise IOError("short reply")
    if line[0:1] == b"+":
        return line[1:-2]
    if line[0:1] == b"$":
        size = int(line[1:-2])
        if size < 0:
            raise IOError("missing value")
        data = f.read(size)
        if len(data)==size and f.read(2)==b"\r\n":
            return data
    raise IOError("Redis reply error")


def serve(token):
    lib = str(Path("root/usr/lib/x86_64-linux-gnu").resolve())
    env = dict(os.environ,LD_LIBRARY_PATH=lib,LUA_CPATH=lib+"/lua/5.1/?.so")
    binary = "root/usr/bin/redis-server"
    (OUT/"version.txt").write_bytes(subprocess.check_output([binary,"--version"],env=env))
    config = f'bind {HOST}\nport {PORT}\nprotected-mode yes\nrequirepass {token}\nsave ""\nappendonly no\n'
    with (OUT/"server.log").open("wb") as log, subprocess.Popen(
            [binary,"-"],stdin=subprocess.PIPE,stdout=log,stderr=log,env=env) as server:
        try:
            server.stdin.write(config.encode())
            server.stdin.close()
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Redis stopped")
                try:
                    with socket.create_connection((HOST,PORT),timeout=1) as s:
                        s.sendall(frame(b"AUTH",token.encode()))
                        if reply(s.makefile("rb"))!=b"OK":
                            raise IOError("authentication failed")
                    break
                except ConnectionRefusedError:
                    time.sleep(.05)
            else:
                raise RuntimeError("Redis startup timeout")
            print("ready",flush=True)
            select.select([sys.stdin],[],[],1200)
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=8)


def table(name, rows):
    with (OUT/name).open("x",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=rows[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def key(i):
    return b"list-%04d"%(i%1000)


def checked(actual, expected):
    if actual != expected:
        raise ValueError("unexpected result")


def study(mode,token):
    with socket.create_connection((HOST,PORT),timeout=10) as sock, sock.makefile("rb") as f:
        sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        def call(*args):
            sock.sendall(frame(*args))
            return reply(f)
        checked(call(b"AUTH",token.encode()),b"OK")
        scripts = [call(b"SCRIPT",b"LOAD",s) for s in (COPY,WALK)]
        values = [base64.b64encode(random.Random(i).randbytes(1048576)) for i in range(2)]
        for i,v in enumerate(values):
            checked(call(b"SET",b"src%d"%i,v),b"OK")
        for i in range(1000):
            checked(call(b"SET",key(i),key(i+1)),b"OK")
        if mode=="mixed":
            import redis_mixed
            return redis_mixed.run(call,scripts[1])
        raw, summaries = [], []
        for rep in range(5 if mode=="full" else 1):
            for depth in [0,1,4,8,16]:
                warm,n = ((10,100) if depth==0 else (100,1000)) if mode=="full" else (2,5)
                rng = random.Random(841+rep)
                for lua in ([True,False] if rep%2 else [False,True]):
                    rng.seed(841+rep)
                    timings = []
                    if not depth:
                        checked(call(b"SET",b"dst",b"initial"),b"OK")
                    for i in range(-warm,n):
                        idx = rng.randrange(1000) if depth else i%2
                        src = key(idx) if depth else b"src%d"%idx
                        d = str(depth).encode()
                        start = time.perf_counter_ns()
                        if lua:
                            result = (call(b"EVALSHA",scripts[1],b"1",src,d) if depth else
                                      call(b"EVALSHA",scripts[0],b"2",src,b"dst"))
                        elif depth:
                            result = src
                            for _ in range(depth):
                                result = call(b"GET",result)
                        else:
                            result = call(b"SET",b"dst",call(b"GET",src))
                        elapsed = (time.perf_counter_ns()-start)/1000
                        checked(result,key(idx+depth) if depth else b"OK")
                        if not depth:
                            checked(call(b"GET",b"dst"),values[idx])
                        if i>=0:
                            timings.append(elapsed)
                        raw.append(dict(rep=rep,depth=depth,lua=int(lua),seq=i,index=idx,us=elapsed))
                    summaries.append(dict(rep=rep,depth=depth,lua=int(lua),warmup=warm,n=n,
                                          p50_us=statistics.median(timings),total_us=sum(timings)))
                print("verified",rep,depth,flush=True)
        for i in range(1000):
            checked(call(b"GET",key(i)),key(i+1))
        for i,v in enumerate(values):
            checked(call(b"GET",b"src%d"%i),v)
        table("raw.csv",raw)
        table("arms.csv",summaries)
        output = []
        for depth in [0,1,4,8,16]:
            pairs = [{r["lua"]:r["p50_us"] for r in summaries if r["rep"]==rep and r["depth"]==depth}
                     for rep in sorted(set(r["rep"] for r in summaries))]
            output.append(dict(depth=depth,rounds=len(pairs),
                client_us=statistics.median(p[0] for p in pairs),
                lua_us=statistics.median(p[1] for p in pairs),
                lua_saved_pct=statistics.median(100*(1-p[1]/p[0]) for p in pairs),
                lua_wins=sum(p[1]<p[0] for p in pairs)))
        table("summary.csv",output)
        (OUT/"verified.json").write_text(json.dumps(dict(mode=mode,measurements=sum(r["n"] for r in summaries),
            checked=len(raw),value_bytes=len(values[0]),source_digests=[hashlib.sha256(v).hexdigest() for v in values],
            raw_sha256=hashlib.sha256((OUT/"raw.csv").read_bytes()).hexdigest()),indent=2))
        print((OUT/"summary.csv").read_text(),flush=True)


if __name__=="__main__":
    if not Path.cwd().name.startswith("redis-") or not OUT.is_dir():
        raise SystemExit("use redis_cloud.py")
    token = sys.stdin.readline().strip()
    if len(token)!=48 or not token.isalnum():
        raise ValueError("bad token")
    if sys.argv[1]=="serve":
        serve(token)
    else:
        study(sys.argv[1],token)
