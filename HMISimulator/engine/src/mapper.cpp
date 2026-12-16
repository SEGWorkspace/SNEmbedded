#include "hmisim/mapper.hpp"

#include <algorithm>
#include <cmath>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <map>
#include <set>
#include <sstream>

#include "hmisim/connector.hpp"
#include "hmisim/protocol.hpp"

namespace fs = std::filesystem;

namespace hmisim {

std::string mapper_slug(const std::string& name) {
    std::string o;
    for (char c : name) {
        unsigned char u = static_cast<unsigned char>(c);
        if (std::isalnum(u)) o += static_cast<char>(std::tolower(u));
        else if (!o.empty() && o.back() != '_') o += '_';
    }
    while (!o.empty() && o.back() == '_') o.pop_back();
    if (o.size() > 48) o.resize(48);
    return o.empty() ? "connector" : o;
}

SignalMapper::SignalMapper(const SignalDatabase& hmi, std::string dir) : hmi_(hmi), dir_(std::move(dir)) {}

std::string SignalMapper::safe_path(const std::string& rel) const {
    if (rel.empty()) throw DatabaseError("file name missing");
    fs::path root = fs::weakly_canonical(fs::absolute(dir_));
    fs::path p = fs::weakly_canonical(root / fs::path(rel));
    auto r = p.lexically_relative(root);
    if (r.empty() || r.native().rfind(fs::path("..").native(), 0) == 0 || p.is_relative())
        throw DatabaseError("'" + rel + "' is outside the mapper folder");
    return p.string();
}

static void write_text(const fs::path& p, const std::string& text) {
    std::ofstream f(p, std::ios::binary);
    if (!f) throw DatabaseError("cannot write " + p.string());
    f << text;
}

// A loaded vehicle database: "raw" is kept for saving (it keeps ecu_rules and comments-free
// layout), "view" is the normalised form the window draws.
static Json db_reply(const Json& raw, const std::string& name_hint) {
    SignalDatabase db = SignalDatabase::from_json(raw);
    Json r = Json::object();
    r["raw"] = raw;
    Json view = db.to_json();
    if (db.name.empty() || db.name == "signals") view["database"]["name"] = name_hint;
    r["view"] = view;
    Json w = Json::array();
    for (auto& m : db.validate()) w.push_back(m);
    r["warnings"] = w;
    r["pdus"] = static_cast<double>(db.pdus.size());
    r["signals"] = static_cast<double>(db.all_signals().size());
    return r;
}

static Json load_db_file(const std::string& path, const std::vector<std::string>& rx_nodes) {
    std::string ext = fs::path(path).extension().string();
    for (auto& c : ext) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    if (ext == ".dbc") return db_reply(import_dbc(path, rx_nodes).to_json(), fs::path(path).stem().string());
    return db_reply(Json::parse_file(path), fs::path(path).stem().string());
}

static ConnectorProfile profile_of(const Json& j) {
    Json p = j;
    if (p.str("vehicle_db").empty()) p["vehicle_db"] = "vehicle.json";
    return ConnectorProfile::from_json(p, "");
}

static std::string endpoint_port(const std::string& ep) {
    auto c = ep.rfind(':');
    return c == std::string::npos ? ep : ep.substr(c + 1);
}

std::vector<std::pair<std::string, std::string>> SignalMapper::make_files(const std::string& slug, const Json& profile_in,
                                                                         const Json& vehicle_raw, const Json& target) {
    const std::string conn_file = slug + "_connector.json", db_file = slug + "_vehicle.json";
    // customer database with the target link from the window
    Json vdb = vehicle_raw;
    TransportConfig t;
    t.name = "target";
    const Json& vts = static_cast<const Json&>(vdb)["transports"];
    if (vts.is_array() && vts.size() > 0) t = TransportConfig::from_json(vts[size_t{0}]);
    if (!target.str("type").empty()) t.type = target.str("type");
    if (!target.str("protocol").empty()) t.protocol = target.str("protocol");
    if (target.contains("remote")) t.remote = target.str("remote");
    if (target.contains("listen")) t.listen = target.str("listen");
    if (target.contains("interface")) t.interface_ip = target.str("interface");
    Json ts = Json::array();
    ts.push_back(t.to_json());
    if (vdb["transports"].is_array())
        for (size_t i = 1; i < vdb["transports"].size(); ++i) ts.push_back(static_cast<const Json&>(vdb)["transports"][i]);
    vdb["transports"] = ts;
    SignalDatabase check_db = SignalDatabase::from_json(vdb);   // throws on a broken database
    (void)check_db;

    Json prof = Json::object();
    Json meta = profile_in["connector"].is_object() ? profile_in["connector"] : Json::object();
    if (meta.str("name").empty()) meta["name"] = slug;
    prof["connector"] = meta;
    prof["vehicle_db"] = db_file;
    prof["tx"] = profile_in["tx"].is_array() ? profile_in["tx"] : Json::array();
    prof["rx"] = profile_in["rx"].is_array() ? profile_in["rx"] : Json::array();
    (void)profile_of(prof);   // throws on a broken rule

    std::string name = meta.str("name"), customer = meta.str("customer");
    bool udp = t.type == "udp";
    std::string sim_listen_port = endpoint_port(t.listen), sim_remote_port = endpoint_port(t.remote);
    std::string ecu_args = "--listen 0.0.0.0:" + sim_remote_port + " --remote 127.0.0.1:" + sim_listen_port + " --protocol " + t.protocol;

    std::vector<std::pair<std::string, std::string>> out;
    out.emplace_back(conn_file, prof.dump(2) + "\n");
    out.emplace_back(db_file, vdb.dump(2) + "\n");

    auto sh = [&](const std::string& what, const std::string& cmd) {
        return "#!/bin/sh\n"
               "# Generated by the Magna HMI HIL Simulator signal mapper.\n"
               "# " + what + "\n"
               "# Set HMISIM to the hmisim binary if it is not in the repository build folder or on PATH.\n"
               "HERE=\"$(cd \"$(dirname \"$0\")\" && pwd)\"\n"
               "HMISIM=\"${HMISIM:-$HERE/../../../build/hmisim}\"\n"
               "[ -x \"$HMISIM\" ] || HMISIM=hmisim\n" +
               cmd + "\n";
    };
    auto bat = [&](const std::string& what, const std::string& cmd) {
        return "@echo off\r\n"
               "rem Generated by the Magna HMI HIL Simulator signal mapper.\r\n"
               "rem " + what + "\r\n"
               "rem Set HMISIM to hmisim.exe if it is not in the repository build folder or on PATH.\r\n"
               "set \"HERE=%~dp0\"\r\n"
               "if \"%HMISIM%\"==\"\" set \"HMISIM=%HERE%..\\..\\..\\build\\Release\\hmisim.exe\"\r\n"
               "if not exist \"%HMISIM%\" set \"HMISIM=hmisim.exe\"\r\n" +
               cmd + "\r\n";
    };
    std::string run_what = "Runs the simulator against " + (customer.empty() ? name : customer) + " (" + t.remote + ") through the connector.";
    out.emplace_back("run_hil.sh", sh(run_what, "exec \"$HMISIM\" run --connector \"$HERE/" + conn_file + "\" \"$@\""));
    out.emplace_back("run_hil.bat", bat(run_what, "\"%HMISIM%\" run --connector \"%HERE%" + conn_file + "\" %*"));
    std::string test_what = "Runs test scenarios headless through the connector and writes reports. Pass scenario files, default: the repository scenarios.";
    out.emplace_back("run_tests.sh", sh(test_what, "[ $# -gt 0 ] || set -- \"$HERE\"/../../../scenarios/*.json\n"
                                                    "exec \"$HMISIM\" test \"$@\" --connector \"$HERE/" + conn_file + "\" --report-dir \"$HERE/reports\""));
    out.emplace_back("run_tests.bat", bat(test_what, "set \"SCEN=%*\"\r\nif \"%SCEN%\"==\"\" set \"SCEN=%HERE%..\\..\\..\\scenarios\\*.json\"\r\n"
                                                      "\"%HMISIM%\" test %SCEN% --connector \"%HERE%" + conn_file + "\" --report-dir \"%HERE%reports\""));
    if (udp) {
        std::string ecu_what = "Desk test without hardware: a fake customer target on this PC that answers the simulator.";
        out.emplace_back("run_fake_ecu.sh", sh(ecu_what, "exec \"$HMISIM\" ecu --db \"$HERE/" + db_file + "\" " + ecu_args + " --no-control \"$@\""));
        out.emplace_back("run_fake_ecu.bat", bat(ecu_what, "\"%HMISIM%\" ecu --db \"%HERE%" + db_file + "\" " + ecu_args + " --no-control %*"));
    }

    ConnectorProfile p = profile_of(prof);
    std::ostringstream md;
    md << "# " << name << "\n\n"
       << "Generated by the signal mapper of the Magna HMI HIL Simulator.\n\n"
       << "| | |\n|---|---|\n"
       << "| Customer | " << (customer.empty() ? "-" : customer) << " |\n"
       << "| Version | " << meta.str("version", "1.0") << " |\n"
       << "| Customer database | `" << db_file << "` (" << check_db.pdus.size() << " PDUs, " << check_db.all_signals().size() << " signals) |\n"
       << "| Rules | " << p.tx.size() << " TX (HMI → target), " << p.rx.size() << " RX (target → HMI) |\n"
       << "| Target link | " << t.type << " / " << t.protocol << ", target " << t.remote << ", listen " << t.listen << " |\n\n"
       << "## Files\n\n"
       << "| File | Use |\n|---|---|\n"
       << "| `" << conn_file << "` | Connector profile: how HMI signals convert to the customer's signals and back |\n"
       << "| `" << db_file << "` | Customer signal database with the target link |\n"
       << "| `run_hil.sh` / `run_hil.bat` | Simulator, control panel and API against the target |\n"
       << "| `run_tests.sh` / `run_tests.bat` | Scenarios headless, reports in `reports/` |\n";
    if (udp) md << "| `run_fake_ecu.sh` / `run_fake_ecu.bat` | Fake customer target for a desk test on one PC |\n";
    md << "\n## Run\n\n```sh\n";
    if (udp) md << "./run_fake_ecu.sh      # only for a desk test without hardware\n";
    md << "./run_hil.sh           # then open http://127.0.0.1:8600/\n./run_tests.sh\n```\n\n"
       << "On Windows use the `.bat` files. Override the target address without editing files:\n"
       << "`run_hil.sh --remote <thor-ip>:<port> --listen 0.0.0.0:<port>`.\n\n"
       << "Check the mapping at any time with `hmisim connector check --connector " << conn_file << "`.\n";
    out.emplace_back("README.md", md.str());
    return out;
}

void SignalMapper::handle(const std::string& cmd, const Json& req, Json& r) const {
    if (cmd == "mapper_info") {
        Json u = Json::array();
        for (auto& x : unit_conversions()) u.push_back(x);
        r["units"] = u;
        r["folder"] = fs::weakly_canonical(fs::absolute(dir_)).string();
        Json h = Json::object();
        h["name"] = hmi_.name;
        h["version"] = hmi_.version;
        r["hmi"] = h;
    } else if (cmd == "mapper_list") {
        Json profiles = Json::array(), dbs = Json::array();
        fs::path root = fs::absolute(dir_);
        if (fs::exists(root)) {
            std::vector<fs::path> files;
            for (auto it = fs::recursive_directory_iterator(root); it != fs::recursive_directory_iterator(); ++it) {
                if (it.depth() > 2) { it.disable_recursion_pending(); continue; }
                if (it->is_regular_file()) files.push_back(it->path());
            }
            std::sort(files.begin(), files.end());
            for (auto& f : files) {
                std::string rel = fs::relative(f, root).generic_string();
                std::string ext = f.extension().string();
                for (auto& c : ext) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
                if (ext == ".dbc") {
                    Json d = Json::object();
                    d["file"] = rel;
                    d["name"] = f.stem().string();
                    d["format"] = "dbc";
                    dbs.push_back(d);
                    continue;
                }
                if (ext != ".json") continue;
                try {
                    Json j = Json::parse_file(f.string());
                    if (j.contains("connector") && (j.contains("tx") || j.contains("rx"))) {
                        Json d = Json::object();
                        d["file"] = rel;
                        d["name"] = j["connector"].str("name", f.stem().string());
                        d["customer"] = j["connector"].str("customer");
                        d["rules"] = static_cast<double>(j["tx"].size() + j["rx"].size());
                        profiles.push_back(d);
                    } else if (j.contains("pdus")) {
                        Json d = Json::object();
                        d["file"] = rel;
                        d["name"] = j["database"].str("name", f.stem().string());
                        d["format"] = "json";
                        d["pdus"] = static_cast<double>(j["pdus"].size());
                        dbs.push_back(d);
                    }
                } catch (const std::exception&) {
                }
            }
        }
        r["profiles"] = profiles;
        r["databases"] = dbs;
    } else if (cmd == "mapper_open") {
        std::string path = safe_path(req.str("file"));
        Json prof = Json::parse_file(path);
        std::string vref = prof.str("vehicle_db");
        if (vref.empty()) throw DatabaseError("profile has no vehicle_db");
        fs::path vpath = fs::path(vref).is_relative() ? fs::path(path).parent_path() / vref : fs::path(vref);
        r["profile"] = prof;
        r["file"] = req.str("file");
        r["vehicle"] = load_db_file(vpath.string(), {});
        r["vehicle_file"] = fs::relative(fs::weakly_canonical(vpath), fs::weakly_canonical(fs::absolute(dir_))).generic_string();
    } else if (cmd == "mapper_load_db") {
        std::vector<std::string> nodes;
        for (auto& n : req["rx_nodes"].is_array() ? req["rx_nodes"].as_array() : Json::Array{}) nodes.push_back(n.as_string());
        if (req.contains("file")) {
            r["vehicle"] = load_db_file(safe_path(req.str("file")), nodes);
        } else {
            std::string fmt = req.str("format", "json"), text = req.str("text"), name = req.str("name", "customer");
            if (text.empty()) throw DatabaseError("no database text");
            if (fmt == "dbc") {
                fs::path tmp = fs::temp_directory_path() / ("hmisim_mapper_" + mapper_slug(name) + ".dbc");
                write_text(tmp, text);
                Json v;
                try {
                    SignalDatabase d = import_dbc(tmp.string(), nodes);
                    d.name = fs::path(name).stem().string();
                    v = db_reply(d.to_json(), d.name);
                } catch (...) {
                    fs::remove(tmp);
                    throw;
                }
                fs::remove(tmp);
                r["vehicle"] = v;
            } else {
                r["vehicle"] = db_reply(Json::parse(text), fs::path(name).stem().string());
            }
        }
    } else if (cmd == "mapper_auto") {
        SignalDatabase vdb = SignalDatabase::from_json(req["vehicle_db"]);
        r["profile"] = generate_profile(hmi_, vdb, "vehicle.json");
    } else if (cmd == "mapper_suggest") {
        SignalDatabase vdb = SignalDatabase::from_json(req["vehicle_db"]);
        bool tx = req.str("dir", "tx") == "tx";
        const Signal& a = (tx ? hmi_ : vdb).signal(req.str("from"));
        const Signal& b = (tx ? vdb : hmi_).signal(req.str("to"));
        r["rule"] = suggest_rule(a, b);
    } else if (cmd == "mapper_check") {
        SignalDatabase vdb = SignalDatabase::from_json(req["vehicle_db"]);
        Json issues = Json::array();
        int errors = 0, warnings = 0;
        Json rules = Json::array();
        try {
            ConnectorProfile p = profile_of(req["profile"]);
            for (auto& i : p.check(hmi_, vdb)) {
                Json x = Json::object();
                x["level"] = i.level;
                x["where"] = i.where;
                x["message"] = i.message;
                errors += i.level == "error";
                warnings += i.level == "warning";
                issues.push_back(x);
            }
            for (auto* list : {&p.tx, &p.rx})
                for (auto& rule : *list) {
                    Json x = Json::object();
                    x["dir"] = rule.dir;
                    x["index"] = rule.index;
                    x["summary"] = rule.summary();
                    rules.push_back(x);
                }
        } catch (const std::exception& e) {
            Json x = Json::object();
            std::string m = e.what();
            auto colon = m.find("]: ");
            x["level"] = "error";
            x["where"] = colon != std::string::npos && (m[0] == 't' || m[0] == 'r') ? m.substr(0, colon + 1) : "profile";
            x["message"] = colon != std::string::npos ? m.substr(colon + 3) : m;
            issues.push_back(x);
            ++errors;
        }
        r["issues"] = issues;
        r["rules"] = rules;
        r["errors"] = errors;
        r["warnings"] = warnings;
    } else if (cmd == "mapper_preview") {
        SignalDatabase vdb = SignalDatabase::from_json(req["vehicle_db"]);
        ConnectorProfile p = profile_of(req["profile"]);
        bool tx = req.str("dir", "tx") == "tx";
        auto& list = tx ? p.tx : p.rx;
        size_t idx = static_cast<size_t>(req.integer("index"));
        if (idx >= list.size()) throw DatabaseError("no such rule");
        const SignalDatabase& src = tx ? hmi_ : vdb;
        const SignalDatabase& dst = tx ? vdb : hmi_;
        const Json& in = req["inputs"];
        auto get = [&](const std::string& n) {
            const Signal& s = src.signal(n);
            return in.contains(n) ? s.to_physical(in[n]) : s.initial;
        };
        Json out = Json::array();
        for (auto& [name, v] : evaluate_rule(list[idx], src, dst, get)) {
            Json x = Json::object();
            const Signal& s = dst.signal(name);
            double c = s.to_physical(Json(v));
            x["signal"] = name;
            x["value"] = c;
            x["text"] = s.format(c);
            x["clamped"] = std::fabs(c - v) > 1e-9;
            out.push_back(x);
        }
        r["outputs"] = out;
    } else if (cmd == "mapper_save") {
        const Json& prof = req["profile"];
        std::string name = req.str("name", prof["connector"].str("name", "connector"));
        std::string slug = mapper_slug(name);
        fs::path folder = safe_path(slug);
        bool existed = fs::exists(folder);
        if (existed && !req.boolean("overwrite")) {
            r["exists"] = true;
            r["folder"] = folder.string();
            r["saved"] = false;
            return;
        }
        auto files = make_files(slug, prof, req["vehicle_db"], req["target"]);
        fs::create_directories(folder);
        Json list = Json::array();
        for (auto& [fname, text] : files) {
            fs::path p = folder / fname;
            write_text(p, text);
            if (p.extension() == ".sh")
                fs::permissions(p, fs::perms::owner_exec | fs::perms::group_exec | fs::perms::others_exec, fs::perm_options::add);
            Json x = Json::object();
            x["name"] = fname;
            x["path"] = p.string();
            x["content"] = text;
            list.push_back(x);
        }
        r["saved"] = true;
        r["overwritten"] = existed;
        r["folder"] = folder.string();
        r["profile_file"] = slug + "/" + slug + "_connector.json";
        r["files"] = list;
    } else {
        throw DatabaseError("unknown mapper command '" + cmd + "'");
    }
}

}  // namespace hmisim
