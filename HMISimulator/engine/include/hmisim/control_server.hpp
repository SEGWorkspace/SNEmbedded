// Control server: serves the browser control panel (static files) and the JSON control API
// over WebSocket at ws://host:port/api/ws. The C# and Java SDKs use the same API.
// See docs/CONTROL_API.md for every command and event.
#pragma once

#include <atomic>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include "hmisim/engine.hpp"
#include "hmisim/scenario.hpp"

namespace hmisim {

class VehicleConnector;
class SignalMapper;

struct ControlServerOptions {
    std::string listen = "127.0.0.1:8600";   // use 0.0.0.0:8600 to allow other PCs on the LAN
    std::string web_root;                     // folder with index.html, app.js, styles.css
    std::string scenario_dir;                 // scenarios listed in the panel
    std::string record_dir = ".";
    std::string report_dir = "reports";
    VehicleConnector* connector = nullptr;    // set when the target is reached through a connector
    std::string mapper_dir;                   // signal mapper folder (profiles, customer databases, generated files)
};

class ControlServer {
public:
    ControlServer(Engine& e, ControlServerOptions opt);
    ~ControlServer();
    void start();
    void stop();
    uint16_t port() const { return port_; }
    // handle one API request (also used by tests); returns the reply object
    Json handle(const Json& req);

private:
    struct Client {
        net::Socket sock;
        std::string from;
        std::mutex mu;
        std::atomic<bool> alive{true};
        std::atomic<bool> trace{false};
        bool send(const std::string& text);
    };
    void accept_loop();
    void serve_http(std::shared_ptr<Client> c);
    void serve_ws(std::shared_ptr<Client> c, const std::string& initial);
    void push_loop();
    void broadcast(const Json& msg, bool trace_only = false);
    Json status_json() const;
    Json model_json() const;
    Json values_json() const;
    std::string static_file(const std::string& target, std::string& mime) const;
    void run_scenario_async(Scenario sc);

    Engine& e_;
    ControlServerOptions opt_;
    std::unique_ptr<SignalMapper> mapper_;
    net::Socket listener_;
    uint16_t port_ = 0;
    std::atomic<bool> running_{false};
    std::thread accept_thread_, push_thread_;
    std::vector<std::thread> workers_;
    std::mutex clients_mu_;
    std::vector<std::shared_ptr<Client>> clients_;

    std::mutex changed_mu_;
    std::unordered_map<std::string, double> changed_;
    std::vector<Json> frames_;
    std::vector<Json> events_;
    int value_listener_ = 0, frame_listener_ = 0, timeout_listener_ = 0;

    std::mutex scen_mu_;
    std::thread scen_thread_;
    std::unique_ptr<ScenarioRunner> runner_;
    std::atomic<bool> scen_running_{false};
    Json last_result_;
    std::unique_ptr<Recorder> recorder_;
    std::string recording_path_;
    std::thread replay_thread_;
    std::atomic<bool> replay_stop_{false}, replay_running_{false};
};

}  // namespace hmisim
