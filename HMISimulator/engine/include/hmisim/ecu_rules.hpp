// Fake-ECU behaviour for sim-to-sim tests: lets a second simulator in the "target" role answer
// like the real target would, from rules in the database ("ecu_rules"):
//
//   {"on": {"signal": "SWC_VolumeUp", "edge": "rising"},          // edge: rising | falling | change
//    "if": {"signal": "Ignition", "op": "==", "value": "ON"},     // optional guard
//    "set": {"TGT_Volume": {"add": 1}}}                           // value | {"add": n} | {"copy": "Sig"} | {"bit": n, "value": 0|1}
//   "if" may also be a list (all must hold), "if_any" a list (one must hold); "else" is applied
//   when the guard fails.
//   {"mirror": {"from": "VehicleSpeed", "to": "TGT_DisplayedSpeed", "factor": 1.0, "offset": 0}}
#pragma once

#include <string>
#include <unordered_map>
#include <vector>

#include "hmisim/engine.hpp"

namespace hmisim {

class EcuRules {
public:
    EcuRules(Engine& e, const Json& rules);
    ~EcuRules();
    size_t size() const { return rules_.size(); }
    static Json load_rules(const std::string& db_path);   // reads "ecu_rules" from the database file

private:
    void on_value(const std::string& sig, double v);
    bool cond(const Json& c) const;
    void apply(const Json& set);
    Engine& e_;
    std::vector<Json> rules_;
    std::unordered_map<std::string, double> last_;
    int listener_ = 0;
};

// Writes a C99 header + source with the PDU/signal tables for the target library (target/c).
void export_c(const SignalDatabase& db, const std::string& out_dir, const std::string& stem = "hmi_db");

}  // namespace hmisim
