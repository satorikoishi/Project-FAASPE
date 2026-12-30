set -eu
commit=2cec4ccffd0596cf742aa0d2414388b3c9b7731d
case "$1" in
  store) ip=10.10.1.2 ;;
  client) ip=10.10.1.1 ;;
  *) exit 1 ;;
esac
hostname -I | tr ' ' '\n' | grep -Fx "$ip"
sha256sum *.py *.cc *.sh facebook.txt >output/harness.sha256
if [ "$2" = new ]; then
  git init -q src
  git -C src fetch --depth 1 -q https://github.com/stanford-mast/pocket.git "$commit"
  git -C src checkout --detach -q FETCH_HEAD
else
  for p in src; do ln -s "../$2/$p" "$p"; done
fi
git -C src rev-parse HEAD >output/upstream.txt
grep -Fx "$commit" output/upstream.txt
git -C src diff --exit-code HEAD
if [ "$1" = store ]; then
  if [ "$2" = new ]; then
    apt-get download openjdk-8-jdk-headless openjdk-8-jre-headless >output/download.log
    for f in *.deb; do dpkg-deb -x "$f" jdk; done
    sha256sum *.deb >output/packages.sha256
    mkdir jars classes
    for p in com/ibm/narpc/narpc/1.3/narpc-1.3 commons-cli/commons-cli/1.3.1/commons-cli-1.3.1 \
        org/slf4j/slf4j-api/1.7.12/slf4j-api-1.7.12 org/slf4j/slf4j-simple/1.7.12/slf4j-simple-1.7.12; do
      curl -fsSL --retry 2 "https://repo.maven.apache.org/maven2/$p.jar" -o "jars/$(basename "$p").jar"
    done
  else
    for p in jdk jars classes; do ln -s "../$2/$p" "$p"; done
    (cd "../$2" && sha256sum *.deb) >output/packages.sha256
  fi
  sha256sum -c <<'JARS'
3a2f057041aa6a8813f5b59b695f726c5e85014a703d208d7e1689098e92d8c0  jars/commons-cli-1.3.1.jar
9d0a8fa5e3dd587552991ca4829fabdbcb18b525e935d300ac551e895ff1cf82  jars/narpc-1.3.jar
0aee9a77a4940d72932b0d0d9557793f872e66a03f598e473f45e7efecdccf99  jars/slf4j-api-1.7.12.jar
ff15e390d71e9852c296fb63986995609dc8c6681f9eff45ef65281a94649acd  jars/slf4j-simple-1.7.12.jar
JARS
  sha256sum jars/* >>output/packages.sha256
  java=jdk/usr/lib/jvm/java-8-openjdk-amd64/bin
  "$java/java" -version 2>output/java.txt
  if [ "$2" = new ]; then
    find src/pocket-core/{client,namenode,storage,storage-narpc,rpc,rpc-narpc}/src/main/java -name '*.java' >sources
    "$java/javac" -d classes -cp 'jars/*' @sources >output/javac.log 2>&1
  fi
else
  g++ --version >output/compiler.txt
  if [ "$2" = new ] || ! cmp -s build.sh "../$2/build.sh"; then
    cp -R src/client native
    sed -i '/^  cache->PutBlock(offset, block);$/a\  return 0;' native/client/crail_store.cc
    sed -i 's/^int CrailInputstream::Close() {}$/int CrailInputstream::Close() { return 0; }/' native/client/crail_inputstream.cc
    for file in crail_store.cc crail_inputstream.cc; do
      diff -U0 "src/client/client/$file" "native/client/$file" >>output/client.patch || test $? = 1
    done
    test "$(grep -c '^+.*return 0;' output/client.patch)" = 2
    cmake -S native -B build >output/cmake.log 2>&1
    cmake --build build --target cppcrail -j4 >output/build.log 2>&1
  else
    ln -s "../$2/build" build
    cp "../$2/output/client.patch" output/
  fi
  g++ -O3 -fPIC -shared -std=c++14 -Isrc/client/client -Isrc/client/pocket bridge.cc \
    src/client/pocket/pocket_dispatcher.cc -Lbuild/client -lcppcrail -Wl,-rpath,'$ORIGIN/build/client' -o bridge.so
  sha256sum bridge.so build/client/libcppcrail.so >output/client.sha256
fi
