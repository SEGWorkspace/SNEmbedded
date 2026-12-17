#include "hmisim/connector.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <set>

namespace hmisim {

namespace fs = std::filesystem;
static constexpr double kPi = 3.14159265358979323846;

// ------------------------------------------------------------------ helpers
static std::string lower(std::string s) {
    for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

static std::string num_key(double x) {
    char b[48];
    if (std::fabs(x - std::round(x)) < 1e-9) std::snprintf(b, sizeof b, "%lld", static_cast<long long>(std::llround(x)));
    else std::snprintf(b, sizeof b, "%g", x);
    return b;
}

static std::vector<std::string> names(const Json& j) {
    std::vector<std::string> v;
    if (j.is_string()) v.push_back(j.as_string());
    else if (j.is_array())
        for (auto& x : j.as_array()) v.push_back(x.as_string());
    return v;
}

// A value written in a rule: number, numeric string or label of the given signal.
static double value_for(const Signal& s, const Json& v) { return s.to_physical(v); }

static std::string canon_unit(const std::string& unit);

const std::vector<std::string>& unit_conversions() {
    static const std::vector<std::string> u = {
        "km/h->m/s", "m/s->km/h", "km/h->mph", "mph->km/h", "m/s->mph", "mph->m/s", "km->mi", "mi->km", "m->ft", "ft->m",
        "degC->degF", "degF->degC", "degC->K", "K->degC", "%->ratio", "ratio->%", "kW->W", "W->kW", "s->ms", "ms->s",
        "bar->kPa", "kPa->bar", "rpm->rad/s", "rad/s->rpm", "deg->rad", "rad->deg"};
    return u;
}

double convert_unit(const std::string& spec, double x) {
    std::string u = lower(spec);
    u.erase(std::remove(u.begin(), u.end(), ' '), u.end());
    if (u == "km/h->m/s" || u == "kph->mps") return x / 3.6;
    if (u == "m/s->km/h" || u == "mps->kph") return x * 3.6;
    if (u == "km/h->mph" || u == "kph->mph") return x / 1.609344;
    if (u == "mph->km/h" || u == "mph->kph") return x * 1.609344;
    if (u == "m/s->mph") return x * 3.6 / 1.609344;
    if (u == "mph->m/s") return x * 1.609344 / 3.6;
    if (u == "km->mi") return x / 1.609344;
    if (u == "mi->km") return x * 1.609344;
    if (u == "m->ft") return x / 0.3048;
    if (u == "ft->m") return x * 0.3048;
    if (u == "degc->degf" || u == "c->f" || u == "°c->°f") return x * 1.8 + 32;
    if (u == "degf->degc" || u == "f->c" || u == "°f->°c") return (x - 32) / 1.8;
    if (u == "degc->k" || u == "c->k") return x + 273.15;
    if (u == "k->degc" || u == "k->c") return x - 273.15;
    if (u == "%->ratio") return x / 100;
    if (u == "ratio->%") return x * 100;
    if (u == "kw->w") return x * 1000;
    if (u == "w->kw") return x / 1000;
    if (u == "s->ms") return x * 1000;
    if (u == "ms->s") return x / 1000;
    if (u == "bar->kpa") return x * 100;
    if (u == "kpa->bar") return x / 100;
    if (u == "rpm->rad/s") return x * 2 * kPi / 60;
    if (u == "rad/s->rpm") return x * 60 / (2 * kPi);
    if (u == "deg->rad") return x * kPi / 180;
    if (u == "rad->deg") return x * 180 / kPi;
    throw DatabaseError("unknown unit conversion '" + spec + "'");
}

// ------------------------------------------------------------------ parsing
static ConvStep parse_step(const std::string& op, const Json& v) {
    ConvStep s;
    s.op = op;
    if (op == "unit") {
        s.unit = v.as_string();
        convert_unit(s.unit, 1.0);   // validates
    } else if (op == "scale" || op == "offset" || op == "threshold" || op == "round") {
        s.a = v.as_number();
    } else if (op == "clamp") {
        if (!v.is_array() || v.size() != 2) throw DatabaseError("clamp needs [low, high]");
        s.a = v[0].as_number();
        s.b = v[1].as_number();
    } else if (op == "map") {
        if (!v.is_object()) throw DatabaseError("map needs an object {from: to}");
        s.table = v;
    } else if (op == "lookup") {
        if (!v.is_array() || v.size() < 2) throw DatabaseError("lookup needs at least two [x, y] points");
        for (auto& pt : v.as_array())
            if (!pt.is_array() || pt.size() != 2) throw DatabaseError("lookup points must be [x, y]");
        s.table = v;
    } else if (op == "invert") {
        if (!v.as_bool()) s.op = "noop";
    } else {
        throw DatabaseError("unknown conversion '" + op + "'");
    }
    return s;
}

static MapRule parse_rule(const Json& j, const std::string& dir, int index) {
    if (!j.is_object()) throw DatabaseError(dir + "[" + std::to_string(index) + "]: rule must be an object");
    MapRule r;
    r.index = index;
    r.dir = dir;
    r.kind = j.str("kind", "direct");
    r.from = names(j["from"]);
    r.to = names(j["to"]);
    r.codes = j["codes"];
    r.none = j["none"];
    r.value = j["value"];
    r.on = j.num("on", 1);
    r.off = j.num("off", 0);
    r.note = j.str("note");
    static const char* order[] = {"unit", "map", "scale", "offset", "lookup", "invert", "threshold", "round", "clamp"};
    if (j["convert"].is_array()) {
        for (auto& st : j["convert"].as_array()) {
            if (!st.is_object() || st.size() != 1) throw DatabaseError("each convert step is one {op: value}");
            auto& [k, v] = st.as_object().front();
            r.steps.push_back(parse_step(k, v));
        }
    } else {
        for (auto* k : order)
            if (j.contains(k)) r.steps.push_back(parse_step(k, j[k]));
    }
    static const std::set<std::string> kinds = {"direct", "encode", "decode", "pack_bits", "unpack_bits", "const"};
    if (!kinds.count(r.kind)) throw DatabaseError("unknown kind '" + r.kind + "'");
    if (r.to.empty()) throw DatabaseError("rule needs \"to\"");
    if (r.kind != "const" && r.from.empty()) throw DatabaseError("rule needs \"from\"");
    if ((r.kind == "direct" || r.kind == "decode" || r.kind == "unpack_bits") && r.from.size() != 1)
        throw DatabaseError(r.kind + " takes exactly one \"from\" signal");
    if ((r.kind == "encode" || r.kind == "pack_bits") && r.to.size() != 1)
        throw DatabaseError(r.kind + " writes exactly one \"to\" signal");
    if ((r.kind == "encode" || r.kind == "decode") && !r.codes.is_object())
        throw DatabaseError(r.kind + " needs \"codes\": {signal: code}");
    if (r.kind == "const" && r.value.is_null()) throw DatabaseError("const needs \"value\"");
    return r;
}

ConnectorProfile ConnectorProfile::from_json(const Json& j, const std::string& path) {
    ConnectorProfile p;
    p.path = path;
    const Json& c = j["connector"];
    p.name = c.str("name", "connector");
    p.customer = c.str("customer");
    p.version = c.str("version", "1.0");
    p.description = c.str("description");
    p.vehicle_db = j.str("vehicle_db");
    if (p.vehicle_db.empty()) throw DatabaseError("connector profile needs \"vehicle_db\"");
    if (!path.empty() && fs::path(p.vehicle_db).is_relative())
        p.vehicle_db = fs::weakly_canonical(fs::absolute(path).parent_path() / p.vehicle_db).string();
    for (const char* dir : {"tx", "rx"}) {
        const Json& arr = j[dir];
        if (arr.is_null()) continue;
        if (!arr.is_array()) throw DatabaseError(std::string(dir) + " must be a list of rules");
        int i = 0;
        for (auto& r : arr.as_array()) {
            try {
                (std::string(dir) == "tx" ? p.tx : p.rx).push_back(parse_rule(r, dir, i));
            } catch (const std::exception& e) {
                throw DatabaseError(std::string(dir) + "[" + std::to_string(i) + "]: " + e.what());
            }
            ++i;
        }
    }
    return p;
}

ConnectorProfile ConnectorProfile::load(const std::string& path) { return from_json(Json::parse_file(path), path); }

// ------------------------------------------------------------------ evaluation
static double apply_steps(const std::vector<ConvStep>& steps, double x, const Signal* src, const Signal* dst) {
    const Signal* label_sig = src;   // labels make sense until a numeric step changes the value
    for (auto& s : steps) {
        if (s.op == "noop") continue;
        if (s.op == "unit") x = convert_unit(s.unit, x);
        else if (s.op == "scale") x *= s.a;
        else if (s.op == "offset") x += s.a;
        else if (s.op == "invert") x = x != 0 ? 0 : 1;
        else if (s.op == "threshold") x = x >= s.a ? 1 : 0;
        else if (s.op == "round") x = s.a > 0 ? std::round(x / s.a) * s.a : std::round(x);
        else if (s.op == "clamp") x = std::min(std::max(x, s.a), s.b);
        else if (s.op == "lookup") {
            auto& pts = s.table.as_array();
            if (x <= pts.front()[0].as_number()) x = pts.front()[1].as_number();
            else if (x >= pts.back()[0].as_number()) x = pts.back()[1].as_number();
            else
                for (size_t i = 1; i < pts.size(); ++i) {
                    double x0 = pts[i - 1][0].as_number(), x1 = pts[i][0].as_number();
                    if (x <= x1) {
                        double y0 = pts[i - 1][1].as_number(), y1 = pts[i][1].as_number();
                        x = x1 == x0 ? y1 : y0 + (y1 - y0) * (x - x0) / (x1 - x0);
                        break;
                    }
                }
        } else if (s.op == "map") {
            const Json* hit = nullptr;
            if (label_sig)
                if (auto l = label_sig->enum_label(x))
                    for (auto& [k, v] : s.table.as_object())
                        if (lower(k) == lower(*l)) { hit = &v; break; }
            if (!hit) {
                std::string nk = num_key(x);
                for (auto& [k, v] : s.table.as_object())
                    if (k == nk) { hit = &v; break; }
            }
            if (!hit && s.table.contains("default")) hit = &s.table["default"];
            if (hit) {
                if (hit->is_string() && dst) x = dst->to_physical(*hit);
                else x = hit->is_string() ? Json(hit->as_string()).as_int() : hit->as_number();
            }
            label_sig = dst;   // after a map the value is in the destination's terms
            continue;
        }
        label_sig = nullptr;
    }
    return x;
}

std::vector<std::pair<std::string, double>> evaluate_rule(const MapRule& r, const SignalDatabase& src, const SignalDatabase& dst,
                                                          const std::function<double(const std::string&)>& get) {
    std::vector<std::pair<std::string, double>> out;
    const Signal* d0 = dst.find_signal(r.to.front());
    if (r.kind == "const") {
        for (auto& t : r.to) out.emplace_back(t, value_for(dst.signal(t), r.value));
        return out;
    }
    if (r.kind == "direct") {
        const Signal& s = src.signal(r.from.front());
        double x = get(s.name);
        for (auto& t : r.to) {
            const Signal& d = dst.signal(t);
            out.emplace_back(t, d.clamp(apply_steps(r.steps, x, &s, &d)));
        }
        return out;
    }
    if (r.kind == "encode") {
        const Signal& d = dst.signal(r.to.front());
        double code = r.none.is_null() ? 0 : value_for(d, r.none);
        for (auto& [sig, c] : r.codes.as_object()) {
            if (get(sig) != 0) {
                code = value_for(d, c);
                break;
            }
        }
        out.emplace_back(d.name, d.clamp(apply_steps(r.steps, code, nullptr, &d)));
        return out;
    }
    if (r.kind == "decode") {
        const Signal& s = src.signal(r.from.front());
        double x = apply_steps(r.steps, get(s.name), &s, nullptr);
        for (auto& t : r.to) {
            const Json& c = r.codes[t];
            bool hit = !c.is_null() && std::fabs(x - value_for(s, c)) < 1e-9;
            out.emplace_back(t, hit ? r.on : r.off);
        }
        return out;
    }
    if (r.kind == "pack_bits") {
        double v = 0;
        for (size_t i = 0; i < r.from.size(); ++i)
            if (get(r.from[i]) != 0) v += std::ldexp(1.0, static_cast<int>(i));
        out.emplace_back(r.to.front(), d0 ? d0->clamp(apply_steps(r.steps, v, nullptr, d0)) : v);
        return out;
    }
    // unpack_bits
    const Signal& s = src.signal(r.from.front());
    auto bits = static_cast<uint64_t>(std::llround(std::max(0.0, apply_steps(r.steps, get(s.name), &s, nullptr))));
    for (size_t i = 0; i < r.to.size(); ++i) out.emplace_back(r.to[i], (bits >> i) & 1 ? r.on : r.off);
    return out;
}

std::string MapRule::summary() const {
    std::string s;
    auto add = [&](const std::string& x) { s += (s.empty() ? "" : ", ") + x; };
    if (kind != "direct") add(kind);
    if (kind == "const") add("= " + (value.is_string() ? value.as_string() : value.dump()));
    for (auto& st : steps) {
        if (st.op == "unit") add(st.unit);
        else if (st.op == "scale") add("× " + num_key(st.a));
        else if (st.op == "offset") add((st.a < 0 ? "− " : "+ ") + num_key(std::fabs(st.a)));
        else if (st.op == "map") add("enum map (" + std::to_string(st.table.size()) + ")");
        else if (st.op == "lookup") add("lookup (" + std::to_string(st.table.size()) + " points)");
        else if (st.op == "invert") add("invert");
        else if (st.op == "threshold") add("≥ " + num_key(st.a));
        else if (st.op == "round") add("round " + num_key(st.a));
        else if (st.op == "clamp") add("clamp " + num_key(st.a) + "…" + num_key(st.b));
    }
    if (kind == "encode" || kind == "decode") add(std::to_string(codes.size()) + " codes");
    return s.empty() ? "copy" : s;
}

// ------------------------------------------------------------------ checking
static bool is_e2e_signal(const SignalDatabase& db, const Signal& s) {
    const Pdu& p = db.pdu(s.pdu);
    return p.e2e && (p.e2e->counter_signal == s.name || p.e2e->crc_signal == s.name);
}

std::vector<ConnectorIssue> ConnectorProfile::check(const SignalDatabase& hmi, const SignalDatabase& veh) const {
    std::vector<ConnectorIssue> out;
    auto issue = [&](const std::string& lvl, const std::string& where, const std::string& m) { out.push_back({lvl, where, m}); };
    std::map<std::string, std::string> written;   // target signal -> first rule
    std::set<std::string> used_src_tx, used_src_rx;
    for (auto* rules : {&tx, &rx}) {
        for (auto& r : *rules) {
            std::string where = r.dir + "[" + std::to_string(r.index) + "]";
            bool is_tx = r.dir == "tx";
            const SignalDatabase& src = is_tx ? hmi : veh;
            const SignalDatabase& dst = is_tx ? veh : hmi;
            std::string sname = is_tx ? "HMI" : "vehicle", dname = is_tx ? "vehicle" : "HMI";
            Direction want_dst = is_tx ? Direction::Tx : Direction::Rx;
            bool ok = true;
            for (auto& f : r.from) {
                const Signal* s = src.find_signal(f);
                if (!s) { issue("error", where, "unknown " + sname + " signal '" + f + "'"); ok = false; continue; }
                (is_tx ? used_src_tx : used_src_rx).insert(f);
                Direction d = src.pdu(s->pdu).direction;
                if (is_tx && d != Direction::Tx) issue("warning", where, "'" + f + "' is an HMI feedback (rx) signal; tx rules normally read HMI tx signals");
                if (!is_tx && d != Direction::Rx) issue("error", where, "'" + f + "' is sent by the simulator (vehicle tx), it never arrives from the target");
            }
            for (auto& t : r.to) {
                const Signal* s = dst.find_signal(t);
                if (!s) { issue("error", where, "unknown " + dname + " signal '" + t + "'"); ok = false; continue; }
                if (dst.pdu(s->pdu).direction != want_dst)
                    issue("error", where, "'" + t + "' is in " + dname + " PDU " + s->pdu + " which goes the other way");
                if (is_tx && is_e2e_signal(dst, *s)) issue("warning", where, "'" + t + "' is an E2E counter/CRC; the engine overwrites it");
                auto [it, fresh] = written.emplace(dname + ":" + t, where);
                if (!fresh) issue("warning", where, "'" + t + "' is also written by " + it->second + " (last write wins)");
            }
            if (!ok) continue;
            // enum labels used in maps and codes
            const Signal* s0 = r.from.empty() ? nullptr : src.find_signal(r.from.front());
            const Signal* d0 = dst.find_signal(r.to.front());
            for (auto& st : r.steps) {
                if (st.op != "map") continue;
                for (auto& [k, v] : st.table.as_object()) {
                    if (k != "default" && s0 && !s0->enums.empty() && !s0->enum_raw(k) && num_key(std::atof(k.c_str())) != k)
                        issue("warning", where, "map key '" + k + "' is not a label of " + s0->name);
                    if (v.is_string() && v.as_string() == "TODO") {
                        issue("error", where, "map entry '" + k + "' is still TODO (pick a " + (d0 ? d0->name : std::string("target")) + " label)");
                        continue;
                    }
                    if (v.is_string() && d0) {
                        try { d0->to_physical(v); } catch (const std::exception&) {
                            issue("error", where, "'" + v.as_string() + "' is not a label of " + d0->name);
                        }
                    }
                }
                if (s0 && !s0->enums.empty())
                    for (auto& [raw, label] : s0->enums) {
                        bool covered = st.table.contains("default");
                        for (auto& [k, v] : st.table.as_object()) covered = covered || lower(k) == lower(label) || k == std::to_string(raw);
                        if (!covered) issue("warning", where, s0->name + " = " + label + " has no entry in the map and no default (passes through as " + std::to_string(raw) + ")");
                    }
            }
            if (r.kind == "encode" || r.kind == "decode") {
                const Signal* coded = r.kind == "encode" ? d0 : s0;
                for (auto& [k, v] : r.codes.as_object()) {
                    const SignalDatabase& keydb = r.kind == "encode" ? src : dst;
                    if (!keydb.find_signal(k)) issue("error", where, "codes key '" + k + "' is not a known signal");
                    if (r.kind == "encode" && std::find(r.from.begin(), r.from.end(), k) == r.from.end())
                        issue("warning", where, "codes key '" + k + "' is not listed in \"from\"");
                    if (r.kind == "decode" && std::find(r.to.begin(), r.to.end(), k) == r.to.end())
                        issue("warning", where, "codes key '" + k + "' is not listed in \"to\"");
                    if (coded) {
                        try { coded->to_physical(v); } catch (const std::exception&) {
                            issue("error", where, "code '" + (v.is_string() ? v.as_string() : v.dump()) + "' is not valid for " + coded->name);
                        }
                    }
                }
            }
            if (r.kind == "pack_bits" && d0 && !d0->is_float() && r.from.size() > static_cast<size_t>(d0->length))
                issue("error", where, std::to_string(r.from.size()) + " bits do not fit into " + d0->name + " (" + std::to_string(d0->length) + " bits)");
            // range: push the source range through a numeric conversion and compare
            if (r.kind == "direct" && s0 && d0 && s0->enums.empty() && d0->enums.empty()) {
                bool numeric = std::all_of(r.steps.begin(), r.steps.end(), [](const ConvStep& st) { return st.op != "map"; });
                if (numeric) {
                    try {
                        double a = apply_steps(r.steps, s0->phys_min(), s0, d0), b = apply_steps(r.steps, s0->phys_max(), s0, d0);
                        double lo = std::min(a, b), hi = std::max(a, b);
                        double tol = std::fabs(d0->factor);
                        if (lo < d0->phys_min() - tol || hi > d0->phys_max() + tol)
                            issue("warning", where, s0->name + " " + num_key(s0->phys_min()) + "…" + num_key(s0->phys_max()) + " " + s0->unit +
                                                        " becomes " + num_key(lo) + "…" + num_key(hi) + " but " + d0->name + " holds " +
                                                        num_key(d0->phys_min()) + "…" + num_key(d0->phys_max()) + " " + d0->unit + " (clamped)");
                        if (!s0->unit.empty() && !d0->unit.empty() && canon_unit(s0->unit) != canon_unit(d0->unit)) {
                            bool has_unit = std::any_of(r.steps.begin(), r.steps.end(), [](const ConvStep& st) { return st.op == "unit" || st.op == "scale" || st.op == "lookup"; });
                            if (!has_unit) issue("warning", where, "units differ (" + s0->unit + " -> " + d0->unit + ") but no unit/scale conversion is set");
                        }
                    } catch (const std::exception&) {
                    }
                }
            }
            if (!s0 || !d0) continue;
            if (r.kind == "direct" && !s0->enums.empty() && !d0->enums.empty() &&
                std::none_of(r.steps.begin(), r.steps.end(), [](const ConvStep& st) { return st.op == "map"; }) && s0->enums != d0->enums)
                issue("warning", where, s0->name + " and " + d0->name + " have different enums; add a \"map\"");
        }
    }
    // coverage
    std::vector<std::string> miss_tx, miss_rx, veh_unset;
    for (auto* s : hmi.all_signals()) {
        if (is_e2e_signal(hmi, *s)) continue;
        bool tx_side = hmi.pdu(s->pdu).direction == Direction::Tx;
        if (tx_side && !used_src_tx.count(s->name)) miss_tx.push_back(s->name);
        if (!tx_side && !written.count("HMI:" + s->name)) miss_rx.push_back(s->name);
    }
    for (auto* s : veh.all_signals())
        if (veh.pdu(s->pdu).direction == Direction::Tx && !is_e2e_signal(veh, *s) && !written.count("vehicle:" + s->name))
            veh_unset.push_back(s->name);
    auto join = [](const std::vector<std::string>& v) {
        std::string o;
        for (auto& x : v) o += (o.empty() ? "" : ", ") + x;
        return o;
    };
    if (!miss_rx.empty())
        issue("warning", "coverage", std::to_string(miss_rx.size()) + " HMI feedback signal(s) get no value from the target: " + join(miss_rx));
    if (!miss_tx.empty())
        issue("info", "coverage", std::to_string(miss_tx.size()) + " HMI signal(s) are not sent to the target: " + join(miss_tx));
    if (!veh_unset.empty())
        issue("info", "coverage", std::to_string(veh_unset.size()) + " vehicle signal(s) stay at their initial value: " + join(veh_unset));
    std::set<std::string> fed;
    for (auto& [k, v] : written)
        if (k.rfind("HMI:", 0) == 0) fed.insert(hmi.signal(k.substr(4)).pdu);
    for (auto& p : hmi.pdus)
        if (p.direction == Direction::Rx && p.timeout_ms > 0 && !fed.count(p.name))
            issue("warning", "coverage", "HMI PDU " + p.name + " is never fed, so it will report a timeout");
    return out;
}

// ------------------------------------------------------------------ template generator
static std::string norm(const std::string& s) {
    std::string o;
    for (char c : s)
        if (std::isalnum(static_cast<unsigned char>(c))) o += static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return o;
}

static std::string canon_unit(const std::string& unit) {
    std::string u = lower(unit);
    if (u == "°c" || u == "degc" || u == "c" || u == "deg c") return "degC";
    if (u == "°f" || u == "degf" || u == "f" || u == "deg f") return "degF";
    if (u == "kph" || u == "km/h" || u == "kmh") return "km/h";
    if (u == "mps" || u == "m/s") return "m/s";
    if (u == "kw") return "kW";
    if (u == "w") return "W";
    if (u == "pct" || u == "percent") return "%";
    return u;
}

static std::string unit_spec(const std::string& a, const std::string& b) {
    std::string s = canon_unit(a) + "->" + canon_unit(b);
    try {
        convert_unit(s, 1);
        return s;
    } catch (const std::exception&) {
        return "";
    }
}

Json suggest_rule(const Signal& from, const Signal& to) {
    Json r = Json::object();
    r["from"] = from.name;
    r["to"] = to.name;
    if (!from.unit.empty() && !to.unit.empty() && canon_unit(from.unit) != canon_unit(to.unit)) {
        std::string u = unit_spec(from.unit, to.unit);
        if (!u.empty()) r["unit"] = u;
        else r["note"] = "TODO: convert " + from.unit + " to " + to.unit;
    }
    if (!from.enums.empty() && !to.enums.empty() && from.enums != to.enums) {
        Json m = Json::object();
        bool all = true;
        for (auto& [raw, label] : from.enums) {
            std::string hit;
            for (auto& [r2, l2] : to.enums)
                if (norm(l2) == norm(label) || norm(l2).rfind(norm(label), 0) == 0) { hit = l2; break; }
            if (hit.empty()) all = false;
            m[label] = hit.empty() ? Json("TODO") : Json(hit);
        }
        r["map"] = m;
        if (!all) r["note"] = "TODO: complete the enum map";
    }
    return r;
}

Json generate_profile(const SignalDatabase& hmi, const SignalDatabase& veh, const std::string& vehicle_db_ref) {
    Json j = Json::object();
    Json c = Json::object();
    c["name"] = "New connector";
    c["customer"] = veh.name;
    c["version"] = "0.1";
    c["description"] = "Generated by hmisim connector init. Review every rule, then fill the todo lists.";
    j["connector"] = c;
    j["vehicle_db"] = vehicle_db_ref;
    std::set<std::string> used_veh;
    auto match = [&](const Signal& s, Direction want) -> const Signal* {
        const Signal* best = nullptr;
        for (auto* v : veh.all_signals()) {
            if (veh.pdu(v->pdu).direction != want || used_veh.count(v->name) || is_e2e_signal(veh, *v)) continue;
            if ((!s.vss.empty() && s.vss == v->vss) || norm(s.name) == norm(v->name)) return v;
            std::string a = norm(s.name), b = norm(v->name);
            if (!best && a.size() > 4 && b.size() > 4 && (a.find(b) != std::string::npos || b.find(a) != std::string::npos)) best = v;
        }
        return best;
    };
    auto make_rule = [](const Signal& from, const Signal& to) { return suggest_rule(from, to); };
    Json tx = Json::array(), rx = Json::array(), todo_tx = Json::array(), todo_rx = Json::array(), unused = Json::array();
    for (auto* s : hmi.all_signals()) {
        if (is_e2e_signal(hmi, *s)) continue;
        bool is_tx = hmi.pdu(s->pdu).direction == Direction::Tx;
        const Signal* m = match(*s, is_tx ? Direction::Tx : Direction::Rx);
        if (!m) { (is_tx ? todo_tx : todo_rx).push_back(s->name); continue; }
        used_veh.insert(m->name);
        if (is_tx) tx.push_back(make_rule(*s, *m));
        else rx.push_back(make_rule(*m, *s));
    }
    for (auto* v : veh.all_signals())
        if (!used_veh.count(v->name) && !is_e2e_signal(veh, *v)) unused.push_back(v->name + " (" + to_string(veh.pdu(v->pdu).direction) + ")");
    j["tx"] = tx;
    j["rx"] = rx;
    Json todo = Json::object();
    todo["hmi_tx_not_mapped"] = todo_tx;
    todo["hmi_rx_not_mapped"] = todo_rx;
    todo["vehicle_signals_not_used"] = unused;
    j["todo"] = todo;
    return j;
}

// ------------------------------------------------------------------ runtime
VehicleConnector::VehicleConnector(Engine& hmi, Engine& vehicle, ConnectorProfile profile)
    : hmi_(hmi), vehicle_(vehicle), profile_(std::move(profile)) {
    for (auto& r : profile_.tx)
        for (auto& f : r.from) tx_by_source_[f].push_back(&r);
    for (auto& r : profile_.rx) {
        std::set<std::string> pdus;
        for (auto& f : r.from)
            if (auto* s = vehicle_.db().find_signal(f)) pdus.insert(s->pdu);
        for (auto& p : pdus) rx_by_vehicle_pdu_[p].push_back(&r);
    }
    for (auto& r : profile_.tx) {
        std::set<std::string> vp;
        for (auto& t : r.to)
            if (auto* s = vehicle_.db().find_signal(t)) vp.insert(s->pdu);
        for (auto& f : r.from)
            if (auto* s = hmi_.db().find_signal(f))
                for (auto& p : vp) {
                    auto& v = fed_vehicle_pdus_[s->pdu];
                    if (std::find(v.begin(), v.end(), p) == v.end()) v.push_back(p);
                }
    }
    sync_tx();
    hmi_listeners_.push_back(hmi_.add_value_listener([this](const std::string& s, double, const std::string& src) {
        if (src != "connector") on_hmi_value(s);
    }));
    hmi_listeners_.push_back(hmi_.add_pdu_control_listener([this](const std::string& p, const std::string& a, bool f) { on_control(p, a, f); }));
    vehicle_listeners_.push_back(vehicle_.add_rx_hook([this](Engine&, const Pdu& p, const ValueMap&) { on_vehicle_rx(p); }));
}

VehicleConnector::~VehicleConnector() {
    for (int id : hmi_listeners_) hmi_.remove_listener(id);
    for (int id : vehicle_listeners_) vehicle_.remove_listener(id);
}

void VehicleConnector::error(const MapRule& r, const std::exception& e) {
    errors_++;
    std::lock_guard<std::mutex> l(mu_);
    last_error_ = r.dir + "[" + std::to_string(r.index) + "]: " + e.what();
}

void VehicleConnector::apply_tx(const MapRule& r) {
    try {
        auto out = evaluate_rule(r, hmi_.db(), vehicle_.db(), [this](const std::string& s) { return hmi_.get(s); });
        for (auto& [k, v] : out) vehicle_.set(k, Json(v), "connector");
        tx_updates_++;
    } catch (const std::exception& e) {
        error(r, e);
    }
}

void VehicleConnector::sync_tx() {
    for (auto& r : profile_.tx) apply_tx(r);
    for (auto& r : profile_.rx)
        if (r.kind == "const") {
            try {
                for (auto& [k, v] : evaluate_rule(r, vehicle_.db(), hmi_.db(), [](const std::string&) { return 0.0; }))
                    hmi_.set(k, Json(v), "connector");
            } catch (const std::exception& e) {
                error(r, e);
            }
        }
}

void VehicleConnector::on_hmi_value(const std::string& sig) {
    auto it = tx_by_source_.find(sig);
    if (it == tx_by_source_.end()) return;
    for (auto* r : it->second) apply_tx(*r);
}

void VehicleConnector::on_vehicle_rx(const Pdu& p) {
    auto it = rx_by_vehicle_pdu_.find(p.name);
    if (it == rx_by_vehicle_pdu_.end()) return;
    std::map<std::string, ValueMap> by_pdu;   // HMI rx PDU -> values
    for (auto* r : it->second) {
        try {
            auto out = evaluate_rule(*r, vehicle_.db(), hmi_.db(), [this](const std::string& s) { return vehicle_.get(s); });
            for (auto& [k, v] : out) by_pdu[hmi_.db().signal(k).pdu][k] = v;
            rx_updates_++;
        } catch (const std::exception& e) {
            error(*r, e);
        }
    }
    for (auto& [pdu, vals] : by_pdu) {
        if (hmi_.db().pdu(pdu).direction != Direction::Rx) {
            for (auto& [k, v] : vals) hmi_.set(k, Json(v), "connector");
            continue;
        }
        hmi_.inject_rx(pdu, vals, "vehicle:" + p.name);
    }
}

std::vector<std::string> VehicleConnector::vehicle_pdus_for(const std::string& sig) const {
    std::vector<std::string> out;
    auto it = tx_by_source_.find(sig);
    if (it == tx_by_source_.end()) return out;
    for (auto* r : it->second)
        for (auto& t : r->to)
            if (auto* s = vehicle_.db().find_signal(t))
                if (std::find(out.begin(), out.end(), s->pdu) == out.end()) out.push_back(s->pdu);
    return out;
}

std::vector<const MapRule*> VehicleConnector::rx_rules_for(const std::string& pdu) const {
    auto it = rx_by_vehicle_pdu_.find(pdu);
    return it == rx_by_vehicle_pdu_.end() ? std::vector<const MapRule*>{} : it->second;
}

void VehicleConnector::deliver_rx(const std::string& vehicle_pdu) { on_vehicle_rx(vehicle_.db().pdu(vehicle_pdu)); }

void VehicleConnector::on_control(const std::string& pdu, const std::string& action, bool flag) {
    auto it = fed_vehicle_pdus_.find(pdu);
    if (it == fed_vehicle_pdus_.end()) return;
    for (auto& vp : it->second) {
        if (action == "pause") vehicle_.pause_pdu(vp, flag);
        else if (action == "send") vehicle_.send_pdu(vp);
    }
}

Json VehicleConnector::stats() const {
    Json j = Json::object();
    j["name"] = profile_.name;
    j["customer"] = profile_.customer;
    j["tx_updates"] = static_cast<double>(tx_updates_.load());
    j["rx_updates"] = static_cast<double>(rx_updates_.load());
    j["errors"] = static_cast<double>(errors_.load());
    std::lock_guard<std::mutex> l(mu_);
    j["last_error"] = last_error_;
    return j;
}

Json VehicleConnector::info() const {
    Json j = stats();
    j["version"] = profile_.version;
    j["description"] = profile_.description;
    j["vehicle_db"] = profile_.vehicle_db;
    j["vehicle_db_name"] = vehicle_.db().name;
    Json rules = Json::array();
    auto side = [](const Engine& e, const std::vector<std::string>& sigs) {
        Json a = Json::array();
        for (auto& n : sigs) {
            Json x = Json::object();
            x["signal"] = n;
            const Signal* s = e.db().find_signal(n);
            double v = s ? e.get(n) : 0;
            x["value"] = v;
            x["text"] = s ? s->format(v) : "?";
            x["pdu"] = s ? s->pdu : "";
            a.push_back(x);
        }
        return a;
    };
    for (auto* list : {&profile_.tx, &profile_.rx})
        for (auto& r : *list) {
            Json x = Json::object();
            x["dir"] = r.dir;
            x["index"] = r.index;
            x["kind"] = r.kind;
            x["conversion"] = r.summary();
            x["note"] = r.note;
            bool tx = r.dir == "tx";
            x["from"] = side(tx ? hmi_ : vehicle_, r.from);
            x["to"] = side(tx ? vehicle_ : hmi_, r.to);
            rules.push_back(x);
        }
    j["rules"] = rules;
    Json pdus = Json::array();
    for (auto& p : vehicle_.db().pdus) {
        auto st = vehicle_.status(p.name);
        Json x = Json::object();
        x["name"] = p.name;
        x["id"] = hex(p.id);
        x["dir"] = vehicle_.is_tx(p) ? "tx" : "rx";
        x["tx"] = static_cast<double>(st.tx_count);
        x["rx"] = static_cast<double>(st.rx_count);
        x["timed_out"] = st.timed_out;
        x["paused"] = vehicle_.is_paused(p.name);
        pdus.push_back(x);
    }
    j["vehicle_pdus"] = pdus;
    return j;
}

}  // namespace hmisim
