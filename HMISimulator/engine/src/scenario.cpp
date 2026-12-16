#include "hmisim/scenario.hpp"

#include <algorithm>
#include <cmath>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <thread>

namespace hmisim {

using namespace std::chrono_literals;

namespace {
struct StepFailed : std::runtime_error { using std::runtime_error::runtime_error; };
struct Aborted : std::runtime_error { using std::runtime_error::runtime_error; };
struct ScenarioError : std::runtime_error { using std::runtime_error::runtime_error; };

double unix_now() {
    return std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
}

std::string fmt(double v) {
    char b[32];
    std::snprintf(b, sizeof b, "%g", v);
    return b;
}

std::string time_str(double unix_s, const char* f = "%Y-%m-%d %H:%M:%S") {
    std::time_t t = static_cast<std::time_t>(unix_s);
    std::tm tm{};
#ifdef _WIN32
    localtime_s(&tm, &t);
#else
    localtime_r(&t, &tm);
#endif
    char b[64];
    std::strftime(b, sizeof b, f, &tm);
    return b;
}

std::string xml_esc(const std::string& s) {
    std::string o;
    for (char c : s) {
        switch (c) {
            case '&': o += "&amp;"; break;
            case '<': o += "&lt;"; break;
            case '>': o += "&gt;"; break;
            case '"': o += "&quot;"; break;
            case '\'': o += "&apos;"; break;
            default: o += c;
        }
    }
    return o;
}
}  // namespace

// ------------------------------------------------------------------ results
Json TestResult::to_json() const {
    Json j = Json::object();
    j["name"] = name;
    j["description"] = description;
    j["status"] = status;
    j["duration"] = duration;
    j["message"] = message;
    Json l = Json::array();
    for (auto& s : log) {
        Json e = Json::object();
        e["t"] = s.t;
        e["text"] = s.text;
        e["ok"] = s.ok < 0 ? Json() : Json(s.ok == 1);
        l.push_back(e);
    }
    j["log"] = l;
    return j;
}

int SuiteResult::passed() const { int n = 0; for (auto& t : tests) n += t.status == "passed"; return n; }
int SuiteResult::failed() const { int n = 0; for (auto& t : tests) n += t.status == "failed"; return n; }
int SuiteResult::errors() const { int n = 0; for (auto& t : tests) n += t.status == "error"; return n; }
int SuiteResult::skipped() const { int n = 0; for (auto& t : tests) n += t.status == "skipped"; return n; }
bool SuiteResult::ok() const { return !tests.empty() && failed() == 0 && errors() == 0; }

Json SuiteResult::to_json() const {
    Json j = Json::object();
    j["name"] = name;
    j["file"] = file;
    j["target"] = target;
    j["started"] = started;
    j["duration"] = duration;
    j["passed"] = passed();
    j["failed"] = failed();
    j["errors"] = errors();
    j["skipped"] = skipped();
    Json t = Json::array();
    for (auto& x : tests) t.push_back(x.to_json());
    j["tests"] = t;
    return j;
}

Scenario Scenario::from_json(const Json& j, const std::string& path) {
    if (!j.is_object()) throw ScenarioError("a scenario must be a JSON object");
    Scenario s;
    s.path = path;
    s.name = j.str("name", path.empty() ? "scenario" : std::filesystem::path(path).stem().string());
    s.description = j.str("description");
    if (j["setup"].is_array()) s.setup = j["setup"];
    if (j["teardown"].is_array()) s.teardown = j["teardown"];
    if (j["tests"].is_array()) {
        int i = 0;
        for (auto& t : j["tests"].as_array()) {
            ++i;
            if (!t.is_object() || !t["steps"].is_array()) throw ScenarioError("test #" + std::to_string(i) + " needs a 'steps' array");
            Json c = t;
            if (c.str("name").empty()) c["name"] = "test_" + std::to_string(i);
            s.tests.push_back(c);
        }
    } else if (j["steps"].is_array()) {
        Json c = Json::object();
        c["name"] = s.name;
        c["steps"] = j["steps"];
        s.tests.push_back(c);
    }
    if (s.tests.empty()) throw ScenarioError("scenario has no tests");
    return s;
}

Scenario Scenario::load(const std::string& path) { return from_json(Json::parse_file(path), path); }

bool compare_values(double a, const std::string& op, const std::vector<double>& ex, double tol) {
    const double eps = 1e-9;
    if (ex.empty()) throw ScenarioError("expect needs a value");
    double e = ex[0];
    if (op == "==") return std::fabs(a - e) <= tol + eps;
    if (op == "!=") return std::fabs(a - e) > tol + eps;
    if (op == "<") return a < e;
    if (op == "<=") return a <= e + tol;
    if (op == ">") return a > e;
    if (op == ">=") return a >= e - tol;
    if (op == "in") {
        for (double x : ex)
            if (std::fabs(a - x) <= tol + eps) return true;
        return false;
    }
    if (op == "between") {
        if (ex.size() < 2) throw ScenarioError("between needs [low, high]");
        return a >= ex[0] - tol && a <= ex[1] + tol;
    }
    throw ScenarioError("unknown operator '" + op + "' (use == != < <= > >= in between)");
}

void rotate_control(Engine& e, const Control& c, int steps, double interval_s, const std::function<void(double)>& sleep) {
    const Signal& s = e.db().signal(c.signal);
    int dir = steps >= 0 ? 1 : -1;
    int n = std::abs(steps);
    for (int i = 0; i < n; ++i) {
        double v = e.get(s.name) + dir * c.step;
        if (c.wrap) {
            double span = s.phys_max() - s.phys_min() + std::fabs(s.factor);
            if (v > s.phys_max()) v -= span;
            else if (v < s.phys_min()) v += span;
        }
        e.set(s.name, Json(v), "rotary");
        if (i < n - 1) sleep(interval_s);
    }
}

void touch_control(Engine& e, const Control& c, double x, double y, bool pressed) {
    if (!c.x_signal.empty()) e.set(c.x_signal, Json(x), "touch");
    if (!c.y_signal.empty()) e.set(c.y_signal, Json(y), "touch");
    e.set(c.signal, Json(pressed ? c.on_value : c.off_value), "touch");
}

// ------------------------------------------------------------------ runner
void ScenarioRunner::log(const std::string& text, int ok) {
    StepLog s{std::chrono::duration<double>(Clock::now() - t0_).count(), text, ok};
    s.t = std::round(s.t * 1000) / 1000;
    if (cur_) cur_->log.push_back(s);
    if (on_log) on_log(cur_ ? cur_->name : "", s);
}

void ScenarioRunner::sleep(double s) {
    auto end = Clock::now() + std::chrono::microseconds(static_cast<int64_t>(std::max(0.0, s) * 1e6));
    while (Clock::now() < end) {
        if (stop_) throw Aborted("stopped by user");
        std::this_thread::sleep_for(std::min<Clock::duration>(end - Clock::now(), 10ms));
    }
}

bool ScenarioRunner::wait(const std::function<bool()>& check, double timeout) {
    auto end = Clock::now() + std::chrono::microseconds(static_cast<int64_t>(timeout * 1e6));
    while (true) {
        if (check()) return true;
        if (stop_) throw Aborted("stopped by user");
        auto left = std::chrono::duration<double>(end - Clock::now()).count();
        if (left <= 0) return false;
        e_.wait_for(check, std::min(left, 0.05));
    }
}

void ScenarioRunner::steps(const Json& list) {
    if (!list.is_array()) return;
    for (auto& s : list.as_array()) {
        if (stop_) throw Aborted("stopped by user");
        run_step(s);
    }
}

static std::vector<double> expected_values(const Signal& s, const Json& v) {
    std::vector<double> out;
    if (v.is_array())
        for (auto& x : v.as_array()) out.push_back(s.to_physical(x));
    else
        out.push_back(s.to_physical(v));
    return out;
}

void ScenarioRunner::run_step(const Json& step) {
    Json st = step;
    if (st.is_string()) {
        Json o = Json::object();
        o[st.as_string()] = Json();
        st = o;
    }
    if (!st.is_object() || st.size() != 1) throw ScenarioError("a step must be an object with one key: " + step.dump());
    const std::string kind = st.as_object()[0].first;
    const Json& a = st.as_object()[0].second;
    auto sleeper = [this](double s) { sleep(s); };
    auto target = [&](const Json& spec) -> std::pair<std::string, const Control*> {
        if (spec.is_string()) return {spec.as_string(), e_.db().control(spec.as_string())};
        if (spec.contains("control")) {
            const Control* c = e_.db().control(spec.str("control"));
            if (!c) throw ScenarioError("unknown control '" + spec.str("control") + "'");
            return {c->signal, c};
        }
        if (spec.contains("signal")) return {spec.str("signal"), nullptr};
        throw ScenarioError(kind + " needs 'signal' or 'control'");
    };

    if (kind == "set") {
        std::string desc;
        for (auto& [k, v] : a.as_object()) {
            e_.set(k, v, "scenario");
            desc += (desc.empty() ? "" : ", ") + k + "=" + (v.is_string() ? v.as_string() : v.dump());
        }
        log("set " + desc);
    } else if (kind == "press" || kind == "hold" || kind == "release") {
        auto [name, c] = target(a);
        double on = a.is_object() && a.contains("value") ? e_.db().signal(name).to_physical(a["value"]) : (c ? c->on_value : 1);
        double off = a.is_object() && a.contains("release") ? e_.db().signal(name).to_physical(a["release"]) : (c ? c->off_value : 0);
        if (kind == "hold") { e_.set(name, Json(on), "scenario"); log("hold " + name); }
        else if (kind == "release") { e_.set(name, Json(off), "scenario"); log("release " + name); }
        else {
            double d = a.is_object() ? a.num("duration", 0.1) : 0.1;
            e_.set(name, Json(on), "scenario");
            log("press " + name + " for " + fmt(d) + " s");
            sleep(d);
            e_.set(name, Json(off), "scenario");
        }
    } else if (kind == "ramp") {
        std::string sig = a.str("signal");
        const Signal& s = e_.db().signal(sig);
        double from = a.contains("from") ? s.to_physical(a["from"]) : e_.get(sig);
        double to = s.to_physical(a["to"]);
        double dur = a.num("duration", 1.0), step = a.num("step_ms", 50) / 1000.0;
        int n = std::max(1, static_cast<int>(dur / step));
        log("ramp " + sig + " " + fmt(from) + " -> " + fmt(to) + " in " + fmt(dur) + " s");
        for (int i = 1; i <= n; ++i) {
            e_.set(sig, Json(from + (to - from) * i / n), "scenario");
            sleep(step);
        }
    } else if (kind == "rotate") {
        auto [name, c] = target(a);
        Control tmp;
        if (!c) { tmp.name = name; tmp.type = "rotary"; tmp.signal = name; tmp.step = a.num("step", 1); c = &tmp; }
        int n = static_cast<int>(a.integer("steps", 1));
        log("rotate " + c->name + " by " + std::to_string(n) + " detents");
        rotate_control(e_, *c, n, a.num("interval", 0.08), sleeper);
    } else if (kind == "touch" || kind == "swipe") {
        auto [name, c] = target(a);
        if (!c || c->type != "touch") throw ScenarioError(kind + " needs a touch control");
        if (kind == "touch") {
            double x = a.num("x"), y = a.num("y");
            log("touch " + c->name + " at (" + fmt(x) + ", " + fmt(y) + ")");
            touch_control(e_, *c, x, y, true);
            sleep(a.num("duration", 0.1));
            touch_control(e_, *c, x, y, false);
        } else {
            double x0 = a["from"][0].as_number(), y0 = a["from"][1].as_number();
            double x1 = a["to"][0].as_number(), y1 = a["to"][1].as_number();
            double dur = a.num("duration", 0.3);
            int n = std::max(2, static_cast<int>(dur / 0.02));
            log("swipe " + c->name + " (" + fmt(x0) + "," + fmt(y0) + ") -> (" + fmt(x1) + "," + fmt(y1) + ")");
            for (int i = 0; i <= n; ++i) {
                touch_control(e_, *c, x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n, true);
                sleep(dur / n);
            }
            touch_control(e_, *c, x1, y1, false);
        }
    } else if (kind == "wait") {
        double s = a.as_number();
        log("wait " + fmt(s) + " s");
        sleep(s);
    } else if (kind == "wait_until" || kind == "expect" || kind == "expect_stable") {
        std::string sig = a.str("signal");
        const Signal& s = e_.db().signal(sig);
        std::string op = a.str("op", "==");
        auto ex = expected_values(s, a["value"]);
        double tol = a.num("tolerance", 0);
        auto check = [&] { return compare_values(e_.get(sig), op, ex, tol); };
        compare_values(0, op, ex, tol);   // validates the operator up front
        std::string desc = sig + " " + op + " " + (a["value"].is_string() ? a["value"].as_string() : a["value"].dump());
        if (kind == "expect_stable") {
            double dur = a.num("duration", 1.0);
            auto end = Clock::now() + std::chrono::microseconds(static_cast<int64_t>(dur * 1e6));
            while (Clock::now() < end) {
                if (!check()) {
                    std::string m = "expect " + desc + " stable for " + fmt(dur) + " s -> became " + e_.label(sig);
                    log(m, 0);
                    throw StepFailed(m);
                }
                sleep(0.01);
            }
            log("expect " + desc + " stable for " + fmt(dur) + " s", 1);
        } else {
            double within = kind == "wait_until" ? a.num("timeout", 5.0) : a.num("within", 0.0);
            bool ok = within > 0 ? wait(check, within) : check();
            std::string m = std::string(kind == "wait_until" ? "wait until " : "expect ") + desc +
                            (within > 0 ? " within " + fmt(within) + " s" : "") + " -> actual " + e_.label(sig);
            log(m, ok ? 1 : 0);
            if (!ok) throw StepFailed(m);
        }
    } else if (kind == "expect_timeout") {
        std::string pdu = a.str("pdu");
        e_.db().pdu(pdu);
        bool want = a.boolean("state", true);
        double within = a.num("within", 0);
        auto check = [&] { return e_.status(pdu).timed_out == want; };
        bool ok = within > 0 ? wait(check, within) : check();
        std::string m = "expect " + pdu + " timeout=" + (want ? "true" : "false") + (within > 0 ? " within " + fmt(within) + " s" : "");
        log(m, ok ? 1 : 0);
        if (!ok) throw StepFailed(m);
    } else if (kind == "pause_pdu" || kind == "resume_pdu") {
        std::string p = a.is_string() ? a.as_string() : a.str("pdu");
        e_.pause_pdu(p, kind == "pause_pdu");
        log((kind == "pause_pdu" ? "pause " : "resume ") + p);
    } else if (kind == "send") {
        std::string p = a.is_string() ? a.as_string() : a.str("pdu");
        e_.send_pdu(p);
        log("send " + p);
    } else if (kind == "log") {
        log(a.is_string() ? a.as_string() : a.dump());
    } else if (kind == "repeat") {
        int n = static_cast<int>(a.integer("count", 1));
        for (int i = 0; i < n; ++i) {
            log("repeat " + std::to_string(i + 1) + "/" + std::to_string(n));
            steps(a["steps"]);
        }
    } else {
        throw ScenarioError("unknown step '" + kind + "'");
    }
}

SuiteResult ScenarioRunner::run(const Scenario& sc, const std::vector<std::string>& only) {
    SuiteResult suite;
    suite.name = sc.name;
    suite.file = sc.path;
    suite.started = unix_now();
    for (auto* t : e_.transports()) suite.target += (suite.target.empty() ? "" : ", ") + t->describe();
    t0_ = Clock::now();
    for (auto& spec : sc.tests) {
        std::string name = spec.str("name");
        if (!only.empty() && std::find(only.begin(), only.end(), name) == only.end()) continue;
        TestResult r;
        r.name = name;
        r.description = spec.str("description");
        cur_ = &r;
        auto t0 = Clock::now();
        try {
            if (stop_) throw Aborted("stopped by user");
            steps(sc.setup);
            steps(spec["steps"]);
            r.status = "passed";
        } catch (const StepFailed& e) {
            r.status = "failed";
            r.message = e.what();
        } catch (const Aborted& e) {
            r.status = "skipped";
            r.message = e.what();
        } catch (const std::exception& e) {
            r.status = "error";
            r.message = e.what();
            log(r.message, 0);
        }
        try {
            if (!stop_) steps(sc.teardown);
        } catch (const std::exception& e) {
            if (r.status == "passed") { r.status = "error"; r.message = std::string("teardown: ") + e.what(); }
        }
        r.duration = std::round(std::chrono::duration<double>(Clock::now() - t0).count() * 1000) / 1000;
        cur_ = nullptr;
        suite.tests.push_back(r);
        if (on_test) on_test(suite.tests.back());
    }
    suite.duration = std::round(std::chrono::duration<double>(Clock::now() - t0_).count() * 1000) / 1000;
    return suite;
}

// ------------------------------------------------------------------ reports
std::string report_junit(const std::vector<SuiteResult>& suites) {
    std::ostringstream o;
    o << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<testsuites>\n";
    for (auto& s : suites) {
        o << "  <testsuite name=\"" << xml_esc(s.name) << "\" tests=\"" << s.tests.size() << "\" failures=\"" << s.failed()
          << "\" errors=\"" << s.errors() << "\" skipped=\"" << s.skipped() << "\" time=\"" << s.duration
          << "\" timestamp=\"" << time_str(s.started, "%Y-%m-%dT%H:%M:%S") << "\">\n";
        for (auto& t : s.tests) {
            o << "    <testcase classname=\"" << xml_esc(s.name) << "\" name=\"" << xml_esc(t.name) << "\" time=\"" << t.duration << "\">\n";
            if (t.status == "failed") o << "      <failure message=\"" << xml_esc(t.message) << "\">" << xml_esc(t.message) << "</failure>\n";
            else if (t.status == "error") o << "      <error message=\"" << xml_esc(t.message) << "\">" << xml_esc(t.message) << "</error>\n";
            else if (t.status == "skipped") o << "      <skipped message=\"" << xml_esc(t.message) << "\"/>\n";
            o << "      <system-out>";
            for (auto& l : t.log) {
                char b[32];
                std::snprintf(b, sizeof b, "[%8.3f] ", l.t);
                o << b << (l.ok == 1 ? "PASS " : l.ok == 0 ? "FAIL " : "     ") << xml_esc(l.text) << "\n";
            }
            o << "</system-out>\n    </testcase>\n";
        }
        o << "  </testsuite>\n";
    }
    o << "</testsuites>\n";
    return o.str();
}

std::string report_json(const std::vector<SuiteResult>& suites) {
    Json a = Json::array();
    for (auto& s : suites) a.push_back(s.to_json());
    return a.dump(2);
}

std::string report_html(const std::vector<SuiteResult>& suites, const std::string& title) {
    int total = 0, passed = 0;
    for (auto& s : suites) { total += static_cast<int>(s.tests.size()); passed += s.passed(); }
    auto color = [](const std::string& st) {
        if (st == "passed") return "#3fae6a";
        if (st == "failed") return "#e0544e";
        if (st == "error") return "#e3a33b";
        return "#8d8d95";
    };
    std::ostringstream o;
    o << "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>" << xml_esc(title) << "</title><style>"
      << "body{background:#0d0d0f;color:#e6e6e6;font-family:'Segoe UI',Inter,Roboto,sans-serif;margin:32px}"
      << "h1{color:#d4af37;letter-spacing:2px}h2{color:#f3d27a;border-bottom:1px solid #333;padding-bottom:4px}"
      << ".meta{color:#8d8d95;font-size:12px}.badge{color:#111;font-weight:700;border-radius:4px;padding:2px 8px;font-size:12px}"
      << "details{background:#17171b;border:1px solid #2a2a30;border-radius:6px;margin:8px 0;padding:8px 12px}"
      << "summary{cursor:pointer;font-weight:600}table{border-collapse:collapse;width:100%;margin-top:8px;font-size:13px}"
      << "td,th{border-bottom:1px solid #26262b;padding:3px 8px;text-align:left}th{color:#d4af37}"
      << "tr.ok td:nth-child(2){color:#3fae6a}tr.nok td{color:#e0544e}.msg{color:#e0544e}"
      << ".kpi{display:inline-block;background:#17171b;border:1px solid #2a2a30;border-radius:8px;padding:12px 20px;margin-right:12px}"
      << ".kpi b{font-size:24px;display:block}</style></head><body><h1>" << xml_esc(title) << "</h1>"
      << "<div><span class=kpi><b>" << total << "</b>tests</span><span class=kpi><b style=\"color:#3fae6a\">" << passed
      << "</b>passed</span><span class=kpi><b style=\"color:#e0544e\">" << total - passed << "</b>not passed</span></div>";
    for (auto& s : suites) {
        o << "<h2>" << xml_esc(s.name) << "</h2><p class=meta>" << xml_esc(s.file) << " &middot; target: " << xml_esc(s.target)
          << " &middot; " << time_str(s.started) << " &middot; " << s.duration << " s</p>";
        for (auto& t : s.tests) {
            o << "<details" << (t.status != "passed" ? " open" : "") << "><summary><span class=badge style=\"background:"
              << color(t.status) << "\">";
            std::string up = t.status;
            for (auto& c : up) c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
            o << up << "</span> " << xml_esc(t.name) << " <span class=meta>" << t.duration << " s</span></summary>";
            if (!t.description.empty()) o << "<p class=meta>" << xml_esc(t.description) << "</p>";
            if (!t.message.empty()) o << "<p class=msg>" << xml_esc(t.message) << "</p>";
            o << "<table><tr><th>t [s]</th><th></th><th>step</th></tr>";
            for (auto& l : t.log)
                o << "<tr class=\"" << (l.ok == 1 ? "ok" : l.ok == 0 ? "nok" : "") << "\"><td>" << l.t << "</td><td>"
                  << (l.ok == 1 ? "&#10004;" : l.ok == 0 ? "&#10008;" : "") << "</td><td>" << xml_esc(l.text) << "</td></tr>";
            o << "</table></details>";
        }
    }
    o << "</body></html>\n";
    return o.str();
}

std::vector<std::string> write_reports(const std::vector<SuiteResult>& suites, const std::string& dir, const std::string& stem) {
    std::filesystem::create_directories(dir);
    std::vector<std::string> out;
    auto write = [&](const std::string& ext, const std::string& body) {
        std::string p = (std::filesystem::path(dir) / (stem + "." + ext)).string();
        std::ofstream f(p, std::ios::binary);
        f << body;
        out.push_back(p);
    };
    write("xml", report_junit(suites));
    write("html", report_html(suites));
    write("json", report_json(suites));
    return out;
}

// ------------------------------------------------------------------ record / replay
Recorder::Recorder(Engine& e, const std::string& path) : e_(e) {
    f_ = std::fopen(path.c_str(), "wb");
    if (!f_) throw std::runtime_error("cannot write " + path);
    listener_ = e_.add_frame_listener([this](const FrameEvent& ev) {
        Json j = Json::object();
        j["t"] = std::round(ev.ts * 1e6) / 1e6;
        j["dir"] = ev.direction;
        j["pdu"] = ev.pdu;
        j["id"] = ev.pdu_id;
        j["transport"] = ev.transport;
        if (!ev.data.empty()) j["data"] = to_hex(ev.data);
        if (ev.data.empty() && !ev.values.empty()) {
            Json v = Json::object();
            for (auto& [k, x] : ev.values) v[k] = x;
            j["values"] = v;
        }
        std::string line = j.dump() + "\n";
        std::lock_guard<std::mutex> l(mu_);
        if (f_) {
            std::fwrite(line.data(), 1, line.size(), f_);
            ++count_;
        }
    });
}

Recorder::~Recorder() { close(); }

void Recorder::close() {
    if (listener_) e_.remove_listener(listener_);
    listener_ = 0;
    std::lock_guard<std::mutex> l(mu_);
    if (f_) std::fclose(f_);
    f_ = nullptr;
}

size_t replay_file(Engine& e, const std::string& path, double speed, const std::string& direction, const std::atomic<bool>* stop) {
    std::ifstream f(path);
    if (!f) throw std::runtime_error("cannot open " + path);
    std::vector<Json> frames;
    std::string line;
    while (std::getline(f, line)) {
        if (line.find_first_not_of(" \t\r") == std::string::npos) continue;
        Json j = Json::parse(line);
        if (!direction.empty() && j.str("dir") != direction) continue;
        frames.push_back(j);
    }
    if (speed <= 0) speed = 1;
    e.set_source_label("replay");
    auto start = Clock::now();
    double t_first = frames.empty() ? 0 : frames.front().num("t");
    size_t n = 0;
    for (auto& j : frames) {
        if (stop && *stop) break;
        auto at = start + std::chrono::microseconds(static_cast<int64_t>((j.num("t") - t_first) / speed * 1e6));
        std::this_thread::sleep_until(at);
        if (j.contains("data")) {
            e.send_raw(static_cast<uint32_t>(j.integer("id")), from_hex(j.str("data")));
        } else if (j["values"].is_object()) {
            e.set_many(j["values"], "replay");
        }
        ++n;
    }
    e.set_source_label("simulated");
    return n;
}

}  // namespace hmisim
