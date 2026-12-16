#include "hmisim/codec.hpp"

#include <cmath>
#include <cstring>

namespace hmisim {

uint64_t physical_to_raw(const Signal& s, double phys) {
    phys = s.clamp(phys);
    double scaled = (phys - s.offset) / s.factor;
    if (s.value_type == ValueType::Float32) {
        float f = static_cast<float>(scaled);
        uint32_t u;
        std::memcpy(&u, &f, 4);
        return u;
    }
    if (s.value_type == ValueType::Float64) {
        uint64_t u;
        std::memcpy(&u, &scaled, 8);
        return u;
    }
    double r = std::round(scaled);
    int64_t raw;
    if (r <= static_cast<double>(s.raw_min())) raw = s.raw_min();
    else if (r >= static_cast<double>(s.raw_max())) raw = s.raw_max();
    else raw = static_cast<int64_t>(r);
    uint64_t mask = s.length >= 64 ? ~uint64_t(0) : ((uint64_t(1) << s.length) - 1);
    return static_cast<uint64_t>(raw) & mask;
}

double raw_to_physical(const Signal& s, uint64_t raw) {
    double v;
    if (s.value_type == ValueType::Float32) {
        uint32_t u = static_cast<uint32_t>(raw);
        float f;
        std::memcpy(&f, &u, 4);
        v = f;
    } else if (s.value_type == ValueType::Float64) {
        std::memcpy(&v, &raw, 8);
    } else if (s.value_type == ValueType::Signed && s.length < 64 && (raw >> (s.length - 1)) & 1) {
        v = static_cast<double>(static_cast<int64_t>(raw) - (int64_t(1) << s.length));
    } else if (s.value_type == ValueType::Signed) {
        v = static_cast<double>(static_cast<int64_t>(raw));
    } else {
        v = static_cast<double>(raw);
    }
    double phys = v * s.factor + s.offset;
    // remove binary noise such as 0.30000000000000004
    return std::round(phys * 1e9) / 1e9;
}

void insert_raw(Bytes& data, const Signal& s, uint64_t raw, int pdu_length) {
    auto pos = s.bit_positions(pdu_length);
    for (size_t i = 0; i < pos.size(); ++i) {
        int b = pos[i];
        uint8_t m = static_cast<uint8_t>(1u << (b % 8));
        if ((raw >> i) & 1) data[static_cast<size_t>(b / 8)] |= m;
        else data[static_cast<size_t>(b / 8)] &= static_cast<uint8_t>(~m);
    }
}

uint64_t extract_raw(const Bytes& data, const Signal& s, int pdu_length) {
    auto pos = s.bit_positions(pdu_length);
    uint64_t raw = 0;
    for (size_t i = 0; i < pos.size(); ++i) {
        int b = pos[i];
        if (static_cast<size_t>(b / 8) < data.size() && (data[static_cast<size_t>(b / 8)] >> (b % 8)) & 1)
            raw |= uint64_t(1) << i;
    }
    return raw;
}

Bytes encode_pdu(const Pdu& pdu, const ValueMap& values) {
    Bytes data(static_cast<size_t>(pdu.length), 0);
    for (auto& s : pdu.signals) {
        auto it = values.find(s.name);
        double v = it == values.end() ? s.initial : it->second;
        insert_raw(data, s, physical_to_raw(s, v), pdu.length);
    }
    return data;
}

ValueMap decode_pdu(const Pdu& pdu, const Bytes& in) {
    Bytes data = in;
    data.resize(static_cast<size_t>(pdu.length), 0);
    ValueMap out;
    for (auto& s : pdu.signals) out[s.name] = raw_to_physical(s, extract_raw(data, s, pdu.length));
    return out;
}

uint8_t crc8_j1850(const uint8_t* data, size_t n, uint8_t crc) {
    for (size_t i = 0; i < n; ++i) {
        crc ^= data[i];
        for (int b = 0; b < 8; ++b) crc = (crc & 0x80) ? static_cast<uint8_t>((crc << 1) ^ 0x1D) : static_cast<uint8_t>(crc << 1);
    }
    return crc ^ 0xFF;
}

uint8_t e2e_crc(const Pdu& pdu, const Bytes& in) {
    Bytes data = in;
    data.resize(static_cast<size_t>(pdu.length), 0);
    const Signal* cs = pdu.signal(pdu.e2e->crc_signal);
    if (cs) insert_raw(data, *cs, 0, pdu.length);
    Bytes buf;
    buf.push_back(static_cast<uint8_t>(pdu.e2e->data_id & 0xFF));
    buf.push_back(static_cast<uint8_t>(pdu.e2e->data_id >> 8));
    buf.insert(buf.end(), data.begin(), data.end());
    return crc8_j1850(buf.data(), buf.size());
}

void apply_e2e(const Pdu& pdu, Bytes& data, uint32_t counter) {
    if (!pdu.e2e) return;
    if (const Signal* c = pdu.signal(pdu.e2e->counter_signal)) {
        uint64_t mod = c->length >= 32 ? (uint64_t(1) << 32) : (uint64_t(1) << c->length);
        insert_raw(data, *c, counter % mod, pdu.length);
    }
    if (const Signal* c = pdu.signal(pdu.e2e->crc_signal)) {
        uint64_t mask = (uint64_t(1) << std::min(c->length, 8)) - 1;
        insert_raw(data, *c, e2e_crc(pdu, data) & mask, pdu.length);
    }
}

bool check_e2e(const Pdu& pdu, const Bytes& data) {
    if (!pdu.e2e || pdu.e2e->crc_signal.empty()) return true;
    const Signal* c = pdu.signal(pdu.e2e->crc_signal);
    if (!c || data.size() < static_cast<size_t>(pdu.length)) return false;
    uint64_t mask = (uint64_t(1) << std::min(c->length, 8)) - 1;
    return extract_raw(data, *c, pdu.length) == (e2e_crc(pdu, data) & mask);
}

std::string to_hex(const Bytes& b, char sep) {
    static const char* d = "0123456789ABCDEF";
    std::string out;
    for (size_t i = 0; i < b.size(); ++i) {
        if (i && sep) out += sep;
        out += d[b[i] >> 4];
        out += d[b[i] & 0xF];
    }
    return out;
}

Bytes from_hex(const std::string& s) {
    Bytes out;
    int hi = -1;
    for (char c : s) {
        int v;
        if (c >= '0' && c <= '9') v = c - '0';
        else if (c >= 'a' && c <= 'f') v = c - 'a' + 10;
        else if (c >= 'A' && c <= 'F') v = c - 'A' + 10;
        else continue;
        if (hi < 0) hi = v;
        else { out.push_back(static_cast<uint8_t>(hi << 4 | v)); hi = -1; }
    }
    return out;
}

}  // namespace hmisim
