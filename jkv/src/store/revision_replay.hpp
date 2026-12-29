#pragma once
// Only for the two-node L0 replay build. Request and reply share the inline thread.
#include "abskvs.h"
#include <chrono>
#ifdef FAASPE_CHECKED
#include <zlib.h>
#endif
#ifdef FAASPE_T4
#include "t4_cpu.hpp"
#endif
#ifdef FAASPE_T23
#include <thread>
#endif

namespace replay {
struct Stats {
#ifdef FAASPE_CHECKED
    uint32_t crc = 0;
#endif
    uint64_t gets = 0, puts = 0, bytes = 0, elapsed_ns = 0;
#ifdef FAASPE_T4
    std::string work;
#endif
    std::string encode() const {
#ifdef FAASPE_T4
        return fmt::format("{} {} {} {} {}", gets, puts, bytes, elapsed_ns, work);
#else
        return fmt::format("{} {} {} {}", gets, puts, bytes, elapsed_ns);
#endif
    }
};
inline thread_local Stats stats;

inline bool run(AbstractKVStore& store, const std::string& params, const std::string& client) {
    using Clock = std::chrono::steady_clock;
    const auto start = Clock::now();
    stats = {};
    std::istringstream input(params);
    std::string key;
    uint64_t n;
#ifdef FAASPE_T4
    uint32_t loops, seed;
    if (!(input >> key >> n >> loops >> seed) || !n || n > 64 || loops > 10000000 ||
        key.rfind("1:t04-", 0) != 0 || (client.rfind("fg-",0) && client.rfind("bg-",0))) return false;
#else
    if (!(input >> key >> n) || !n || client != "1" || key.rfind("1:t01-", 0) != 0) return false;
#endif
    const auto sep = key.find('/');
    if (sep == std::string::npos) return false;
    const auto prefix = key.substr(0, sep + 1);
    const auto item = key.substr(sep + 1);
    bool found = false;
    auto read = [&](const std::string& k) {
        auto value = store.get(k, found);
#ifdef FAASPE_CHECKED
        // Include a delimiter for every visited value, including empty adjacency lists.
        stats.crc = crc32(stats.crc, reinterpret_cast<const Bytef*>(value.first.c_str()),
                          value.first.size() + 1);
#endif
        ++stats.gets;
        stats.bytes += value.first.size();
        return value;
    };
    if (item == "source") {
        auto value = read(key);
        if (!found) return false;
        value.second = n;
        if (!store.put(prefix + "target", value)) return false;
        ++stats.puts;
        stats.bytes += value.first.size();
    } else if (item.rfind("graph-", 0) == 0 && n <= 2) {
        auto root = read(key);
        if (!found) return false;
        if (n == 2) {
            std::istringstream adjacent(root.first);
            std::string id;
            while (adjacent >> id) {
                read(prefix + "graph-" + id);
                if (!found) return false;
            }
        }
#ifdef FAASPE_T23
    } else if (item.rfind("list-", 0) == 0 && n <= 64) {
        for (uint64_t i = 0; i < n; ++i) {
            auto link = read(key);
            if (!found || link.first.rfind("list-", 0) != 0) return false;
            key = prefix + link.first;
        }
#endif
    } else if (item.rfind("value-", 0) == 0 && n <= 64) {
#ifdef FAASPE_T23
        // Controlled service delay. The real reads still execute.
        if (item == "value-load2000") std::this_thread::sleep_for(std::chrono::milliseconds(2));
#endif
        for (uint64_t i = 0; i < n; ++i) {
            read(key);
            if (!found) return false;
        }
    } else {
        return false;
    }
#ifdef FAASPE_T4
    if (loops && !t4::request(loops, seed, stats.work)) return false;
#endif
    stats.elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
    return true;
}
} // namespace replay
