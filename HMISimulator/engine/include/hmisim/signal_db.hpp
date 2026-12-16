// Signal database: signals, PDUs, driver controls, transports and vehicle model settings.
//
// Bit layout follows the DBC convention:
//   intel    (little endian): start_bit is the least significant bit of the signal.
//   motorola (big endian):    start_bit is the most significant bit, sawtooth numbering
//                             (byte * 8 + bit, bit 7 = MSB of the byte).
#pragma once

#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

#include "hmisim/json.hpp"

namespace hmisim {

class DatabaseError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

enum class ByteOrder { Intel, Motorola };
enum class ValueType { Unsigned, Signed, Float32, Float64 };
enum class Direction { Tx, Rx };

struct Signal {
    std::string name;
    int start_bit = 0;
    int length = 1;
    ByteOrder byte_order = ByteOrder::Intel;
    ValueType value_type = ValueType::Unsigned;
    double factor = 1.0;
    double offset = 0.0;
    std::optional<double> minimum;
    std::optional<double> maximum;
    std::string unit;
    double initial = 0.0;
    std::map<int64_t, std::string> enums;   // raw value -> label
    std::string description;
    std::string vss;                         // COVESA VSS path, e.g. Vehicle.Speed
    std::string pdu;                         // owning PDU (filled by the database)

    bool is_float() const { return value_type == ValueType::Float32 || value_type == ValueType::Float64; }
    int64_t raw_min() const;
    int64_t raw_max() const;
    double phys_min() const;
    double phys_max() const;
    std::optional<int64_t> enum_raw(const std::string& label) const;
    // number, numeric string (incl. 0x..) or enum label -> clamped physical value
    double to_physical(const Json& value) const;
    double clamp(double phys) const;
    std::string format(double phys) const;           // "48.5 km/h" or enum label
    std::optional<std::string> enum_label(double phys) const;
    std::vector<int> bit_positions(int pdu_length) const;   // LSB first, byte*8+bit
    Json to_json() const;
};

struct E2EConfig {
    std::string counter_signal;
    std::string crc_signal;
    uint16_t data_id = 0;
};

struct Pdu {
    std::string name;
    uint32_t id = 0;
    int length = 8;
    Direction direction = Direction::Tx;
    double cycle_ms = 0;          // 0 = event only
    bool send_on_change = true;
    double timeout_ms = 0;        // rx deadline monitoring
    std::string transport;        // "" = default transport
    std::optional<uint16_t> someip_service;
    std::optional<uint16_t> someip_method;
    uint16_t someip_instance = 1;
    uint16_t someip_eventgroup = 1;
    std::string description;
    std::optional<E2EConfig> e2e;
    std::vector<Signal> signals;

    const Signal* signal(const std::string& n) const;
    Json to_json() const;
};

struct Control {
    std::string name;
    std::string type;             // button toggle selector slider rotary touch number
    std::string signal;
    std::string group = "General";
    std::string label;
    double on_value = 1;
    double off_value = 0;
    double step = 1;
    bool wrap = true;
    std::string push_signal;      // rotary push
    std::string x_signal, y_signal;
    std::string shortcut;
    Json to_json() const;
};

struct TransportConfig {
    std::string name = "default";
    std::string type = "udp";     // udp tcp_client tcp_server websocket_server websocket_client loopback
    std::string protocol = "soad";  // soad someip raw (websocket: json)
    std::string remote = "127.0.0.1:50000";
    std::string listen = "0.0.0.0:50001";
    std::string multicast;        // group to join for rx
    std::string interface_ip;     // local NIC address
    int ttl = 8;
    bool bundle = true;
    bool mirror_all = false;      // also carries every TX PDU of other transports (e.g. WebSocket VSS feed)
    uint16_t someip_client_id = 0x0100;
    bool someip_sd = false;
    int someip_sd_port = 30490;
    std::string someip_sd_group = "224.244.224.245";
    Json to_json() const;
    static TransportConfig from_json(const Json& j);
};

struct VehicleModelConfig {
    bool enabled = false;
    std::string speed_signal, accel_signal, brake_signal, gear_signal, rpm_signal, odometer_signal;
    std::string soc_signal;       // battery state of charge (EV)
    double max_speed_kmh = 220;
    double battery_kwh = 75;
    Json to_json() const;
};

class SignalDatabase {
public:
    std::string name = "HMI";
    std::string version = "1.0";
    std::string description;
    std::vector<Pdu> pdus;
    std::vector<Control> controls;
    std::vector<TransportConfig> transports;
    VehicleModelConfig vehicle_model;
    std::string path;

    static SignalDatabase from_json(const Json& j);
    static SignalDatabase load(const std::string& path, bool validate = true);   // .json or .dbc
    Json to_json() const;
    void save(const std::string& path) const;

    void reindex();
    std::vector<std::string> validate() const;

    const Signal& signal(const std::string& name) const;
    const Signal* find_signal(const std::string& name) const;
    const Signal* signal_by_vss(const std::string& vss) const;
    const Pdu& pdu(const std::string& name) const;
    const Pdu* find_pdu(const std::string& name) const;
    const Pdu* pdu_by_id(uint32_t id) const;
    const Pdu* pdu_by_someip(uint16_t service, uint16_t method) const;
    const Control* control(const std::string& name) const;
    const TransportConfig* transport(const std::string& name) const;
    std::vector<const Signal*> all_signals() const;

private:
    std::unordered_map<std::string, std::pair<size_t, size_t>> sig_index_;   // pdu idx, sig idx
    std::unordered_map<std::string, size_t> pdu_name_index_;
    std::unordered_map<uint32_t, size_t> pdu_id_index_;
};

// DBC import (BO_, SG_, VAL_, CM_, BA_ GenMsgCycleTime). Messages become TX PDUs unless
// their transmitter node is listed in rx_nodes.
SignalDatabase import_dbc(const std::string& path, const std::vector<std::string>& rx_nodes = {});

std::string to_string(ByteOrder b);
std::string to_string(ValueType v);
std::string to_string(Direction d);
std::string hex(uint64_t v, int width = 0);

}  // namespace hmisim
