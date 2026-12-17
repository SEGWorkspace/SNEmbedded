// hmisim - Magna HMI HIL Simulator engine (command line).
#include <algorithm>
#include <atomic>
#include <csignal>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <thread>

#include "hmisim/connector.hpp"
#include "hmisim/control_server.hpp"
#include "hmisim/ecu_rules.hpp"
#include "hmisim/engine.hpp"
#include "hmisim/scenario.hpp"
#include "hmisim/version.hpp"

using namespace hmisim;
namespace fs = std::filesystem;

static std::atomic<bool> g_stop{false};
static void on_signal(int) { g_stop = true; }

static const char* kUsage = R"(Magna HMI HIL Simulator engine )" HMISIM_VERSION R"(

Usage: hmisim <command> [options]

Commands
  run        Run the simulator with the control panel / API (default role: hmi)
  ecu        Run as a fake ECU (role target + ecu_rules) for sim-to-sim tests
  monitor    Passive monitor: print every decoded PDU received
  test       Run scenario files headless and write JUnit/HTML/JSON reports
  replay     Replay a recording (.jsonl) to the target
  send       Set signals, send their PDUs once and exit
  validate   Check a signal database
  import     Convert a DBC file to the JSON database format
  export-c   Generate C tables for the target library (target/c)
  connector  Vehicle data connector tools: check | convert | init
  version    Print the version

Common options
  --db <file>            Signal database (.json or .dbc)            [config/magna_hmi.json]
  --role hmi|target|monitor
  --remote <host:port>   Target address for every transport (e.g. 192.168.1.50:50000)
  --listen <host:port>   Local receive address for every transport
  --protocol soad|someip|raw
  --transport udp|tcp_client|tcp_server|websocket_server|websocket_client
  --interface <ip>       Local NIC address (multicast / binding)
                         (these four apply to the target link, not to the VSS feed)
  --feed <host:port>     Add a WebSocket VSS JSON feed (e.g. 0.0.0.0:8765)
  --no-feed              Drop the VSS feed transports of the database
  --control <host:port>  Control panel + API address                 [127.0.0.1:8600]
  --no-control           Do not start the control server
  --web <dir>            Control panel files                         [web/dist]
  --scenarios <dir>      Scenario folder for the panel               [scenarios]
  --set Sig=value        Set a signal at start (repeatable)
  --duration <s>         Stop after s seconds (0 = until Ctrl+C)
  --vehicle-model on|off
  --verbose              Print every frame (run, ecu)
  --connector <file>     Talk to the target in a customer's layout through a connector profile
                         (run, test, replay, send). --remote/--listen/... then apply to the
                         customer link; the panel, scenarios and SDKs keep the HMI signal names.
  --mapper-dir <dir>     Signal mapper folder: profiles, customer databases, generated
                         HIL files (http://host:port/mapper.html)    [config/connectors]

test:     hmisim test [options] <scenario.json>... [--report-dir reports] [--only Test]
replay:   hmisim replay [options] <recording.jsonl> [--speed 1.0] [--direction tx|rx|all]
send:     hmisim send [options] --set Sig=value [--pdu Name]
import:   hmisim import <file.dbc> -o <db.json> [--rx-node ECU]...
export-c: hmisim export-c [--db file] -o <dir> [--stem hmi_db]
connector check   --connector <profile.json>            check names, enums, ranges, coverage
connector convert --connector <profile.json> [--set HmiSig=v]... [--rx VehSig=v]...
                                                        dry run: show converted values and bytes
connector init    --vehicle-db <customer.json|.dbc> [-o profile.json]
                                                        generate a starting profile

Exit code: 0 ok, 1 test failures, 2 usage or configuration error.
)";

struct Args {
    std::string cmd;
    std::map<std::string, std::string> opt;
    std::multimap<std::string, std::string> multi;
    std::vector<std::string> pos;
    bool has(const std::string& k) const { return opt.count(k) > 0; }
    std::string get(const std::string& k, const std::string& d = "") const {
        auto it = opt.find(k);
        return it == opt.end() ? d : it->second;
    }
};

static Args parse(int argc, char** argv) {
    static const std::set<std::string> flags = {"--no-control", "--no-feed", "--verbose", "-h", "--help"};
    static const std::set<std::string> repeat = {"--set", "--only", "--rx-node", "--rx"};
    Args a;
    for (int i = 1; i < argc; ++i) {
        std::string s = argv[i];
        if (a.cmd.empty() && s[0] != '-') { a.cmd = s; continue; }
        if (s.rfind("-", 0) == 0) {
            if (flags.count(s)) { a.opt[s] = "1"; continue; }
            std::string v;
            auto eq = s.find('=');
            if (s.rfind("--", 0) == 0 && eq != std::string::npos) { v = s.substr(eq + 1); s = s.substr(0, eq); }
            else if (i + 1 < argc) v = argv[++i];
            else throw std::runtime_error("option " + s + " needs a value");
            if (repeat.count(s)) a.multi.emplace(s, v);
            else a.opt[s] = v;
        } else {
            a.pos.push_back(s);
        }
    }
    return a;
}

static std::string exe_dir;

// look for a default file next to the executable, its parents, or the current directory
static std::string find_default(const std::string& rel) {
    std::vector<fs::path> roots = {fs::current_path(), fs::path(exe_dir), fs::path(exe_dir) / "..", fs::path(exe_dir) / "../..",
                                   fs::path(exe_dir) / "../../..", fs::path(exe_dir) / "../share/hmisim"};
    for (auto& r : roots) {
        fs::path p = r / rel;
        if (fs::exists(p)) return fs::weakly_canonical(p).string();
    }
    return rel;
}

static void apply_link_overrides(SignalDatabase& db, const Args& a);

static SignalDatabase load_db(const Args& a, bool keep_feeds = true) {
    std::string path = a.get("--db", find_default("config/magna_hmi.json"));
    SignalDatabase db = SignalDatabase::load(path);
    if (!keep_feeds || a.has("--no-feed"))
        db.transports.erase(std::remove_if(db.transports.begin(), db.transports.end(),
                                           [](const TransportConfig& t) { return t.mirror_all; }),
                            db.transports.end());
    if (a.has("--feed")) {   // add a WebSocket VSS feed on the given address
        TransportConfig f;
        f.name = "vss_feed_cli";
        f.type = "websocket_server";
        f.protocol = "json";
        f.listen = a.get("--feed");
        f.remote = "";
        f.mirror_all = true;
        db.transports.push_back(f);
    }
    if (db.transports.empty()) db.transports.push_back(TransportConfig{});
    apply_link_overrides(db, a);
    if (a.has("--vehicle-model")) db.vehicle_model.enabled = a.get("--vehicle-model") == "on";
    auto problems = db.validate();
    if (!problems.empty()) {
        std::string m = "invalid configuration:";
        for (auto& p : problems) m += "\n  " + p;
        throw DatabaseError(m);
    }
    return db;
}

static void apply_link_overrides(SignalDatabase& db, const Args& a) {
    for (auto& t : db.transports) {
        if (t.mirror_all) continue;   // command-line overrides apply to the target link, not the VSS feed
        if (a.has("--remote")) t.remote = a.get("--remote");
        if (a.has("--listen")) t.listen = a.get("--listen");
        if (a.has("--protocol")) t.protocol = a.get("--protocol");
        if (a.has("--transport")) {
            t.type = a.get("--transport");
            if (t.type.rfind("websocket", 0) == 0) t.protocol = "json";
        }
        if (a.has("--interface")) t.interface_ip = a.get("--interface");
    }
}

// The engines of one run: with --connector the HMI engine keeps the canonical database and an
// internal link, and a second engine speaks the customer's layout on the real transports.
struct Stack {
    std::unique_ptr<Engine> hmi, vehicle;
    std::unique_ptr<VehicleConnector> connector;
    Engine& main() { return *hmi; }
    Engine& wire() { return vehicle ? *vehicle : *hmi; }
    void start() {
        if (vehicle) vehicle->start();
        hmi->start();
    }
    void stop() {
        hmi->stop();
        if (vehicle) vehicle->stop();
    }
};

static Stack make_stack(const Args& a, Role role, bool keep_feeds = true) {
    Stack st;
    SignalDatabase db = load_db(a, keep_feeds);
    if (!a.has("--connector")) {
        st.hmi = std::make_unique<Engine>(std::move(db), role);
        return st;
    }
    if (role != Role::Hmi) throw std::runtime_error("--connector works with the hmi role (run, test, replay, send)");
    ConnectorProfile prof = ConnectorProfile::load(a.get("--connector"));
    SignalDatabase vdb = SignalDatabase::load(prof.vehicle_db);
    vdb.vehicle_model.enabled = false;
    if (vdb.transports.empty()) vdb.transports.push_back(TransportConfig{});
    apply_link_overrides(vdb, a);
    // HMI side: an internal link first (default transport), then the feeds of the HMI database
    std::vector<TransportConfig> ts;
    TransportConfig link;
    link.name = "connector";
    link.type = "internal";
    link.protocol = "raw";
    link.remote = "via connector '" + prof.name + "'";
    link.listen = "";
    ts.push_back(link);
    for (auto& t : db.transports)
        if (t.mirror_all) ts.push_back(t);
    db.transports = ts;
    for (auto& p : db.pdus) p.transport.clear();
    auto issues = prof.check(db, vdb);
    for (auto& i : issues)
        if (i.level == "error") throw DatabaseError("connector " + i.where + ": " + i.message + "  (run: hmisim connector check)");
    st.hmi = std::make_unique<Engine>(std::move(db), Role::Hmi);
    st.vehicle = std::make_unique<Engine>(std::move(vdb), Role::Hmi);
    st.connector = std::make_unique<VehicleConnector>(*st.hmi, *st.vehicle, std::move(prof));
    return st;
}

static void apply_sets(Engine& e, const Args& a) {
    for (auto [it, end] = a.multi.equal_range("--set"); it != end; ++it) {
        auto eq = it->second.find('=');
        if (eq == std::string::npos) throw std::runtime_error("--set needs Signal=value");
        e.set(it->second.substr(0, eq), Json(it->second.substr(eq + 1)), "cli");
    }
}

static void print_frame(const Engine& e, const FrameEvent& f) {
    std::printf("%10.4f %s %-24s %-8s %s", f.ts, f.direction.c_str(), f.pdu.c_str(), hex(f.pdu_id).c_str(),
                to_hex(f.data).c_str());
    if (!f.e2e_ok) std::printf("  [E2E CRC ERROR]");
    if (f.direction == "rx" && !f.values.empty()) {
        std::printf("\n           ");
        for (auto& [k, v] : f.values) {
            const Signal* s = e.db().find_signal(k);
            std::printf(" %s=%s", k.c_str(), s ? s->format(v).c_str() : std::to_string(v).c_str());
        }
    }
    std::printf("\n");
    std::fflush(stdout);
}

static void wait_until_stopped(double duration) {
    auto end = Clock::now() + std::chrono::milliseconds(static_cast<int64_t>(duration * 1000));
    while (!g_stop && (duration <= 0 || Clock::now() < end)) std::this_thread::sleep_for(std::chrono::milliseconds(50));
}

static void print_transports(Engine& e) {
    for (auto* t : e.transports()) std::printf("  transport %-12s %s\n", t->name().c_str(), t->describe().c_str());
}

static void print_link(Stack& st) {
    if (!st.connector) return;
    auto& prof = st.connector->profile();
    std::printf("  connector %s (%s) -> vehicle db %s (%zu PDUs): %zu tx rules, %zu rx rules\n", prof.name.c_str(),
                prof.customer.c_str(), st.vehicle->db().name.c_str(), st.vehicle->db().pdus.size(), prof.tx.size(), prof.rx.size());
    for (auto* t : st.vehicle->transports()) std::printf("  vehicle link %-9s %s\n", t->name().c_str(), t->describe().c_str());
}

static int cmd_run(const Args& a, Role role, bool ecu) {
    Stack st = make_stack(a, role, role == Role::Hmi);
    Engine& e = st.main();
    std::string db_path = e.db().path;
    std::unique_ptr<EcuRules> rules;
    if (ecu) {
        Json r = EcuRules::load_rules(db_path);
        rules = std::make_unique<EcuRules>(e, r);
    }
    if (a.has("--verbose") || role == Role::Monitor) {
        Engine& w = st.wire();
        w.add_frame_listener([&w](const FrameEvent& f) { print_frame(w, f); });
    }
    e.add_timeout_listener([](const std::string& p, bool to) {
        std::printf("%s %s\n", to ? "[TIMEOUT]" : "[RECOVERED]", p.c_str());
        std::fflush(stdout);
    });
    apply_sets(e, a);
    st.start();
    std::printf("hmisim %s  role=%s  db=%s (%zu PDUs, %zu signals)\n", HMISIM_VERSION, to_string(role).c_str(),
                db_path.c_str(), e.db().pdus.size(), e.db().all_signals().size());
    print_transports(e);
    print_link(st);
    if (rules) std::printf("  fake ECU: %zu rules\n", rules->size());
    std::unique_ptr<ControlServer> cs;
    if (!a.has("--no-control")) {
        ControlServerOptions o;
        o.listen = a.get("--control", "127.0.0.1:8600");
        o.web_root = a.get("--web", find_default("web/dist"));
        o.scenario_dir = a.get("--scenarios", find_default("scenarios"));
        o.record_dir = a.get("--record-dir", "recordings");
        o.report_dir = a.get("--report-dir", "reports");
        o.connector = st.connector.get();
        o.mapper_dir = a.get("--mapper-dir", find_default("config/connectors"));
        cs = std::make_unique<ControlServer>(e, o);
        cs->start();
        auto [h, p] = parse_endpoint(o.listen);
        std::printf("  control panel: http://%s:%u/   API: ws://%s:%u/api/ws\n", h == "0.0.0.0" ? "localhost" : h.c_str(),
                    cs->port(), h == "0.0.0.0" ? "localhost" : h.c_str(), cs->port());
    }
    std::printf("Running. Press Ctrl+C to stop.\n");
    std::fflush(stdout);
    wait_until_stopped(std::stod(a.get("--duration", "0")));
    if (cs) cs->stop();
    rules.reset();
    st.stop();
    for (auto* t : st.wire().transports()) {
        auto s = t->stats();
        std::printf("  %s: tx %llu frames, rx %llu frames, %llu errors%s%s\n", t->name().c_str(),
                    static_cast<unsigned long long>(s.tx_frames), static_cast<unsigned long long>(s.rx_frames),
                    static_cast<unsigned long long>(s.errors), s.last_error.empty() ? "" : ", last: ", s.last_error.c_str());
    }
    return 0;
}

static int cmd_test(const Args& a) {
    if (a.pos.empty()) throw std::runtime_error("test needs at least one scenario file");
    Stack st = make_stack(a, parse_role(a.get("--role", "hmi")));
    Engine& e = st.main();
    apply_sets(e, a);
    st.start();
    print_transports(e);
    print_link(st);
    std::vector<std::string> only;
    for (auto [it, end] = a.multi.equal_range("--only"); it != end; ++it) only.push_back(it->second);
    // give the target a moment to see our cyclic PDUs before the first test
    std::this_thread::sleep_for(std::chrono::milliseconds(static_cast<int>(std::stod(a.get("--settle", "0.3")) * 1000)));
    std::vector<SuiteResult> suites;
    ScenarioRunner runner(e);
    runner.on_log = [](const std::string&, const StepLog& s) {
        std::printf("    [%7.3f] %s %s\n", s.t, s.ok == 1 ? "PASS" : s.ok == 0 ? "FAIL" : "    ", s.text.c_str());
        std::fflush(stdout);
    };
    std::thread watcher([&] {
        while (!g_stop) std::this_thread::sleep_for(std::chrono::milliseconds(50));
        runner.stop();
    });
    for (auto& f : a.pos) {
        Scenario sc = Scenario::load(f);
        std::printf("\n== %s (%s)\n", sc.name.c_str(), f.c_str());
        runner.on_test = [](const TestResult& r) {
            std::printf("  %-7s %s (%.2f s)%s%s\n", r.status.c_str(), r.name.c_str(), r.duration, r.message.empty() ? "" : "  ",
                        r.message.c_str());
        };
        suites.push_back(runner.run(sc, only));
    }
    g_stop = true;
    watcher.join();
    st.stop();
    auto files = write_reports(suites, a.get("--report-dir", "reports"), a.get("--report-name", "hmi_report"));
    int total = 0, passed = 0;
    for (auto& s : suites) { total += static_cast<int>(s.tests.size()); passed += s.passed(); }
    std::printf("\n%d/%d tests passed. Reports:\n", passed, total);
    for (auto& f : files) std::printf("  %s\n", f.c_str());
    bool ok = total > 0;
    for (auto& s : suites) ok = ok && s.ok();
    return ok ? 0 : 1;
}

static int cmd_replay(const Args& a) {
    if (a.pos.empty()) throw std::runtime_error("replay needs a recording file");
    Stack st = make_stack(a, parse_role(a.get("--role", "hmi")));
    Engine& e = st.main();
    st.start();
    print_transports(e);
    print_link(st);
    std::string dir = a.get("--direction", "tx");
    std::atomic<bool> stop{false};
    std::thread watcher([&] {
        while (!g_stop && !stop) std::this_thread::sleep_for(std::chrono::milliseconds(50));
        stop = true;
    });
    size_t n = replay_file(e, a.pos[0], std::stod(a.get("--speed", "1")), dir == "all" ? "" : dir, &stop);
    stop = true;
    watcher.join();
    st.stop();
    std::printf("replayed %zu frames\n", n);
    return 0;
}

static int cmd_send(const Args& a) {
    Stack st = make_stack(a, Role::Hmi);
    Engine& e = st.main();
    Engine& w = st.wire();
    std::set<std::string> pdus;
    for (auto [it, end] = a.multi.equal_range("--set"); it != end; ++it) {
        std::string sig = it->second.substr(0, it->second.find('='));
        if (st.connector)
            for (auto& p : st.connector->vehicle_pdus_for(sig)) pdus.insert(p);
        else
            pdus.insert(e.db().signal(sig).pdu);
    }
    if (a.has("--pdu")) pdus.insert(a.get("--pdu"));
    for (auto* t : w.transports()) t->start([](const RxKey&, const Bytes&, const std::string&) {});
    apply_sets(e, a);
    for (auto& p : pdus) {
        w.send_pdu(p);
        std::printf("sent %s %s\n", p.c_str(), to_hex(w.encode(w.db().pdu(p))).c_str());
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    for (auto* t : w.transports()) t->stop();
    return 0;
}

// ------------------------------------------------------------------ connector tools
static int cmd_connector(const Args& a) {
    std::string sub = a.pos.empty() ? "" : a.pos[0];
    if (sub == "init") {
        if (!a.has("--vehicle-db")) throw std::runtime_error("usage: hmisim connector init --vehicle-db <file> [-o profile.json]");
        SignalDatabase hmi = SignalDatabase::load(a.get("--db", find_default("config/magna_hmi.json")));
        SignalDatabase veh = SignalDatabase::load(a.get("--vehicle-db"));
        std::string ref = a.get("--vehicle-db");
        if (a.has("-o")) {
            std::error_code ec;
            auto rel = fs::relative(fs::absolute(ref), fs::absolute(a.get("-o")).parent_path(), ec);
            if (!ec && !rel.empty()) ref = rel.generic_string();
        }
        Json j = generate_profile(hmi, veh, ref);
        std::string text = j.dump(2);
        if (a.has("-o")) {
            std::ofstream(a.get("-o")) << text << "\n";
            std::printf("wrote %s: %zu tx and %zu rx rules matched; see \"todo\" for the rest\n", a.get("-o").c_str(),
                        j["tx"].size(), j["rx"].size());
        } else {
            std::printf("%s\n", text.c_str());
        }
        return 0;
    }
    if (!a.has("--connector")) throw std::runtime_error("usage: hmisim connector check|convert --connector <profile.json>");
    if (sub == "check") {
        ConnectorProfile prof = ConnectorProfile::load(a.get("--connector"));
        SignalDatabase hmi = SignalDatabase::load(a.get("--db", find_default("config/magna_hmi.json")));
        SignalDatabase veh = SignalDatabase::load(prof.vehicle_db);
        std::printf("connector  %s v%s (%s)\n", prof.name.c_str(), prof.version.c_str(), prof.customer.c_str());
        std::printf("HMI side   %s: %zu PDUs, %zu signals\n", hmi.name.c_str(), hmi.pdus.size(), hmi.all_signals().size());
        std::printf("vehicle    %s: %zu PDUs, %zu signals (%s)\n", veh.name.c_str(), veh.pdus.size(), veh.all_signals().size(),
                    prof.vehicle_db.c_str());
        std::printf("rules      %zu tx (HMI -> vehicle), %zu rx (vehicle -> HMI)\n\n", prof.tx.size(), prof.rx.size());
        int errors = 0, warnings = 0;
        for (auto& i : prof.check(hmi, veh)) {
            if (i.level == "error") errors++;
            if (i.level == "warning") warnings++;
            std::string lvl = i.level;
            for (auto& c : lvl) c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
            std::printf("%-7s %-9s %s\n", lvl.c_str(), i.where.c_str(), i.message.c_str());
        }
        std::printf("\n%d error(s), %d warning(s)\n", errors, warnings);
        return errors ? 1 : 0;
    }
    if (sub == "convert") {
        Args b = a;
        b.opt.erase("--remote");
        Stack st = make_stack(b, Role::Hmi, false);
        Engine& h = st.main();
        Engine& v = *st.vehicle;
        std::set<std::string> vpdus;
        for (auto [it, end] = a.multi.equal_range("--set"); it != end; ++it) {
            auto eq = it->second.find('=');
            if (eq == std::string::npos) throw std::runtime_error("--set needs Signal=value");
            std::string sig = it->second.substr(0, eq);
            double phys = h.set(sig, Json(it->second.substr(eq + 1)), "cli");
            std::printf("HMI      %-22s = %s\n", sig.c_str(), h.db().signal(sig).format(phys).c_str());
            for (auto& p : st.connector->vehicle_pdus_for(sig)) vpdus.insert(p);
        }
        for (auto& pn : vpdus) {
            const Pdu& p = v.db().pdu(pn);
            Bytes bytes = v.encode(p);
            ValueMap dec = decode_pdu(p, bytes);
            std::printf("\nvehicle  %s %s  bytes %s\n", p.name.c_str(), hex(p.id).c_str(), to_hex(bytes).c_str());
            for (auto& s : p.signals) std::printf("           %-22s = %s\n", s.name.c_str(), s.format(dec[s.name]).c_str());
        }
        std::set<std::string> rx_pdus;
        if (a.multi.count("--rx")) std::printf("\n");
        for (auto [it, end] = a.multi.equal_range("--rx"); it != end; ++it) {
            auto eq = it->second.find('=');
            if (eq == std::string::npos) throw std::runtime_error("--rx needs VehicleSignal=value");
            std::string sig = it->second.substr(0, eq);
            double phys = v.set(sig, Json(it->second.substr(eq + 1)), "cli");
            std::printf("vehicle  %-22s = %s\n", sig.c_str(), v.db().signal(sig).format(phys).c_str());
            rx_pdus.insert(v.db().signal(sig).pdu);
        }
        std::set<std::string> touched;
        auto lid = h.add_value_listener([&](const std::string& s, double, const std::string&) { touched.insert(s); });
        for (auto& p : rx_pdus) st.connector->deliver_rx(p);
        h.remove_listener(lid);
        for (auto& p : rx_pdus)
            for (auto* r : st.connector->rx_rules_for(p))
                for (auto& t : r->to) touched.insert(t);
        if (!rx_pdus.empty()) std::printf("\n");
        for (auto& s : touched) std::printf("HMI      %-22s = %s\n", s.c_str(), h.db().signal(s).format(h.get(s)).c_str());
        return 0;
    }
    throw std::runtime_error("unknown connector command '" + sub + "' (check, convert, init)");
}

int main(int argc, char** argv) {
    std::signal(SIGINT, on_signal);
    std::signal(SIGTERM, on_signal);
    try {
        exe_dir = fs::absolute(fs::path(argv[0])).parent_path().string();
    } catch (...) {
        exe_dir = ".";
    }
    try {
        Args a = parse(argc, argv);
        if (a.cmd.empty() || a.cmd == "help" || a.has("--help") || a.has("-h")) {
            std::fputs(kUsage, stdout);
            return a.cmd.empty() ? 2 : 0;
        }
        if (a.cmd == "version") { std::printf("hmisim %s\n", HMISIM_VERSION); return 0; }
        if (a.cmd == "run") return cmd_run(a, parse_role(a.get("--role", "hmi")), false);
        if (a.cmd == "ecu") return cmd_run(a, Role::Target, true);
        if (a.cmd == "monitor") return cmd_run(a, Role::Monitor, false);
        if (a.cmd == "test") return cmd_test(a);
        if (a.cmd == "replay") return cmd_replay(a);
        if (a.cmd == "send") return cmd_send(a);
        if (a.cmd == "connector") return cmd_connector(a);
        if (a.cmd == "validate") {
            std::string p = a.pos.empty() ? a.get("--db", find_default("config/magna_hmi.json")) : a.pos[0];
            SignalDatabase db = SignalDatabase::load(p, false);
            auto problems = db.validate();
            std::printf("%s: %zu PDUs, %zu signals, %zu controls, %zu transports\n", p.c_str(), db.pdus.size(),
                        db.all_signals().size(), db.controls.size(), db.transports.size());
            for (auto& x : problems) std::printf("  ERROR %s\n", x.c_str());
            std::printf(problems.empty() ? "OK\n" : "%zu problem(s)\n", problems.size());
            return problems.empty() ? 0 : 2;
        }
        if (a.cmd == "import") {
            if (a.pos.empty() || !a.has("-o")) throw std::runtime_error("usage: hmisim import <file.dbc> -o <db.json>");
            std::vector<std::string> rx;
            for (auto [it, end] = a.multi.equal_range("--rx-node"); it != end; ++it) rx.push_back(it->second);
            SignalDatabase db = import_dbc(a.pos[0], rx);
            db.save(a.get("-o"));
            std::printf("wrote %s: %zu PDUs, %zu signals\n", a.get("-o").c_str(), db.pdus.size(), db.all_signals().size());
            return 0;
        }
        if (a.cmd == "export-c") {
            SignalDatabase db = SignalDatabase::load(a.get("--db", find_default("config/magna_hmi.json")));
            std::string out = a.get("-o", ".");
            export_c(db, out, a.get("--stem", "hmi_db"));
            std::printf("wrote %s/%s.h and .c\n", out.c_str(), a.get("--stem", "hmi_db").c_str());
            return 0;
        }
        std::fprintf(stderr, "unknown command '%s'\n\n%s", a.cmd.c_str(), kUsage);
        return 2;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "error: %s\n", e.what());
        return 2;
    }
}
