// Simulation engine: signal values, cyclic / on-change transmission, reception and decoding,
// deadline monitoring, E2E, delayed actions (button releases) and the vehicle model.
//
// Roles
//   hmi      acts as the HMI box: sends tx PDUs, receives rx PDUs (normal HIL use)
//   target   mirror image: sends rx PDUs, receives tx PDUs (fake ECU / sim-to-sim peer)
//   monitor  sends nothing, decodes everything it receives (passive viewer)
#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include "hmisim/codec.hpp"
#include "hmisim/signal_db.hpp"
#include "hmisim/transport.hpp"

namespace hmisim {

enum class Role { Hmi, Target, Monitor };
Role parse_role(const std::string& s);
std::string to_string(Role r);

using Clock = std::chrono::steady_clock;

struct FrameEvent {
    double ts = 0;                 // seconds since engine start
    std::string direction;         // tx | rx
    std::string pdu;
    uint32_t pdu_id = 0;
    Bytes data;
    std::string transport;
    std::string source;
    bool e2e_ok = true;
    ValueMap values;
};

struct PduStatus {
    uint64_t tx_count = 0, rx_count = 0, e2e_errors = 0;
    Clock::time_point last_rx{};
    bool timed_out = false;
    uint32_t counter = 0;
};

class VehicleModel;

class Engine {
public:
    explicit Engine(SignalDatabase db, Role role = Role::Hmi, std::vector<std::unique_ptr<Transport>> transports = {});
    ~Engine();
    Engine(const Engine&) = delete;
    Engine& operator=(const Engine&) = delete;

    const SignalDatabase& db() const { return db_; }
    Role role() const { return role_; }
    bool is_tx(const Pdu& p) const;
    std::vector<const Pdu*> tx_pdus() const;
    std::vector<const Pdu*> rx_pdus() const;

    void start();
    void stop();
    bool running() const { return running_; }
    double now() const;            // seconds since start

    // ---- values
    double get(const std::string& signal) const;
    std::string label(const std::string& signal) const;
    double set(const std::string& signal, const Json& value, const std::string& source = "api");
    void set_many(const Json& values, const std::string& source = "api");
    void press(const std::string& signal, double duration_s, double on_value = 1, double off_value = 0);
    void reset();
    ValueMap snapshot() const;
    bool wait_for(const std::function<bool()>& pred, double timeout_s);

    // ---- PDUs
    void pause_pdu(const std::string& pdu, bool paused);
    bool is_paused(const std::string& pdu) const;
    void send_pdu(const std::string& pdu);
    void send_raw(uint32_t pdu_id, const Bytes& data);
    void resend_all();             // e.g. when a peer connects
    PduStatus status(const std::string& pdu) const;
    Bytes encode(const Pdu& p);
    // Deliver values for an RX PDU as if its frame had arrived (used by the vehicle connector):
    // updates values, rx count, deadline monitoring and listeners. Unknown signals are ignored.
    void inject_rx(const std::string& pdu, const ValueMap& values, const std::string& source);

    // ---- transports
    std::vector<Transport*> transports() const;
    Transport* transport_for(const Pdu& p) const;
    void set_source_label(const std::string& label);   // simulated | replay (WebSocket feed)
    // Replace all transports (engine must be stopped), e.g. to point at another target.
    void reconfigure(const std::vector<TransportConfig>& cfgs);
    const std::vector<TransportConfig>& transport_configs() const { return db_.transports; }

    // ---- vehicle model
    void enable_vehicle_model(bool on);
    bool vehicle_model_enabled() const { return vehicle_on_; }

    // ---- listeners (called from engine threads; keep them short)
    using ValueListener = std::function<void(const std::string& signal, double value, const std::string& source)>;
    using FrameListener = std::function<void(const FrameEvent&)>;
    using TimeoutListener = std::function<void(const std::string& pdu, bool timed_out)>;
    using RxHook = std::function<void(Engine&, const Pdu&, const ValueMap&)>;
    // pause_pdu / send_pdu calls, so a connector can forward them: action "pause" (flag = paused) or "send"
    using PduControlListener = std::function<void(const std::string& pdu, const std::string& action, bool flag)>;
    int add_value_listener(ValueListener fn);
    int add_frame_listener(FrameListener fn);
    int add_timeout_listener(TimeoutListener fn);
    int add_rx_hook(RxHook fn);
    int add_pdu_control_listener(PduControlListener fn);
    void remove_listener(int id);

private:
    void loop();
    void transmit(const std::vector<const Pdu*>& pdus);
    void on_rx(Transport& t, const RxKey& key, const Bytes& payload, const std::string& from);
    void on_rx_json(Transport& t, const RxKey& key, const std::string& from);
    void check_timeouts(Clock::time_point now);
    void notify_value(const std::string& s, double v, const std::string& src);
    void emit_frame(const FrameEvent& e);
    void mark_changed(const Signal& s);

    SignalDatabase db_;
    Role role_;
    std::vector<std::unique_ptr<Transport>> transports_;
    std::unordered_map<std::string, double> values_;
    std::unordered_map<std::string, PduStatus> status_;
    std::set<std::string> pending_, paused_;
    std::unordered_map<std::string, Clock::time_point> next_due_;
    struct Delayed { Clock::time_point at; std::string signal; double value; };
    std::vector<Delayed> delayed_;
    mutable std::mutex mu_;
    std::condition_variable cv_;
    std::thread thread_;
    std::atomic<bool> running_{false};
    Clock::time_point t0_ = Clock::now();

    std::mutex lmu_;
    int next_listener_ = 1;
    std::map<int, ValueListener> value_listeners_;
    std::map<int, FrameListener> frame_listeners_;
    std::map<int, TimeoutListener> timeout_listeners_;
    std::map<int, RxHook> rx_hooks_;
    std::map<int, PduControlListener> control_listeners_;
    void notify_control(const std::string& pdu, const std::string& action, bool flag);

    std::unique_ptr<VehicleModel> vehicle_;
    std::atomic<bool> vehicle_on_{false};
};

// Simple longitudinal vehicle model: pedals and gear drive speed, rpm, odometer and battery SoC.
class VehicleModel {
public:
    VehicleModel(const VehicleModelConfig& cfg, Engine& e) : cfg_(cfg), e_(e) {}
    void step(double dt);
    double speed_kmh() const { return speed_; }

private:
    char gear() const;
    double val(const std::string& s, double def = 0) const;
    VehicleModelConfig cfg_;
    Engine& e_;
    double speed_ = 0, written_ = 0, odo_ = -1, soc_ = -1, odo_w_ = -1, soc_w_ = -1;
};

}  // namespace hmisim
