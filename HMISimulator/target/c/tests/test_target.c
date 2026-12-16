/* Unit tests for the C99 target library. Vectors match the C++ engine tests. */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "hmi_db.h"
#include "hmi_target.h"

static int failures = 0, checks = 0;
#define CHECK(c)                                                              \
    do {                                                                      \
        ++checks;                                                             \
        if (!(c)) {                                                           \
            ++failures;                                                       \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #c);               \
        }                                                                     \
    } while (0)
#define NEAR(a, b) CHECK(fabs((a) - (b)) < 1e-6)

static void test_intel_motorola(void) {
    hmi_signal_def_t intel = {"I", 4, 12, HMI_INTEL, HMI_UNSIGNED, 1, 0, 0, 4095, 0};
    hmi_signal_def_t moto = {"M", 7, 16, HMI_MOTOROLA, HMI_UNSIGNED, 1, 0, 0, 65535, 0};
    uint8_t d[8] = {0};
    hmi_insert_raw(d, 8, &intel, 0xABC);
    CHECK(d[0] == 0xC0 && d[1] == 0xAB);
    CHECK(hmi_extract_raw(d, 8, &intel) == 0xABC);
    memset(d, 0, 8);
    hmi_insert_raw(d, 8, &moto, 0x1234);
    CHECK(d[0] == 0x12 && d[1] == 0x34);
    CHECK(hmi_extract_raw(d, 8, &moto) == 0x1234);
}

static void test_scaling_signed(void) {
    hmi_signal_def_t s = {"T", 0, 8, HMI_INTEL, HMI_SIGNED, 0.5, -10, -74, 53.5, 0};
    uint8_t d[1] = {0};
    hmi_insert_raw(d, 1, &s, hmi_phys_to_raw(&s, -20));
    CHECK(d[0] == 0xEC); /* raw -20 */
    NEAR(hmi_raw_to_phys(&s, hmi_extract_raw(d, 1, &s)), -20);
    hmi_insert_raw(d, 1, &s, hmi_phys_to_raw(&s, 1000)); /* clamped */
    NEAR(hmi_raw_to_phys(&s, hmi_extract_raw(d, 1, &s)), 53.5);
}

static void test_crc(void) {
    const uint8_t v[] = {0x00, 0x00, 0x00, 0x00};
    const uint8_t w[] = {0xF2, 0x01, 0x83};
    CHECK(hmi_crc8_j1850(v, 4, 0xFF) == 0x59);
    CHECK(hmi_crc8_j1850(w, 3, 0xFF) == 0x37);
}

static void test_generated_tables(void) {
    const hmi_pdu_def_t *p = hmi_find_pdu(hmi_db_pdus, HMI_DB_PDU_COUNT, HMI_PDU_VEH_POWERTRAIN_ID);
    uint8_t d[8];
    CHECK(p != NULL);
    hmi_pdu_init(p, d);
    hmi_set(p, d, HMI_SIG_VEHICLESPEED, 123.45);
    hmi_set(p, d, HMI_SIG_GEARPOSITION, HMI_GEARPOSITION_D);
    NEAR(hmi_get(p, d, HMI_SIG_VEHICLESPEED), 123.45);
    NEAR(hmi_get(p, d, HMI_SIG_GEARPOSITION), HMI_GEARPOSITION_D);
    CHECK(hmi_signal_index(p, "AccelPedal") == HMI_SIG_ACCELPEDAL);
}

static void test_e2e_and_framing(void) {
    const hmi_pdu_def_t *p = &hmi_db_pdus[HMI_PDU_HMI_STEERINGWHEEL_IDX];
    uint8_t d[8], buf[64];
    size_t n, off = 0;
    hmi_frame_t f;
    hmi_pdu_init(p, d);
    hmi_set(p, d, HMI_SIG_SWC_VOLUMEUP, 1);
    hmi_e2e_protect(p, d, 5);
    CHECK(hmi_e2e_check(p, d) == 1);
    NEAR(hmi_get(p, d, HMI_SIG_SWC_COUNTER), 5);
    d[0] ^= 0x02; /* corrupt */
    CHECK(hmi_e2e_check(p, d) == 0);
    n = hmi_soad_pack(buf, sizeof buf, p->id, d, 8);
    n += hmi_soad_pack(buf + n, sizeof buf - n, 0x120, d, 8);
    CHECK(n == 32);
    CHECK(hmi_soad_next(buf, n, &off, &f) == 1 && f.id == 0x100 && f.length == 8);
    CHECK(hmi_soad_next(buf, n, &off, &f) == 1 && f.id == 0x120);
    CHECK(hmi_soad_next(buf, n, &off, &f) == 0);
    off = 0;
    n = hmi_someip_pack(buf, sizeof buf, 0x6001, 0x8001, 0x100, 7, d, 8);
    CHECK(n == 24);
    CHECK(hmi_someip_next(buf, n, &off, &f) == 1 && f.service == 0x6001 && f.method == 0x8001 && f.length == 8);
    CHECK(hmi_find_pdu_someip(hmi_db_pdus, HMI_DB_PDU_COUNT, 0x6001, 0x8001) == p);
}

static void test_timeout(void) {
    const hmi_pdu_def_t *p = &hmi_db_pdus[HMI_PDU_TGT_DISPLAYSTATUS_IDX];
    hmi_rx_state_t st = {0, 0, 0, 0};
    hmi_rx_seen(&st, 1000);
    CHECK(hmi_rx_check_timeout(p, &st, 1400) == 0);
    CHECK(hmi_rx_check_timeout(p, &st, 1600) == 1);
    CHECK(hmi_rx_check_timeout(p, &st, 1700) == 0); /* only once */
    hmi_rx_seen(&st, 1800);
    CHECK(st.timed_out == 0);
}

int main(void) {
    test_intel_motorola();
    test_scaling_signed();
    test_crc();
    test_generated_tables();
    test_e2e_and_framing();
    test_timeout();
    printf("%d checks, %d failures\n", checks, failures);
    return failures ? 1 : 0;
}
