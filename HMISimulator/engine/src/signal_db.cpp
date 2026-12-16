#include "hmisim/signal_db.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <limits>
#include <set>
#include <sstream>

namespace hmisim {

std::string to_string(ByteOrder b) { return b == ByteOrder::Intel ? "intel" : "motorola"; }
std::string to_string(ValueType v) {
    switch (v) {
        case ValueType::Signed: return "signed";
        case ValueType::Float32: return "float32";
        case ValueType::Float64: return "float64";
        default: return "unsigned";
    }
}
std::string to_string(Direction d) { return d == Direction::Tx ? "tx" : "rx"; }

std::string hex(uint64_t v, int width) {
    char buf[32];
    std::snprintf(buf, sizeof buf, "0x%0*llX", width, static_cast<unsigned long long>(v));
    return buf;
}

static std::string lower(std::string s) {
    for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

// ------------------------------------------------------------------ Signal
int64_t Signal::raw_min() const {
    if (value_type == ValueType::Signed) return -(int64_t(1) << (length - 1));
    return 0;
}
int64_t Signal::raw_max() const {
    if (value_type == ValueType::Signed) return (int64_t(1) << (length - 1)) - 1;
    if (length >= 63) return std::numeric_limits<int64_t>::max();
    return (int64_t(1) << length) - 1;
}
double Signal::phys_min() const {
    if (minimum) return *minimum;
    if (is_float()) return -3.4e38;
    double a = raw_min() * factor + offset, b = static_cast<double>(raw_max()) * factor + offset;
    return std::min(a, b);
}
double Signal::phys_max() const {
    if (maximum) return *maximum;
    if (is_float()) return 3.4e38;
    double a = raw_min() * factor + offset, b = static_cast<double>(raw_max()) * factor + offset;
    return std::max(a, b);
}

std::optional<int64_t> Signal::enum_raw(const std::string& label) const {
    std::string l = lower(label);
    for (auto& [k, v] : enums)
        if (lower(v) == l) return k;
    return std::nullopt;
}

double Signal::clamp(double v) const { return std::max(phys_min(), std::min(phys_max(), v)); }

double Signal::to_physical(const Json& value) const {
    if (value.is_string()) {
        if (auto r = enum_raw(value.as_string())) return clamp(static_cast<double>(*r) * factor + offset);
        try {
            return clamp(value.as_number());
        } catch (const JsonError&) {
            std::string labels;
            for (auto& [k, v] : enums) labels += (labels.empty() ? "" : ", ") + v;
            throw DatabaseError(name + ": '" + value.as_string() + "' is not a number or a known enum label (" +
                                (labels.empty() ? "no enums" : labels) + ")");
        }
    }
    if (value.is_null()) return clamp(initial);
    return clamp(value.as_number());
}

std::optional<std::string> Signal::enum_label(double phys) const {
    if (enums.empty()) return std::nullopt;
    double raw = (phys - offset) / (factor == 0 ? 1 : factor);
    double r = std::round(raw);
    if (std::fabs(raw - r) > 1e-9) return std::nullopt;
    auto it = enums.find(static_cast<int64_t>(r));
    if (it == enums.end()) return std::nullopt;
    return it->second;
}

std::string Signal::format(double phys) const {
    if (auto l = enum_label(phys)) return *l;
    char buf[64];
    if (std::floor(phys) == phys && std::fabs(phys) < 1e15)
        std::snprintf(buf, sizeof buf, "%lld", static_cast<long long>(phys));
    else
        std::snprintf(buf, sizeof buf, "%.4g", phys);
    std::string s = buf;
    if (!unit.empty()) s += " " + unit;
    return s;
}

std::vector<int> Signal::bit_positions(int pdu_length) const {
    std::vector<int> out;
    out.reserve(static_cast<size_t>(length));
    if (byte_order == ByteOrder::Intel) {
        for (int i = 0; i < length; ++i) out.push_back(start_bit + i);
    } else {
        int pos = start_bit;
        std::vector<int> seq;
        for (int i = 0; i < length; ++i) {
            seq.push_back(pos);
            pos = (pos % 8 == 0) ? pos + 15 : pos - 1;
        }
        out.assign(seq.rbegin(), seq.rend());
    }
    for (int b : out)
        if (b < 0 || b >= pdu_length * 8)
            throw DatabaseError("Signal " + name + ": bit " + std::to_string(b) + " lies outside its PDU (" +
                                std::to_string(pdu_length) + " bytes)");
    return out;
}

Json Signal::to_json() const {
    Json j = Json::object();
    j["name"] = name;
    j["start_bit"] = start_bit;
    j["length"] = length;
    if (byte_order != ByteOrder::Intel) j["byte_order"] = to_string(byte_order);
    if (value_type != ValueType::Unsigned) j["value_type"] = to_string(value_type);
    if (factor != 1.0) j["factor"] = factor;
    if (offset != 0.0) j["offset"] = offset;
    if (minimum) j["minimum"] = *minimum;
    if (maximum) j["maximum"] = *maximum;
    if (!unit.empty()) j["unit"] = unit;
    if (initial != 0.0) j["initial"] = initial;
    if (!enums.empty()) {
        Json e = Json::object();
        for (auto& [k, v] : enums) e[std::to_string(k)] = v;
        j["enum"] = e;
    }
    if (!vss.empty()) j["vss"] = vss;
    if (!description.empty()) j["description"] = description;
    return j;
}

// ------------------------------------------------------------------ Pdu
const Signal* Pdu::signal(const std::string& n) const {
    for (auto& s : signals)
        if (s.name == n) return &s;
    return nullptr;
}

Json Pdu::to_json() const {
    Json j = Json::object();
    j["name"] = name;
    j["id"] = hex(id);
    j["length"] = length;
    j["direction"] = to_string(direction);
    if (cycle_ms > 0) j["cycle_ms"] = cycle_ms;
    if (!send_on_change) j["send_on_change"] = false;
    if (timeout_ms > 0) j["timeout_ms"] = timeout_ms;
    if (!transport.empty()) j["transport"] = transport;
    if (someip_service) {
        Json s = Json::object();
        s["service"] = hex(*someip_service, 4);
        s["method"] = hex(someip_method.value_or(0), 4);
        s["instance"] = someip_instance;
        s["eventgroup"] = someip_eventgroup;
        j["someip"] = s;
    }
    if (e2e) {
        Json e = Json::object();
        e["counter_signal"] = e2e->counter_signal;
        e["crc_signal"] = e2e->crc_signal;
        e["data_id"] = e2e->data_id;
        j["e2e"] = e;
    }
    if (!description.empty()) j["description"] = description;
    Json sigs = Json::array();
    for (auto& s : signals) sigs.push_back(s.to_json());
    j["signals"] = sigs;
    return j;
}

Json Control::to_json() const {
    Json j = Json::object();
    j["name"] = name;
    j["type"] = type;
    j["signal"] = signal;
    j["group"] = group;
    if (!label.empty()) j["label"] = label;
    if (on_value != 1) j["on_value"] = on_value;
    if (off_value != 0) j["off_value"] = off_value;
    if (step != 1) j["step"] = step;
    if (!wrap) j["wrap"] = false;
    if (!push_signal.empty()) j["push_signal"] = push_signal;
    if (!x_signal.empty()) j["x_signal"] = x_signal;
    if (!y_signal.empty()) j["y_signal"] = y_signal;
    if (!shortcut.empty()) j["shortcut"] = shortcut;
    return j;
}

Json TransportConfig::to_json() const {
    Json j = Json::object();
    j["name"] = name;
    j["type"] = type;
    j["protocol"] = protocol;
    j["remote"] = remote;
    j["listen"] = listen;
    if (!multicast.empty()) j["multicast"] = multicast;
    if (!interface_ip.empty()) j["interface"] = interface_ip;
    j["ttl"] = ttl;
    j["bundle"] = bundle;
    if (mirror_all) j["mirror_all"] = true;
    if (protocol == "someip") {
        j["someip_client_id"] = hex(someip_client_id, 4);
        j["someip_sd"] = someip_sd;
        j["someip_sd_port"] = someip_sd_port;
        j["someip_sd_group"] = someip_sd_group;
    }
    return j;
}

TransportConfig TransportConfig::from_json(const Json& t) {
    TransportConfig c;
    c.name = t.str("name", "default");
    c.type = lower(t.str("type", "udp"));
    c.protocol = lower(t.str("protocol", c.type.rfind("websocket", 0) == 0 ? "json" : "soad"));
    c.remote = t.str("remote", c.remote);
    c.listen = t.str("listen", c.listen);
    c.multicast = t.str("multicast");
    c.interface_ip = t.str("interface");
    c.ttl = static_cast<int>(t.integer("ttl", 8));
    c.bundle = t.boolean("bundle", true);
    c.mirror_all = t.boolean("mirror_all", false);
    c.someip_client_id = static_cast<uint16_t>(t.integer("someip_client_id", 0x0100));
    c.someip_sd = t.boolean("someip_sd", false);
    c.someip_sd_port = static_cast<int>(t.integer("someip_sd_port", 30490));
    c.someip_sd_group = t.str("someip_sd_group", c.someip_sd_group);
    return c;
}

Json VehicleModelConfig::to_json() const {
    Json j = Json::object();
    j["enabled"] = enabled;
    j["speed_signal"] = speed_signal;
    j["accel_signal"] = accel_signal;
    j["brake_signal"] = brake_signal;
    j["gear_signal"] = gear_signal;
    j["rpm_signal"] = rpm_signal;
    j["odometer_signal"] = odometer_signal;
    j["soc_signal"] = soc_signal;
    j["max_speed_kmh"] = max_speed_kmh;
    j["battery_kwh"] = battery_kwh;
    return j;
}

// ------------------------------------------------------------------ parsing
static ByteOrder parse_order(const std::string& s) {
    std::string l = lower(s);
    if (l == "intel" || l == "little" || l == "little_endian" || l == "le") return ByteOrder::Intel;
    if (l == "motorola" || l == "big" || l == "big_endian" || l == "be") return ByteOrder::Motorola;
    throw DatabaseError("byte_order must be intel or motorola, got '" + s + "'");
}
static ValueType parse_vtype(const std::string& s) {
    std::string l = lower(s);
    if (l == "unsigned" || l == "uint") return ValueType::Unsigned;
    if (l == "signed" || l == "int") return ValueType::Signed;
    if (l == "float32" || l == "float") return ValueType::Float32;
    if (l == "float64" || l == "double") return ValueType::Float64;
    throw DatabaseError("value_type must be unsigned, signed, float32 or float64, got '" + s + "'");
}

static Signal signal_from(const Json& d) {
    Signal s;
    s.name = d.str("name");
    if (s.name.empty()) throw DatabaseError("signal without a name");
    s.start_bit = static_cast<int>(d.integer("start_bit", 0));
    s.length = static_cast<int>(d.integer("length", 1));
    s.byte_order = parse_order(d.str("byte_order", "intel"));
    s.value_type = parse_vtype(d.str("value_type", "unsigned"));
    s.factor = d.num("factor", 1.0);
    s.offset = d.num("offset", 0.0);
    if (!d["minimum"].is_null()) s.minimum = d["minimum"].as_number();
    if (!d["maximum"].is_null()) s.maximum = d["maximum"].as_number();
    s.unit = d.str("unit");
    s.initial = d.num("initial", 0.0);
    s.description = d.str("description");
    s.vss = d.str("vss");
    if (d["enum"].is_object())
        for (auto& [k, v] : d["enum"].as_object()) s.enums[Json(k).as_int()] = v.is_string() ? v.as_string() : v.dump();
    if (!d["initial"].is_null() && d["initial"].is_string()) {
        if (auto r = s.enum_raw(d["initial"].as_string())) s.initial = static_cast<double>(*r) * s.factor + s.offset;
    }
    return s;
}

static Pdu pdu_from(const Json& d) {
    Pdu p;
    p.name = d.str("name");
    if (p.name.empty()) throw DatabaseError("PDU without a name");
    if (d["id"].is_null()) throw DatabaseError("PDU " + p.name + " has no id");
    p.id = static_cast<uint32_t>(d["id"].as_int());
    p.length = static_cast<int>(d.integer("length", 8));
    std::string dir = lower(d.str("direction", "tx"));
    if (dir != "tx" && dir != "rx") throw DatabaseError("PDU " + p.name + ": direction must be tx or rx");
    p.direction = dir == "tx" ? Direction::Tx : Direction::Rx;
    p.cycle_ms = d.num("cycle_ms", 0);
    p.send_on_change = d.boolean("send_on_change", true);
    p.timeout_ms = d.num("timeout_ms", 0);
    p.transport = d.str("transport");
    p.description = d.str("description");
    const Json& sip = d["someip"];
    if (sip.is_object()) {
        p.someip_service = static_cast<uint16_t>(sip["service"].as_int());
        p.someip_method = static_cast<uint16_t>(sip["method"].as_int());
        p.someip_instance = static_cast<uint16_t>(sip.integer("instance", 1));
        p.someip_eventgroup = static_cast<uint16_t>(sip.integer("eventgroup", 1));
    }
    const Json& e = d["e2e"];
    if (e.is_object()) {
        E2EConfig c;
        c.counter_signal = e.str("counter_signal");
        c.crc_signal = e.str("crc_signal");
        c.data_id = static_cast<uint16_t>(e.integer("data_id", 0));
        p.e2e = c;
    }
    for (auto& s : d["signals"].is_array() ? d["signals"].as_array() : Json::Array{}) p.signals.push_back(signal_from(s));
    return p;
}

static Control control_from(const Json& d) {
    Control c;
    c.name = d.str("name");
    c.type = lower(d.str("type", "button"));
    c.signal = d.str("signal");
    c.group = d.str("group", "General");
    c.label = d.str("label");
    c.on_value = d.num("on_value", 1);
    c.off_value = d.num("off_value", 0);
    c.step = d.num("step", 1);
    c.wrap = d.boolean("wrap", true);
    c.push_signal = d.str("push_signal");
    c.x_signal = d.str("x_signal");
    c.y_signal = d.str("y_signal");
    c.shortcut = d.str("shortcut");
    return c;
}

SignalDatabase SignalDatabase::from_json(const Json& j) {
    SignalDatabase db;
    const Json& meta = j["database"];
    db.name = meta.str("name", "HMI");
    db.version = meta.str("version", "1.0");
    db.description = meta.str("description");
    if (j["transports"].is_array())
        for (auto& t : j["transports"].as_array()) db.transports.push_back(TransportConfig::from_json(t));
    if (j["pdus"].is_array())
        for (auto& p : j["pdus"].as_array()) db.pdus.push_back(pdu_from(p));
    if (j["controls"].is_array())
        for (auto& c : j["controls"].as_array()) db.controls.push_back(control_from(c));
    const Json& vm = j["vehicle_model"];
    if (vm.is_object()) {
        auto& v = db.vehicle_model;
        v.enabled = vm.boolean("enabled", false);
        v.speed_signal = vm.str("speed_signal");
        v.accel_signal = vm.str("accel_signal");
        v.brake_signal = vm.str("brake_signal");
        v.gear_signal = vm.str("gear_signal");
        v.rpm_signal = vm.str("rpm_signal");
        v.odometer_signal = vm.str("odometer_signal");
        v.soc_signal = vm.str("soc_signal");
        v.max_speed_kmh = vm.num("max_speed_kmh", 220);
        v.battery_kwh = vm.num("battery_kwh", 75);
    }
    db.reindex();
    return db;
}

SignalDatabase SignalDatabase::load(const std::string& path, bool validate) {
    std::string ext = lower(path.substr(path.find_last_of('.') == std::string::npos ? path.size() : path.find_last_of('.')));
    SignalDatabase db = ext == ".dbc" ? import_dbc(path) : from_json(Json::parse_file(path));
    db.path = path;
    if (validate) {
        auto problems = db.validate();
        if (!problems.empty()) {
            std::string msg = "Invalid signal database " + path + ":";
            for (auto& p : problems) msg += "\n  " + p;
            throw DatabaseError(msg);
        }
    }
    return db;
}

Json SignalDatabase::to_json() const {
    Json j = Json::object();
    Json meta = Json::object();
    meta["name"] = name;
    meta["version"] = version;
    if (!description.empty()) meta["description"] = description;
    j["database"] = meta;
    Json t = Json::array();
    for (auto& x : transports) t.push_back(x.to_json());
    j["transports"] = t;
    Json p = Json::array();
    for (auto& x : pdus) p.push_back(x.to_json());
    j["pdus"] = p;
    Json c = Json::array();
    for (auto& x : controls) c.push_back(x.to_json());
    j["controls"] = c;
    j["vehicle_model"] = vehicle_model.to_json();
    return j;
}

void SignalDatabase::save(const std::string& p) const {
    std::ofstream f(p, std::ios::binary);
    if (!f) throw DatabaseError("cannot write " + p);
    f << to_json().dump(2) << "\n";
}

void SignalDatabase::reindex() {
    sig_index_.clear();
    pdu_name_index_.clear();
    pdu_id_index_.clear();
    for (size_t i = 0; i < pdus.size(); ++i) {
        pdu_name_index_[pdus[i].name] = i;
        pdu_id_index_[pdus[i].id] = i;
        for (size_t k = 0; k < pdus[i].signals.size(); ++k) {
            pdus[i].signals[k].pdu = pdus[i].name;
            sig_index_[pdus[i].signals[k].name] = {i, k};
        }
    }
}

std::vector<std::string> SignalDatabase::validate() const {
    std::vector<std::string> out;
    std::map<uint32_t, std::string> ids;
    std::map<std::string, std::string> seen;
    std::set<std::string> tnames;
    for (auto& t : transports) {
        static const std::set<std::string> kinds = {"udp", "tcp_client", "tcp_server", "websocket_server",
                                                    "websocket_client", "loopback", "internal"};
        if (!kinds.count(t.type)) out.push_back("Transport " + t.name + ": unknown type '" + t.type + "'");
        if (t.protocol != "soad" && t.protocol != "someip" && t.protocol != "raw" && t.protocol != "json")
            out.push_back("Transport " + t.name + ": protocol must be soad, someip, raw or json");
        if (!tnames.insert(t.name).second) out.push_back("Transport '" + t.name + "' defined more than once");
    }
    for (auto& p : pdus) {
        if (ids.count(p.id)) out.push_back("PDU " + p.name + ": id " + hex(p.id) + " already used by " + ids[p.id]);
        ids[p.id] = p.name;
        if (p.length <= 0 || p.length > 4096) out.push_back("PDU " + p.name + ": length must be 1..4096");
        if (!p.transport.empty() && !transport(p.transport))
            out.push_back("PDU " + p.name + ": unknown transport '" + p.transport + "'");
        std::map<int, std::string> used;
        for (auto& s : p.signals) {
            if (seen.count(s.name)) out.push_back("Signal " + s.name + ": defined in both " + seen[s.name] + " and " + p.name);
            seen[s.name] = p.name;
            if (s.length <= 0 || s.length > 64) {
                out.push_back("Signal " + s.name + ": length must be 1..64");
                continue;
            }
            if (s.value_type == ValueType::Float32 && s.length != 32) out.push_back("Signal " + s.name + ": float32 needs length 32");
            if (s.value_type == ValueType::Float64 && s.length != 64) out.push_back("Signal " + s.name + ": float64 needs length 64");
            if (s.factor == 0) out.push_back("Signal " + s.name + ": factor must not be 0");
            try {
                for (int b : s.bit_positions(p.length)) {
                    auto it = used.find(b);
                    if (it != used.end()) {
                        out.push_back("Signal " + s.name + ": overlaps " + it->second + " in PDU " + p.name + " (bit " +
                                      std::to_string(b) + ")");
                        break;
                    }
                    used[b] = s.name;
                }
            } catch (const DatabaseError& e) {
                out.push_back(e.what());
            }
        }
        if (p.e2e) {
            if (!p.e2e->counter_signal.empty() && !p.signal(p.e2e->counter_signal))
                out.push_back("PDU " + p.name + ": e2e counter_signal '" + p.e2e->counter_signal + "' is not in this PDU");
            if (!p.e2e->crc_signal.empty() && !p.signal(p.e2e->crc_signal))
                out.push_back("PDU " + p.name + ": e2e crc_signal '" + p.e2e->crc_signal + "' is not in this PDU");
        }
    }
    static const std::set<std::string> ctypes = {"button", "toggle", "selector", "slider", "rotary", "touch", "number"};
    for (auto& c : controls) {
        if (!ctypes.count(c.type)) out.push_back("Control " + c.name + ": unknown type '" + c.type + "'");
        for (auto* n : {&c.signal, &c.push_signal, &c.x_signal, &c.y_signal})
            if (!n->empty() && !find_signal(*n)) out.push_back("Control " + c.name + ": unknown signal '" + *n + "'");
    }
    const auto& v = vehicle_model;
    if (v.enabled)
        for (auto* n : {&v.speed_signal, &v.accel_signal, &v.brake_signal, &v.gear_signal, &v.rpm_signal,
                        &v.odometer_signal, &v.soc_signal})
            if (!n->empty() && !find_signal(*n)) out.push_back("vehicle_model: unknown signal '" + *n + "'");
    return out;
}

const Signal* SignalDatabase::find_signal(const std::string& n) const {
    auto it = sig_index_.find(n);
    if (it == sig_index_.end()) return nullptr;
    return &pdus[it->second.first].signals[it->second.second];
}
const Signal& SignalDatabase::signal(const std::string& n) const {
    if (auto* s = find_signal(n)) return *s;
    throw DatabaseError("Unknown signal '" + n + "'");
}
const Signal* SignalDatabase::signal_by_vss(const std::string& vss) const {
    for (auto& p : pdus)
        for (auto& s : p.signals)
            if (s.vss == vss) return &s;
    return nullptr;
}
const Pdu* SignalDatabase::find_pdu(const std::string& n) const {
    auto it = pdu_name_index_.find(n);
    return it == pdu_name_index_.end() ? nullptr : &pdus[it->second];
}
const Pdu& SignalDatabase::pdu(const std::string& n) const {
    if (auto* p = find_pdu(n)) return *p;
    throw DatabaseError("Unknown PDU '" + n + "'");
}
const Pdu* SignalDatabase::pdu_by_id(uint32_t id) const {
    auto it = pdu_id_index_.find(id);
    return it == pdu_id_index_.end() ? nullptr : &pdus[it->second];
}
const Pdu* SignalDatabase::pdu_by_someip(uint16_t service, uint16_t method) const {
    for (auto& p : pdus)
        if (p.someip_service && *p.someip_service == service && p.someip_method && *p.someip_method == method) return &p;
    return nullptr;
}
const Control* SignalDatabase::control(const std::string& n) const {
    for (auto& c : controls)
        if (c.name == n) return &c;
    return nullptr;
}
const TransportConfig* SignalDatabase::transport(const std::string& n) const {
    for (auto& t : transports)
        if (t.name == n) return &t;
    return nullptr;
}
std::vector<const Signal*> SignalDatabase::all_signals() const {
    std::vector<const Signal*> out;
    for (auto& p : pdus)
        for (auto& s : p.signals) out.push_back(&s);
    return out;
}

// ------------------------------------------------------------------ DBC import
namespace {
std::string trim(const std::string& s) {
    size_t a = s.find_first_not_of(" \t\r\n");
    if (a == std::string::npos) return "";
    size_t b = s.find_last_not_of(" \t\r\n");
    return s.substr(a, b - a + 1);
}
std::vector<std::string> split_ws(const std::string& s) {
    std::vector<std::string> out;
    std::istringstream is(s);
    std::string t;
    while (is >> t) out.push_back(t);
    return out;
}
}  // namespace

SignalDatabase import_dbc(const std::string& path, const std::vector<std::string>& rx_nodes) {
    std::ifstream f(path, std::ios::binary);
    if (!f) throw DatabaseError("cannot open " + path);
    std::stringstream ss;
    ss << f.rdbuf();
    std::string text = ss.str();
    SignalDatabase db;
    db.name = path.substr(path.find_last_of("/\\") == std::string::npos ? 0 : path.find_last_of("/\\") + 1);
    std::map<uint32_t, size_t> by_id;
    std::istringstream lines(text);
    std::string line;
    Pdu* cur = nullptr;
    auto find_sig = [&](uint32_t id, const std::string& n) -> Signal* {
        auto it = by_id.find(id);
        if (it == by_id.end()) return nullptr;
        for (auto& s : db.pdus[it->second].signals)
            if (s.name == n) return &s;
        return nullptr;
    };
    while (std::getline(lines, line)) {
        std::string t = trim(line);
        if (t.rfind("BO_ ", 0) == 0) {
            // BO_ 256 MsgName: 8 Transmitter
            auto parts = split_ws(t.substr(4));
            if (parts.size() < 3) continue;
            Pdu p;
            uint64_t raw = std::stoull(parts[0]);
            p.id = static_cast<uint32_t>(raw & 0x1FFFFFFF);    // strip extended-id flag
            p.name = parts[1];
            if (!p.name.empty() && p.name.back() == ':') p.name.pop_back();
            p.length = std::stoi(parts[2]);
            std::string tx = parts.size() > 3 ? parts[3] : "";
            p.direction = std::find(rx_nodes.begin(), rx_nodes.end(), tx) != rx_nodes.end() ? Direction::Rx : Direction::Tx;
            by_id[p.id] = db.pdus.size();
            db.pdus.push_back(p);
            cur = &db.pdus.back();
        } else if (t.rfind("SG_ ", 0) == 0 && cur) {
            // SG_ Name [M|m12] : start|len@1+ (factor,offset) [min|max] "unit" Receivers
            size_t colon = t.find(':');
            if (colon == std::string::npos) continue;
            auto head = split_ws(t.substr(4, colon - 4));
            std::string rest = trim(t.substr(colon + 1));
            Signal s;
            s.name = head.empty() ? "" : head[0];
            size_t bar = rest.find('|'), at = rest.find('@');
            s.start_bit = std::stoi(rest.substr(0, bar));
            s.length = std::stoi(rest.substr(bar + 1, at - bar - 1));
            s.byte_order = rest[at + 1] == '1' ? ByteOrder::Intel : ByteOrder::Motorola;
            s.value_type = rest[at + 2] == '-' ? ValueType::Signed : ValueType::Unsigned;
            size_t lp = rest.find('('), cm = rest.find(',', lp), rp = rest.find(')', lp);
            s.factor = std::stod(rest.substr(lp + 1, cm - lp - 1));
            s.offset = std::stod(rest.substr(cm + 1, rp - cm - 1));
            size_t lb = rest.find('[', rp), pb = rest.find('|', lb), rb = rest.find(']', lb);
            double mn = std::stod(rest.substr(lb + 1, pb - lb - 1)), mx = std::stod(rest.substr(pb + 1, rb - pb - 1));
            if (mn != 0 || mx != 0) { s.minimum = mn; s.maximum = mx; }
            size_t q1 = rest.find('"', rb), q2 = rest.find('"', q1 + 1);
            if (q1 != std::string::npos && q2 != std::string::npos) s.unit = rest.substr(q1 + 1, q2 - q1 - 1);
            cur->signals.push_back(s);
        } else if (t.rfind("VAL_ ", 0) == 0) {
            // VAL_ 256 Sig 0 "Off" 1 "On" ;
            std::istringstream is(t.substr(5));
            uint64_t id;
            std::string sname;
            is >> id >> sname;
            Signal* s = find_sig(static_cast<uint32_t>(id & 0x1FFFFFFF), sname);
            std::string rest;
            std::getline(is, rest);
            size_t p = 0;
            while (s) {
                size_t q1 = rest.find('"', p);
                if (q1 == std::string::npos) break;
                size_t q2 = rest.find('"', q1 + 1);
                auto nums = split_ws(rest.substr(p, q1 - p));
                if (nums.empty() || q2 == std::string::npos) break;
                s->enums[std::stoll(nums.back())] = rest.substr(q1 + 1, q2 - q1 - 1);
                p = q2 + 1;
            }
        } else if (t.rfind("BA_ \"GenMsgCycleTime\" BO_ ", 0) == 0) {
            auto parts = split_ws(t.substr(26));
            if (parts.size() >= 2) {
                auto it = by_id.find(static_cast<uint32_t>(std::stoull(parts[0]) & 0x1FFFFFFF));
                if (it != by_id.end()) db.pdus[it->second].cycle_ms = std::stod(parts[1]);
            }
        } else if (t.rfind("CM_ SG_ ", 0) == 0) {
            std::istringstream is(t.substr(8));
            uint64_t id;
            std::string sname;
            is >> id >> sname;
            size_t q1 = t.find('"'), q2 = t.rfind('"');
            if (Signal* s = find_sig(static_cast<uint32_t>(id & 0x1FFFFFFF), sname); s && q2 > q1)
                s->description = t.substr(q1 + 1, q2 - q1 - 1);
        }
    }
    db.reindex();
    return db;
}

}  // namespace hmisim
