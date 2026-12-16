// Pack physical signal values into PDU bytes and back, plus E2E protection (alive counter + CRC-8).
#pragma once

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

#include "hmisim/signal_db.hpp"

namespace hmisim {

using Bytes = std::vector<uint8_t>;
using ValueMap = std::unordered_map<std::string, double>;

uint64_t physical_to_raw(const Signal& s, double phys);
double raw_to_physical(const Signal& s, uint64_t raw);

void insert_raw(Bytes& data, const Signal& s, uint64_t raw, int pdu_length);
uint64_t extract_raw(const Bytes& data, const Signal& s, int pdu_length);

// Build a payload; signals missing from values use their initial value.
Bytes encode_pdu(const Pdu& pdu, const ValueMap& values);
// Decode a payload; a short payload is padded with zeros as AUTOSAR COM does.
ValueMap decode_pdu(const Pdu& pdu, const Bytes& data);

// CRC-8 SAE J1850 (poly 0x1D, init 0xFF, xor-out 0xFF) as used by AUTOSAR E2E profile 1.
uint8_t crc8_j1850(const uint8_t* data, size_t n, uint8_t crc = 0xFF);
uint8_t e2e_crc(const Pdu& pdu, const Bytes& data);
void apply_e2e(const Pdu& pdu, Bytes& data, uint32_t counter);
bool check_e2e(const Pdu& pdu, const Bytes& data);

std::string to_hex(const Bytes& b, char sep = ' ');
Bytes from_hex(const std::string& s);

}  // namespace hmisim
