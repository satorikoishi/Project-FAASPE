set -eu
case "$1" in
  cache_server) ip=10.10.1.1 ;;
  jkv_server) ip=10.10.1.2 ;;
  *) exit 2 ;;
esac
hostname -I | tr ' ' '\n' | grep -Fx "$ip"
mkdir output
(hostname -f; hostname -I; uname -a; lscpu; free -b; protoc --version; g++ --version; date -u) > storage.txt
if [ "$1" = cache_server ]; then
  cp storage.txt output/client.txt
  cp tracked.diff source.json revision/paper.json output/
  ~/t01-env/bin/pip freeze >> output/client.txt
fi
cd jkv
sed -i 's/Protobuf CONFIG REQUIRED/Protobuf REQUIRED/;s#^set(_PROTOBUF_LIBPROTOBUF .*#set(_PROTOBUF_LIBPROTOBUF protobuf)#;s#^set(_PROTOBUF_PROTOC .*#set(_PROTOBUF_PROTOC /usr/bin/protoc)#' CMakeLists.txt
sed 's/10.0.16.45/10.10.1.2/g;s/50050/54100/' config/config.example > config/config.ini
flags=-DFAASPE_T1
if [ "${2:-}" = offload ]; then
  flags="$flags -DFAASPE_T4 -DFAASPE_OFFLOAD"
  # Limit the standalone experimental services to their private interfaces.
  sed -i "s|tcp://\\*:[{][}]|tcp://$ip:{}|g" src/util/config.hpp
  grep -Fq "tcp://$ip:{}" src/util/config.hpp
  g++ -O3 -shared -fPIC src/store/t4_work.cpp -o t4_work.so
  printf '\ntarget_sources(jkv_server PRIVATE src/store/t4_work.cpp)\n' >> CMakeLists.txt
fi
if [ "${2:-}" = t4 ]; then
  flags="$flags -DFAASPE_T4"
  g++ -O3 -shared -fPIC src/store/t4_work.cpp -o t4_work.so
fi
if [ "${2:-}" = t23 ]; then flags="$flags -DFAASPE_T23"; fi
if [ "${2:-}" = checked ]; then
  flags="$flags -DFAASPE_T23 -DFAASPE_CHECKED"
  printf '\ntarget_link_libraries(jkv_server z)\n' >> CMakeLists.txt
fi
cmake -B build -DCMAKE_BUILD_TYPE=Release "-DCMAKE_CXX_FLAGS=$flags" > build.log
cmake --build build --target "$1" -j4 >> build.log
tail -1 build.log
