#include "hmisim/engine.hpp"

#include <algorithm>
#include <cmath>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mmsystem.h>
#ifdef _MSC_VER
#pragma comment(lib, "winmm.lib")
#endif
#endif

namespace hmisim {

using namespace std::chrono_literals;

Role parse_role(const std::string& s) {
    if (s == "hmi") return Role::Hmi;
    if (s == "target" || s == "ecu") return Role::Target;
    if (s == "monitor") return Role::Monitor;
    throw DatabaseError("role must be hmi, target or monitor");
}
std::string to_string(Role r) { return r == Role::Hmi ? "hmi" : r == Role::Target ? "target" : "monitor"; }

static TransportConfig default_transport() { return TransportConfig{}; }

Engine::Engine(SignalDatabase db, Role role, std::vector<std::unique_ptr<Transport>> transports)
    : db_(std::move(db)), role_(role), transports_(std::move(transports)) {
    db_.reindex();
    if (transports_.empty()) {
        if (db_.transports.empty()) db_.transports.push_back(default_transport());
        for (auto& c : db_.transports) transports_.push_back(create_transport(c));
    }
    for (auto* s : db_.all_signals()) values_[s->name] = s->clamp(s->initial);
    for (auto& p : db_.pdus) status_[p.name] = PduStatus{};
    if (db_.vehicle_model.enabled && role_ != Role::Monitor) {
        vehicle_ = std::make_unique<VehicleModel>(db_.vehicle_model, *this);
        vehicle_on_ = true;
    }
}

Engine::~Engine() { stop(); }

bool Engine::is_tx(const Pdu& p) const {
    if (role_ == Role::Monitor) return false;
    return (p.direction == Direction::Tx) != (role_ == Role::Target);
}

std::vector<const Pdu*> Engine::tx_pdus() const {
    std::vector<const Pdu*> v;
    for (auto& p : db_.pdus)
        if (is_tx(p)) v.push_back(&p);
    return v;
}
std::vector<const Pdu*> Engine::rx_pdus() const {
    std::vector<const Pdu*> v;
    for (auto& p : db_.pdus)
        if (!is_tx(p)) v.push_back(&p);
    return v;
}

Transport* Engine::transport_for(const Pdu& p) const {
    if (transports_.empty()) return nullptr;
    if (!p.transport.empty())
        for (auto& t : transports_)
            if (t->name() == p.transport) return t.get();
    return transports_.front().get();
}

std::vector<Transport*> Engine::transports() const {
    std::vector<Transport*> v;
    for (auto& t : transports_) v.push_back(t.get());
    return v;
}

void Engine::set_source_label(const std::string& label) {
    for (auto& t : transports_) t->source_label = label;
}

void Engine::reconfigure(const std::vector<TransportConfig>& cfgs) {
    if (running_) throw DatabaseError("stop the engine before changing transports");
    std::vector<std::unique_ptr<Transport>> fresh;
    for (auto& c : cfgs) fresh.push_back(create_transport(c));
    transports_ = std::move(fresh);
    db_.transports = cfgs;
}

double Engine::now() const { return std::chrono::duration<double>(Clock::now() - t0_).count(); }

// ------------------------------------------------------------------ lifecycle
void Engine::start() {
    if (running_) return;
#ifdef _WIN32
    timeBeginPeriod(1);   // 1 ms timer resolution so 10 ms cycles keep their period
#endif
    t0_ = Clock::now();
    for (auto& t : transports_) {
        Transport* tp = t.get();
        tp->offered.clear();
        for (auto* p : tx_pdus())
            if (p->someip_service && transport_for(*p) == tp) {
                auto key = std::make_pair(*p->someip_service, p->someip_instance);
                if (std::find(tp->offered.begin(), tp->offered.end(), key) == tp->offered.end()) tp->offered.push_back(key);
            }
        tp->on_connect = [this] { resend_all(); };
        tp->start([this, tp](const RxKey& k, const Bytes& d, const std::string& from) { on_rx(*tp, k, d, from); });
    }
    auto now = Clock::now();
    {
        std::lock_guard<std::mutex> l(mu_);
        for (auto& p : db_.pdus) {
            status_[p.name].last_rx = now;
            if (is_tx(p) && p.cycle_ms > 0) next_due_[p.name] = now;
        }
    }
    running_ = true;
    thread_ = std::thread([this] { loop(); });
}

void Engine::stop() {
    if (!running_) return;
    running_ = false;
    cv_.notify_all();
    if (thread_.joinable()) thread_.join();
    for (auto& t : transports_) t->stop();
#ifdef _WIN32
    timeEndPeriod(1);
#endif
}

// ------------------------------------------------------------------ values
double Engine::get(const std::string& name) const {
    db_.signal(name);
    std::lock_guard<std::mutex> l(mu_);
    return values_.at(name);
}

std::string Engine::label(const std::string& name) const { return db_.signal(name).format(get(name)); }

void Engine::mark_changed(const Signal& s) {
    const Pdu& p = db_.pdu(s.pdu);
    if (is_tx(p) && (p.send_on_change || p.cycle_ms <= 0)) pending_.insert(p.name);
}

double Engine::set(const std::string& name, const Json& value, const std::string& source) {
    const Signal& s = db_.signal(name);
    double phys = s.to_physical(value);
    bool changed;
    {
        std::lock_guard<std::mutex> l(mu_);
        double& cur = values_[name];
        changed = cur != phys;
        cur = phys;
        if (changed) mark_changed(s);
    }
    cv_.notify_all();
    if (changed) notify_value(name, phys, source);
    return phys;
}

void Engine::set_many(const Json& values, const std::string& source) {
    if (!values.is_object()) throw DatabaseError("set expects an object of signal: value");
    for (auto& [k, v] : values.as_object()) set(k, v, source);
}

void Engine::press(const std::string& name, double duration_s, double on_value, double off_value) {
    set(name, Json(on_value), "press");
    std::lock_guard<std::mutex> l(mu_);
    delayed_.push_back({Clock::now() + std::chrono::microseconds(static_cast<int64_t>(duration_s * 1e6)), name, off_value});
}

void Engine::reset() {
    for (auto* s : db_.all_signals()) set(s->name, Json(s->initial), "reset");
}

ValueMap Engine::snapshot() const {
    std::lock_guard<std::mutex> l(mu_);
    ValueMap m;
    for (auto& [k, v] : values_) m[k] = v;
    return m;
}

bool Engine::wait_for(const std::function<bool()>& pred, double timeout_s) {
    auto deadline = Clock::now() + std::chrono::microseconds(static_cast<int64_t>(timeout_s * 1e6));
    while (true) {
        if (pred()) return true;
        auto now = Clock::now();
        if (now >= deadline) return false;
        std::unique_lock<std::mutex> l(mu_);
        cv_.wait_for(l, std::min<Clock::duration>(deadline - now, 20ms));
    }
}

// ------------------------------------------------------------------ PDUs
void Engine::pause_pdu(const std::string& name, bool paused) {
    db_.pdu(name);
    {
        std::lock_guard<std::mutex> l(mu_);
        if (paused) paused_.insert(name);
        else paused_.erase(name);
    }
    notify_control(name, "pause", paused);
}

bool Engine::is_paused(const std::string& name) const {
    std::lock_guard<std::mutex> l(mu_);
    return paused_.count(name) > 0;
}

PduStatus Engine::status(const std::string& name) const {
    std::lock_guard<std::mutex> l(mu_);
    auto it = status_.find(name);
    if (it == status_.end()) throw DatabaseError("Unknown PDU '" + name + "'");
    return it->second;
}

Bytes Engine::encode(const Pdu& p) {
    std::lock_guard<std::mutex> l(mu_);
    ValueMap v;
    for (auto& s : p.signals) v[s.name] = values_[s.name];
    Bytes d = encode_pdu(p, v);
    if (p.e2e) apply_e2e(p, d, status_[p.name].counter++);
    return d;
}

void Engine::send_pdu(const std::string& name) {
    transmit({&db_.pdu(name)});
    notify_control(name, "send", true);
}

void Engine::inject_rx(const std::string& name, const ValueMap& in, const std::string& source) {
    const Pdu& p = db_.pdu(name);
    ValueMap all;
    std::vector<std::pair<std::string, double>> changed;
    bool was_to;
    {
        std::lock_guard<std::mutex> l(mu_);
        auto& st = status_[p.name];
        st.rx_count++;
        st.last_rx = Clock::now();
        was_to = st.timed_out;
        st.timed_out = false;
        for (auto& s : p.signals) {
            auto it = in.find(s.name);
            if (it != in.end()) {
                double v = s.clamp(it->second);
                if (values_[s.name] != v) changed.emplace_back(s.name, v);
                values_[s.name] = v;
            }
            all[s.name] = values_[s.name];
        }
    }
    cv_.notify_all();
    if (was_to) {
        std::lock_guard<std::mutex> l(lmu_);
        for (auto& [id, cb] : timeout_listeners_) cb(p.name, false);
    }
    for (auto& [k, v] : changed) notify_value(k, v, "rx");
    FrameEvent e;
    e.ts = now();
    e.direction = "rx";
    e.pdu = p.name;
    e.pdu_id = p.id;
    e.data = encode_pdu(p, all);
    e.transport = "connector";
    e.source = source;
    e.values = all;
    emit_frame(e);
}

void Engine::resend_all() {
    std::lock_guard<std::mutex> l(mu_);
    for (auto* p : tx_pdus()) pending_.insert(p->name);
    cv_.notify_all();
}

void Engine::send_raw(uint32_t id, const Bytes& data) {
    const Pdu* p = db_.pdu_by_id(id);
    Pdu tmp;
    if (!p) {
        tmp.name = hex(id);
        tmp.id = id;
        tmp.length = static_cast<int>(data.size());
        p = &tmp;
    }
    Transport* t = transport_for(*p);
    if (t) t->send({{p, data}});
    for (auto& m : transports_)
        if (m.get() != t && m->config().mirror_all) m->send({{p, data}});
    FrameEvent e;
    e.ts = now();
    e.direction = "tx";
    e.pdu = p->name;
    e.pdu_id = id;
    e.data = data;
    e.transport = t ? t->name() : "";
    e.source = "raw";
    emit_frame(e);
}

void Engine::transmit(const std::vector<const Pdu*>& pdus) {
    std::map<Transport*, std::vector<std::pair<const Pdu*, Bytes>>> by_t;
    std::vector<FrameEvent> events;
    bool want_events;
    {
        std::lock_guard<std::mutex> l(lmu_);
        want_events = !frame_listeners_.empty();
    }
    for (auto* p : pdus) {
        Transport* t = transport_for(*p);
        if (!t) continue;
        Bytes d = encode(*p);
        {
            std::lock_guard<std::mutex> l(mu_);
            status_[p->name].tx_count++;
        }
        if (want_events) {
            FrameEvent e;
            e.ts = now();
            e.direction = "tx";
            e.pdu = p->name;
            e.pdu_id = p->id;
            e.data = d;
            e.transport = t->name();
            {
                std::lock_guard<std::mutex> l(mu_);
                for (auto& s : p->signals) e.values[s.name] = values_[s.name];
            }
            events.push_back(std::move(e));
        }
        for (auto& m : transports_)
            if (m.get() != t && m->config().mirror_all) by_t[m.get()].emplace_back(p, d);
        by_t[t].emplace_back(p, std::move(d));
    }
    for (auto& [t, frames] : by_t) t->send(frames);
    for (auto& e : events) emit_frame(e);
}

void Engine::loop() {
    auto last_vehicle = Clock::now();
    while (running_) {
        auto now = Clock::now();
        std::vector<const Pdu*> due;
        std::vector<Delayed> fire;
        {
            std::lock_guard<std::mutex> l(mu_);
            // delayed actions (button releases)
            for (auto it = delayed_.begin(); it != delayed_.end();) {
                if (it->at <= now) { fire.push_back(*it); it = delayed_.erase(it); }
                else ++it;
            }
        }
        for (auto& d : fire) set(d.signal, Json(d.value), "press");
        {
            std::lock_guard<std::mutex> l(mu_);
            std::set<std::string> pending;
            pending.swap(pending_);
            for (auto& p : db_.pdus) {
                if (!is_tx(p) || paused_.count(p.name)) continue;
                auto nd = next_due_.find(p.name);
                bool cyc = nd != next_due_.end() && now >= nd->second;
                if (pending.count(p.name) || cyc) {
                    due.push_back(&p);
                    if (p.cycle_ms > 0) {
                        // fixed grid; skip missed slots instead of sending a burst
                        auto per = std::chrono::microseconds(static_cast<int64_t>(p.cycle_ms * 1000));
                        Clock::time_point n = (nd != next_due_.end() ? nd->second : now) + per;
                        if (n < now) n = now + per;
                        next_due_[p.name] = n;
                    }
                }
            }
        }
        if (!due.empty()) transmit(due);
        check_timeouts(now);
        if (vehicle_on_ && vehicle_ && now - last_vehicle >= 20ms) {
            vehicle_->step(std::chrono::duration<double>(now - last_vehicle).count());
            last_vehicle = now;
        } else if (!vehicle_on_) {
            last_vehicle = now;
        }
        std::unique_lock<std::mutex> l(mu_);
        if (!pending_.empty()) continue;
        auto wake = now + 5ms;
        for (auto& [k, t] : next_due_)
            if (!paused_.count(k)) wake = std::min(wake, t);
        for (auto& d : delayed_) wake = std::min(wake, d.at);
        cv_.wait_until(l, wake, [this] { return !pending_.empty() || !running_; });
    }
}

void Engine::enable_vehicle_model(bool on) {
    if (on && !vehicle_) vehicle_ = std::make_unique<VehicleModel>(db_.vehicle_model, *this);
    vehicle_on_ = on && db_.vehicle_model.speed_signal.size();
}

// ------------------------------------------------------------------ receive
void Engine::on_rx(Transport& t, const RxKey& key, const Bytes& payload, const std::string& from) {
    if (key.kind == RxKey::Kind::Json) { on_rx_json(t, key, from); return; }
    const Pdu* p = nullptr;
    if (key.kind == RxKey::Kind::PduId) p = db_.pdu_by_id(key.pdu_id);
    else if (key.kind == RxKey::Kind::SomeIp) p = db_.pdu_by_someip(key.service, key.method);
    else {
        std::vector<const Pdu*> c;
        for (auto* x : rx_pdus())
            if (transport_for(*x) == &t) c.push_back(x);
        if (c.size() == 1) p = c[0];
    }
    if (!p) {
        FrameEvent e;
        e.ts = now();
        e.direction = "rx";
        e.pdu = "?";
        e.pdu_id = key.kind == RxKey::Kind::PduId ? key.pdu_id : 0;
        e.data = payload;
        e.transport = t.name();
        e.source = from;
        emit_frame(e);
        return;
    }
    if (is_tx(*p)) return;   // our own PDU echoed back (multicast loop)
    bool ok = check_e2e(*p, payload);
    ValueMap dec = decode_pdu(*p, payload);
    std::vector<std::pair<std::string, double>> changed;
    bool was_to;
    {
        std::lock_guard<std::mutex> l(mu_);
        auto& st = status_[p->name];
        st.rx_count++;
        st.last_rx = Clock::now();
        if (!ok) st.e2e_errors++;
        was_to = st.timed_out;
        st.timed_out = false;
        for (auto& [k, v] : dec) {
            if (values_[k] != v) changed.emplace_back(k, v);
            values_[k] = v;
        }
    }
    cv_.notify_all();
    if (was_to) {
        std::lock_guard<std::mutex> l(lmu_);
        for (auto& [id, cb] : timeout_listeners_) cb(p->name, false);
    }
    for (auto& [k, v] : changed) notify_value(k, v, "rx");
    FrameEvent e;
    e.ts = now();
    e.direction = "rx";
    e.pdu = p->name;
    e.pdu_id = p->id;
    e.data = payload;
    e.transport = t.name();
    e.source = from;
    e.e2e_ok = ok;
    e.values = dec;
    emit_frame(e);
    std::vector<RxHook> hooks;
    {
        std::lock_guard<std::mutex> l(lmu_);
        for (auto& [id, h] : rx_hooks_) hooks.push_back(h);
    }
    for (auto& h : hooks) h(*this, *p, dec);
}

void Engine::on_rx_json(Transport& t, const RxKey& key, const std::string& from) {
    // values keyed by signal name or VSS path; numbers or enum labels
    std::vector<std::pair<std::string, double>> changed;
    std::set<std::string> pdus;
    ValueMap dec;
    for (auto& [k, v] : key.values.as_object()) {
        const Signal* s = db_.find_signal(k);
        if (!s) s = db_.signal_by_vss(k);
        if (!s) continue;
        double phys;
        try {
            phys = s->to_physical(v);
        } catch (const std::exception&) {
            continue;
        }
        dec[s->name] = phys;
        pdus.insert(s->pdu);
        std::lock_guard<std::mutex> l(mu_);
        if (values_[s->name] != phys) changed.emplace_back(s->name, phys);
        values_[s->name] = phys;
        if (is_tx(db_.pdu(s->pdu))) mark_changed(*s);   // remote control of our own TX signals
        auto& st = status_[s->pdu];
        st.rx_count++;
        st.last_rx = Clock::now();
        st.timed_out = false;
    }
    cv_.notify_all();
    for (auto& [k, v] : changed) notify_value(k, v, "rx");
    FrameEvent e;
    e.ts = now();
    e.direction = "rx";
    e.pdu = key.pdu_name.empty() ? (pdus.size() == 1 ? *pdus.begin() : "json") : key.pdu_name;
    e.transport = t.name();
    e.source = from;
    e.values = dec;
    emit_frame(e);
}

void Engine::check_timeouts(Clock::time_point now) {
    std::vector<std::string> fired;
    {
        std::lock_guard<std::mutex> l(mu_);
        for (auto& p : db_.pdus) {
            if (is_tx(p) || p.timeout_ms <= 0) continue;
            auto& st = status_[p.name];
            if (!st.timed_out && std::chrono::duration<double, std::milli>(now - st.last_rx).count() > p.timeout_ms) {
                st.timed_out = true;
                fired.push_back(p.name);
            }
        }
    }
    if (fired.empty()) return;
    cv_.notify_all();
    std::lock_guard<std::mutex> l(lmu_);
    for (auto& n : fired)
        for (auto& [id, cb] : timeout_listeners_) cb(n, true);
}

// ------------------------------------------------------------------ listeners
int Engine::add_value_listener(ValueListener fn) {
    std::lock_guard<std::mutex> l(lmu_);
    value_listeners_[next_listener_] = std::move(fn);
    return next_listener_++;
}
int Engine::add_frame_listener(FrameListener fn) {
    std::lock_guard<std::mutex> l(lmu_);
    frame_listeners_[next_listener_] = std::move(fn);
    return next_listener_++;
}
int Engine::add_timeout_listener(TimeoutListener fn) {
    std::lock_guard<std::mutex> l(lmu_);
    timeout_listeners_[next_listener_] = std::move(fn);
    return next_listener_++;
}
int Engine::add_pdu_control_listener(PduControlListener fn) {
    std::lock_guard<std::mutex> l(lmu_);
    control_listeners_[next_listener_] = std::move(fn);
    return next_listener_++;
}
void Engine::notify_control(const std::string& pdu, const std::string& action, bool flag) {
    std::vector<PduControlListener> ls;
    {
        std::lock_guard<std::mutex> l(lmu_);
        for (auto& [id, f] : control_listeners_) ls.push_back(f);
    }
    for (auto& f : ls) f(pdu, action, flag);
}
int Engine::add_rx_hook(RxHook fn) {
    std::lock_guard<std::mutex> l(lmu_);
    rx_hooks_[next_listener_] = std::move(fn);
    return next_listener_++;
}
void Engine::remove_listener(int id) {
    std::lock_guard<std::mutex> l(lmu_);
    value_listeners_.erase(id);
    frame_listeners_.erase(id);
    timeout_listeners_.erase(id);
    rx_hooks_.erase(id);
    control_listeners_.erase(id);
}

void Engine::notify_value(const std::string& s, double v, const std::string& src) {
    std::vector<ValueListener> ls;
    {
        std::lock_guard<std::mutex> l(lmu_);
        for (auto& [id, f] : value_listeners_) ls.push_back(f);
    }
    for (auto& f : ls) f(s, v, src);
}

void Engine::emit_frame(const FrameEvent& e) {
    std::vector<FrameListener> ls;
    {
        std::lock_guard<std::mutex> l(lmu_);
        for (auto& [id, f] : frame_listeners_) ls.push_back(f);
    }
    for (auto& f : ls) f(e);
}

// ------------------------------------------------------------------ vehicle model
double VehicleModel::val(const std::string& s, double def) const {
    if (s.empty() || !e_.db().find_signal(s)) return def;
    return e_.get(s);
}

char VehicleModel::gear() const {
    if (cfg_.gear_signal.empty()) return 'D';
    std::string l = e_.label(cfg_.gear_signal);
    return l.empty() ? 'D' : static_cast<char>(std::toupper(static_cast<unsigned char>(l[0])));
}

void VehicleModel::step(double dt) {
    // a speed set from outside (panel, scenario, replay) becomes the model's new state
    if (!cfg_.speed_signal.empty()) {
        double cur = val(cfg_.speed_signal, speed_);
        if (std::fabs(cur - written_) > 0.011) speed_ = cur;
    }
    if (odo_ < 0 || std::fabs(val(cfg_.odometer_signal, odo_w_) - odo_w_) > 0.11) odo_ = val(cfg_.odometer_signal, 0);
    if (soc_ < 0 || std::fabs(val(cfg_.soc_signal, soc_w_) - soc_w_) > 0.11) soc_ = val(cfg_.soc_signal, 80);
    double accel = std::clamp(val(cfg_.accel_signal), 0.0, 100.0) / 100.0;
    double brake = std::clamp(val(cfg_.brake_signal), 0.0, 100.0) / 100.0;
    char g = gear();
    double v = speed_ / 3.6;
    bool drive = g == 'D' || g == 'R' || g == 'M' || g == 'S' || (g >= '1' && g <= '9');
    double traction = drive ? 4.5 * accel * std::max(0.15, 1.0 - speed_ / cfg_.max_speed_kmh) : 0.0;
    double braking = 9.0 * brake + (g == 'P' ? 6.0 : 0.0);
    double resist = (v > 0 ? 0.15 : 0.0) + 0.0004 * v * v;
    double creep = (drive && accel == 0 && brake == 0 && v < 7 / 3.6) ? 0.6 : 0.0;
    v += (traction + creep - resist) * dt;
    if (braking > 0) v -= braking * dt;
    v = std::clamp(v, 0.0, cfg_.max_speed_kmh / 3.6);
    speed_ = v * 3.6;
    odo_ += v * dt / 1000.0;
    // energy: ~0.18 kWh/km at cruise plus acceleration power, regen while braking
    double power_kw = (traction * 1800 * v) / 1000.0 + 0.4 - (brake > 0 ? 0.6 * brake * v * 1.5 : 0);
    soc_ = std::clamp(soc_ - power_kw * dt / 3600.0 / cfg_.battery_kwh * 100.0, 0.0, 100.0);
    if (!cfg_.speed_signal.empty()) written_ = e_.set(cfg_.speed_signal, Json(std::round(speed_ * 100) / 100), "vehicle");
    if (!cfg_.rpm_signal.empty()) {
        double rpm;
        if (g == 'P' || g == 'N') rpm = 800 + accel * 4800;
        else rpm = std::min(6500.0, 800 + std::fmod(speed_, 35.0) / 35.0 * 2600 + accel * 900);
        e_.set(cfg_.rpm_signal, Json(std::round(rpm)), "vehicle");
    }
    if (!cfg_.odometer_signal.empty()) odo_w_ = e_.set(cfg_.odometer_signal, Json(std::round(odo_ * 10) / 10), "vehicle");
    if (!cfg_.soc_signal.empty()) soc_w_ = e_.set(cfg_.soc_signal, Json(std::round(soc_ * 10) / 10), "vehicle");
}

}  // namespace hmisim
