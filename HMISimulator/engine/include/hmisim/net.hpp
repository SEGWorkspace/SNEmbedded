// Thin cross-platform socket layer (Winsock 2 on Windows, BSD sockets on Linux/macOS).
#pragma once

#include <cstdint>
#include <string>

#include "hmisim/codec.hpp"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#endif

namespace hmisim::net {

#ifdef _WIN32
using socket_t = SOCKET;
constexpr socket_t kInvalid = INVALID_SOCKET;
#else
using socket_t = int;
constexpr socket_t kInvalid = -1;
#endif

class NetError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

void init();                          // WSAStartup on Windows (idempotent)
std::string last_error();

sockaddr_in make_addr(const std::string& host, uint16_t port);   // resolves names
std::string addr_host(const sockaddr_in& a);
uint16_t addr_port(const sockaddr_in& a);
bool is_multicast(const std::string& host);

// RAII socket
class Socket {
public:
    Socket() = default;
    explicit Socket(socket_t s) : s_(s) {}
    ~Socket() { close(); }
    Socket(const Socket&) = delete;
    Socket& operator=(const Socket&) = delete;
    Socket(Socket&& o) noexcept : s_(o.s_) { o.s_ = kInvalid; }
    Socket& operator=(Socket&& o) noexcept;

    static Socket udp();
    static Socket tcp();

    bool valid() const { return s_ != kInvalid; }
    socket_t handle() const { return s_; }
    void close();
    void shutdown();

    void reuse_addr();
    void broadcast(bool on);
    void nodelay(bool on);
    void recv_buffer(int bytes);
    void bind(const std::string& host, uint16_t port);
    uint16_t local_port() const;
    void listen(int backlog = 8);
    void join_multicast(const std::string& group, const std::string& iface);
    void multicast_ttl(int ttl);
    void multicast_loop(bool on);
    void multicast_interface(const std::string& iface);

    // wait until readable; false on timeout
    bool wait_readable(int timeout_ms) const;
    Socket accept(sockaddr_in* peer = nullptr);
    bool connect(const std::string& host, uint16_t port, int timeout_ms);

    int send_to(const uint8_t* data, size_t n, const sockaddr_in& to);
    int recv_from(uint8_t* buf, size_t n, sockaddr_in* from);
    bool send_all(const char* data, size_t n);
    int recv(char* buf, size_t n);         // 0 = closed, <0 = error

private:
    socket_t s_ = kInvalid;
};

}  // namespace hmisim::net
