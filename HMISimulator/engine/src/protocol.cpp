#include "hmisim/protocol.hpp"

#include <cstring>
#include <random>

namespace hmisim {

static void put16(Bytes& b, uint16_t v) { b.push_back(static_cast<uint8_t>(v >> 8)); b.push_back(static_cast<uint8_t>(v)); }
static void put32(Bytes& b, uint32_t v) { put16(b, static_cast<uint16_t>(v >> 16)); put16(b, static_cast<uint16_t>(v)); }
static uint16_t get16(const uint8_t* p) { return static_cast<uint16_t>(p[0] << 8 | p[1]); }
static uint32_t get32(const uint8_t* p) { return uint32_t(get16(p)) << 16 | get16(p + 2); }

// ------------------------------------------------------------------ SoAd
Bytes soad_pack(uint32_t pdu_id, const Bytes& payload) {
    Bytes out;
    out.reserve(8 + payload.size());
    put32(out, pdu_id);
    put32(out, static_cast<uint32_t>(payload.size()));
    out.insert(out.end(), payload.begin(), payload.end());
    return out;
}

std::vector<std::pair<uint32_t, Bytes>> soad_unpack(Bytes& buf) {
    std::vector<std::pair<uint32_t, Bytes>> out;
    size_t pos = 0;
    while (buf.size() - pos >= 8) {
        uint32_t id = get32(&buf[pos]);
        uint32_t len = get32(&buf[pos + 4]);
        if (len > (1u << 20)) {
            buf.clear();
            throw ProtocolError("SoAd length " + std::to_string(len) + " is not plausible");
        }
        if (buf.size() - pos - 8 < len) break;
        out.emplace_back(id, Bytes(buf.begin() + static_cast<long>(pos + 8), buf.begin() + static_cast<long>(pos + 8 + len)));
        pos += 8 + len;
    }
    buf.erase(buf.begin(), buf.begin() + static_cast<long>(pos));
    return out;
}

// ------------------------------------------------------------------ SOME/IP
Bytes SomeIpMessage::pack() const {
    Bytes b;
    b.reserve(16 + payload.size());
    put16(b, service);
    put16(b, method);
    put32(b, static_cast<uint32_t>(payload.size() + 8));
    put16(b, client);
    put16(b, session);
    b.push_back(protocol_version);
    b.push_back(interface_version);
    b.push_back(message_type);
    b.push_back(return_code);
    b.insert(b.end(), payload.begin(), payload.end());
    return b;
}

std::vector<SomeIpMessage> someip_unpack(Bytes& buf) {
    std::vector<SomeIpMessage> out;
    size_t pos = 0;
    while (buf.size() - pos >= 16) {
        const uint8_t* p = &buf[pos];
        uint32_t len = get32(p + 4);
        if (len < 8 || len > (1u << 20)) {
            buf.clear();
            throw ProtocolError("SOME/IP length " + std::to_string(len) + " is not valid");
        }
        if (buf.size() - pos - 8 < len) break;
        SomeIpMessage m;
        m.service = get16(p);
        m.method = get16(p + 2);
        m.client = get16(p + 8);
        m.session = get16(p + 10);
        m.protocol_version = p[12];
        m.interface_version = p[13];
        m.message_type = p[14];
        m.return_code = p[15];
        m.payload.assign(p + 16, p + 8 + len);
        out.push_back(std::move(m));
        pos += 8 + len;
    }
    buf.erase(buf.begin(), buf.begin() + static_cast<long>(pos));
    return out;
}

// ------------------------------------------------------------------ SOME/IP-SD
static bool parse_ipv4(const std::string& s, uint8_t out[4]) {
    unsigned a, b, c, d;
    char tail;
    if (std::sscanf(s.c_str(), "%u.%u.%u.%u%c", &a, &b, &c, &d, &tail) != 4 || a > 255 || b > 255 || c > 255 || d > 255)
        return false;
    out[0] = static_cast<uint8_t>(a); out[1] = static_cast<uint8_t>(b);
    out[2] = static_cast<uint8_t>(c); out[3] = static_cast<uint8_t>(d);
    return true;
}

Bytes sd_pack(const std::vector<SdEntry>& entries, uint16_t session, bool reboot, bool unicast) {
    Bytes ent, opts;
    uint8_t n_options = 0;
    for (auto& e : entries) {
        uint8_t idx = e.endpoints.empty() ? 0 : n_options;
        for (auto& ep : e.endpoints) {
            uint8_t ip[4] = {0, 0, 0, 0};
            if (!parse_ipv4(ep.address, ip)) throw ProtocolError("SD endpoint needs an IPv4 address: " + ep.address);
            put16(opts, 9);
            opts.push_back(SD_OPT_IPV4_ENDPOINT);
            opts.push_back(0);
            opts.insert(opts.end(), ip, ip + 4);
            opts.push_back(0);
            opts.push_back(ep.l4);
            put16(opts, ep.port);
            ++n_options;
        }
        ent.push_back(e.type);
        ent.push_back(idx);
        ent.push_back(0);
        ent.push_back(static_cast<uint8_t>((e.endpoints.size() & 0x0F) << 4));
        put16(ent, e.service);
        put16(ent, e.instance);
        ent.push_back(e.major);
        ent.push_back(static_cast<uint8_t>(e.ttl >> 16));
        ent.push_back(static_cast<uint8_t>(e.ttl >> 8));
        ent.push_back(static_cast<uint8_t>(e.ttl));
        if (e.is_eventgroup()) {
            put16(ent, static_cast<uint16_t>(e.counter & 0x0F));
            put16(ent, e.eventgroup);
        } else {
            put32(ent, e.minor);
        }
    }
    SomeIpMessage m;
    m.service = SD_SERVICE;
    m.method = SD_METHOD;
    m.client = 0;
    m.session = session;
    m.interface_version = 1;
    m.message_type = MT_NOTIFICATION;
    m.payload.push_back(static_cast<uint8_t>((reboot ? 0x80 : 0) | (unicast ? 0x40 : 0)));
    m.payload.insert(m.payload.end(), {0, 0, 0});
    put32(m.payload, static_cast<uint32_t>(ent.size()));
    m.payload.insert(m.payload.end(), ent.begin(), ent.end());
    put32(m.payload, static_cast<uint32_t>(opts.size()));
    m.payload.insert(m.payload.end(), opts.begin(), opts.end());
    return m.pack();
}

std::vector<SdEntry> sd_unpack(const Bytes& pl) {
    if (pl.size() < 12) throw ProtocolError("SD payload too short");
    uint32_t elen = get32(&pl[4]);
    if (8 + elen + 4 > pl.size()) throw ProtocolError("SD entries length invalid");
    uint32_t olen = get32(&pl[8 + elen]);
    size_t obase = 8 + elen + 4;
    if (obase + olen > pl.size()) throw ProtocolError("SD options length invalid");
    std::vector<std::optional<SdEndpoint>> options;
    size_t p = 0;
    while (p + 3 <= olen) {
        uint16_t len = get16(&pl[obase + p]);
        uint8_t typ = pl[obase + p + 2];
        const uint8_t* body = &pl[obase + p + 3];
        if (typ == SD_OPT_IPV4_ENDPOINT && len >= 9 && p + 3 + len <= olen) {
            SdEndpoint ep;
            ep.address = std::to_string(body[1]) + "." + std::to_string(body[2]) + "." + std::to_string(body[3]) + "." +
                         std::to_string(body[4]);
            ep.l4 = body[6];
            ep.port = get16(body + 7);
            options.emplace_back(ep);
        } else {
            options.emplace_back(std::nullopt);
        }
        p += 3 + len;
    }
    std::vector<SdEntry> out;
    for (size_t i = 0; i + 16 <= elen; i += 16) {
        const uint8_t* e = &pl[8 + i];
        SdEntry x;
        x.type = e[0];
        uint8_t idx1 = e[1], idx2 = e[2], n1 = e[3] >> 4, n2 = e[3] & 0x0F;
        x.service = get16(e + 4);
        x.instance = get16(e + 6);
        x.major = e[8];
        x.ttl = uint32_t(e[9]) << 16 | uint32_t(e[10]) << 8 | e[11];
        if (x.is_eventgroup()) {
            x.counter = static_cast<uint8_t>(get16(e + 12) & 0x0F);
            x.eventgroup = get16(e + 14);
        } else {
            x.minor = get32(e + 12);
        }
        auto add = [&](int start, int n) {
            for (int k = start; k < start + n; ++k)
                if (k >= 0 && static_cast<size_t>(k) < options.size() && options[static_cast<size_t>(k)])
                    x.endpoints.push_back(*options[static_cast<size_t>(k)]);
        };
        add(idx1, n1);
        add(idx2, n2);
        out.push_back(x);
    }
    return out;
}

// ------------------------------------------------------------------ SHA-1 / Base64 (RFC 3174, RFC 4648)
std::string sha1(const std::string& msg) {
    uint32_t h[5] = {0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0};
    std::string m = msg;
    uint64_t bits = static_cast<uint64_t>(msg.size()) * 8;
    m += static_cast<char>(0x80);
    while (m.size() % 64 != 56) m += static_cast<char>(0);
    for (int i = 7; i >= 0; --i) m += static_cast<char>((bits >> (i * 8)) & 0xFF);
    auto rol = [](uint32_t v, int n) { return (v << n) | (v >> (32 - n)); };
    for (size_t off = 0; off < m.size(); off += 64) {
        uint32_t w[80];
        for (int i = 0; i < 16; ++i) {
            const auto* p = reinterpret_cast<const uint8_t*>(&m[off + static_cast<size_t>(i) * 4]);
            w[i] = uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3];
        }
        for (int i = 16; i < 80; ++i) w[i] = rol(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4];
        for (int i = 0; i < 80; ++i) {
            uint32_t f, k;
            if (i < 20) { f = (b & c) | (~b & d); k = 0x5A827999; }
            else if (i < 40) { f = b ^ c ^ d; k = 0x6ED9EBA1; }
            else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDC; }
            else { f = b ^ c ^ d; k = 0xCA62C1D6; }
            uint32_t t = rol(a, 5) + f + e + k + w[i];
            e = d; d = c; c = rol(b, 30); b = a; a = t;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e;
    }
    std::string out;
    for (uint32_t v : h)
        for (int i = 3; i >= 0; --i) out += static_cast<char>((v >> (i * 8)) & 0xFF);
    return out;
}

std::string base64_encode(const std::string& in) {
    static const char* t = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    size_t i = 0;
    while (i + 2 < in.size()) {
        uint32_t v = uint32_t(uint8_t(in[i])) << 16 | uint32_t(uint8_t(in[i + 1])) << 8 | uint8_t(in[i + 2]);
        out += t[v >> 18]; out += t[(v >> 12) & 63]; out += t[(v >> 6) & 63]; out += t[v & 63];
        i += 3;
    }
    if (i + 1 == in.size()) {
        uint32_t v = uint32_t(uint8_t(in[i])) << 16;
        out += t[v >> 18]; out += t[(v >> 12) & 63]; out += "==";
    } else if (i + 2 == in.size()) {
        uint32_t v = uint32_t(uint8_t(in[i])) << 16 | uint32_t(uint8_t(in[i + 1])) << 8;
        out += t[v >> 18]; out += t[(v >> 12) & 63]; out += t[(v >> 6) & 63]; out += '=';
    }
    return out;
}

std::string websocket_accept_key(const std::string& key) {
    return base64_encode(sha1(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"));
}

std::string ws_frame(const std::string& payload, uint8_t opcode, bool mask) {
    std::string f;
    f += static_cast<char>(0x80 | opcode);
    uint8_t mbit = mask ? 0x80 : 0;
    size_t n = payload.size();
    if (n < 126) {
        f += static_cast<char>(mbit | n);
    } else if (n < 65536) {
        f += static_cast<char>(mbit | 126);
        f += static_cast<char>(n >> 8);
        f += static_cast<char>(n & 0xFF);
    } else {
        f += static_cast<char>(mbit | 127);
        for (int i = 7; i >= 0; --i) f += static_cast<char>((static_cast<uint64_t>(n) >> (i * 8)) & 0xFF);
    }
    if (!mask) return f + payload;
    static thread_local std::mt19937 rng{std::random_device{}()};
    uint32_t k = rng();
    char key[4] = {static_cast<char>(k >> 24), static_cast<char>(k >> 16), static_cast<char>(k >> 8), static_cast<char>(k)};
    f.append(key, 4);
    for (size_t i = 0; i < n; ++i) f += static_cast<char>(payload[i] ^ key[i % 4]);
    return f;
}

std::vector<std::pair<uint8_t, std::string>> WsFrameReader::feed(const char* data, size_t n) {
    buf_.append(data, n);
    std::vector<std::pair<uint8_t, std::string>> out;
    while (buf_.size() >= 2) {
        auto b0 = static_cast<uint8_t>(buf_[0]), b1 = static_cast<uint8_t>(buf_[1]);
        bool fin = b0 & 0x80;
        uint8_t op = b0 & 0x0F;
        bool masked = b1 & 0x80;
        uint64_t len = b1 & 0x7F;
        size_t pos = 2;
        if (len == 126) {
            if (buf_.size() < 4) break;
            len = uint64_t(uint8_t(buf_[2])) << 8 | uint8_t(buf_[3]);
            pos = 4;
        } else if (len == 127) {
            if (buf_.size() < 10) break;
            len = 0;
            for (int i = 0; i < 8; ++i) len = len << 8 | uint8_t(buf_[2 + static_cast<size_t>(i)]);
            pos = 10;
        }
        if (len > (16u << 20)) throw ProtocolError("WebSocket frame too large");
        char key[4] = {0, 0, 0, 0};
        if (masked) {
            if (buf_.size() < pos + 4) break;
            std::memcpy(key, &buf_[pos], 4);
            pos += 4;
        }
        if (buf_.size() < pos + len) break;
        std::string payload = buf_.substr(pos, static_cast<size_t>(len));
        buf_.erase(0, pos + static_cast<size_t>(len));
        if (masked)
            for (size_t i = 0; i < payload.size(); ++i) payload[i] = static_cast<char>(payload[i] ^ key[i % 4]);
        if ((op == WS_TEXT || op == WS_BIN) && !fin) { frag_op_ = op; frag_ = payload; continue; }
        if (op == WS_CONT) {
            frag_ += payload;
            if (fin && frag_op_ >= 0) { out.emplace_back(static_cast<uint8_t>(frag_op_), frag_); frag_op_ = -1; frag_.clear(); }
            continue;
        }
        out.emplace_back(op, std::move(payload));
    }
    return out;
}

std::pair<std::string, uint16_t> parse_endpoint(const std::string& text, const std::string& default_host) {
    std::string t = text;
    while (!t.empty() && (t.back() == ' ' || t.back() == '/')) t.pop_back();
    if (t.rfind("ws://", 0) == 0) t = t.substr(5);
    if (t.empty()) throw ProtocolError("empty endpoint");
    try {
        if (t[0] == '[') {
            size_t e = t.find("]:");
            if (e == std::string::npos) throw ProtocolError("bad endpoint " + text);
            return {t.substr(1, e - 1), static_cast<uint16_t>(std::stoi(t.substr(e + 2)))};
        }
        size_t c = t.rfind(':');
        if (c == std::string::npos) return {default_host, static_cast<uint16_t>(std::stoi(t))};
        std::string host = t.substr(0, c);
        return {host.empty() ? default_host : host, static_cast<uint16_t>(std::stoi(t.substr(c + 1)))};
    } catch (const std::invalid_argument&) {
        throw ProtocolError("bad endpoint '" + text + "' (use host:port)");
    }
}

}  // namespace hmisim
