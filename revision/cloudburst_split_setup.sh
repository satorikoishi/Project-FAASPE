#!/usr/bin/env bash
# Independent two-host deployment. Only Anna sockets use the experiment interface.
set -euo pipefail
umask 077
case "$1" in
    client) ip=10.10.1.1; build=cache ;;
    store) ip=10.10.1.2; build=anna ;;
    *) exit 2 ;;
esac
hostname -I | tr ' ' '\n' | grep -Fx "$ip"
mkdir output requests
taskset -pc 26-31 $$
renice 12 -p $$
sha256sum cloudburst_* > output/source.sha256
(uname -sr; date -u; python3 --version; protoc --version; g++ -dumpfullversion;
 dpkg-query -W libzmq3-dev libprotobuf-dev libfmt-dev libspdlog-dev) > output/environment.txt

checkout() {
    git init -q "$1"
    git -C "$1" remote add origin "https://github.com/hydro-project/$2.git"
    git -C "$1" fetch -q --depth 1 origin "$3"
    git -C "$1" checkout -q --detach "$3"
    git -C "$1" submodule update -q --init --recursive
    test "$(git -C "$1/common" rev-parse HEAD)" = "$4"
    printf '%s %s common %s\n' "$2" "$3" "$4" >> output/upstream.txt
}
shared=7d4a950acbc2dee46dc5f398d352dfa02ffe56df
checkout anna anna 53956c9c7bc5a5e966872d36a45fc8f002480678 "$shared"
sed 's/127\.0\.0\.1/10.10.1.2/g; /^user:/,/^server:/s/^  ip: .*/  ip: 10.10.1.1/' \
    anna/conf/anna-local.yml > output/anna-config.yml
cp output/anna-config.yml anna/conf/
apt-get download libyaml-cpp-dev libyaml-cpp0.7
sha256sum *.deb > output/debs.sha256
for deb in *.deb; do dpkg-deb -x "$deb" pkg; done
if [ "$build" = cache ]; then
    checkout cb cloudburst 07905ae3f489fb2a9b920f701c3023c02ee8b877 "$shared"
    checkout cache anna-cache 573fc1eeef1b1a0fd1a4aef45ed11ef79c9820a0 a96ed5b1235f4d9b2ff5a77328ef10af8c73bcf5
    python3 -m venv venv
    venv/bin/pip install -q --disable-pip-version-check numpy==1.26.4 pandas==1.5.3 pyarrow==11.0.0 \
        cloudpickle==2.2.1 protobuf==3.20.3 PyYAML==6.0.2 pyzmq==25.1.2 requests==2.32.5
    venv/bin/pip freeze > output/python.txt
    test "${#PWD}" -lt 86
    cp output/anna-config.yml cache/conf/
    sed -i '1i#include <spdlog/sinks/basic_file_sink.h>' cache/src/cache/cache.cpp
    sed -i "s@ipc:///requests/@ipc://$PWD/requests/@g" cache/common/include/threads.hpp \
        cache/include/cache_threads.hpp cb/cloudburst/shared/anna_ipc_client.py
    # Leave all Python function submission and executor sockets on loopback.
    sed -i 's|tcp://\*:|tcp://127.0.0.1:|g' cb/cloudburst/{server/utils,client/client}.py
    sed -i 's|tcp://\*:|tcp://10.10.1.1:|g' anna/client/python/anna/common.py
    sed -i "s/UserThread(ip, offset)/UserThread('10.10.1.1', offset)/" anna/client/python/anna/client.py
    sed -i "s/AnnaTcpClient('127.0.0.1', '127.0.0.1'/AnnaTcpClient('10.10.1.2', '10.10.1.1'/" \
        cb/cloudburst/server/executor/server.py
    sed 's/routing_address: 127.0.0.1/routing_address: 10.10.1.2/' \
        cb/conf/cloudburst-local.yml > cb/conf/split.yml
    sed 's/^mgmt_ip: NULL$/mgmt_ip: 127.0.0.1/' cb/conf/split.yml > cb/conf/executor-ipc.yml
    cp cb/conf/{split,executor-ipc}.yml output/
    git -C cb diff --ignore-submodules > output/cb.diff
    git -C anna diff --ignore-submodules > output/anna.diff
    (cd anna/client/python && bash -e compile.sh)
    (cd cb && bash -e scripts/build.sh)
    targets=(anna-cache)
else
    sed -i '1i#include <spdlog/sinks/basic_file_sink.h>' anna/src/{monitor/monitoring,route/routing,kvs/server}.cpp
    sed -i 's/O_RDWR | O_CREAT);/O_RDWR | O_CREAT, 0600);/' anna/include/kvs/server_utils.hpp
    targets=(anna-kvs anna-route anna-monitor)
fi
sed -i -E 's|^ADD_SUBDIRECTORY\(.*DIR\}/([a-z]+)\)|ADD_CUSTOM_TARGET(\1)|' "$build/CMakeLists.txt"
sed -i '/^    yaml-cpp$/a\    fmt' "$build/src/CMakeLists.txt"
sed -i "s|tcp://\\*:|tcp://$ip:|g" "$build/common/include/threads.hpp"
grep -Fq "tcp://$ip:" "$build/common/include/threads.hpp"
git -C "$build" diff --ignore-submodules > "output/$build.diff"
git -C "$build/common" diff > output/common.diff
cmake -S "$build" -B "$build/build" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CXX_FLAGS="-I$PWD/pkg/usr/include" -DCMAKE_EXE_LINKER_FLAGS="-L$PWD/pkg/usr/lib/x86_64-linux-gnu"
cmake --build "$build/build" --target "${targets[@]}" -j3 > build.log 2>&1
sha256sum "$build"/build/target/*/anna-* > output/binaries.sha256
