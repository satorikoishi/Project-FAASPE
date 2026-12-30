"""CloudLab-only supervisor for the original Pocket metadata and DRAM servers."""
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time

PRIVATE = "10.10.1.2"
OUT = Path("output")
JAVA = "jdk/usr/lib/jvm/java-8-openjdk-amd64/bin/java"


def serve():
    addresses = subprocess.check_output(["ip","-4","-o","addr","show"],text=True).splitlines()
    interface, = [r.split()[1] for r in addresses if r.split()[3].split("/")[0]==PRIVATE]
    if sum(r.split()[1]==interface for r in addresses)!=1:
        raise RuntimeError("ambiguous storage address")
    servers = []
    with tempfile.TemporaryDirectory(dir="/dev/shm",prefix=Path.cwd().name) as ram:
        Path("conf").mkdir()
        config = f"""crail.blocksize 65536
crail.buffersize 524288
crail.slicesize 262144
crail.cachelimit 134217728
crail.cachepath {ram}/cache
crail.singleton true
crail.statistics true
crail.token.expiration 1
crail.debug false
crail.rpctimeout 4000
crail.namenode.rpctype org.apache.crail.namenode.rpc.tcp.TcpNameNode
crail.namenode.address crail://{PRIVATE}:55210
crail.storage.types org.apache.crail.storage.tcp.TcpStorageTier
crail.storage.tcp.interface {interface}
crail.storage.tcp.port 55211
crail.storage.tcp.nodelay true
crail.storage.tcp.allocationsize 268435456
crail.storage.tcp.storagelimit 2147483648
crail.storage.tcp.datapath {ram}/data
crail.storage.tcp.populatemmap true
"""
        Path("conf/crail-site.conf").write_text(config)
        (OUT/"config.txt").write_text(config)
        try:
            for name,port in [("namenode.NameNode",55210),("storage.StorageServer",55211)]:
                log = OUT/(name+".log")
                with log.open("wb") as handle:
                    servers.append(subprocess.Popen([
                        JAVA,"-Djava.net.preferIPv4Stack=true","-Xmx512m","-cp","classes:jars/*",
                        "org.apache.crail."+name],stdin=subprocess.DEVNULL,stdout=handle,
                        stderr=subprocess.STDOUT,env=dict(os.environ,CRAIL_HOME=str(Path.cwd()))))
                for _ in range(150):
                    if any(p.poll() is not None for p in servers):
                        raise RuntimeError(log.read_text()[-800:])
                    txt = subprocess.check_output(["ss","-lnptH","sport","=",str(port)],text=True)
                    if (f"{PRIVATE}:{port} " in txt and f"pid={servers[-1].pid}," in txt and
                            (port==55210 or "freeBlocks 32768" in log.read_text())):
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError(txt[:150]+log.read_text()[-800:])
            print("ready", flush=True)
            select.select([sys.stdin], [], [], 560)
            if any(p.poll() is not None for p in servers):
                raise RuntimeError("server exited early")
        finally:
            for p in reversed(servers):
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
            (OUT/"shutdown.txt").write_text("Stopped all child processes\n")


if __name__=="__main__":
    if not Path.cwd().name.startswith("pocket-"):
        raise SystemExit("use pocket_cloud.py")
    serve()
