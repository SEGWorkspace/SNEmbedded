/* hmi_target - see hmi_target.h */
#include "hmi_target.h"

#include <math.h>
#include <string.h>

/* bit position (byte*8 + bit) of bit i (0 = LSB) of a signal */
static int bit_pos(const hmi_signal_def_t *s, int i) {
    if (s->byte_order == HMI_INTEL) return (int)s->start_bit + i;
    /* Motorola: start at the MSB, walk towards the LSB in sawtooth order */
    int pos = s->start_bit;
    int steps = (int)s->length - 1 - i;
    while (steps-- > 0) pos = (pos % 8 == 0) ? pos + 15 : pos - 1;
    return pos;
}

uint64_t hmi_extract_raw(const uint8_t *data, uint16_t pdu_len, const hmi_signal_def_t *s) {
    uint64_t raw = 0;
    int i;
    for (i = 0; i < s->length; ++i) {
        int b = bit_pos(s, i);
        if (b < 0 || b >= (int)pdu_len * 8) continue;
        if ((data[b / 8] >> (b % 8)) & 1u) raw |= (uint64_t)1 << i;
    }
    return raw;
}

void hmi_insert_raw(uint8_t *data, uint16_t pdu_len, const hmi_signal_def_t *s, uint64_t raw) {
    int i;
    for (i = 0; i < s->length; ++i) {
        int b = bit_pos(s, i);
        uint8_t m;
        if (b < 0 || b >= (int)pdu_len * 8) continue;
        m = (uint8_t)(1u << (b % 8));
        if ((raw >> i) & 1u) data[b / 8] |= m;
        else data[b / 8] &= (uint8_t)~m;
    }
}

double hmi_raw_to_phys(const hmi_signal_def_t *s, uint64_t raw) {
    double v;
    if (s->value_type == HMI_FLOAT32) {
        uint32_t u = (uint32_t)raw;
        float f;
        memcpy(&f, &u, 4);
        v = f;
    } else if (s->value_type == HMI_FLOAT64) {
        memcpy(&v, &raw, 8);
    } else if (s->value_type == HMI_SIGNED && s->length < 64 && ((raw >> (s->length - 1)) & 1u)) {
        v = (double)((int64_t)raw - ((int64_t)1 << s->length));
    } else if (s->value_type == HMI_SIGNED) {
        v = (double)(int64_t)raw;
    } else {
        v = (double)raw;
    }
    return v * s->factor + s->offset;
}

uint64_t hmi_phys_to_raw(const hmi_signal_def_t *s, double phys) {
    double scaled;
    if (phys < s->minimum) phys = s->minimum;
    if (phys > s->maximum) phys = s->maximum;
    scaled = (phys - s->offset) / s->factor;
    if (s->value_type == HMI_FLOAT32) {
        float f = (float)scaled;
        uint32_t u;
        memcpy(&u, &f, 4);
        return u;
    }
    if (s->value_type == HMI_FLOAT64) {
        uint64_t u;
        memcpy(&u, &scaled, 8);
        return u;
    }
    {
        int64_t r = (int64_t)llround(scaled);
        uint64_t mask = s->length >= 64 ? ~(uint64_t)0 : (((uint64_t)1 << s->length) - 1);
        if (s->value_type == HMI_SIGNED) {
            int64_t lo = -((int64_t)1 << (s->length - 1)), hi = ((int64_t)1 << (s->length - 1)) - 1;
            if (r < lo) r = lo;
            if (r > hi) r = hi;
        } else {
            if (r < 0) r = 0;
            if (s->length < 64 && (uint64_t)r > mask) r = (int64_t)mask;
        }
        return (uint64_t)r & mask;
    }
}

double hmi_get(const hmi_pdu_def_t *p, const uint8_t *data, uint16_t index) {
    if (index >= p->signal_count) return 0.0;
    return hmi_raw_to_phys(&p->signals[index], hmi_extract_raw(data, p->length, &p->signals[index]));
}

void hmi_set(const hmi_pdu_def_t *p, uint8_t *data, uint16_t index, double phys) {
    if (index >= p->signal_count) return;
    hmi_insert_raw(data, p->length, &p->signals[index], hmi_phys_to_raw(&p->signals[index], phys));
}

void hmi_pdu_init(const hmi_pdu_def_t *p, uint8_t *data) {
    uint16_t i;
    memset(data, 0, p->length);
    for (i = 0; i < p->signal_count; ++i) hmi_set(p, data, i, p->signals[i].initial);
}

int hmi_signal_index(const hmi_pdu_def_t *p, const char *name) {
    uint16_t i;
    for (i = 0; i < p->signal_count; ++i)
        if (strcmp(p->signals[i].name, name) == 0) return (int)i;
    return -1;
}

/* ------------------------------------------------------------------ E2E */
uint8_t hmi_crc8_j1850(const uint8_t *data, size_t n, uint8_t crc) {
    size_t i;
    int b;
    for (i = 0; i < n; ++i) {
        crc ^= data[i];
        for (b = 0; b < 8; ++b) crc = (crc & 0x80u) ? (uint8_t)((crc << 1) ^ 0x1Du) : (uint8_t)(crc << 1);
    }
    return (uint8_t)(crc ^ 0xFFu);
}

static uint8_t e2e_crc(const hmi_pdu_def_t *p, const uint8_t *data) {
    uint8_t buf[2 + 4096];
    uint16_t n = p->length > 4096 ? 4096 : p->length;
    buf[0] = (uint8_t)(p->data_id & 0xFFu);
    buf[1] = (uint8_t)(p->data_id >> 8);
    memcpy(buf + 2, data, n);
    if (p->crc_index >= 0) hmi_insert_raw(buf + 2, n, &p->signals[p->crc_index], 0);
    return hmi_crc8_j1850(buf, (size_t)n + 2u, 0xFF);
}

void hmi_e2e_protect(const hmi_pdu_def_t *p, uint8_t *data, uint32_t counter) {
    if (p->counter_index >= 0) {
        const hmi_signal_def_t *c = &p->signals[p->counter_index];
        uint64_t mod = c->length >= 32 ? ((uint64_t)1 << 32) : ((uint64_t)1 << c->length);
        hmi_insert_raw(data, p->length, c, (uint64_t)counter % mod);
    }
    if (p->crc_index >= 0) {
        const hmi_signal_def_t *c = &p->signals[p->crc_index];
        uint64_t mask = ((uint64_t)1 << (c->length < 8 ? c->length : 8)) - 1;
        hmi_insert_raw(data, p->length, c, e2e_crc(p, data) & mask);
    }
}

int hmi_e2e_check(const hmi_pdu_def_t *p, const uint8_t *data) {
    const hmi_signal_def_t *c;
    uint64_t mask;
    if (p->crc_index < 0) return 1;
    c = &p->signals[p->crc_index];
    mask = ((uint64_t)1 << (c->length < 8 ? c->length : 8)) - 1;
    return hmi_extract_raw(data, p->length, c) == (e2e_crc(p, data) & mask);
}

/* ------------------------------------------------------------------ framing */
static void put16(uint8_t *b, uint16_t v) { b[0] = (uint8_t)(v >> 8); b[1] = (uint8_t)v; }
static void put32(uint8_t *b, uint32_t v) { put16(b, (uint16_t)(v >> 16)); put16(b + 2, (uint16_t)v); }
static uint16_t get16(const uint8_t *b) { return (uint16_t)((b[0] << 8) | b[1]); }
static uint32_t get32(const uint8_t *b) { return ((uint32_t)get16(b) << 16) | get16(b + 2); }

size_t hmi_soad_pack(uint8_t *out, size_t cap, uint32_t id, const uint8_t *payload, uint32_t len) {
    if (cap < 8u + len) return 0;
    put32(out, id);
    put32(out + 4, len);
    if (len) memcpy(out + 8, payload, len);
    return 8u + len;
}

int hmi_soad_next(const uint8_t *buf, size_t len, size_t *offset, hmi_frame_t *out) {
    uint32_t plen;
    if (*offset >= len) return 0;
    if (len - *offset < 8) return -1;
    plen = get32(buf + *offset + 4);
    if (len - *offset - 8 < plen) return -1;
    memset(out, 0, sizeof *out);
    out->id = get32(buf + *offset);
    out->payload = buf + *offset + 8;
    out->length = plen;
    *offset += 8u + plen;
    return 1;
}

size_t hmi_someip_pack(uint8_t *out, size_t cap, uint16_t service, uint16_t method, uint16_t client,
                       uint16_t session, const uint8_t *payload, uint32_t len) {
    if (cap < 16u + len) return 0;
    put16(out, service);
    put16(out + 2, method);
    put32(out + 4, len + 8u);
    put16(out + 8, client);
    put16(out + 10, session);
    out[12] = 1;    /* protocol version */
    out[13] = 1;    /* interface version */
    out[14] = 0x02; /* notification */
    out[15] = 0;    /* E_OK */
    if (len) memcpy(out + 16, payload, len);
    return 16u + len;
}

int hmi_someip_next(const uint8_t *buf, size_t len, size_t *offset, hmi_frame_t *out) {
    uint32_t mlen;
    if (*offset >= len) return 0;
    if (len - *offset < 16) return -1;
    mlen = get32(buf + *offset + 4);
    if (mlen < 8 || len - *offset - 8 < mlen) return -1;
    memset(out, 0, sizeof *out);
    out->service = get16(buf + *offset);
    out->method = get16(buf + *offset + 2);
    out->payload = buf + *offset + 16;
    out->length = mlen - 8u;
    *offset += 8u + mlen;
    return 1;
}

const hmi_pdu_def_t *hmi_find_pdu(const hmi_pdu_def_t *t, size_t n, uint32_t id) {
    size_t i;
    for (i = 0; i < n; ++i)
        if (t[i].id == id) return &t[i];
    return NULL;
}

const hmi_pdu_def_t *hmi_find_pdu_someip(const hmi_pdu_def_t *t, size_t n, uint16_t service, uint16_t method) {
    size_t i;
    for (i = 0; i < n; ++i)
        if (t[i].someip_service == service && t[i].someip_method == method) return &t[i];
    return NULL;
}

void hmi_rx_seen(hmi_rx_state_t *st, uint64_t now_ms) {
    st->last_rx_ms = now_ms;
    st->timed_out = 0;
    st->rx_count++;
}

int hmi_rx_check_timeout(const hmi_pdu_def_t *p, hmi_rx_state_t *st, uint64_t now_ms) {
    uint32_t limit = p->timeout_ms ? p->timeout_ms : (p->cycle_ms ? p->cycle_ms * 5u : 0u);
    if (!limit || st->timed_out) return 0;
    if (now_ms - st->last_rx_ms > limit) {
        st->timed_out = 1;
        return 1;
    }
    return 0;
}
