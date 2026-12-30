#!/usr/bin/env bash
# Run via SSH on a CloudLab node. Inspect source and try header / syntax checks only.
set -eu
if [[ -z ${SSH_CONNECTION:-} || ! -d $HOME/projects ]]; then
    echo "Use an SSH session to a prepared CloudLab project host." >&2
    exit 2
fi
export LC_ALL=C GIT_TERMINAL_PROMPT=0
umask 077
work=$(mktemp -d "$HOME/projects/offload-preflight-XXXXXXXX")
cd "$work"
echo "workspace=${work##*/}"
echo "started=$(date -u +%FT%TZ)"
grep '^PRETTY_NAME=' /etc/os-release
uname -rm
for tool in gcc make git pkg-config cargo rustc rustup ofed_info; do
    if command -v "$tool" >/dev/null; then
        echo "$tool available"
    else
        echo "$tool absent from PATH"
    fi
done
gcc --version | sed -n '1p'
if command -v lspci >/dev/null; then
    lspci -nn | grep -i Ethernet || true
fi
grep -E '^HugePages_Total:|^Hugepagesize:' /proc/meminfo
if [[ -e /sys/class/net/ens1f1 ]]; then
    echo "ens1f1 present"
else
    echo "ens1f1 absent"
fi
if command -v pkg-config >/dev/null; then
    for lib in libdpdk libibverbs libpcap numa; do
        if version=$(pkg-config --modversion "$lib" 2>/dev/null); then
            echo "$lib pkg-config $version"
        else
            echo "$lib missing from pkg-config"
        fi
    done
fi
for header in rte_eal.h infiniband/verbs.h pcap.h numa.h; do
    if printf '#include <%s>\n' "$header" | gcc -fsyntax-only -x c - 2>/dev/null; then
        echo "$header visible"
    else
        echo "$header compile check failed"
    fi
done

inspect_source() (
    repo=$1
    rev=$2
    echo "repository=$repo"
    git init -q "${repo##*/}"
    cd "${repo##*/}"
    git fetch -q --depth=1 "https://github.com/$repo.git" "$rev"
    git checkout -q --detach FETCH_HEAD
    test "$(git rev-parse HEAD)" = "$rev"
    git log -1 --format='commit=%H %cI'
    if [[ -f setup.sh ]]; then
        grep -nE 'rustup default|ens1f1' setup.sh
    else
        echo "no top-level setup.sh"
        git grep -nE 'nightly|ens1f1' -- scripts/everything || true
    fi
    grep -n '^DPDK_VER=' net/3rdparty/get-dpdk.sh
    grep -nE '^default =|^pushback =' db/Cargo.toml
    if [[ -e splinter/src/bin/client/pushback-kayak.rs ]]; then
        grep -nE '^(slo|kayak_[xr]loop_factor|invoke_p|max_out) ' splinter/client.toml-example
        sha256sum splinter/src/bin/client/pushback-kayak.rs
    else
        grep -nE 'const MAX_RX_PACKETS|const CREDIT_LIMIT_US|let time_trigger|queue_length >=' db/src/sched.rs
        git grep -nE 'const (GET|PUT|MULTIGET)_CREDIT' -- '*.rs' || true
        sha256sum db/src/sched.rs db/src/context.rs
    fi
    cd net/native
    for unit in *.c; do
        if grep -q 'include.*rte_' "$unit"; then
            echo "checking $unit in clean checkout, without bootstrapping DPDK"
            if gcc -std=gnu99 -I../3rdparty/dpdk/build/include -Iinclude -D_GNU_SOURCE \
                -fsyntax-only "$unit" > "$work/compiler.log" 2>&1; then
                echo "C syntax check passed"
            else
                sed -n '1,8p' "$work/compiler.log"
            fi
            exit 0
        fi
    done
    echo "no C translation unit directly includes rte_ headers" >&2
    exit 1
)
if [[ ${1:-} == --asfp-release ]]; then
    git ls-remote --tags https://github.com/utah-scs/splinter.git 'refs/tags/ATC*'
    inspect_source utah-scs/splinter 0e153ba01e77d6b14b65149519aa9b9f4c2fddbb
else
    inspect_source SymbioticLab/Kayak 1e09ed4966f1ff7569e8969a10b6388deea23962
    inspect_source utah-scs/splinter 7382303182863a3f2ca575a3c421fdf4361885de
fi
echo "Prerequisite inspection complete"
