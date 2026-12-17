// Engine unit and integration tests (own minimal test runner, no third-party framework).
#include <atomic>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <functional>
#include <string>
#include <thread>
#include <vector>

#include "hmisim/connector.hpp"
#include "hmisim/control_server.hpp"
#include "hmisim/ecu_rules.hpp"
#include "hmisim/engine.hpp"
#include "hmisim/mapper.hpp"
#include "hmisim/protocol.hpp"
#include "hmisim/scenario.hpp"

using namespace hmisim;
namespace fs = std::filesystem;

static int g_checks = 0, g_failed = 0;
static std::vector<std::pair<std::string, std::function<void()>>>& registry() {
    static std::vector<std::pair<std::string, std::function<void()>>> r;
    return r;
}
struct Reg {
    Reg(const char* n, std::function<void()> f) { registry().emplace_back(n, std::move(f)); }
};
#define TEST(name)                         \
    static void name();                    \
    static Reg reg_##name(#name, name);    \
    static void name()
#define CHECK(c)                                                                         \
    do {                                                                                 \
        ++g_checks;                                                                      \
        if (!(c)) {                                                                      \
            ++g_failed;                                                                  \
            std::printf("    FAIL %s:%d: %s\n", __FILE__, __LINE__, #c);                 \
        }                                                                                \
    } while (0)
#define CHECK_NEAR(a, b) CHECK(std::fabs((a) - (b)) < 1e-6)
#define THROWS(expr)                         \
    do {                                     \
        bool t_ = false;                     \
        try { expr; } catch (...) { t_ = true; } \
        CHECK(t_);                           \
    } while (0)

static std::string src(const std::string& rel) { return (fs::path(HMISIM_SOURCE_DIR) / rel).string(); }

static SignalDatabase small_db() {
    return SignalDatabase::from_json(Json::parse(R"({
      "pdus": [
        {"name": "Cmd", "id": "0x10", "length": 8, "direction": "tx", "cycle_ms": 20,
         "e2e": {"counter_signal": "Cnt", "crc_signal": "Crc", "data_id": 7},
         "someip": {"service": "0x1234", "method": "0x8001"},
         "signals": [
           {"name": "Btn", "start_bit": 0, "length": 1},
           {"name": "Gear", "start_bit": 1, "length": 3, "enum": {"0": "P", "1": "R", "2": "N", "3": "D"}},
           {"name": "Speed", "start_bit": 8, "length": 16, "factor": 0.01, "unit": "km/h", "maximum": 300},
           {"name": "Temp", "start_bit": 24, "length": 8, "value_type": "signed", "factor": 0.5, "offset": -10},
           {"name": "Big", "start_bit": 39, "length": 12, "byte_order": "motorola"},
           {"name": "Cnt", "start_bit": 48, "length": 4},
           {"name": "Crc", "start_bit": 56, "length": 8}]},
        {"name": "Fb", "id": "0x20", "length": 4, "direction": "rx", "timeout_ms": 150,
         "someip": {"service": "0x1234", "method": "0x8002"},
         "signals": [{"name": "Vol", "start_bit": 0, "length": 8, "maximum": 40, "vss": "Vehicle.Cabin.Volume"},
                     {"name": "Screen", "start_bit": 8, "length": 4, "enum": {"0": "Home", "5": "Settings"}}]}
      ],
      "controls": [{"name": "knob", "type": "rotary", "signal": "Big", "step": 1}],
      "transports": [{"name": "lb", "type": "loopback"}]
    })"));
}

// ------------------------------------------------------------------ JSON
TEST(json_roundtrip) {
    Json j = Json::parse(R"({"a": [1, 2.5, "x\né", true, null], /* c */ "b": {"c": -3e2}, // tail
                              "h": "0x1F",})");
    CHECK(j["a"].size() == 5);
    CHECK_NEAR(j["a"][1].as_number(), 2.5);
    CHECK(j["a"][2].as_string() == "x\n\xC3\xA9");
    CHECK_NEAR(j["b"]["c"].as_number(), -300);
    CHECK(j["h"].as_int() == 31);
    Json k = Json::parse(j.dump());
    CHECK(k.dump() == j.dump());
    THROWS(Json::parse("{\"a\": }"));
    THROWS(Json::parse("[1,2"));
}

// ------------------------------------------------------------------ codec
TEST(codec_intel_motorola_signed_scaling) {
    auto db = small_db();
    CHECK(db.validate().empty());
    const Pdu& p = db.pdu("Cmd");
    ValueMap v{{"Btn", 1}, {"Gear", 3}, {"Speed", 123.45}, {"Temp", -20}, {"Big", 0xABC}};
    Bytes d = encode_pdu(p, v);
    CHECK(d.size() == 8);
    CHECK(d[0] == (1 | (3 << 1)));
    CHECK(d[1] == (12345 & 0xFF) && d[2] == (12345 >> 8));
    CHECK(d[3] == 0xEC);                          // (-20 + 10) / 0.5 = -20 -> 0xEC
    CHECK(d[4] == 0xAB && (d[5] >> 4) == 0xC);   // motorola MSB at bit 39
    ValueMap back = decode_pdu(p, d);
    CHECK_NEAR(back["Speed"], 123.45);
    CHECK_NEAR(back["Temp"], -20);
    CHECK_NEAR(back["Big"], 0xABC);
    CHECK_NEAR(back["Gear"], 3);
    // clamping and enum labels
    const Signal& sp = db.signal("Speed");
    CHECK_NEAR(sp.to_physical(Json(999)), 300);
    CHECK_NEAR(db.signal("Gear").to_physical(Json("d")), 3);
    CHECK(db.signal("Gear").format(1) == "R");
    CHECK(sp.format(48.5) == "48.5 km/h");
    THROWS(db.signal("Gear").to_physical(Json("X")));
}

TEST(codec_float_and_64bit) {
    Signal f;
    f.name = "F";
    f.length = 32;
    f.value_type = ValueType::Float32;
    Pdu p;
    p.name = "P";
    p.length = 4;
    p.signals.push_back(f);
    Bytes d = encode_pdu(p, {{"F", 3.25}});
    CHECK_NEAR(decode_pdu(p, d)["F"], 3.25);
}

TEST(validation_finds_problems) {
    Json j = Json::parse(R"({"pdus": [
      {"name": "A", "id": 1, "length": 2, "signals": [{"name": "x", "start_bit": 0, "length": 8},
                                                       {"name": "y", "start_bit": 4, "length": 8}]},
      {"name": "B", "id": 1, "length": 1, "signals": [{"name": "x", "start_bit": 4, "length": 8}]}]})");
    auto db = SignalDatabase::from_json(j);
    auto problems = db.validate();
    std::string all;
    for (auto& p : problems) all += p + "\n";
    CHECK(all.find("overlaps") != std::string::npos);
    CHECK(all.find("already used") != std::string::npos);
    CHECK(all.find("defined in both") != std::string::npos);
    CHECK(all.find("outside its PDU") != std::string::npos);
}

TEST(e2e_crc_and_counter) {
    const uint8_t v1[] = {0, 0, 0, 0}, v2[] = {0xF2, 0x01, 0x83};
    CHECK(crc8_j1850(v1, 4) == 0x59);   // AUTOSAR CRC-8 SAE J1850 test vectors
    CHECK(crc8_j1850(v2, 3) == 0x37);
    auto db = small_db();
    const Pdu& p = db.pdu("Cmd");
    Bytes d = encode_pdu(p, {{"Btn", 1}});
    apply_e2e(p, d, 17);
    CHECK(check_e2e(p, d));
    CHECK_NEAR(decode_pdu(p, d)["Cnt"], 1);   // 17 % 16
    d[0] ^= 1;
    CHECK(!check_e2e(p, d));
}

// ------------------------------------------------------------------ protocols
TEST(soad_and_someip_framing) {
    Bytes a = soad_pack(0x100, {1, 2, 3});
    Bytes b = soad_pack(0x200, {4});
    Bytes buf = a;
    buf.insert(buf.end(), b.begin(), b.end());
    buf.push_back(0);   // partial header stays in the buffer
    auto items = soad_unpack(buf);
    CHECK(items.size() == 2 && items[0].first == 0x100 && items[1].second == Bytes{4});
    CHECK(buf.size() == 1);
    SomeIpMessage m;
    m.service = 0x1234;
    m.method = 0x8001;
    m.session = 9;
    m.payload = {9, 8, 7};
    Bytes s = m.pack();
    CHECK(s.size() == 19 && s[7] == 11);
    auto ms = someip_unpack(s);
    CHECK(ms.size() == 1 && ms[0].service == 0x1234 && ms[0].payload.size() == 3 && ms[0].session == 9);
}

TEST(someip_sd_roundtrip) {
    SdEntry offer;
    offer.type = SD_OFFER;
    offer.service = 0x6001;
    offer.instance = 1;
    offer.ttl = 3;
    offer.endpoints.push_back({"192.168.1.20", 30501, L4_UDP});
    SdEntry sub;
    sub.type = SD_SUBSCRIBE;
    sub.service = 0x6001;
    sub.eventgroup = 2;
    sub.endpoints.push_back({"192.168.1.50", 40000, L4_UDP});
    Bytes msg = sd_pack({offer, sub}, 5);
    auto parsed = someip_unpack(msg);
    CHECK(parsed.size() == 1 && parsed[0].service == SD_SERVICE && parsed[0].method == SD_METHOD);
    auto e = sd_unpack(parsed[0].payload);
    CHECK(e.size() == 2);
    CHECK(e[0].type == SD_OFFER && e[0].service == 0x6001 && e[0].endpoints.size() == 1 &&
          e[0].endpoints[0].address == "192.168.1.20" && e[0].endpoints[0].port == 30501);
    CHECK(e[1].type == SD_SUBSCRIBE && e[1].eventgroup == 2 && e[1].endpoints[0].port == 40000);
}

TEST(websocket_primitives) {
    CHECK(websocket_accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=");   // RFC 6455 example
    CHECK(base64_encode("Ma") == "TWE=");
    std::string f = ws_frame(std::string(300, 'x'), WS_TEXT, true);
    WsFrameReader r;
    auto msgs = r.feed(f.data(), 10);
    CHECK(msgs.empty());
    msgs = r.feed(f.data() + 10, f.size() - 10);
    CHECK(msgs.size() == 1 && msgs[0].second == std::string(300, 'x'));
}

TEST(dbc_import) {
    fs::path p = fs::temp_directory_path() / "hmisim_test.dbc";
    {
        std::FILE* f = std::fopen(p.string().c_str(), "w");
        std::fputs("VERSION \"\"\n\nBU_: HMI ECU\n\n"
                   "BO_ 256 Buttons: 8 HMI\n"
                   " SG_ VolUp : 0|1@1+ (1,0) [0|1] \"\" ECU\n"
                   " SG_ Speed : 15|16@0+ (0.01,0) [0|300] \"km/h\" ECU\n"
                   " SG_ Temp : 24|8@1- (0.5,-10) [-40|50] \"C\" ECU\n"
                   "BO_ 512 Feedback: 4 ECU\n"
                   " SG_ Vol : 0|8@1+ (1,0) [0|40] \"\" HMI\n"
                   "CM_ SG_ 256 VolUp \"Volume up button\";\n"
                   "BA_ \"GenMsgCycleTime\" BO_ 256 20;\n"
                   "VAL_ 256 VolUp 0 \"Released\" 1 \"Pressed\" ;\n", f);
        std::fclose(f);
    }
    auto db = import_dbc(p.string(), {"ECU"});
    CHECK(db.pdus.size() == 2);
    CHECK(db.pdu("Buttons").cycle_ms == 20 && db.pdu("Buttons").direction == Direction::Tx);
    CHECK(db.pdu("Feedback").direction == Direction::Rx);
    CHECK(db.signal("Speed").byte_order == ByteOrder::Motorola);
    CHECK(db.signal("Temp").value_type == ValueType::Signed);
    CHECK(db.signal("VolUp").enums.at(1) == "Pressed");
    CHECK(db.signal("VolUp").description == "Volume up button");
    CHECK(db.validate().empty());
    fs::remove(p);
}

TEST(default_database_is_valid) {
    auto db = SignalDatabase::load(src("config/magna_hmi.json"));
    CHECK(db.pdus.size() >= 10);
    CHECK(db.validate().empty());
    for (auto& f : fs::directory_iterator(src("scenarios")))
        if (f.path().extension() == ".json") {
            Scenario s = Scenario::load(f.path().string());
            CHECK(!s.tests.empty());
            // every signal named in a set step exists
            for (auto& t : s.tests)
                for (auto& st : t["steps"].as_array())
                    if (st.is_object() && st.contains("set"))
                        for (auto& [k, v] : st["set"].as_object()) CHECK(db.find_signal(k) != nullptr);
        }
}

// ------------------------------------------------------------------ engine over loopback
struct Pair {
    LoopbackTransport* a;
    LoopbackTransport* b;
    std::unique_ptr<Engine> hmi, ecu;
    Pair() {
        auto ta = std::make_unique<LoopbackTransport>(TransportConfig{});
        auto tb = std::make_unique<LoopbackTransport>(TransportConfig{});
        a = ta.get();
        b = tb.get();
        LoopbackTransport::link(*a, *b);
        std::vector<std::unique_ptr<Transport>> va, vb;
        va.push_back(std::move(ta));
        vb.push_back(std::move(tb));
        hmi = std::make_unique<Engine>(small_db(), Role::Hmi, std::move(va));
        ecu = std::make_unique<Engine>(small_db(), Role::Target, std::move(vb));
    }
};

TEST(engine_cyclic_and_on_change) {
    Pair p;
    p.ecu->start();
    p.hmi->start();
    std::this_thread::sleep_for(std::chrono::milliseconds(210));
    auto n = p.hmi->status("Cmd").tx_count;
    CHECK(n >= 8 && n <= 14);   // 20 ms cycle over ~210 ms
    p.hmi->set("Speed", Json(88.8));
    CHECK(p.ecu->wait_for([&] { return std::fabs(p.ecu->get("Speed") - 88.8) < 1e-9; }, 0.1));
    CHECK(p.ecu->status("Cmd").e2e_errors == 0);
    // target answers, hmi decodes
    p.ecu->set("Vol", Json(25));
    p.ecu->send_pdu("Fb");
    CHECK(p.hmi->wait_for([&] { return p.hmi->get("Vol") == 25; }, 0.2));
    p.hmi->stop();
    p.ecu->stop();
}

TEST(engine_timeout_pause_press) {
    Pair p;
    std::atomic<int> timeouts{0};
    p.hmi->add_timeout_listener([&](const std::string& pdu, bool to) { if (pdu == "Fb" && to) ++timeouts; });
    p.hmi->start();
    p.ecu->start();
    CHECK(p.hmi->wait_for([&] { return p.hmi->status("Fb").timed_out; }, 0.5));   // nothing sent by the ECU
    CHECK(timeouts == 1);
    p.ecu->send_pdu("Fb");
    CHECK(p.hmi->wait_for([&] { return !p.hmi->status("Fb").timed_out; }, 0.2));
    // fault injection: pause the cyclic PDU
    p.hmi->pause_pdu("Cmd", true);
    auto before = p.hmi->status("Cmd").tx_count;
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    CHECK(p.hmi->status("Cmd").tx_count == before);
    p.hmi->pause_pdu("Cmd", false);
    // momentary press
    p.hmi->press("Btn", 0.05);
    CHECK(p.ecu->wait_for([&] { return p.ecu->get("Btn") == 1; }, 0.1));
    CHECK(p.ecu->wait_for([&] { return p.ecu->get("Btn") == 0; }, 0.2));
    p.hmi->stop();
    p.ecu->stop();
}

TEST(scenario_runner_and_reports) {
    Pair p;
    Json rules = Json::parse(R"([{"on": {"signal": "Btn", "edge": "rising"}, "set": {"Vol": {"add": 2}}},
                                 {"on": {"signal": "Gear"}, "if": {"signal": "Gear", "op": "==", "value": "R"},
                                  "set": {"Screen": 5}, "else": {"Screen": "Home"}}])");
    EcuRules ecu_rules(*p.ecu, rules);
    p.hmi->start();
    p.ecu->start();
    Scenario sc = Scenario::from_json(Json::parse(R"({
      "name": "unit",
      "setup": [{"set": {"Gear": "P"}}],
      "tests": [
        {"name": "press raises volume", "steps": [
           {"press": {"signal": "Btn", "duration": 0.05}},
           {"expect": {"signal": "Vol", "op": "==", "value": 2, "within": 0.5}}]},
        {"name": "reverse shows settings", "steps": [
           {"set": {"Gear": "R"}},
           {"expect": {"signal": "Screen", "value": "Settings", "within": 0.5}},
           {"ramp": {"signal": "Speed", "to": 10, "duration": 0.1, "step_ms": 20}},
           {"expect": {"signal": "Speed", "op": "between", "value": [9.9, 10.1]}}]},
        {"name": "rotary", "steps": [
           {"rotate": {"control": "knob", "steps": -2, "interval": 0}},
           {"expect": {"signal": "Big", "value": 4094}}]},
        {"name": "fails on purpose", "steps": [
           {"expect": {"signal": "Vol", "op": ">", "value": 30, "within": 0.1}}]},
        {"name": "error on unknown signal", "steps": [{"set": {"Nope": 1}}]}
      ]})"));
    ScenarioRunner r(*p.hmi);
    SuiteResult res = r.run(sc);
    CHECK(res.tests.size() == 5);
    CHECK(res.tests[0].status == "passed");
    CHECK(res.tests[1].status == "passed");
    CHECK(res.tests[2].status == "passed");
    CHECK(res.tests[3].status == "failed");
    CHECK(res.tests[4].status == "error");
    CHECK(res.passed() == 3 && !res.ok());
    std::string junit = report_junit(std::vector<SuiteResult>{res});
    CHECK(junit.find("failures=\"1\"") != std::string::npos && junit.find("errors=\"1\"") != std::string::npos);
    CHECK(report_html(std::vector<SuiteResult>{res}).find("FAILED") != std::string::npos);
    CHECK(Json::parse(report_json(std::vector<SuiteResult>{res}))[0].integer("passed") == 3);
    p.hmi->stop();
    p.ecu->stop();
}

// ------------------------------------------------------------------ real sockets
TEST(udp_soad_sim_to_sim) {
    // two engines on this PC talking over real UDP sockets, like two PCs on a LAN
    auto db_a = small_db(), db_b = small_db();
    TransportConfig ta;
    ta.name = "lb";
    ta.type = "udp";
    ta.remote = "127.0.0.1:47811";
    ta.listen = "127.0.0.1:47812";
    TransportConfig tb = ta;
    tb.remote = "127.0.0.1:47812";
    tb.listen = "127.0.0.1:47811";
    db_a.transports = {ta};
    db_b.transports = {tb};
    Engine hmi(db_a, Role::Hmi), ecu(db_b, Role::Target);
    ecu.start();
    hmi.start();
    hmi.set("Gear", Json("D"));
    CHECK(ecu.wait_for([&] { return ecu.label("Gear") == "D"; }, 0.5));
    ecu.set("Vol", Json(33));
    ecu.send_pdu("Fb");
    CHECK(hmi.wait_for([&] { return hmi.get("Vol") == 33; }, 0.5));
    CHECK(hmi.transports()[0]->stats().tx_frames > 0);
    hmi.stop();
    ecu.stop();
}

TEST(someip_over_tcp) {
    auto db_a = small_db(), db_b = small_db();
    TransportConfig srv;
    srv.name = "lb";
    srv.type = "tcp_server";
    srv.protocol = "someip";
    srv.listen = "127.0.0.1:47813";
    TransportConfig cli = srv;
    cli.type = "tcp_client";
    cli.remote = "127.0.0.1:47813";
    db_a.transports = {srv};
    db_b.transports = {cli};
    Engine hmi(db_a, Role::Hmi), ecu(db_b, Role::Target);
    hmi.start();
    ecu.start();
    CHECK(ecu.wait_for([&] { return ecu.transports()[0]->connected(); }, 3.0));
    hmi.set("Speed", Json(42));
    CHECK(ecu.wait_for([&] { return ecu.get("Speed") == 42; }, 1.0));
    ecu.set("Screen", Json("Settings"));
    CHECK(hmi.wait_for([&] { return hmi.label("Screen") == "Settings"; }, 1.0));
    hmi.stop();
    ecu.stop();
}

// minimal blocking WebSocket client used by the tests
struct WsClient {
    net::Socket s;
    WsFrameReader r;
    std::vector<std::string> pending;
    bool connect(uint16_t port, const std::string& path) {
        s = net::Socket::tcp();
        if (!s.connect("127.0.0.1", port, 2000)) return false;
        std::string req = "GET " + path + " HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n";
        s.send_all(req.data(), req.size());
        HttpRequest head;
        std::string rest;
        std::string resp;
        char buf[4096];
        while (resp.find("\r\n\r\n") == std::string::npos && s.wait_readable(2000)) {
            int n = s.recv(buf, sizeof buf);
            if (n <= 0) return false;
            resp.append(buf, static_cast<size_t>(n));
        }
        size_t e = resp.find("\r\n\r\n");
        if (resp.find("101") == std::string::npos || e == std::string::npos) return false;
        for (auto& [op, m] : r.feed(resp.data() + e + 4, resp.size() - e - 4)) pending.push_back(m);
        return true;
    }
    void send(const std::string& text) {
        auto f = ws_frame(text, WS_TEXT, true);
        s.send_all(f.data(), f.size());
    }
    // next message matching pred within timeout
    Json next(const std::function<bool(const Json&)>& pred, int timeout_ms = 2000) {
        auto end = Clock::now() + std::chrono::milliseconds(timeout_ms);
        char buf[65536];
        while (Clock::now() < end) {
            while (!pending.empty()) {
                Json j = Json::parse(pending.front());
                pending.erase(pending.begin());
                if (pred(j)) return j;
            }
            if (!s.wait_readable(50)) continue;
            int n = s.recv(buf, sizeof buf);
            if (n <= 0) break;
            for (auto& [op, m] : r.feed(buf, static_cast<size_t>(n))) pending.push_back(m);
        }
        return Json();
    }
};

TEST(websocket_vss_feed) {
    auto db = small_db();
    TransportConfig ws;
    ws.name = "lb";
    ws.type = "websocket_server";
    ws.protocol = "json";
    ws.listen = "127.0.0.1:0";
    db.transports = {ws};
    Engine e(db, Role::Hmi);
    e.start();
    uint16_t port = e.transports()[0]->local_port();
    WsClient c;
    CHECK(c.connect(port, "/"));
    e.set("Gear", Json("R"));
    Json m = c.next([](const Json& j) { return j.str("type") == "signals" && j["values"].str("Gear") == "R"; });
    CHECK(m.str("pdu") == "Cmd" && m.str("source") == "simulated");
    // the runtime answers with VSS paths
    c.send(R"({"type": "signals", "values": {"Vehicle.Cabin.Volume": 17, "Screen": "Settings"}})");
    CHECK(e.wait_for([&] { return e.get("Vol") == 17 && e.label("Screen") == "Settings"; }, 1.0));
    e.stop();
}

TEST(control_server_api) {
    Pair p;
    p.hmi->start();
    p.ecu->start();
    ControlServerOptions o;
    o.listen = "127.0.0.1:0";
    o.scenario_dir = src("scenarios");
    o.report_dir = (fs::temp_directory_path() / "hmisim_reports").string();
    ControlServer cs(*p.hmi, o);
    cs.start();
    WsClient c;
    CHECK(c.connect(cs.port(), "/api/ws"));
    c.send(R"({"cmd": "hello", "id": 1})");
    Json hello = c.next([](const Json& j) { return j.str("type") == "reply" && j.integer("id") == 1; });
    CHECK(hello.boolean("ok") && hello["model"]["pdus"].size() == 2);
    c.send(R"({"cmd": "set", "id": 2, "signal": "Speed", "value": 55})");
    CHECK(c.next([](const Json& j) { return j.integer("id") == 2; }).boolean("ok"));
    CHECK(p.ecu->wait_for([&] { return p.ecu->get("Speed") == 55; }, 0.5));
    Json vals = c.next([](const Json& j) { return j.str("type") == "values" && j["values"].contains("Speed"); });
    CHECK_NEAR(vals["values"]["Speed"].as_number(), 55);
    c.send(R"({"cmd": "rotate", "id": 3, "control": "knob", "steps": 3})");
    c.next([](const Json& j) { return j.integer("id") == 3; });
    CHECK_NEAR(p.hmi->get("Big"), 3);
    c.send(R"({"cmd": "nope", "id": 4})");
    Json err = c.next([](const Json& j) { return j.integer("id") == 4; });
    CHECK(!err.boolean("ok", true) && err.str("error").find("unknown command") != std::string::npos);
    // inline scenario
    c.send(R"({"cmd": "scenario_run", "id": 5, "scenario": {"name": "api", "steps": [{"set": {"Speed": 12}},
           {"expect": {"signal": "Speed", "value": 12}}]}})");
    Json done = c.next([](const Json& j) { return j.str("type") == "scenario_result"; }, 3000);
    CHECK(done.integer("passed") == 1);
    Json st = c.next([](const Json& j) { return j.str("type") == "status"; });
    CHECK(st["pdus"].size() == 2);
    cs.stop();
    p.hmi->stop();
    p.ecu->stop();
}

TEST(vehicle_model_accelerates_and_brakes) {
    auto db = SignalDatabase::load(src("config/magna_hmi.json"));
    db.transports.clear();
    TransportConfig lb;
    lb.type = "loopback";
    db.transports.push_back(lb);
    Engine e(db, Role::Hmi);
    e.start();
    e.set("GearPosition", Json("D"));
    e.set("ParkBrake", Json("Released"));
    e.set("AccelPedal", Json(80));
    CHECK(e.wait_for([&] { return e.get("VehicleSpeed") > 15; }, 3.0));
    e.set("AccelPedal", Json(0));
    e.set("BrakePedal", Json(100));
    CHECK(e.wait_for([&] { return e.get("VehicleSpeed") == 0; }, 3.0));
    CHECK(e.get("Odometer") > 12345.6 - 1e-9);
    e.stop();
}

TEST(c_export) {
    auto db = small_db();
    fs::path out = fs::temp_directory_path() / "hmisim_cexport";
    export_c(db, out.string(), "t_db");
    CHECK(fs::exists(out / "t_db.h") && fs::exists(out / "t_db.c"));
    std::FILE* f = std::fopen((out / "t_db.h").string().c_str(), "r");
    char buf[8192] = {0};
    size_t n = std::fread(buf, 1, sizeof buf - 1, f);
    std::fclose(f);
    std::string h(buf, n);
    CHECK(h.find("#define HMI_PDU_CMD_ID 0x10u") != std::string::npos);
    CHECK(h.find("#define HMI_GEAR_D 3") != std::string::npos);
}

// ------------------------------------------------------------------ vehicle data connector
static MapRule rule_from(const std::string& json, const std::string& dir = "tx") {
    Json j = Json::parse(std::string(R"({"connector": {"name": "t"}, "vehicle_db": "v.json", ")") + dir + R"(": [)" + json + "]}");
    auto p = ConnectorProfile::from_json(j, "");
    return dir == "tx" ? p.tx.at(0) : p.rx.at(0);
}

TEST(connector_units_and_steps) {
    CHECK_NEAR(convert_unit("km/h->m/s", 36), 10);
    CHECK_NEAR(convert_unit("m/s->km/h", 10), 36);
    CHECK_NEAR(convert_unit("degC->degF", 100), 212);
    CHECK_NEAR(convert_unit("degF->degC", 32), 0);
    CHECK(std::fabs(convert_unit("km->mi", 100) - 62.137119) < 1e-5);
    THROWS(convert_unit("km->parsec", 1));
    auto db = small_db();
    std::map<std::string, double> v{{"Speed", 100}, {"Gear", 1}, {"Btn", 1}, {"Temp", 0}, {"Vol", 0}};
    auto get = [&](const std::string& n) { return v.at(n); };
    // unit + round
    auto out = evaluate_rule(rule_from(R"({"from": "Speed", "to": "Temp", "unit": "km/h->m/s", "round": 0.5})"), db, db, get);
    CHECK(out.size() == 1 && out[0].first == "Temp");
    CHECK_NEAR(out[0].second, 28);   // 27.78 -> 28.0 (step 0.5)
    // map by label, destination label resolved by the destination signal
    out = evaluate_rule(rule_from(R"({"from": "Gear", "to": "Screen", "map": {"R": "Settings", "default": "Home"}})"), db, db, get);
    CHECK_NEAR(out[0].second, 5);
    v["Gear"] = 3;
    out = evaluate_rule(rule_from(R"({"from": "Gear", "to": "Screen", "map": {"R": "Settings", "default": "Home"}})"), db, db, get);
    CHECK_NEAR(out[0].second, 0);
    // explicit convert order, lookup, clamp, invert, threshold
    out = evaluate_rule(rule_from(R"({"from": "Speed", "to": "Vol", "convert": [{"lookup": [[0, 0], [200, 40]]}, {"clamp": [0, 30]}]})"), db, db, get);
    CHECK_NEAR(out[0].second, 20);
    out = evaluate_rule(rule_from(R"({"from": "Btn", "to": "Btn", "invert": true})"), db, db, get);
    CHECK_NEAR(out[0].second, 0);
    out = evaluate_rule(rule_from(R"({"from": "Speed", "to": "Btn", "threshold": 50})"), db, db, get);
    CHECK_NEAR(out[0].second, 1);
    // encode / decode / pack / unpack / const
    MapRule enc = rule_from(R"({"kind": "encode", "from": ["Btn", "Gear"], "to": "Vol", "codes": {"Btn": 7, "Gear": 9}, "none": 0})");
    out = evaluate_rule(enc, db, db, get);
    CHECK_NEAR(out[0].second, 7);   // first active wins
    v["Btn"] = 0;
    v["Gear"] = 0;
    out = evaluate_rule(enc, db, db, get);
    CHECK_NEAR(out[0].second, 0);
    v["Vol"] = 9;
    out = evaluate_rule(rule_from(R"({"kind": "decode", "from": "Vol", "to": ["Btn", "Gear"], "codes": {"Btn": 7, "Gear": 9}})"), db, db, get);
    CHECK(out.size() == 2 && out[0].second == 0 && out[1].second == 1);
    v["Btn"] = 1;
    v["Gear"] = 1;
    out = evaluate_rule(rule_from(R"({"kind": "pack_bits", "from": ["Btn", "Gear"], "to": "Vol"})"), db, db, get);
    CHECK_NEAR(out[0].second, 3);
    v["Vol"] = 2;
    out = evaluate_rule(rule_from(R"({"kind": "unpack_bits", "from": "Vol", "to": ["Btn", "Gear"]})"), db, db, get);
    CHECK(out[0].second == 0 && out[1].second == 1);
    out = evaluate_rule(rule_from(R"({"kind": "const", "to": "Vol", "value": 12})"), db, db, get);
    CHECK_NEAR(out[0].second, 12);
    THROWS(rule_from(R"({"kind": "teleport", "from": "Btn", "to": "Vol"})"));
}

static bool has_issue(const std::vector<ConnectorIssue>& is, const std::string& level, const std::string& text) {
    for (auto& i : is)
        if (i.level == level && i.message.find(text) != std::string::npos) return true;
    return false;
}

TEST(connector_check_finds_problems) {
    auto db = small_db();
    auto p = ConnectorProfile::from_json(Json::parse(R"({"connector": {"name": "t"}, "vehicle_db": "v.json",
      "tx": [{"from": "Nope", "to": "Vol"},
             {"from": "Speed", "to": "Speed"}, {"from": "Temp", "to": "Speed"},
             {"from": "Gear", "to": "Screen", "map": {"P": "Garage"}},
             {"from": "Speed", "to": "Cnt"}],
      "rx": [{"from": "Speed", "to": "Vol"}]})"), "");
    auto is = p.check(db, db);
    CHECK(has_issue(is, "error", "Nope"));
    CHECK(has_issue(is, "error", "Garage"));
    CHECK(has_issue(is, "warning", "also written by"));
    CHECK(has_issue(is, "warning", "E2E"));
    CHECK(has_issue(is, "error", "goes the other way"));   // tx rule writes Vol, a vehicle rx signal
    // the shipped example profile is clean
    auto ex = ConnectorProfile::load(src("config/connectors/example_oem_connector.json"));
    auto hmi = SignalDatabase::load(src("config/magna_hmi.json"));
    auto veh = SignalDatabase::load(ex.vehicle_db);
    int errors = 0;
    for (auto& i : ex.check(hmi, veh)) errors += i.level == "error";
    CHECK(errors == 0);
    // generated starting profile parses and references the vehicle database
    Json g = generate_profile(hmi, veh, "example_oem_vehicle.json");
    CHECK(g["vehicle_db"].as_string() == "example_oem_vehicle.json");
    CHECK(ConnectorProfile::from_json(g, "").name.size() > 0);
}

// HMI engine (canonical DB, internal link) -> connector -> vehicle engine == loopback == fake OEM ECU
struct ConnectorRig {
    std::unique_ptr<Engine> hmi, vehicle, ecu;
    std::unique_ptr<VehicleConnector> conn;
    std::unique_ptr<EcuRules> rules;
    ConnectorRig() {
        auto prof = ConnectorProfile::load(src("config/connectors/example_oem_connector.json"));
        auto hdb = SignalDatabase::load(src("config/magna_hmi.json"));
        hdb.vehicle_model.enabled = false;
        TransportConfig link;
        link.name = "connector";
        link.type = "internal";
        hdb.transports = {link};
        for (auto& p : hdb.pdus) p.transport.clear();
        auto vdb = SignalDatabase::load(prof.vehicle_db);
        auto edb = SignalDatabase::load(prof.vehicle_db);
        auto ta = std::make_unique<LoopbackTransport>(TransportConfig{});
        auto tb = std::make_unique<LoopbackTransport>(TransportConfig{});
        LoopbackTransport::link(*ta, *tb);
        std::vector<std::unique_ptr<Transport>> va, vb;
        va.push_back(std::move(ta));
        vb.push_back(std::move(tb));
        hmi = std::make_unique<Engine>(std::move(hdb), Role::Hmi);
        vehicle = std::make_unique<Engine>(std::move(vdb), Role::Hmi, std::move(va));
        ecu = std::make_unique<Engine>(std::move(edb), Role::Target, std::move(vb));
        rules = std::make_unique<EcuRules>(*ecu, EcuRules::load_rules(prof.vehicle_db));
        conn = std::make_unique<VehicleConnector>(*hmi, *vehicle, std::move(prof));
        ecu->start();
        vehicle->start();
        hmi->start();
    }
    ~ConnectorRig() {
        hmi->stop();
        vehicle->stop();
        ecu->stop();
    }
};

TEST(connector_end_to_end) {
    ConnectorRig r;
    // tx: canonical names and units in, customer names and units on the wire
    r.hmi->set("VehicleSpeed", Json(100), "test");
    r.hmi->set("GearPosition", Json("D"), "test");
    r.hmi->set("Ignition", Json("ON"), "test");
    CHECK(r.ecu->wait_for([&] { return std::fabs(r.ecu->get("VehSpd_Mps") - 27.78) < 0.01; }, 0.5));
    CHECK(r.ecu->wait_for([&] { return r.ecu->db().signal("Gear_Sel").format(r.ecu->get("Gear_Sel")) == "DRIVE"; }, 0.5));
    // rx: the ECU mirrors speed (mph) and gear back; the HMI sees km/h and its own labels
    CHECK(r.hmi->wait_for([&] { return std::fabs(r.hmi->get("TGT_DisplayedSpeed") - 100) < 0.6; }, 1.0));
    CHECK(r.hmi->wait_for([&] { return r.hmi->db().signal("TGT_DisplayedGear").format(r.hmi->get("TGT_DisplayedGear")) == "D"; }, 1.0));
    // button press: encoded to a code, the ECU raises the volume, the HMI sees TGT_Volume
    double vol0 = r.hmi->get("TGT_Volume");
    r.hmi->press("SWC_VolumeUp", 0.08);
    CHECK(r.hmi->wait_for([&] { return r.hmi->get("TGT_Volume") >= vol0 + 1; }, 1.0));
    // bits: an open door lands in Door_Bits and comes back as TGT_DoorOpenWarning
    r.hmi->set("DoorRR", Json(1), "test");
    CHECK(r.ecu->wait_for([&] { return r.ecu->get("Door_Bits") == 8; }, 0.5));
    CHECK(r.hmi->wait_for([&] { return r.hmi->get("TGT_DoorOpenWarning") == 1; }, 1.0));
    // pause on an HMI PDU pauses the vehicle PDUs it feeds
    auto fed = r.conn->vehicle_pdus_for("VehicleSpeed");
    CHECK(!fed.empty());
    std::string hpdu = r.hmi->db().signal("VehicleSpeed").pdu;
    r.hmi->pause_pdu(hpdu, true);
    std::this_thread::sleep_for(std::chrono::milliseconds(30));
    auto n0 = r.vehicle->status(fed[0]).tx_count;
    std::this_thread::sleep_for(std::chrono::milliseconds(150));
    CHECK(r.vehicle->status(fed[0]).tx_count == n0);
    r.hmi->pause_pdu(hpdu, false);
    CHECK(r.vehicle->wait_for([&] { return r.vehicle->status(fed[0]).tx_count > n0; }, 0.5));
    auto st = r.conn->stats();
    CHECK(st["tx_updates"].as_number() > 0 && st["rx_updates"].as_number() > 0 && st["errors"].as_number() == 0);
}

// ------------------------------------------------------------------ signal mapper backend
TEST(mapper_commands_and_files) {
    auto hmi = SignalDatabase::load(src("config/magna_hmi.json"));
    fs::path dir = fs::temp_directory_path() / "hmisim_mapper_test";
    fs::remove_all(dir);
    fs::create_directories(dir);
    fs::copy(src("config/connectors/example_oem_vehicle.json"), dir / "oem.json");
    SignalMapper m(hmi, dir.string());
    auto call = [&](const std::string& cmd, Json req) {
        Json r = Json::object();
        m.handle(cmd, req, r);
        return r;
    };
    CHECK(mapper_slug("My Customer v2!") == "my_customer_v2");
    Json info = call("mapper_info", Json::object());
    CHECK(info["units"].size() > 10);
    Json list = call("mapper_list", Json::object());
    CHECK(list["databases"].size() == 1 && list["databases"][0].str("file") == "oem.json");
    Json q = Json::object();
    q["file"] = "../../etc/passwd";
    THROWS(call("mapper_load_db", q));
    q["file"] = "oem.json";
    Json veh = call("mapper_load_db", q)["vehicle"];
    CHECK(veh["pdus"].as_number() == 12);
    CHECK(veh["raw"].contains("ecu_rules"));   // raw keeps the fake ECU rules
    // suggest: unit and enum map guessed
    Json s = Json::object();
    s["vehicle_db"] = veh["raw"];
    s["dir"] = "tx";
    s["from"] = "VehicleSpeed";
    s["to"] = "VehSpd_Mps";
    CHECK(call("mapper_suggest", s)["rule"].str("unit") == "km/h->m/s");
    // check + preview on the shipped profile
    Json prof = Json::parse_file(src("config/connectors/example_oem_connector.json"));
    Json c = Json::object();
    c["profile"] = prof;
    c["vehicle_db"] = veh["raw"];
    Json chk = call("mapper_check", c);
    CHECK(chk["errors"].as_number() == 0 && chk["rules"].size() == prof["tx"].size() + prof["rx"].size());
    Json pv = c;
    pv["dir"] = "tx";
    int idx = -1;
    for (int i = 0; i < static_cast<int>(prof["tx"].size()); ++i)
        if (prof["tx"][i].str("from") == "GearPosition") idx = i;
    pv["index"] = idx;
    Json in = Json::object();
    in["GearPosition"] = "R";
    pv["inputs"] = in;
    Json out = call("mapper_preview", pv)["outputs"];
    CHECK(out.size() == 1 && out[0].str("text") == "REVERSE");
    // a broken rule is reported, not thrown
    Json bad = prof;
    Json rules = Json::array();
    rules.push_back(Json::parse(R"({"kind": "nonsense", "from": "A", "to": "B"})"));
    bad["tx"] = rules;
    c["profile"] = bad;
    CHECK(call("mapper_check", c)["errors"].as_number() == 1);
    // save: files, scripts, no silent overwrite
    Json sv = Json::object();
    sv["name"] = "Test OEM";
    sv["profile"] = prof;
    sv["vehicle_db"] = veh["raw"];
    sv["target"] = Json::parse(R"({"type": "udp", "protocol": "soad", "remote": "192.168.1.20:41000", "listen": "0.0.0.0:41001"})");
    Json saved = call("mapper_save", sv);
    CHECK(saved.boolean("saved"));
    CHECK(fs::exists(dir / "test_oem" / "test_oem_connector.json") && fs::exists(dir / "test_oem" / "run_hil.bat"));
    CHECK(fs::exists(dir / "test_oem" / "run_fake_ecu.sh"));
    auto gp = ConnectorProfile::load((dir / "test_oem" / "test_oem_connector.json").string());
    auto gdb = SignalDatabase::load(gp.vehicle_db);
    CHECK(gdb.transports[0].remote == "192.168.1.20:41000");
    int errors = 0;
    for (auto& i : gp.check(hmi, gdb)) errors += i.level == "error";
    CHECK(errors == 0);
    CHECK(!call("mapper_save", sv).boolean("saved"));
    sv["overwrite"] = true;
    CHECK(call("mapper_save", sv).boolean("overwritten"));
    Json op = Json::object();
    op["file"] = "test_oem/test_oem_connector.json";
    Json opened = call("mapper_open", op);
    CHECK(opened["profile"]["tx"].size() == prof["tx"].size() && opened.str("vehicle_file") == "test_oem/test_oem_vehicle.json");
    fs::remove_all(dir);
}

int main(int argc, char** argv) {
    std::string filter = argc > 1 ? argv[1] : "";
    int ran = 0;
    for (auto& [name, fn] : registry()) {
        if (!filter.empty() && name.find(filter) == std::string::npos) continue;
        int before = g_failed;
        auto t0 = Clock::now();
        try {
            fn();
        } catch (const std::exception& e) {
            ++g_failed;
            std::printf("    EXCEPTION %s\n", e.what());
        }
        double ms = std::chrono::duration<double, std::milli>(Clock::now() - t0).count();
        std::printf("%s %-40s %7.1f ms\n", g_failed == before ? "PASS" : "FAIL", name.c_str(), ms);
        ++ran;
    }
    std::printf("\n%d tests, %d checks, %d failed checks\n", ran, g_checks, g_failed);
    return g_failed ? 1 : 0;
}
