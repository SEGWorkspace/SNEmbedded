// Wire formats: AUTOSAR SoAd PDU header, SOME/IP, SOME/IP-SD; WebSocket framing (RFC 6455).
#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "hmisim/codec.hpp"

namespace hmisim {

class ProtocolError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------- SoAd
// 4-byte PDU id + 4-byte length (big endian), then the payload. PDUs may be concatenated.
Bytes soad_pack(uint32_t pdu_id, const Bytes& payload);
// Returns complete PDUs; incomplete tail bytes remain in buf (TCP streams).
std::vector<std::pair<uint32_t, Bytes>> soad_unpack(Bytes& buf);

// ---------------------------------------------------------------- SOME/IP
enum : uint8_t {
    MT_REQUEST = 0x00, MT_REQUEST_NO_RETURN = 0x01, MT_NOTIFICATION = 0x02, MT_RESPONSE = 0x80, MT_ERROR = 0x81
};
constexpr uint16_t SD_SERVICE = 0xFFFF;
constexpr uint16_t SD_METHOD = 0x8100;

struct SomeIpMessage {
    uint16_t service = 0, method = 0, client = 0, session = 1;
    uint8_t protocol_version = 1, interface_version = 1, message_type = MT_NOTIFICATION, return_code = 0;
    Bytes payload;
    Bytes pack() const;
};
std::vector<SomeIpMessage> someip_unpack(Bytes& buf);

// ---------------------------------------------------------------- SOME/IP-SD
enum : uint8_t { SD_FIND = 0x00, SD_OFFER = 0x01, SD_SUBSCRIBE = 0x06, SD_SUBSCRIBE_ACK = 0x07 };
constexpr uint8_t SD_OPT_IPV4_ENDPOINT = 0x04;
constexpr uint8_t L4_UDP = 0x11, L4_TCP = 0x06;

struct SdEndpoint {
    std::string address;
    uint16_t port = 0;
    uint8_t l4 = L4_UDP;
};

struct SdEntry {
    uint8_t type = SD_OFFER;
    uint16_t service = 0, instance = 1;
    uint8_t major = 1;
    uint32_t ttl = 3;
    uint32_t minor = 0;          // service entries
    uint16_t eventgroup = 0;     // eventgroup entries
    uint8_t counter = 0;
    std::vector<SdEndpoint> endpoints;
    bool is_eventgroup() const { return type == SD_SUBSCRIBE || type == SD_SUBSCRIBE_ACK; }
};

Bytes sd_pack(const std::vector<SdEntry>& entries, uint16_t session, bool reboot = true, bool unicast = true);
std::vector<SdEntry> sd_unpack(const Bytes& payload);

// ---------------------------------------------------------------- WebSocket
std::string sha1(const std::string& data);          // 20 raw bytes
std::string base64_encode(const std::string& data);
std::string websocket_accept_key(const std::string& client_key);

enum : uint8_t { WS_CONT = 0x0, WS_TEXT = 0x1, WS_BIN = 0x2, WS_CLOSE = 0x8, WS_PING = 0x9, WS_PONG = 0xA };
std::string ws_frame(const std::string& payload, uint8_t opcode = WS_TEXT, bool mask = false);

class WsFrameReader {
public:
    // Feed bytes; returns complete messages (opcode, payload). Throws ProtocolError on bad input.
    std::vector<std::pair<uint8_t, std::string>> feed(const char* data, size_t n);

private:
    std::string buf_;
    std::string frag_;
    int frag_op_ = -1;
};

// ---------------------------------------------------------------- helpers
// "host:port", ":port", "port" or "[v6]:port"
std::pair<std::string, uint16_t> parse_endpoint(const std::string& text, const std::string& default_host = "0.0.0.0");

}  // namespace hmisim
