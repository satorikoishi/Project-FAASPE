#!/usr/bin/env bash
# CloudLab node 1 only. Start from a fresh private directory created by the SSH launcher.
set -euo pipefail
umask 077
hostname -I | tr ' ' '\n' | grep -Fx 10.10.1.2
mkdir output requests
taskset -pc 26-31 $$
renice 12 -p $$
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 SERVER_TYPE=memory
sha256sum cloudburst_* > output/source.sha256
(uname -sr; date -u; python3 --version; protoc --version; g++ -dumpfullversion; cmake --version;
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
checkout cb cloudburst 07905ae3f489fb2a9b920f701c3023c02ee8b877 "$shared"
checkout anna anna 53956c9c7bc5a5e966872d36a45fc8f002480678 "$shared"
checkout cache anna-cache 573fc1eeef1b1a0fd1a4aef45ed11ef79c9820a0 a96ed5b1235f4d9b2ff5a77328ef10af8c73bcf5

# Extract packages without installing them. Use this checkout's private venv.
apt-get download libyaml-cpp-dev libyaml-cpp0.7
sha256sum *.deb > output/debs.sha256
for deb in *.deb; do dpkg-deb -x "$deb" pkg; done
python3 -m venv venv
venv/bin/pip install -q --disable-pip-version-check numpy==1.26.4 pandas==1.5.3 pyarrow==11.0.0 \
    cloudpickle==2.2.1 protobuf==3.20.3 PyYAML==6.0.2 pyzmq==25.1.2 requests==2.32.5
venv/bin/pip freeze > output/python.txt
export PYTHONPATH="$PWD/cb:$PWD/anna/client/python"
export LD_LIBRARY_PATH="$PWD/pkg/usr/lib/x86_64-linux-gnu"
test "${#PWD}" -lt 86

# Build against the installed Ubuntu headers, replacing vendor download targets.
for dir in anna cache; do
    sed -i -E 's|^ADD_SUBDIRECTORY\(.*DIR\}/([a-z]+)\)|ADD_CUSTOM_TARGET(\1)|' "$dir/CMakeLists.txt"
    sed -i '/^    yaml-cpp$/a\    fmt' "$dir/src/CMakeLists.txt"
    sed -i 's|tcp://\*:|tcp://127.0.0.1:|g' "$dir/common/include/threads.hpp"
done
sed -i '1i#include <spdlog/sinks/basic_file_sink.h>' anna/src/{monitor/monitoring,route/routing,kvs/server}.cpp cache/src/cache/cache.cpp
sed -i 's/O_RDWR | O_CREAT);/O_RDWR | O_CREAT, 0600);/' anna/include/kvs/server_utils.hpp
sed -i 's|tcp://\*:|tcp://127.0.0.1:|g' anna/client/python/anna/common.py cb/cloudburst/{server/utils,client/client}.py
sed -i "s@ipc:///requests/@ipc://$PWD/requests/@g" cache/common/include/threads.hpp \
    cache/include/cache_threads.hpp cb/cloudburst/shared/anna_ipc_client.py
for tree in cb anna cache anna/common cache/common; do
    git -C "$tree" diff --ignore-submodules > "output/${tree//\//_}.diff"
done
cp anna/conf/anna-local.yml anna/conf/anna-config.yml
cp anna/conf/anna-local.yml cache/conf/anna-config.yml
sed 's/^mgmt_ip: NULL$/mgmt_ip: 127.0.0.1/' cb/conf/cloudburst-local.yml > cb/conf/executor-ipc.yml
cp cb/conf/{cloudburst-local,executor-ipc}.yml anna/conf/anna-local.yml output/
(cd anna/client/python && bash -e compile.sh)
(cd cb && bash -e scripts/build.sh)
for dir in anna cache; do
    cmake -S "$dir" -B "$dir/build" -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_CXX_FLAGS="-I$PWD/pkg/usr/include" -DCMAKE_EXE_LINKER_FLAGS="-L$LD_LIBRARY_PATH"
done
cmake --build anna/build --target anna-kvs anna-route anna-monitor -j3 > anna-build.log 2>&1
cmake --build cache/build --target anna-cache -j3 > cache-build.log 2>&1
sha256sum anna/build/target/kvs/anna-* cache/build/target/cache/anna-cache > output/binaries.sha256
venv/bin/python -u cloudburst_node.py launch "$1" output
