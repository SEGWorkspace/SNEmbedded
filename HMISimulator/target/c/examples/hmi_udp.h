/* Minimal UDP helpers for the examples (POSIX sockets or Winsock). */
#ifndef HMI_UDP_H
#define HMI_UDP_H

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
typedef SOCKET hmi_sock_t;
#define HMI_BAD_SOCK INVALID_SOCKET
static void hmi_sock_close(hmi_sock_t s) { closesocket(s); }
static uint64_t hmi_now_ms(void) { return (uint64_t)GetTickCount64(); }
static void hmi_sleep_ms(unsigned ms) { Sleep(ms); }
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
typedef int hmi_sock_t;
#define HMI_BAD_SOCK (-1)
static void hmi_sock_close(hmi_sock_t s) { close(s); }
static uint64_t hmi_now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}
static void hmi_sleep_ms(unsigned ms) {
    struct timespec ts;
    ts.tv_sec = ms / 1000u;
    ts.tv_nsec = (long)(ms % 1000u) * 1000000L;
    nanosleep(&ts, NULL);
}
#endif

static hmi_sock_t hmi_udp_open(uint16_t port, const char *mcast_group) {
    hmi_sock_t s;
    struct sockaddr_in a;
    int one = 1;
#ifdef _WIN32
    WSADATA d;
    WSAStartup(MAKEWORD(2, 2), &d);
#endif
    s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (s == HMI_BAD_SOCK) return s;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, (const char *)&one, sizeof one);
    setsockopt(s, SOL_SOCKET, SO_BROADCAST, (const char *)&one, sizeof one);
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons(port);
    a.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(s, (struct sockaddr *)&a, sizeof a) != 0) {
        hmi_sock_close(s);
        return HMI_BAD_SOCK;
    }
    if (mcast_group && *mcast_group) {
        struct ip_mreq m;
        inet_pton(AF_INET, mcast_group, &m.imr_multiaddr);
        m.imr_interface.s_addr = htonl(INADDR_ANY);
        setsockopt(s, IPPROTO_IP, IP_ADD_MEMBERSHIP, (const char *)&m, sizeof m);
    }
    return s;
}

/* wait up to timeout_ms; returns bytes received, 0 on timeout, <0 on error */
static int hmi_udp_recv(hmi_sock_t s, uint8_t *buf, size_t cap, struct sockaddr_in *from, unsigned timeout_ms) {
    fd_set rf;
    struct timeval tv;
#ifdef _WIN32
    int len = sizeof *from;
#else
    socklen_t len = sizeof *from;
#endif
    FD_ZERO(&rf);
    FD_SET(s, &rf);
    tv.tv_sec = (long)(timeout_ms / 1000u);
    tv.tv_usec = (long)(timeout_ms % 1000u) * 1000L;
    if (select((int)s + 1, &rf, NULL, NULL, &tv) <= 0) return 0;
    return (int)recvfrom(s, (char *)buf, (int)cap, 0, (struct sockaddr *)from, &len);
}

static int hmi_udp_send(hmi_sock_t s, const uint8_t *data, size_t n, const struct sockaddr_in *to) {
    return (int)sendto(s, (const char *)data, (int)n, 0, (const struct sockaddr *)to, sizeof *to);
}

static int hmi_parse_addr(const char *text, struct sockaddr_in *out) {
    char host[64];
    const char *c = strrchr(text, ':');
    size_t hl;
    if (!c) return 0;
    hl = (size_t)(c - text);
    if (hl == 0 || hl >= sizeof host) return 0;
    memcpy(host, text, hl);
    host[hl] = 0;
    memset(out, 0, sizeof *out);
    out->sin_family = AF_INET;
    out->sin_port = htons((uint16_t)atoi(c + 1));
    return inet_pton(AF_INET, host, &out->sin_addr) == 1;
}

#endif
