#include "hmisim/control_server.hpp"

#include "hmisim/connector.hpp"
#include "hmisim/mapper.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <sstream>

namespace hmisim {

namespace fs = std::filesystem;
using namespace std::chrono_literals;

bool ControlServer::Client::send(const std::string& text) {
    std::string f = ws_frame(text, WS_TEXT, false);
    std::lock_guard<std::mutex> l(mu);
    if (!alive) return false;
    if (!sock.send_all(f.data(), f.size())) {
        alive = false;
        return false;
    }
    return true;
}

ControlServer::ControlServer(Engine& e, ControlServerOptions opt) : e_(e), opt_(std::move(opt)) {
    mapper_ = std::make_unique<SignalMapper>(e_.db(), opt_.mapper_dir.empty() ? std::string("connectors") : opt_.mapper_dir);
}

ControlServer::~ControlServer() { stop(); }

void ControlServer::start() {
    if (running_) return;
    auto [h, p] = parse_endpoint(opt_.listen, "127.0.0.1");
    listener_ = net::Socket::tcp();
    listener_.reuse_addr();
    listener_.bind(h, p);
    listener_.listen(16);
    port_ = listener_.local_port();
    value_listener_ = e_.add_value_listener([this](const std::string& s, double v, const std::string&) {
        std::lock_guard<std::mutex> l(changed_mu_);
        changed_[s] = v;
    });
    frame_listener_ = e_.add_frame_listener([this](const FrameEvent& ev) {
        Json j = Json::object();
        j["t"] = std::round(ev.ts * 1e4) / 1e4;
        j["dir"] = ev.direction;
        j["pdu"] = ev.pdu;
        j["id"] = ev.pdu_id;
        j["data"] = to_hex(ev.data);
        j["transport"] = ev.transport;
        j["source"] = ev.source;
        if (!ev.e2e_ok) j["e2e_ok"] = false;
        std::lock_guard<std::mutex> l(changed_mu_);
        if (frames_.size() < 400) frames_.push_back(j);
    });
    timeout_listener_ = e_.add_timeout_listener([this](const std::string& pdu, bool to) {
        Json j = Json::object();
        j["type"] = "timeout";
        j["pdu"] = pdu;
        j["timed_out"] = to;
        std::lock_guard<std::mutex> l(changed_mu_);
        events_.push_back(j);
    });
    running_ = true;
    accept_thread_ = std::thread([this] { accept_loop(); });
    push_thread_ = std::thread([this] { push_loop(); });
}

void ControlServer::stop() {
    if (!running_) return;
    running_ = false;
    if (runner_) runner_->stop();
    replay_stop_ = true;
    listener_.close();
    {
        std::lock_guard<std::mutex> l(clients_mu_);
        for (auto& c : clients_) { c->alive = false; c->sock.shutdown(); }
    }
    if (accept_thread_.joinable()) accept_thread_.join();
    if (push_thread_.joinable()) push_thread_.join();
    for (auto& w : workers_)
        if (w.joinable()) w.join();
    workers_.clear();
    if (scen_thread_.joinable()) scen_thread_.join();
    if (replay_thread_.joinable()) replay_thread_.join();
    recorder_.reset();
    e_.remove_listener(value_listener_);
    e_.remove_listener(frame_listener_);
    e_.remove_listener(timeout_listener_);
}

void ControlServer::accept_loop() {
    while (running_) {
        if (!listener_.wait_readable(100)) continue;
        sockaddr_in peer{};
        net::Socket s = listener_.accept(&peer);
        if (!s.valid()) continue;
        auto c = std::make_shared<Client>();
        c->sock = std::move(s);
        c->from = net::addr_host(peer) + ":" + std::to_string(net::addr_port(peer));
        workers_.emplace_back([this, c] { serve_http(c); });
    }
}

static const char* mime_for(const std::string& path) {
    auto ext = fs::path(path).extension().string();
    if (ext == ".html") return "text/html; charset=utf-8";
    if (ext == ".js" || ext == ".mjs") return "text/javascript; charset=utf-8";
    if (ext == ".css") return "text/css; charset=utf-8";
    if (ext == ".json") return "application/json";
    if (ext == ".svg") return "image/svg+xml";
    if (ext == ".png") return "image/png";
    if (ext == ".ico") return "image/x-icon";
    return "application/octet-stream";
}

std::string ControlServer::static_file(const std::string& target, std::string& mime) const {
    if (opt_.web_root.empty()) return {};
    std::string path = target.substr(0, target.find('?'));
    if (path == "/" || path.empty()) path = "/index.html";
    if (path.find("..") != std::string::npos) return {};
    fs::path full = fs::path(opt_.web_root) / path.substr(1);
    std::ifstream f(full, std::ios::binary);
    if (!f) return {};
    std::stringstream ss;
    ss << f.rdbuf();
    mime = mime_for(full.string());
    return ss.str();
}

void ControlServer::serve_http(std::shared_ptr<Client> c) {
    HttpRequest req;
    std::string rest;
    if (!read_http_head(c->sock, req, rest)) return;
    auto respond = [&](int code, const std::string& status, const std::string& mime, const std::string& body) {
        std::string h = "HTTP/1.1 " + std::to_string(code) + " " + status + "\r\nContent-Type: " + mime +
                        "\r\nContent-Length: " + std::to_string(body.size()) +
                        "\r\nCache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n";
        c->sock.send_all(h.data(), h.size());
        c->sock.send_all(body.data(), body.size());
    };
    std::string path = req.target.substr(0, req.target.find('?'));
    if (path == "/api/ws") {
        std::string key = req.header("sec-websocket-key");
        if (key.empty()) { respond(400, "Bad Request", "text/plain", "WebSocket upgrade required"); return; }
        std::string h = "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        "Sec-WebSocket-Accept: " + websocket_accept_key(key) + "\r\n\r\n";
        c->sock.send_all(h.data(), h.size());
        c->sock.nodelay(true);
        serve_ws(c, rest);
        return;
    }
    if (req.method == "GET" && path == "/api/model") { respond(200, "OK", "application/json", model_json().dump()); return; }
    if (req.method == "GET" && path == "/api/status") { respond(200, "OK", "application/json", status_json().dump()); return; }
    if (req.method == "GET" && path == "/api/values") { respond(200, "OK", "application/json", values_json().dump()); return; }
    if (req.method == "POST" && path == "/api/command") {
        // read body (Content-Length) and run one command: lets curl / CI scripts drive the simulator
        size_t len = static_cast<size_t>(std::atoi(req.header("content-length").c_str()));
        std::string body = rest;
        char buf[4096];
        while (body.size() < len && c->sock.wait_readable(2000)) {
            int n = c->sock.recv(buf, sizeof buf);
            if (n <= 0) break;
            body.append(buf, static_cast<size_t>(n));
        }
        Json reply;
        try {
            reply = handle(Json::parse(body));
        } catch (const std::exception& ex) {
            reply = Json::object();
            reply["type"] = "reply";
            reply["ok"] = false;
            reply["error"] = ex.what();
        }
        respond(reply.boolean("ok") ? 200 : 400, reply.boolean("ok") ? "OK" : "Bad Request", "application/json", reply.dump());
        return;
    }
    if (req.method == "GET") {
        std::string mime;
        std::string body = static_file(req.target, mime);
        if (!body.empty()) { respond(200, "OK", mime, body); return; }
        if (path == "/" || path == "/index.html") {
            respond(200, "OK", "text/html; charset=utf-8",
                    "<!DOCTYPE html><html><body style='background:#111;color:#ddd;font-family:sans-serif'>"
                    "<h2>HMI HIL Simulator engine</h2><p>The control panel files were not found. Start the engine with "
                    "<code>--web &lt;folder&gt;</code> pointing at web/dist.</p><p>API: ws://host:port/api/ws</p></body></html>");
            return;
        }
    }
    respond(404, "Not Found", "text/plain", "not found");
}

void ControlServer::serve_ws(std::shared_ptr<Client> c, const std::string& initial) {
    {
        std::lock_guard<std::mutex> l(clients_mu_);
        clients_.push_back(c);
    }
    WsFrameReader reader;
    std::vector<char> buf(65536);
    auto process = [&](const char* d, size_t n) {
        for (auto& [op, payload] : reader.feed(d, n)) {
            if (op == WS_PING) { std::lock_guard<std::mutex> l(c->mu); auto f = ws_frame(payload, WS_PONG); c->sock.send_all(f.data(), f.size()); continue; }
            if (op == WS_CLOSE) { c->alive = false; return; }
            if (op != WS_TEXT) continue;
            Json reply;
            Json req;
            try {
                req = Json::parse(payload);
                if (req.str("cmd") == "trace") c->trace = req.boolean("enabled", true);
                reply = handle(req);
            } catch (const std::exception& ex) {
                reply = Json::object();
                reply["type"] = "reply";
                reply["ok"] = false;
                reply["error"] = ex.what();
                if (req.contains("id")) reply["id"] = req["id"];
            }
            c->send(reply.dump());
        }
    };
    try {
        if (!initial.empty()) process(initial.data(), initial.size());
        while (running_ && c->alive) {
            if (!c->sock.wait_readable(100)) continue;
            int n = c->sock.recv(buf.data(), buf.size());
            if (n <= 0) break;
            process(buf.data(), static_cast<size_t>(n));
        }
    } catch (const std::exception&) {
    }
    c->alive = false;
    std::lock_guard<std::mutex> l(clients_mu_);
    clients_.erase(std::remove(clients_.begin(), clients_.end(), c), clients_.end());
}

void ControlServer::broadcast(const Json& msg, bool trace_only) {
    std::string text = msg.dump();
    std::vector<std::shared_ptr<Client>> cs;
    {
        std::lock_guard<std::mutex> l(clients_mu_);
        cs = clients_;
    }
    for (auto& c : cs)
        if (!trace_only || c->trace) c->send(text);
}

void ControlServer::push_loop() {
    auto next_status = Clock::now();
    while (running_) {
        std::this_thread::sleep_for(50ms);
        std::unordered_map<std::string, double> changed;
        std::vector<Json> frames, events;
        {
            std::lock_guard<std::mutex> l(changed_mu_);
            changed.swap(changed_);
            frames.swap(frames_);
            events.swap(events_);
        }
        if (!changed.empty()) {
            Json v = Json::object();
            for (auto& [k, x] : changed) v[k] = x;
            Json m = Json::object();
            m["type"] = "values";
            m["values"] = v;
            broadcast(m);
        }
        if (!frames.empty()) {
            Json m = Json::object();
            m["type"] = "frames";
            m["frames"] = Json(Json::Array(frames.begin(), frames.end()));
            broadcast(m, true);
        }
        for (auto& ev : events) broadcast(ev);
        if (Clock::now() >= next_status) {
            next_status = Clock::now() + 500ms;
            broadcast(status_json());
        }
    }
}

Json ControlServer::values_json() const {
    Json v = Json::object();
    for (auto* s : e_.db().all_signals()) v[s->name] = e_.get(s->name);
    return v;
}

Json ControlServer::model_json() const {
    Json m = e_.db().to_json();
    m["type"] = "model";
    m["role"] = to_string(e_.role());
    if (auto* c = opt_.connector) {
        // the target link the user edits is the customer's one
        Json ts = Json::array();
        for (auto& t : c->vehicle().transport_configs()) ts.push_back(t.to_json());
        for (auto& t : e_.transport_configs())
            if (t.mirror_all) ts.push_back(t.to_json());
        m["transports"] = ts;
        Json ci = Json::object();
        ci["name"] = c->profile().name;
        ci["customer"] = c->profile().customer;
        ci["vehicle_db"] = c->vehicle().db().name;
        m["connector"] = ci;
    }
    return m;
}

Json ControlServer::status_json() const {
    Json s = Json::object();
    s["type"] = "status";
    s["running"] = e_.running();
    s["role"] = to_string(e_.role());
    s["uptime"] = e_.running() ? e_.now() : 0.0;
    s["vehicle_model"] = e_.vehicle_model_enabled();
    s["scenario_running"] = scen_running_.load();
    s["replay_running"] = replay_running_.load();
    s["recording"] = recording_path_;
    Json ts = Json::array();
    std::vector<Transport*> links;
    if (opt_.connector) {
        for (auto* t : opt_.connector->vehicle().transports()) links.push_back(t);
        for (auto* t : e_.transports())
            if (t->config().mirror_all) links.push_back(t);
    } else {
        links = e_.transports();
    }
    for (auto* t : links) {
        auto st = t->stats();
        Json j = Json::object();
        j["name"] = t->name();
        j["type"] = t->config().type;
        j["protocol"] = t->config().protocol;
        j["remote"] = t->config().remote;
        j["listen"] = t->config().listen;
        j["describe"] = t->describe();
        j["connected"] = t->connected();
        j["tx_frames"] = st.tx_frames;
        j["rx_frames"] = st.rx_frames;
        j["tx_bytes"] = st.tx_bytes;
        j["rx_bytes"] = st.rx_bytes;
        j["errors"] = st.errors;
        j["last_error"] = st.last_error;
        ts.push_back(j);
    }
    s["transports"] = ts;
    Json ps = Json::array();
    for (auto& p : e_.db().pdus) {
        auto st = e_.status(p.name);
        Json j = Json::object();
        j["name"] = p.name;
        j["tx"] = st.tx_count;
        j["rx"] = st.rx_count;
        j["timed_out"] = st.timed_out;
        j["e2e_errors"] = st.e2e_errors;
        j["paused"] = e_.is_paused(p.name);
        j["sending"] = e_.is_tx(p);
        ps.push_back(j);
    }
    s["pdus"] = ps;
    if (opt_.connector) s["connector"] = opt_.connector->stats();
    return s;
}

void ControlServer::run_scenario_async(Scenario sc) {
    std::lock_guard<std::mutex> l(scen_mu_);
    if (scen_running_) throw std::runtime_error("a scenario is already running");
    if (scen_thread_.joinable()) scen_thread_.join();
    runner_ = std::make_unique<ScenarioRunner>(e_);
    runner_->on_log = [this](const std::string& test, const StepLog& s) {
        Json j = Json::object();
        j["type"] = "scenario_log";
        j["test"] = test;
        j["t"] = s.t;
        j["text"] = s.text;
        j["ok"] = s.ok < 0 ? Json() : Json(s.ok == 1);
        std::lock_guard<std::mutex> lk(changed_mu_);
        events_.push_back(j);
    };
    runner_->on_test = [this](const TestResult& r) {
        Json j = r.to_json();
        j["type"] = "scenario_test";
        std::lock_guard<std::mutex> lk(changed_mu_);
        events_.push_back(j);
    };
    scen_running_ = true;
    scen_thread_ = std::thread([this, sc] {
        SuiteResult res = runner_->run(sc);
        std::vector<std::string> files;
        try {
            files = write_reports({res}, opt_.report_dir, "hmi_report_" + std::to_string(static_cast<long long>(res.started)));
        } catch (const std::exception&) {
        }
        Json j = res.to_json();
        j["type"] = "scenario_result";
        Json f = Json::array();
        for (auto& x : files) f.push_back(x);
        j["reports"] = f;
        {
            std::lock_guard<std::mutex> lk(changed_mu_);
            events_.push_back(j);
        }
        last_result_ = j;
        scen_running_ = false;
    });
}

Json ControlServer::handle(const Json& req) {
    Json r = Json::object();
    r["type"] = "reply";
    if (req.contains("id")) r["id"] = req["id"];
    r["ok"] = true;
    std::string cmd = req.str("cmd");
    const auto& db = e_.db();
    auto control_target = [&](const Json& q) -> std::pair<std::string, const Control*> {
        if (q.contains("control")) {
            const Control* c = db.control(q.str("control"));
            if (!c) throw DatabaseError("unknown control '" + q.str("control") + "'");
            return {c->signal, c};
        }
        return {q.str("signal"), nullptr};
    };

    if (cmd == "hello" || cmd == "model") {
        r["model"] = model_json();
        r["values"] = values_json();
        r["status"] = status_json();
    } else if (cmd == "status") {
        r["status"] = status_json();
    } else if (cmd == "get") {
        if (req["signals"].is_array()) {
            Json v = Json::object();
            for (auto& s : req["signals"].as_array()) v[s.as_string()] = e_.get(s.as_string());
            r["values"] = v;
        } else if (req.contains("signal")) {
            r["value"] = e_.get(req.str("signal"));
            r["label"] = e_.label(req.str("signal"));
        } else {
            r["values"] = values_json();
        }
    } else if (cmd == "set") {
        if (req["values"].is_object()) e_.set_many(req["values"], "api");
        else r["value"] = e_.set(req.str("signal"), req["value"], "api");
    } else if (cmd == "press") {
        auto [sig, c] = control_target(req);
        double on = req.contains("value") ? db.signal(sig).to_physical(req["value"]) : (c ? c->on_value : 1);
        double off = c ? c->off_value : 0;
        e_.press(sig, req.num("duration", 0.15), on, off);
    } else if (cmd == "rotate") {
        auto [sig, c] = control_target(req);
        Control tmp;
        if (!c) { tmp.signal = sig; tmp.name = sig; c = &tmp; }
        rotate_control(e_, *c, static_cast<int>(req.integer("steps", 1)), 0.0, [](double) {});
    } else if (cmd == "touch") {
        auto [sig, c] = control_target(req);
        if (!c || c->type != "touch") throw DatabaseError("touch needs a touch control");
        touch_control(e_, *c, req.num("x"), req.num("y"), req.boolean("pressed", true));
    } else if (cmd == "pause_pdu") {
        e_.pause_pdu(req.str("pdu"), req.boolean("paused", true));
    } else if (cmd == "send_pdu") {
        e_.send_pdu(req.str("pdu"));
    } else if (cmd == "reset") {
        e_.reset();
    } else if (cmd == "vehicle_model") {
        e_.enable_vehicle_model(req.boolean("enabled", true));
        r["enabled"] = e_.vehicle_model_enabled();
    } else if (cmd == "trace") {
        r["enabled"] = req.boolean("enabled", true);
    } else if (cmd == "engine") {
        std::string action = req.str("action");
        Engine* veh = opt_.connector ? &opt_.connector->vehicle() : nullptr;
        if (action == "stop") {
            e_.stop();
            if (veh) veh->stop();
        } else if (action == "start") {
            if (veh) veh->start();
            e_.start();
        } else {
            throw DatabaseError("engine action must be start or stop");
        }
    } else if (cmd == "configure_transports") {
        // [{name,type,protocol,remote,listen,...}] ; restarts the engine
        std::vector<TransportConfig> cfgs;
        for (auto& t : req["transports"].as_array()) cfgs.push_back(TransportConfig::from_json(t));
        if (auto* c = opt_.connector) {
            // non-feed transports describe the customer link; feeds stay on the HMI side
            std::vector<TransportConfig> link, hmi;
            for (auto& t : cfgs) (t.mirror_all ? hmi : link).push_back(t);
            for (auto& t : e_.transport_configs())
                if (!t.mirror_all) hmi.insert(hmi.begin(), t);
            Engine& v = c->vehicle();
            bool was = v.running();
            v.stop();
            v.reconfigure(link);
            if (was) v.start();
            bool was_h = e_.running();
            e_.stop();
            e_.reconfigure(hmi);
            if (was_h) e_.start();
        } else {
            bool was = e_.running();
            e_.stop();
            e_.reconfigure(cfgs);
            if (was) e_.start();
        }
    } else if (cmd == "connector") {
        if (!opt_.connector) throw DatabaseError("no connector: start the engine with --connector <profile.json>");
        r["connector"] = opt_.connector->info();
    } else if (cmd == "scenario_list") {
        Json a = Json::array();
        if (!opt_.scenario_dir.empty() && fs::is_directory(opt_.scenario_dir))
            for (auto& f : fs::directory_iterator(opt_.scenario_dir))
                if (f.path().extension() == ".json") {
                    Json j = Json::object();
                    j["file"] = f.path().filename().string();
                    try {
                        Scenario s = Scenario::load(f.path().string());
                        j["name"] = s.name;
                        j["description"] = s.description;
                        j["tests"] = static_cast<int>(s.tests.size());
                    } catch (const std::exception& ex) {
                        j["error"] = ex.what();
                    }
                    a.push_back(j);
                }
        r["scenarios"] = a;
    } else if (cmd == "scenario_get") {
        std::string file = req.str("file");
        if (file.find("..") != std::string::npos) throw DatabaseError("bad file name");
        r["scenario"] = Json::parse_file((fs::path(opt_.scenario_dir) / file).string());
    } else if (cmd == "scenario_run") {
        Scenario sc;
        if (req["scenario"].is_object()) sc = Scenario::from_json(req["scenario"], "inline");
        else {
            std::string file = req.str("file");
            if (file.find("..") != std::string::npos) throw DatabaseError("bad file name");
            fs::path p = fs::path(file).is_absolute() ? fs::path(file) : fs::path(opt_.scenario_dir) / file;
            sc = Scenario::load(p.string());
        }
        run_scenario_async(sc);
        r["name"] = sc.name;
    } else if (cmd == "scenario_stop") {
        if (runner_) runner_->stop();
    } else if (cmd == "scenario_result") {
        r["result"] = last_result_;
    } else if (cmd == "record_start") {
        std::string name = req.str("file", "recording_" + std::to_string(static_cast<long long>(std::time(nullptr))) + ".jsonl");
        if (name.find("..") != std::string::npos) throw DatabaseError("bad file name");
        fs::create_directories(opt_.record_dir);
        recording_path_ = (fs::path(opt_.record_dir) / name).string();
        recorder_ = std::make_unique<Recorder>(e_, recording_path_);
        r["file"] = recording_path_;
    } else if (cmd == "record_stop") {
        size_t n = recorder_ ? recorder_->count() : 0;
        recorder_.reset();
        r["file"] = recording_path_;
        r["frames"] = static_cast<double>(n);
        recording_path_.clear();
    } else if (cmd == "replay") {
        if (replay_running_) throw DatabaseError("a replay is already running");
        std::string file = req.str("file");
        if (file.find("..") != std::string::npos) throw DatabaseError("bad file name");
        fs::path p = fs::path(file).is_absolute() ? fs::path(file) : fs::path(opt_.record_dir) / file;
        if (replay_thread_.joinable()) replay_thread_.join();
        replay_stop_ = false;
        replay_running_ = true;
        double speed = req.num("speed", 1.0);
        std::string dir = req.str("direction", "tx");
        replay_thread_ = std::thread([this, p, speed, dir] {
            try { replay_file(e_, p.string(), speed, dir, &replay_stop_); } catch (const std::exception&) {}
            replay_running_ = false;
        });
    } else if (cmd == "replay_stop") {
        replay_stop_ = true;
    } else if (SignalMapper::is_mapper_command(cmd)) {
        mapper_->handle(cmd, req, r);
    } else {
        throw DatabaseError("unknown command '" + cmd + "'");
    }
    return r;
}

}  // namespace hmisim
