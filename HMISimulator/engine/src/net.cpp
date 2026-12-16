#include "hmisim/net.hpp"

#include <cstring>
#include <mutex>

#ifdef _WIN32
#ifdef _MSC_VER
#pragma comment(lib, "ws2_32.lib")
#endif
#else
#include <cerrno>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

namespace hmisim::net {

void init() {
#ifdef _WIN32
    static std::once_flag once;
    std::call_once(once, [] {
        WSADATA d;
        if (WSAStartup(MAKEWORD(2, 2), &d) != 0) throw NetError("WSAStartup failed");
    });
#endif
}

std::string last_error() {
#ifdef _WIN32
    int e = WSAGetLastError();
    char buf[256] = {0};
    FormatMessageA(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS, nullptr, static_cast<DWORD>(e), 0, buf,
                   sizeof buf, nullptr);
    std::string s = buf;
    while (!s.empty() && (s.back() == '\n' || s.back() == '\r')) s.pop_back();
    return s + " (" + std::to_string(e) + ")";
#else
    return std::strerror(errno);
#endif
}

sockaddr_in make_addr(const std::string& host, uint16_t port) {
    init();
    sockaddr_in a{};
    a.sin_family = AF_INET;
    a.sin_port = htons(port);
    if (host.empty() || host == "0.0.0.0" || host == "*") {
        a.sin_addr.s_addr = htonl(INADDR_ANY);
        return a;
    }
    if (inet_pton(AF_INET, host.c_str(), &a.sin_addr) == 1) return a;
    addrinfo hints{}, *res = nullptr;
    hints.ai_family = AF_INET;
    if (getaddrinfo(host.c_str(), nullptr, &hints, &res) != 0 || !res) throw NetError("cannot resolve host '" + host + "'");
    a.sin_addr = reinterpret_cast<sockaddr_in*>(res->ai_addr)->sin_addr;
    freeaddrinfo(res);
    return a;
}

std::string addr_host(const sockaddr_in& a) {
    char buf[INET_ADDRSTRLEN] = {0};
    inet_ntop(AF_INET, &a.sin_addr, buf, sizeof buf);
    return buf;
}
uint16_t addr_port(const sockaddr_in& a) { return ntohs(a.sin_port); }

bool is_multicast(const std::string& host) {
    in_addr a{};
    if (inet_pton(AF_INET, host.c_str(), &a) != 1) return false;
    uint32_t v = ntohl(a.s_addr);
    return (v >> 28) == 0xE;
}

Socket& Socket::operator=(Socket&& o) noexcept {
    if (this != &o) {
        close();
        s_ = o.s_;
        o.s_ = kInvalid;
    }
    return *this;
}

Socket Socket::udp() {
    init();
    Socket s(::socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP));
    if (!s.valid()) throw NetError("socket(): " + last_error());
    return s;
}
Socket Socket::tcp() {
    init();
    Socket s(::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP));
    if (!s.valid()) throw NetError("socket(): " + last_error());
    return s;
}

void Socket::close() {
    if (s_ == kInvalid) return;
#ifdef _WIN32
    ::closesocket(s_);
#else
    ::close(s_);
#endif
    s_ = kInvalid;
}

void Socket::shutdown() {
    if (s_ == kInvalid) return;
#ifdef _WIN32
    ::shutdown(s_, SD_BOTH);
#else
    ::shutdown(s_, SHUT_RDWR);
#endif
}

template <typename T>
static void setopt(socket_t s, int level, int name, T v, const char* what) {
    if (::setsockopt(s, level, name, reinterpret_cast<const char*>(&v), sizeof v) != 0)
        throw NetError(std::string("setsockopt ") + what + ": " + last_error());
}

void Socket::reuse_addr() { setopt(s_, SOL_SOCKET, SO_REUSEADDR, int(1), "SO_REUSEADDR"); }
void Socket::broadcast(bool on) { setopt(s_, SOL_SOCKET, SO_BROADCAST, int(on), "SO_BROADCAST"); }
void Socket::nodelay(bool on) { setopt(s_, IPPROTO_TCP, TCP_NODELAY, int(on), "TCP_NODELAY"); }
void Socket::recv_buffer(int bytes) {
    try { setopt(s_, SOL_SOCKET, SO_RCVBUF, bytes, "SO_RCVBUF"); } catch (const NetError&) {}
}

void Socket::bind(const std::string& host, uint16_t port) {
    sockaddr_in a = make_addr(host, port);
    if (::bind(s_, reinterpret_cast<sockaddr*>(&a), sizeof a) != 0)
        throw NetError("bind " + host + ":" + std::to_string(port) + ": " + last_error());
}

uint16_t Socket::local_port() const {
    sockaddr_in a{};
    socklen_t len = sizeof a;
    if (::getsockname(s_, reinterpret_cast<sockaddr*>(&a), &len) != 0) return 0;
    return ntohs(a.sin_port);
}

void Socket::listen(int backlog) {
    if (::listen(s_, backlog) != 0) throw NetError("listen: " + last_error());
}

void Socket::join_multicast(const std::string& group, const std::string& iface) {
    ip_mreq m{};
    inet_pton(AF_INET, group.c_str(), &m.imr_multiaddr);
    m.imr_interface.s_addr = iface.empty() ? htonl(INADDR_ANY) : make_addr(iface, 0).sin_addr.s_addr;
    setopt(s_, IPPROTO_IP, IP_ADD_MEMBERSHIP, m, "IP_ADD_MEMBERSHIP");
}
void Socket::multicast_ttl(int ttl) { setopt(s_, IPPROTO_IP, IP_MULTICAST_TTL, ttl, "IP_MULTICAST_TTL"); }
void Socket::multicast_loop(bool on) {
#ifdef _WIN32
    setopt(s_, IPPROTO_IP, IP_MULTICAST_LOOP, DWORD(on), "IP_MULTICAST_LOOP");
#else
    setopt(s_, IPPROTO_IP, IP_MULTICAST_LOOP, static_cast<unsigned char>(on), "IP_MULTICAST_LOOP");
#endif
}
void Socket::multicast_interface(const std::string& iface) {
    in_addr a = make_addr(iface, 0).sin_addr;
    setopt(s_, IPPROTO_IP, IP_MULTICAST_IF, a, "IP_MULTICAST_IF");
}

bool Socket::wait_readable(int timeout_ms) const {
    if (s_ == kInvalid) return false;
#ifdef _WIN32
    WSAPOLLFD p{};
    p.fd = s_;
    p.events = POLLRDNORM;
    int r = WSAPoll(&p, 1, timeout_ms);
#else
    pollfd p{};
    p.fd = s_;
    p.events = POLLIN;
    int r = ::poll(&p, 1, timeout_ms);
#endif
    return r > 0;
}

Socket Socket::accept(sockaddr_in* peer) {
    sockaddr_in a{};
    socklen_t len = sizeof a;
    socket_t c = ::accept(s_, reinterpret_cast<sockaddr*>(&a), &len);
    if (peer) *peer = a;
    return Socket(c);
}

bool Socket::connect(const std::string& host, uint16_t port, int timeout_ms) {
    sockaddr_in a = make_addr(host, port);
#ifdef _WIN32
    u_long nb = 1;
    ioctlsocket(s_, FIONBIO, &nb);
#else
    int fl = fcntl(s_, F_GETFL, 0);
    fcntl(s_, F_SETFL, fl | O_NONBLOCK);
#endif
    int r = ::connect(s_, reinterpret_cast<sockaddr*>(&a), sizeof a);
    bool ok = r == 0;
    if (!ok) {
#ifdef _WIN32
        WSAPOLLFD p{};
        p.fd = s_;
        p.events = POLLWRNORM;
        if (WSAPoll(&p, 1, timeout_ms) > 0 && !(p.revents & (POLLERR | POLLHUP))) ok = true;
#else
        pollfd p{};
        p.fd = s_;
        p.events = POLLOUT;
        if (::poll(&p, 1, timeout_ms) > 0) {
            int err = 0;
            socklen_t el = sizeof err;
            getsockopt(s_, SOL_SOCKET, SO_ERROR, &err, &el);
            ok = err == 0;
        }
#endif
    }
#ifdef _WIN32
    nb = 0;
    ioctlsocket(s_, FIONBIO, &nb);
#else
    fcntl(s_, F_SETFL, fl);
#endif
    return ok;
}

int Socket::send_to(const uint8_t* data, size_t n, const sockaddr_in& to) {
    return static_cast<int>(::sendto(s_, reinterpret_cast<const char*>(data), static_cast<int>(n), 0,
                                     reinterpret_cast<const sockaddr*>(&to), sizeof to));
}

int Socket::recv_from(uint8_t* buf, size_t n, sockaddr_in* from) {
    sockaddr_in a{};
    socklen_t len = sizeof a;
    int r = static_cast<int>(::recvfrom(s_, reinterpret_cast<char*>(buf), static_cast<int>(n), 0,
                                        reinterpret_cast<sockaddr*>(&a), &len));
    if (from) *from = a;
    return r;
}

bool Socket::send_all(const char* data, size_t n) {
    size_t sent = 0;
    while (sent < n) {
#ifdef _WIN32
        int r = ::send(s_, data + sent, static_cast<int>(n - sent), 0);
#else
        int r = static_cast<int>(::send(s_, data + sent, n - sent, MSG_NOSIGNAL));
#endif
        if (r <= 0) return false;
        sent += static_cast<size_t>(r);
    }
    return true;
}

int Socket::recv(char* buf, size_t n) { return static_cast<int>(::recv(s_, buf, static_cast<int>(n), 0)); }

}  // namespace hmisim::net
