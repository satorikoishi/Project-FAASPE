#include <cstdint>

// Both hosts compile the same dependency chain. Unsigned wraparound is intentional.
extern "C" uint32_t t4_work(uint32_t count, uint32_t x) {
    for (uint32_t i = 0; i < count; ++i)
        x = (x * 1664525u + 1013904223u) ^ (x >> 13);
    return x;
}
