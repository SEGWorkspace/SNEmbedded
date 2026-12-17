// Vehicle data connector: an adaptation layer between the fixed HMI signal set and a
// customer's vehicle network (e.g. the signals an NVIDIA Thor HMI stack expects).
//
//   HMI side (canonical)          connector profile            vehicle side (per customer)
//   magna_hmi.json, never   --tx rules: rename, units, -->   customer database: own PDU ids,
//   changes; panel, SDKs,         scale, enum maps,           bit layouts, data types, E2E,
//   scenarios use these     <--rx rules: the other way --    IP / ports. Talks to the target.
//
// Two engines run side by side: the HMI engine works with the canonical database and has no
// network link of its own (an internal "connector" transport); the vehicle engine owns the real
// transports. Every HMI-side change is converted and written to the vehicle engine (tx), every
// frame the vehicle engine receives is converted and delivered to the HMI engine (rx).
//
// Profile file (JSON):
//   {"connector": {"name": "...", "customer": "...", "version": "1.0", "description": "..."},
//    "vehicle_db": "example_oem_vehicle.json",          // relative to the profile file
//    "tx": [ rules HMI -> vehicle ],
//    "rx": [ rules vehicle -> HMI ]}
//
// Rules ("kind" defaults to "direct"):
//   {"from": "VehicleSpeed", "to": "VehSpdMps", "unit": "km/h->m/s"}
//   {"from": "GearPosition", "to": "GearSel", "map": {"P": "PARK", "R": "REV", "default": "INIT"}}
//   {"from": "TGT_Brightness" ..., "convert": [{"scale": 0.392}, {"round": 1}, {"clamp": [0, 100]}]}
//   {"kind": "encode", "from": ["SWC_VolumeUp", ...], "to": "BtnCode", "codes": {"SWC_VolumeUp": "VOL_UP"}, "none": "NONE"}
//   {"kind": "decode", "from": "BtnCode", "to": ["SWC_VolumeUp", ...], "codes": {"SWC_VolumeUp": "VOL_UP"}}
//   {"kind": "pack_bits", "from": ["DoorFL", "DoorFR"], "to": "DoorBits"}      // bit 0, bit 1, ...
//   {"kind": "unpack_bits", "from": "WrnBits", "to": ["TGT_SeatbeltChime", "TGT_DoorOpenWarning"]}
//   {"kind": "const", "to": "VariantCode", "value": 3}
// Conversion steps (shorthand keys on the rule are applied in the order unit, map, scale,
// offset, lookup, invert, threshold, round, clamp; "convert" gives an explicit list):
//   unit: "km/h->m/s" "m/s->km/h" "km/h->mph" "mph->km/h" "km->mi" "mi->km" "degC->degF"
//         "degF->degC" "%->ratio" "ratio->%" "kW->W" "W->kW" "s->ms" "ms->s" "bar->kPa" "kPa->bar"
//   scale: n   offset: n   map: {label-or-number: label-or-number, "default": x}
//   lookup: [[x0, y0], [x1, y1], ...] (linear, clamped)   invert: true (0 <-> 1)
//   threshold: x (>= x -> 1 else 0)   round: step   clamp: [lo, hi]
#pragma once

#include <atomic>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

#include "hmisim/engine.hpp"

namespace hmisim {

struct ConvStep {
    std::string op;      // unit scale offset map lookup invert threshold round clamp
    double a = 0, b = 0;
    std::string unit;
    Json table;          // map: object, lookup: array of pairs
};

struct MapRule {
    int index = 0;
    std::string dir;     // tx | rx
    std::string kind = "direct";   // direct encode decode pack_bits unpack_bits const
    std::vector<std::string> from, to;
    std::vector<ConvStep> steps;
    Json codes;          // encode / decode: {"Signal": code}
    Json none;           // encode: value when nothing is active
    Json value;          // const
    double on = 1, off = 0;   // decode outputs
    std::string note;
    std::string summary() const;   // short human description of the conversion
};

struct ConnectorIssue {
    std::string level;   // error | warning | info
    std::string where;   // "tx[3]" or "coverage"
    std::string message;
};

struct ConnectorProfile {
    std::string name, customer, version, description;
    std::string path, vehicle_db;   // vehicle_db resolved to an absolute path
    std::vector<MapRule> tx, rx;

    static ConnectorProfile load(const std::string& path);
    static ConnectorProfile from_json(const Json& j, const std::string& path);
    // Checks names, directions, enum labels, ranges and coverage against both databases.
    std::vector<ConnectorIssue> check(const SignalDatabase& hmi, const SignalDatabase& vehicle) const;
};

// Evaluates one rule. get(name) returns the current physical value of a source signal.
std::vector<std::pair<std::string, double>> evaluate_rule(const MapRule& r, const SignalDatabase& src,
                                                          const SignalDatabase& dst,
                                                          const std::function<double(const std::string&)>& get);
double convert_unit(const std::string& spec, double x);   // throws on an unknown unit pair
const std::vector<std::string>& unit_conversions();         // every unit pair convert_unit knows

// Suggests a rule from one signal to another: guesses the unit conversion and an enum map ("TODO" where unsure).
Json suggest_rule(const Signal& from, const Signal& to);

// Generates a starting profile: rules for signals that match by name or VSS path, plus "todo" lists.
Json generate_profile(const SignalDatabase& hmi, const SignalDatabase& vehicle, const std::string& vehicle_db_ref);

class VehicleConnector {
public:
    VehicleConnector(Engine& hmi, Engine& vehicle, ConnectorProfile profile);
    ~VehicleConnector();
    VehicleConnector(const VehicleConnector&) = delete;
    VehicleConnector& operator=(const VehicleConnector&) = delete;

    void sync_tx();                          // apply every tx rule (and constants) once
    void deliver_rx(const std::string& vehicle_pdu);   // apply rx rules for one vehicle PDU now
    const ConnectorProfile& profile() const { return profile_; }
    std::vector<std::string> vehicle_pdus_for(const std::string& hmi_signal) const;   // vehicle PDUs it feeds
    std::vector<const MapRule*> rx_rules_for(const std::string& vehicle_pdu) const;
    Engine& hmi() { return hmi_; }
    Engine& vehicle() { return vehicle_; }
    Json info() const;                       // profile, rules with live values, stats
    Json stats() const;

private:
    void on_hmi_value(const std::string& sig);
    void on_vehicle_rx(const Pdu& p);
    void on_control(const std::string& pdu, const std::string& action, bool flag);
    void apply_tx(const MapRule& r);
    void error(const MapRule& r, const std::exception& e);

    Engine& hmi_;
    Engine& vehicle_;
    ConnectorProfile profile_;
    std::unordered_map<std::string, std::vector<const MapRule*>> tx_by_source_, rx_by_vehicle_pdu_;
    std::map<std::string, std::vector<std::string>> fed_vehicle_pdus_;   // HMI tx PDU -> vehicle PDUs it feeds
    std::vector<int> hmi_listeners_, vehicle_listeners_;
    std::atomic<uint64_t> tx_updates_{0}, rx_updates_{0}, errors_{0};
    mutable std::mutex mu_;
    std::string last_error_;
};

}  // namespace hmisim
