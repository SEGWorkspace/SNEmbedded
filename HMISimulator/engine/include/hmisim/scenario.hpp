// Scenario (test script) runner with JUnit XML, HTML and JSON reports.
//
// A scenario is a JSON file:
//   { "name": "Steering wheel volume",
//     "setup":    [ {"set": {"Ignition": "ON"}}, {"wait": 0.3} ],
//     "tests": [ { "name": "Volume up", "steps": [
//         {"press": {"signal": "SWC_VolumeUp", "duration": 0.1}},
//         {"expect": {"signal": "TGT_Volume", "op": ">", "value": 10, "within": 1.0}} ] } ],
//     "teardown": [ {"set": {"Ignition": "OFF"}} ] }
//
// Steps: set, press, hold, release, ramp, rotate, touch, swipe, wait, wait_until, expect,
//        expect_stable, expect_timeout, pause_pdu, resume_pdu, send, log, repeat.
// See docs/SCENARIOS.md for every argument.
#pragma once

#include <atomic>
#include <cstdio>
#include <mutex>
#include <functional>
#include <string>
#include <vector>

#include "hmisim/engine.hpp"
#include "hmisim/json.hpp"

namespace hmisim {

struct StepLog {
    double t = 0;
    std::string text;
    int ok = -1;           // -1 info, 0 fail, 1 pass
};

struct TestResult {
    std::string name, description;
    std::string status = "pending";   // passed failed error skipped
    double duration = 0;
    std::string message;
    std::vector<StepLog> log;
    Json to_json() const;
};

struct SuiteResult {
    std::string name, file, target;
    double started = 0;      // unix time
    double duration = 0;
    std::vector<TestResult> tests;
    int passed() const;
    int failed() const;
    int errors() const;
    int skipped() const;
    bool ok() const;
    Json to_json() const;
};

struct Scenario {
    std::string name, description, path;
    Json setup = Json::array(), teardown = Json::array();
    std::vector<Json> tests;
    static Scenario load(const std::string& path);
    static Scenario from_json(const Json& j, const std::string& path = "");
};

class ScenarioRunner {
public:
    explicit ScenarioRunner(Engine& e) : e_(e) {}
    std::function<void(const std::string& test, const StepLog&)> on_log;
    std::function<void(const TestResult&)> on_test;
    void stop() { stop_ = true; }
    SuiteResult run(const Scenario& s, const std::vector<std::string>& only = {});
    void run_step(const Json& step);

private:
    void steps(const Json& list);
    void log(const std::string& text, int ok = -1);
    void sleep(double s);
    bool wait(const std::function<bool()>& check, double timeout);
    Engine& e_;
    std::atomic<bool> stop_{false};
    TestResult* cur_ = nullptr;
    Clock::time_point t0_;
};

bool compare_values(double actual, const std::string& op, const std::vector<double>& expected, double tol);

// control helpers, shared with the control API
void rotate_control(Engine& e, const Control& c, int steps, double interval_s, const std::function<void(double)>& sleep);
void touch_control(Engine& e, const Control& c, double x, double y, bool pressed);

std::string report_junit(const std::vector<SuiteResult>& suites);
std::string report_html(const std::vector<SuiteResult>& suites, const std::string& title = "HMI HIL Test Report");
std::string report_json(const std::vector<SuiteResult>& suites);
// writes <stem>.xml/.html/.json into dir; returns the paths
std::vector<std::string> write_reports(const std::vector<SuiteResult>& suites, const std::string& dir,
                                       const std::string& stem = "hmi_report");

// ---- recording / replay (JSON lines: {"t":0.123,"dir":"tx","pdu":"X","id":256,"data":"01 02"})
class Recorder {
public:
    Recorder(Engine& e, const std::string& path);
    ~Recorder();
    void close();
    size_t count() const { return count_; }

private:
    Engine& e_;
    int listener_ = 0;
    std::FILE* f_ = nullptr;
    std::mutex mu_;
    size_t count_ = 0;
};

// Replays the frames with direction filter ("tx", "rx" or "" for all) at original timing * speed.
size_t replay_file(Engine& e, const std::string& path, double speed = 1.0, const std::string& direction = "tx",
                   const std::atomic<bool>* stop = nullptr);

}  // namespace hmisim
