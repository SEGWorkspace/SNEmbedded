/*
 * thor_receiver - reference receiver for the target (DRIVE Thor, Jetson, any Linux or Windows PC).
 *
 * Listens for the simulator's PDUs, checks E2E and deadlines, and prints every signal that
 * changed. Use it to confirm the Ethernet link before wiring the real HMI application.
 *
 *   hmi_thor_receiver [--port 50000] [--someip] [--mcast 239.1.1.1] [--all]
 */
#include <stdio.h>
#include <string.h>

#include "hmi_db.h"
#include "hmi_target.h"
#include "hmi_udp.h"

static uint8_t last[HMI_DB_PDU_COUNT][64];
static uint8_t seen[HMI_DB_PDU_COUNT];
static hmi_rx_state_t state[HMI_DB_PDU_COUNT];

static void handle(const hmi_pdu_def_t *p, const uint8_t *data, uint32_t len, int print_all) {
    size_t idx = (size_t)(p - hmi_db_pdus);
    uint8_t buf[64] = {0};
    uint16_t i;
    if (len > sizeof buf) len = sizeof buf;
    memcpy(buf, data, len);
    hmi_rx_seen(&state[idx], hmi_now_ms());
    if (!hmi_e2e_check(p, buf)) {
        state[idx].e2e_errors++;
        printf("[E2E] %s CRC error (%u so far)\n", p->name, state[idx].e2e_errors);
    }
    for (i = 0; i < p->signal_count; ++i) {
        double v = hmi_get(p, buf, i);
        double old = seen[idx] ? hmi_get(p, last[idx], i) : -1e300;
        if (print_all || v != old) printf("%-20s %-22s = %g\n", p->name, p->signals[i].name, v);
    }
    memcpy(last[idx], buf, sizeof buf);
    seen[idx] = 1;
    fflush(stdout);
}

int main(int argc, char **argv) {
    uint16_t port = 50000;
    int someip = 0, print_all = 0, i;
    const char *mcast = NULL;
    uint8_t buf[65536];
    hmi_sock_t s;
    for (i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--port") && i + 1 < argc) port = (uint16_t)atoi(argv[++i]);
        else if (!strcmp(argv[i], "--someip")) someip = 1;
        else if (!strcmp(argv[i], "--mcast") && i + 1 < argc) mcast = argv[++i];
        else if (!strcmp(argv[i], "--all")) print_all = 1;
        else {
            printf("usage: %s [--port 50000] [--someip] [--mcast group] [--all]\n", argv[0]);
            return 2;
        }
    }
    s = hmi_udp_open(port, mcast);
    if (s == HMI_BAD_SOCK) {
        fprintf(stderr, "cannot open UDP port %u\n", port);
        return 1;
    }
    printf("hmi_thor_receiver %s: listening on UDP %u (%s), %u PDUs known\n", HMI_TARGET_VERSION, port,
           someip ? "SOME/IP" : "SoAd", (unsigned)HMI_DB_PDU_COUNT);
    for (;;) {
        struct sockaddr_in from;
        size_t off = 0;
        hmi_frame_t f;
        int n = hmi_udp_recv(s, buf, sizeof buf, &from, 100), r;
        uint64_t now = hmi_now_ms();
        size_t k;
        for (k = 0; k < HMI_DB_PDU_COUNT; ++k)
            if (hmi_db_pdus[k].direction == HMI_DIR_TX && seen[k] && hmi_rx_check_timeout(&hmi_db_pdus[k], &state[k], now))
                printf("[TIMEOUT] %s\n", hmi_db_pdus[k].name);
        if (n <= 0) continue;
        while ((r = someip ? hmi_someip_next(buf, (size_t)n, &off, &f) : hmi_soad_next(buf, (size_t)n, &off, &f)) == 1) {
            const hmi_pdu_def_t *p = someip ? hmi_find_pdu_someip(hmi_db_pdus, HMI_DB_PDU_COUNT, f.service, f.method)
                                            : hmi_find_pdu(hmi_db_pdus, HMI_DB_PDU_COUNT, f.id);
            if (p) handle(p, f.payload, f.length, print_all);
            else printf("unknown PDU 0x%X (%u bytes)\n", someip ? ((unsigned)f.service << 16 | f.method) : f.id, f.length);
        }
        if (r < 0) printf("malformed datagram (%d bytes)\n", n);
    }
}
