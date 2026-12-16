// Minimal JSON value, parser and writer (RFC 8259). Own implementation, standard library only.
#pragma once

#include <cstdint>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace hmisim {

class JsonError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class Json {
public:
    enum class Type { Null, Bool, Number, String, Array, Object };
    using Array = std::vector<Json>;
    using Object = std::vector<std::pair<std::string, Json>>;  // keeps insertion order

    Json() = default;
    Json(std::nullptr_t) {}
    Json(bool b) : type_(Type::Bool), b_(b) {}
    Json(int v) : type_(Type::Number), n_(v) {}
    Json(unsigned v) : type_(Type::Number), n_(v) {}
    Json(long v) : type_(Type::Number), n_(static_cast<double>(v)) {}
    Json(long long v) : type_(Type::Number), n_(static_cast<double>(v)) {}
    Json(unsigned long v) : type_(Type::Number), n_(static_cast<double>(v)) {}
    Json(unsigned long long v) : type_(Type::Number), n_(static_cast<double>(v)) {}
    Json(double v) : type_(Type::Number), n_(v) {}
    Json(const char* s) : type_(Type::String), s_(std::make_shared<std::string>(s)) {}
    Json(std::string s) : type_(Type::String), s_(std::make_shared<std::string>(std::move(s))) {}
    Json(Array a) : type_(Type::Array), a_(std::make_shared<Array>(std::move(a))) {}
    Json(Object o) : type_(Type::Object), o_(std::make_shared<Object>(std::move(o))) {}

    static Json array() { return Json(Array{}); }
    static Json object() { return Json(Object{}); }
    static Json parse(const std::string& text);
    static Json parse_file(const std::string& path);

    Type type() const { return type_; }
    bool is_null() const { return type_ == Type::Null; }
    bool is_bool() const { return type_ == Type::Bool; }
    bool is_number() const { return type_ == Type::Number; }
    bool is_string() const { return type_ == Type::String; }
    bool is_array() const { return type_ == Type::Array; }
    bool is_object() const { return type_ == Type::Object; }

    bool as_bool() const;
    double as_number() const;
    int64_t as_int() const;          // accepts numbers and "0x.." / "0b.." / decimal strings
    const std::string& as_string() const;
    const Array& as_array() const;
    Array& as_array();
    const Object& as_object() const;
    Object& as_object();

    // object access
    bool contains(const std::string& key) const;
    const Json& operator[](const std::string& key) const;   // returns null Json when missing
    Json& operator[](const std::string& key);               // inserts when missing (object only)
    const Json& operator[](size_t i) const;
    const Json& operator[](int i) const { return (*this)[static_cast<size_t>(i)]; }
    const Json& operator[](int i) { return static_cast<const Json&>(*this)[static_cast<size_t>(i)]; }
    size_t size() const;

    // typed getters with defaults
    std::string str(const std::string& key, const std::string& def = "") const;
    double num(const std::string& key, double def = 0.0) const;
    int64_t integer(const std::string& key, int64_t def = 0) const;
    bool boolean(const std::string& key, bool def = false) const;

    void push_back(Json v);

    std::string dump(int indent = -1) const;

private:
    void dump_to(std::string& out, int indent, int level) const;
    void make_unique();

    Type type_ = Type::Null;
    bool b_ = false;
    double n_ = 0.0;
    std::shared_ptr<std::string> s_;
    std::shared_ptr<Array> a_;
    std::shared_ptr<Object> o_;
};

std::string json_escape(const std::string& s);

}  // namespace hmisim
