/*
 * hmi_target - C99 target-side library for the Magna HMI HIL Simulator.
 *
 * Runs on the device under test (NVIDIA DRIVE Thor, Jetson, any Linux/QNX ECU, or Windows).
 * It decodes the PDUs the simulator sends (AUTOSAR SoAd header or SOME/IP), packs feedback
 * PDUs, and checks/protects E2E counters and CRCs. No heap, no third-party code.
 *
 * PDU and signal tables are generated from the simulator database:
 *     hmisim export-c --db config/magna_hmi.json -o target/c/generated
 *
 * Bit layout (same as the simulator and DBC):
 *   HMI_INTEL     start_bit is the least significant bit
 *   HMI_MOTOROLA  start_bit is the most significant bit, sawtooth numbering
 */
#ifndef HMI_TARGET_H
#define HMI_TARGET_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define HMI_TARGET_VERSION "1.0.0"

enum { HMI_INTEL = 0, HMI_MOTOROLA = 1 };
enum { HMI_UNSIGNED = 0, HMI_SIGNED = 1, HMI_FLOAT32 = 2, HMI_FLOAT64 = 3 };
enum { HMI_DIR_TX = 0, HMI_DIR_RX = 1 }; /* as seen from the simulator (HMI box) */

typedef struct {
    const char *name;
    uint16_t start_bit;
    uint8_t length;
    uint8_t byte_order;
    uint8_t value_type;
    double factor;
    double offset;
    double minimum;
    double maximum;
    double initial;
} hmi_signal_def_t;

typedef struct {
    const char *name;
    uint32_t id;
    uint16_t length;
    uint8_t direction;
    uint32_t cycle_ms;
    uint32_t timeout_ms;
    uint16_t someip_service;
    uint16_t someip_method;
    const hmi_signal_def_t *signals;
    uint16_t signal_count;
    int16_t counter_index; /* E2E alive counter signal index, -1 = none */
    int16_t crc_index;     /* E2E CRC signal index, -1 = none */
    uint16_t data_id;
} hmi_pdu_def_t;

/* ------------------------------------------------------------------ signals */
uint64_t hmi_extract_raw(const uint8_t *data, uint16_t pdu_len, const hmi_signal_def_t *sig);
void hmi_insert_raw(uint8_t *data, uint16_t pdu_len, const hmi_signal_def_t *sig, uint64_t raw);
double hmi_raw_to_phys(const hmi_signal_def_t *sig, uint64_t raw);
uint64_t hmi_phys_to_raw(const hmi_signal_def_t *sig, double phys);

/* physical value of signal `index` of `pdu` in `data` (data must hold pdu->length bytes) */
double hmi_get(const hmi_pdu_def_t *pdu, const uint8_t *data, uint16_t index);
/* write a physical value (clamped to the signal range) */
void hmi_set(const hmi_pdu_def_t *pdu, uint8_t *data, uint16_t index, double phys);
/* fill a payload with every signal's initial value */
void hmi_pdu_init(const hmi_pdu_def_t *pdu, uint8_t *data);
/* signal index by name, -1 when not found */
int hmi_signal_index(const hmi_pdu_def_t *pdu, const char *name);

/* ------------------------------------------------------------------ E2E */
uint8_t hmi_crc8_j1850(const uint8_t *data, size_t n, uint8_t init);
/* writes the alive counter and CRC (if the PDU has them) */
void hmi_e2e_protect(const hmi_pdu_def_t *pdu, uint8_t *data, uint32_t counter);
/* 1 = CRC ok or PDU has no CRC, 0 = CRC mismatch */
int hmi_e2e_check(const hmi_pdu_def_t *pdu, const uint8_t *data);

/* ------------------------------------------------------------------ framing */
typedef struct {
    uint32_t id;           /* SoAd PDU id */
    uint16_t service;      /* SOME/IP service id */
    uint16_t method;       /* SOME/IP method / event id */
    const uint8_t *payload;
    uint32_t length;
} hmi_frame_t;

/* AUTOSAR SoAd: 4-byte id + 4-byte length (big endian) + payload. Returns bytes written, 0 if no room. */
size_t hmi_soad_pack(uint8_t *out, size_t cap, uint32_t id, const uint8_t *payload, uint32_t len);
/* Walk the PDUs of a datagram. Start with *offset = 0. Returns 1 while a frame was read, 0 at the end,
 * -1 on a malformed buffer. */
int hmi_soad_next(const uint8_t *buf, size_t len, size_t *offset, hmi_frame_t *out);

/* SOME/IP notification (message type 0x02). Returns bytes written, 0 if no room. */
size_t hmi_someip_pack(uint8_t *out, size_t cap, uint16_t service, uint16_t method, uint16_t client,
                       uint16_t session, const uint8_t *payload, uint32_t len);
int hmi_someip_next(const uint8_t *buf, size_t len, size_t *offset, hmi_frame_t *out);

const hmi_pdu_def_t *hmi_find_pdu(const hmi_pdu_def_t *table, size_t count, uint32_t id);
const hmi_pdu_def_t *hmi_find_pdu_someip(const hmi_pdu_def_t *table, size_t count, uint16_t service, uint16_t method);

/* ------------------------------------------------------------------ deadline monitoring */
typedef struct {
    uint64_t last_rx_ms;
    uint8_t timed_out;
    uint32_t rx_count;
    uint32_t e2e_errors;
} hmi_rx_state_t;

void hmi_rx_seen(hmi_rx_state_t *st, uint64_t now_ms);
/* returns 1 exactly once when the PDU goes into timeout */
int hmi_rx_check_timeout(const hmi_pdu_def_t *pdu, hmi_rx_state_t *st, uint64_t now_ms);

#ifdef __cplusplus
}
#endif
#endif /* HMI_TARGET_H */
