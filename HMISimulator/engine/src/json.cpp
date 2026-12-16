#include "hmisim/json.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>

namespace hmisim {

namespace {

const Json kNull;

class Parser {
public:
    explicit Parser(const std::string& t) : s_(t) {}

    Json parse() {
        ws();
        Json v = value();
        ws();
        if (p_ != s_.size()) fail("unexpected trailing characters");
        return v;
    }

private:
    [[noreturn]] void fail(const std::string& what) {
        size_t line = 1, col = 1;
        for (size_t i = 0; i < p_ && i < s_.size(); ++i) {
            if (s_[i] == '\n') { ++line; col = 1; } else { ++col; }
        }
        throw JsonError("JSON error at line " + std::to_string(line) + ", column " + std::to_string(col) + ": " + what);
    }

    void ws() {
        while (p_ < s_.size()) {
            char c = s_[p_];
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') { ++p_; continue; }
            // comments are accepted in config files: // line and /* block */
            if (c == '/' && p_ + 1 < s_.size() && s_[p_ + 1] == '/') {
                while (p_ < s_.size() && s_[p_] != '\n') ++p_;
                continue;
            }
            if (c == '/' && p_ + 1 < s_.size() && s_[p_ + 1] == '*') {
                size_t e = s_.find("*/", p_ + 2);
                if (e == std::string::npos) fail("unterminated comment");
                p_ = e + 2;
                continue;
            }
            break;
        }
    }

    Json value() {
        if (p_ >= s_.size()) fail("unexpected end of input");
        char c = s_[p_];
        if (c == '{') return object();
        if (c == '[') return array();
        if (c == '"') return Json(string());
        if (c == 't' && s_.compare(p_, 4, "true") == 0) { p_ += 4; return Json(true); }
        if (c == 'f' && s_.compare(p_, 5, "false") == 0) { p_ += 5; return Json(false); }
        if (c == 'n' && s_.compare(p_, 4, "null") == 0) { p_ += 4; return Json(); }
        if (c == '-' || (c >= '0' && c <= '9')) return number();
        fail(std::string("unexpected character '") + c + "'");
    }

    Json object() {
        ++p_;
        Json::Object o;
        ws();
        if (p_ < s_.size() && s_[p_] == '}') { ++p_; return Json(std::move(o)); }
        while (true) {
            ws();
            if (p_ >= s_.size() || s_[p_] != '"') fail("expected object key");
            std::string k = string();
            ws();
            if (p_ >= s_.size() || s_[p_] != ':') fail("expected ':'");
            ++p_;
            ws();
            o.emplace_back(std::move(k), value());
            ws();
            if (p_ < s_.size() && s_[p_] == ',') {
                ++p_;
                ws();
                if (p_ < s_.size() && s_[p_] == '}') { ++p_; break; }  // tolerate trailing comma
                continue;
            }
            if (p_ < s_.size() && s_[p_] == '}') { ++p_; break; }
            fail("expected ',' or '}'");
        }
        return Json(std::move(o));
    }

    Json array() {
        ++p_;
        Json::Array a;
        ws();
        if (p_ < s_.size() && s_[p_] == ']') { ++p_; return Json(std::move(a)); }
        while (true) {
            ws();
            a.push_back(value());
            ws();
            if (p_ < s_.size() && s_[p_] == ',') {
                ++p_;
                ws();
                if (p_ < s_.size() && s_[p_] == ']') { ++p_; break; }
                continue;
            }
            if (p_ < s_.size() && s_[p_] == ']') { ++p_; break; }
            fail("expected ',' or ']'");
        }
        return Json(std::move(a));
    }

    static void utf8(std::string& out, uint32_t cp) {
        if (cp < 0x80) out += static_cast<char>(cp);
        else if (cp < 0x800) { out += static_cast<char>(0xC0 | (cp >> 6)); out += static_cast<char>(0x80 | (cp & 0x3F)); }
        else if (cp < 0x10000) {
            out += static_cast<char>(0xE0 | (cp >> 12));
            out += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
            out += static_cast<char>(0x80 | (cp & 0x3F));
        } else {
            out += static_cast<char>(0xF0 | (cp >> 18));
            out += static_cast<char>(0x80 | ((cp >> 12) & 0x3F));
            out += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
            out += static_cast<char>(0x80 | (cp & 0x3F));
        }
    }

    uint32_t hex4() {
        if (p_ + 4 > s_.size()) fail("bad \\u escape");
        uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            char c = s_[p_++];
            v <<= 4;
            if (c >= '0' && c <= '9') v |= c - '0';
            else if (c >= 'a' && c <= 'f') v |= c - 'a' + 10;
            else if (c >= 'A' && c <= 'F') v |= c - 'A' + 10;
            else fail("bad hex digit");
        }
        return v;
    }

    std::string string() {
        ++p_;
        std::string out;
        while (true) {
            if (p_ >= s_.size()) fail("unterminated string");
            char c = s_[p_++];
            if (c == '"') break;
            if (c != '\\') { out += c; continue; }
            if (p_ >= s_.size()) fail("bad escape");
            char e = s_[p_++];
            switch (e) {
                case '"': out += '"'; break;
                case '\\': out += '\\'; break;
                case '/': out += '/'; break;
                case 'b': out += '\b'; break;
                case 'f': out += '\f'; break;
                case 'n': out += '\n'; break;
                case 'r': out += '\r'; break;
                case 't': out += '\t'; break;
                case 'u': {
                    uint32_t cp = hex4();
                    if (cp >= 0xD800 && cp <= 0xDBFF && p_ + 6 <= s_.size() && s_[p_] == '\\' && s_[p_ + 1] == 'u') {
                        p_ += 2;
                        uint32_t lo = hex4();
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    }
                    utf8(out, cp);
                    break;
                }
                default: fail("bad escape");
            }
        }
        return out;
    }

    Json number() {
        size_t start = p_;
        if (s_[p_] == '-') ++p_;
        while (p_ < s_.size() && (isdigit(static_cast<unsigned char>(s_[p_])) || s_[p_] == '.' || s_[p_] == 'e' ||
                                  s_[p_] == 'E' || s_[p_] == '+' || s_[p_] == '-'))
            ++p_;
        std::string t = s_.substr(start, p_ - start);
        char* end = nullptr;
        double v = std::strtod(t.c_str(), &end);
        if (!end || *end) fail("bad number '" + t + "'");
        return Json(v);
    }

    const std::string& s_;
    size_t p_ = 0;
};

}  // namespace

Json Json::parse(const std::string& text) { return Parser(text).parse(); }

Json Json::parse_file(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) throw JsonError("cannot open " + path);
    std::stringstream ss;
    ss << f.rdbuf();
    try {
        return parse(ss.str());
    } catch (const JsonError& e) {
        throw JsonError(path + ": " + e.what());
    }
}

bool Json::as_bool() const {
    if (type_ == Type::Bool) return b_;
    if (type_ == Type::Number) return n_ != 0;
    if (type_ == Type::String) return *s_ == "true" || *s_ == "1" || *s_ == "on" || *s_ == "yes";
    return false;
}

double Json::as_number() const {
    if (type_ == Type::Number) return n_;
    if (type_ == Type::Bool) return b_ ? 1.0 : 0.0;
    if (type_ == Type::String) {
        const std::string& s = *s_;
        if (s.size() > 2 && s[0] == '0' && (s[1] == 'x' || s[1] == 'X'))
            return static_cast<double>(std::strtoull(s.c_str() + 2, nullptr, 16));
        if (s.size() > 2 && s[0] == '0' && (s[1] == 'b' || s[1] == 'B'))
            return static_cast<double>(std::strtoull(s.c_str() + 2, nullptr, 2));
        char* end = nullptr;
        double v = std::strtod(s.c_str(), &end);
        if (end && *end == 0 && !s.empty()) return v;
        throw JsonError("'" + s + "' is not a number");
    }
    throw JsonError("value is not a number");
}

int64_t Json::as_int() const { return static_cast<int64_t>(std::llround(as_number())); }

const std::string& Json::as_string() const {
    if (type_ != Type::String) throw JsonError("value is not a string");
    return *s_;
}

const Json::Array& Json::as_array() const {
    if (type_ != Type::Array) throw JsonError("value is not an array");
    return *a_;
}
Json::Array& Json::as_array() {
    if (type_ != Type::Array) throw JsonError("value is not an array");
    make_unique();
    return *a_;
}
const Json::Object& Json::as_object() const {
    if (type_ != Type::Object) throw JsonError("value is not an object");
    return *o_;
}
Json::Object& Json::as_object() {
    if (type_ != Type::Object) throw JsonError("value is not an object");
    make_unique();
    return *o_;
}

void Json::make_unique() {
    if (a_ && a_.use_count() > 1) a_ = std::make_shared<Array>(*a_);
    if (o_ && o_.use_count() > 1) o_ = std::make_shared<Object>(*o_);
    if (s_ && s_.use_count() > 1) s_ = std::make_shared<std::string>(*s_);
}

bool Json::contains(const std::string& key) const {
    if (type_ != Type::Object) return false;
    for (auto& kv : *o_)
        if (kv.first == key) return true;
    return false;
}

const Json& Json::operator[](const std::string& key) const {
    if (type_ != Type::Object) return kNull;
    for (auto& kv : *o_)
        if (kv.first == key) return kv.second;
    return kNull;
}

Json& Json::operator[](const std::string& key) {
    if (type_ == Type::Null) { type_ = Type::Object; o_ = std::make_shared<Object>(); }
    auto& o = as_object();
    for (auto& kv : o)
        if (kv.first == key) return kv.second;
    o.emplace_back(key, Json());
    return o.back().second;
}

const Json& Json::operator[](size_t i) const {
    if (type_ != Type::Array || i >= a_->size()) return kNull;
    return (*a_)[i];
}

size_t Json::size() const {
    if (type_ == Type::Array) return a_->size();
    if (type_ == Type::Object) return o_->size();
    return 0;
}

std::string Json::str(const std::string& key, const std::string& def) const {
    const Json& v = (*this)[key];
    if (v.is_string()) return v.as_string();
    if (v.is_number()) {
        double d = v.as_number();
        if (std::floor(d) == d && std::fabs(d) < 1e15) return std::to_string(static_cast<long long>(d));
        return std::to_string(d);
    }
    if (v.is_bool()) return v.as_bool() ? "true" : "false";
    return def;
}
double Json::num(const std::string& key, double def) const {
    const Json& v = (*this)[key];
    return v.is_null() ? def : v.as_number();
}
int64_t Json::integer(const std::string& key, int64_t def) const {
    const Json& v = (*this)[key];
    return v.is_null() ? def : v.as_int();
}
bool Json::boolean(const std::string& key, bool def) const {
    const Json& v = (*this)[key];
    return v.is_null() ? def : v.as_bool();
}

void Json::push_back(Json v) {
    if (type_ == Type::Null) { type_ = Type::Array; a_ = std::make_shared<Array>(); }
    as_array().push_back(std::move(v));
}

std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 2);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof buf, "\\u%04x", c);
                    out += buf;
                } else {
                    out += static_cast<char>(c);
                }
        }
    }
    return out;
}

static void fmt_number(std::string& out, double v) {
    if (!std::isfinite(v)) { out += "null"; return; }
    if (std::floor(v) == v && std::fabs(v) < 9.007e15) {
        out += std::to_string(static_cast<long long>(v));
        return;
    }
    char buf[32];
    std::snprintf(buf, sizeof buf, "%.10g", v);
    out += buf;
}

void Json::dump_to(std::string& out, int indent, int level) const {
    auto nl = [&](int lv) {
        if (indent < 0) return;
        out += '\n';
        out.append(static_cast<size_t>(indent * lv), ' ');
    };
    switch (type_) {
        case Type::Null: out += "null"; break;
        case Type::Bool: out += b_ ? "true" : "false"; break;
        case Type::Number: fmt_number(out, n_); break;
        case Type::String: out += '"'; out += json_escape(*s_); out += '"'; break;
        case Type::Array: {
            out += '[';
            bool first = true;
            for (auto& v : *a_) {
                if (!first) out += ',';
                first = false;
                nl(level + 1);
                v.dump_to(out, indent, level + 1);
            }
            if (!a_->empty()) nl(level);
            out += ']';
            break;
        }
        case Type::Object: {
            out += '{';
            bool first = true;
            for (auto& kv : *o_) {
                if (!first) out += ',';
                first = false;
                nl(level + 1);
                out += '"';
                out += json_escape(kv.first);
                out += indent >= 0 ? "\": " : "\":";
                kv.second.dump_to(out, indent, level + 1);
            }
            if (!o_->empty()) nl(level);
            out += '}';
            break;
        }
    }
}

std::string Json::dump(int indent) const {
    std::string out;
    dump_to(out, indent, 0);
    return out;
}

}  // namespace hmisim
