#pragma once
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <cstdint>
#include <string>

namespace t4 {
inline bool request(uint32_t loops, uint32_t seed, std::string& result) {
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    if (fd < 0) return false;
    sockaddr_un address{AF_UNIX, "t4.sock"};
    timeval limit{10, 0};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit));
    const auto msg = std::to_string(loops) + " " + std::to_string(seed);
    char buffer[512];
    ssize_t size = -1;
    if (connect(fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) == 0 &&
        send(fd, msg.data(), msg.size(), MSG_NOSIGNAL) == static_cast<ssize_t>(msg.size()))
        size = recv(fd, buffer, sizeof(buffer), 0);
    close(fd);
    if (size <= 0 || size >= static_cast<ssize_t>(sizeof(buffer))) return false;
    result.assign(buffer, size);
    return true;
}
}
