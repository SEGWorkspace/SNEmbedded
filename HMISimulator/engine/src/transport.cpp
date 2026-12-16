#include "hmisim/transport.hpp"

#include <chrono>
#include <cmath>
#include <cstring>
#include <ctime>
#include <random>
#include <algorithm>

namespace hmisim {

using namespace std::chrono_literals;

// ======================================================================= base
void Transport::start(RxCallback on_rx) {
    if (running_) return;
    on_rx_ = std::move(on_rx);
    running_ = true;
    try {
        open();
    } catch (...) {
        running_ = false;
        close();
        throw;
    }
}

void Transport::stop() {
    if (!running_) return;
    running_ = false;
    close();
    for (auto& t : threads_)
        if (t.joinable()) t.join();
    threads_.clear();
}

void Transport::spawn(std::function<void()> fn) { threads_.emplace_back(std::move(fn)); }

TransportStats Transport::stats() const {
    std::lock_guard<std::mutex> l(mu_);
    return stats_;
}

void Transport::error(const std::string& what) {
    std::lock_guard<std::mutex> l(mu_);
    stats_.errors++;
    stats_.last_error = what;
}

void Transport::count_tx(size_t frames, size_t bytes) {
    std::lock_guard<std::mutex> l(mu_);
    stats_.tx_frames += frames;
    stats_.tx_bytes += bytes;
}

Bytes Transport::frame(const Pdu& pdu, const Bytes& payload) {
    if (cfg_.protocol == "soad") return soad_pack(pdu.id, payload);
    if (cfg_.protocol == "someip") {
        if (!pdu.someip_service || !pdu.someip_method) throw ProtocolError("PDU " + pdu.name + " has no SOME/IP service/method");
        SomeIpMessage m;
        m.service = *pdu.someip_service;
        m.method = *pdu.someip_method;
        m.client = cfg_.someip_client_id;
        session_ = static_cast<uint16_t>(session_ % 0xFFFF + 1);
        m.session = session_;
        m.message_type = MT_NOTIFICATION;
        m.payload = payload;
        return m.pack();
    }
    return payload;
}

void Transport::send(const std::vector<std::pair<const Pdu*, Bytes>>& frames) {
    if (frames.empty() || !running_) return;
    try {
        std::vector<Bytes> chunks;
        chunks.reserve(frames.size());
        for (auto& [p, d] : frames) chunks.push_back(frame(*p, d));
        std::vector<Bytes> datagrams;
        if (cfg_.bundle && cfg_.protocol != "raw") {
            Bytes cur;
            for (auto& c : chunks) {      // keep datagrams below the Ethernet MTU (no IP fragmentation)
                if (!cur.empty() && cur.size() + c.size() > 1400) {
                    datagrams.push_back(std::move(cur));
                    cur.clear();
                }
                cur.insert(cur.end(), c.begin(), c.end());
            }
            if (!cur.empty()) datagrams.push_back(std::move(cur));
        } else {
            datagrams = std::move(chunks);
        }
        size_t bytes = 0;
        for (auto& dg : datagrams) {
            send_bytes(dg);
            bytes += dg.size();
        }
        count_tx(frames.size(), bytes);
    } catch (const std::exception& e) {
        error(e.what());
    }
}

void Transport::rx(const RxKey& key, const Bytes& payload, const std::string& from) {
    {
        std::lock_guard<std::mutex> l(mu_);
        stats_.rx_frames++;
        stats_.rx_bytes += payload.size();
    }
    if (on_rx_) {
        try {
            on_rx_(key, payload, from);
        } catch (const std::exception& e) {
            error(std::string("rx handler: ") + e.what());
        }
    }
}

void Transport::deliver(const uint8_t* data, size_t n, const std::string& from, Bytes* buffer) {
    Bytes local;
    Bytes& buf = buffer ? *buffer : local;
    buf.insert(buf.end(), data, data + n);
    try {
        if (cfg_.protocol == "soad") {
            for (auto& [id, pl] : soad_unpack(buf)) {
                RxKey k;
                k.kind = RxKey::Kind::PduId;
                k.pdu_id = id;
                rx(k, pl, from);
            }
        } else if (cfg_.protocol == "someip") {
            for (auto& m : someip_unpack(buf)) {
                if (m.service == SD_SERVICE && m.method == SD_METHOD) continue;   // SD handled on its own socket
                RxKey k;
                k.kind = RxKey::Kind::SomeIp;
                k.service = m.service;
                k.method = m.method;
                rx(k, m.payload, from);
            }
        } else {
            RxKey k;
            k.kind = RxKey::Kind::Raw;
            rx(k, buf, from);
            buf.clear();
        }
    } catch (const ProtocolError& e) {
        error(e.what());
        buf.clear();
    }
    if (!buffer) buf.clear();
}

// ======================================================================= UDP
UdpTransport::UdpTransport(TransportConfig c) : Transport(std::move(c)) {}

std::string UdpTransport::describe() const {
    return "UDP/" + cfg_.protocol + " -> " + (cfg_.remote.empty() ? "-" : cfg_.remote) + ", listen " +
           (cfg_.listen.empty() ? "-" : cfg_.listen) + (cfg_.multicast.empty() ? "" : ", group " + cfg_.multicast);
}

void UdpTransport::open() {
    sock_ = net::Socket::udp();
    sock_.reuse_addr();
    sock_.broadcast(true);
    sock_.recv_buffer(1 << 20);
    auto [host, port] = cfg_.listen.empty() ? std::make_pair(std::string("0.0.0.0"), uint16_t(0)) : parse_endpoint(cfg_.listen);
    if (!cfg_.multicast.empty()) {
        sock_.bind("0.0.0.0", port);    // wildcard so group traffic arrives on Windows and Linux
        sock_.join_multicast(cfg_.multicast, cfg_.interface_ip);
    } else {
        sock_.bind(!cfg_.interface_ip.empty() && host == "0.0.0.0" ? cfg_.interface_ip : host, port);
    }
    port_ = sock_.local_port();
    has_remote_ = !cfg_.remote.empty();
    if (has_remote_) {
        auto [rh, rp] = parse_endpoint(cfg_.remote, "127.0.0.1");
        remote_ = net::make_addr(rh, rp);
        if (net::is_multicast(rh)) {
            sock_.multicast_ttl(cfg_.ttl);
            sock_.multicast_loop(true);
            if (!cfg_.interface_ip.empty()) sock_.multicast_interface(cfg_.interface_ip);
        }
    }
    spawn([this] { rx_loop(); });
    if (cfg_.protocol == "someip" && cfg_.someip_sd) {
        sd_sock_ = net::Socket::udp();
        sd_sock_.reuse_addr();
        sd_sock_.bind("0.0.0.0", static_cast<uint16_t>(cfg_.someip_sd_port));
        try {
            sd_sock_.join_multicast(cfg_.someip_sd_group, cfg_.interface_ip);
        } catch (const std::exception& e) {
            error(e.what());
        }
        sd_sock_.multicast_ttl(cfg_.ttl);
        if (!cfg_.interface_ip.empty()) sd_sock_.multicast_interface(cfg_.interface_ip);
        spawn([this] { sd_rx_loop(); });
        spawn([this] { sd_offer_loop(); });
    }
}

void UdpTransport::close() {
    sock_.close();
    sd_sock_.close();
}

void UdpTransport::send_bytes(const Bytes& data) {
    if (has_remote_ && sock_.send_to(data.data(), data.size(), remote_) < 0) error("sendto: " + net::last_error());
    std::set<std::pair<std::string, uint16_t>> subs;
    {
        std::lock_guard<std::mutex> l(mu_);
        subs = subs_;
    }
    for (auto& [h, p] : subs) {
        sockaddr_in a = net::make_addr(h, p);
        if (has_remote_ && a.sin_addr.s_addr == remote_.sin_addr.s_addr && a.sin_port == remote_.sin_port) continue;
        sock_.send_to(data.data(), data.size(), a);
    }
}

void UdpTransport::rx_loop() {
    std::vector<uint8_t> buf(65536);
    while (running_) {
        if (!sock_.wait_readable(100)) continue;
        sockaddr_in from{};
        int n = sock_.recv_from(buf.data(), buf.size(), &from);
        if (n < 0) {
            if (running_) {
                // Windows reports ICMP port-unreachable of a previous send as WSAECONNRESET: harmless
                std::this_thread::sleep_for(5ms);
            }
            continue;
        }
        deliver(buf.data(), static_cast<size_t>(n), net::addr_host(from) + ":" + std::to_string(net::addr_port(from)));
    }
}

std::string UdpTransport::local_ip() const {
    if (!cfg_.interface_ip.empty()) return cfg_.interface_ip;
    try {
        auto s = net::Socket::udp();
        sockaddr_in a = has_remote_ ? remote_ : net::make_addr("192.0.2.1", 9);
        if (::connect(s.handle(), reinterpret_cast<sockaddr*>(&a), sizeof a) == 0) {
            sockaddr_in l{};
            socklen_t len = sizeof l;
            getsockname(s.handle(), reinterpret_cast<sockaddr*>(&l), &len);
            return net::addr_host(l);
        }
    } catch (...) {
    }
    return "127.0.0.1";
}

Bytes UdpTransport::sd_offer_message() {
    sd_session_ = static_cast<uint16_t>(sd_session_ % 0xFFFF + 1);
    SdEndpoint ep{local_ip(), port_, L4_UDP};
    std::vector<SdEntry> entries;
    for (auto& [svc, inst] : offered) {
        SdEntry e;
        e.type = SD_OFFER;
        e.service = svc;
        e.instance = inst;
        e.ttl = 3;
        e.endpoints.push_back(ep);
        entries.push_back(e);
    }
    return sd_pack(entries, sd_session_);
}

void UdpTransport::sd_offer_loop() {
    auto next = std::chrono::steady_clock::now();
    while (running_) {
        if (std::chrono::steady_clock::now() >= next) {
            if (!offered.empty()) {
                Bytes m = sd_offer_message();
                sd_sock_.send_to(m.data(), m.size(), net::make_addr(cfg_.someip_sd_group, static_cast<uint16_t>(cfg_.someip_sd_port)));
            }
            next += 1s;
        }
        std::this_thread::sleep_for(50ms);
    }
}

void UdpTransport::sd_rx_loop() {
    std::vector<uint8_t> buf(65536);
    while (running_) {
        if (!sd_sock_.wait_readable(100)) continue;
        sockaddr_in from{};
        int n = sd_sock_.recv_from(buf.data(), buf.size(), &from);
        if (n <= 0) continue;
        Bytes b(buf.begin(), buf.begin() + n);
        try {
            for (auto& m : someip_unpack(b))
                if (m.service == SD_SERVICE && m.method == SD_METHOD) on_sd(m, from);
        } catch (const ProtocolError&) {
        }
    }
}

std::set<std::pair<std::string, uint16_t>> UdpTransport::subscribers() const {
    std::lock_guard<std::mutex> l(mu_);
    return subs_;
}

void UdpTransport::on_sd(const SomeIpMessage& m, const sockaddr_in& from) {
    std::vector<SdEntry> entries;
    try {
        entries = sd_unpack(m.payload);
    } catch (const ProtocolError&) {
        return;
    }
    std::set<uint16_t> services;
    for (auto& o : offered) services.insert(o.first);
    std::vector<SdEntry> acks;
    for (auto& e : entries) {
        if (e.type != SD_SUBSCRIBE || !services.count(e.service)) continue;
        std::vector<SdEndpoint> eps = e.endpoints;
        if (eps.empty()) eps.push_back({net::addr_host(from), net::addr_port(from), L4_UDP});
        {
            std::lock_guard<std::mutex> l(mu_);
            for (auto& ep : eps) {
                if (e.ttl == 0) subs_.erase({ep.address, ep.port});
                else subs_.insert({ep.address, ep.port});
            }
        }
        SdEntry ack = e;
        ack.type = SD_SUBSCRIBE_ACK;
        ack.endpoints.clear();
        acks.push_back(ack);
    }
    if (!acks.empty()) {
        sd_session_ = static_cast<uint16_t>(sd_session_ % 0xFFFF + 1);
        Bytes msg = sd_pack(acks, sd_session_);
        sd_sock_.send_to(msg.data(), msg.size(), from);
        if (on_connect) on_connect();
    }
}

// ======================================================================= TCP client
TcpClientTransport::TcpClientTransport(TransportConfig c) : Transport(std::move(c)) {
    auto ep = parse_endpoint(cfg_.remote, "127.0.0.1");
    host_ = ep.first;
    port_ = ep.second;
}

std::string TcpClientTransport::describe() const {
    return "TCP client/" + cfg_.protocol + " -> " + host_ + ":" + std::to_string(port_) + (connected_ ? " (connected)" : " (connecting)");
}

void TcpClientTransport::open() { spawn([this] { loop(); }); }

void TcpClientTransport::close() {
    connected_ = false;
    std::lock_guard<std::mutex> l(send_mu_);
    sock_.shutdown();
}

void TcpClientTransport::loop() {
    auto backoff = 250ms;
    std::vector<char> buf(65536);
    while (running_) {
        try {
            net::Socket s = net::Socket::tcp();
            if (s.connect(host_, port_, 2000)) {
                s.nodelay(true);
                {
                    std::lock_guard<std::mutex> l(send_mu_);
                    sock_ = std::move(s);
                }
                connected_ = true;
                backoff = 250ms;
                if (on_connect) on_connect();
                Bytes pending;
                while (running_) {
                    if (!sock_.wait_readable(100)) continue;
                    int n = sock_.recv(buf.data(), buf.size());
                    if (n <= 0) break;
                    deliver(reinterpret_cast<uint8_t*>(buf.data()), static_cast<size_t>(n), host_ + ":" + std::to_string(port_), &pending);
                }
            }
        } catch (const std::exception& e) {
            error(e.what());
        }
        connected_ = false;
        {
            std::lock_guard<std::mutex> l(send_mu_);
            sock_.close();
        }
        if (!running_) break;
        std::this_thread::sleep_for(backoff);
        backoff = std::min(backoff * 2, std::chrono::milliseconds(2000));
    }
}

void TcpClientTransport::send_bytes(const Bytes& data) {
    std::lock_guard<std::mutex> l(send_mu_);
    if (connected_ && !sock_.send_all(reinterpret_cast<const char*>(data.data()), data.size())) {
        connected_ = false;
        sock_.shutdown();
    }
}

// ======================================================================= TCP server
TcpServerTransport::TcpServerTransport(TransportConfig c) : Transport(std::move(c)) {}

std::string TcpServerTransport::describe() const {
    size_t n;
    {
        std::lock_guard<std::mutex> l(const_cast<std::mutex&>(clients_mu_));
        n = clients_.size();
    }
    return "TCP server/" + cfg_.protocol + " on " + cfg_.listen + " (" + std::to_string(n) + " clients)";
}

bool TcpServerTransport::connected() const {
    std::lock_guard<std::mutex> l(const_cast<std::mutex&>(clients_mu_));
    return !clients_.empty();
}

void TcpServerTransport::open() {
    auto [h, p] = parse_endpoint(cfg_.listen);
    server_ = net::Socket::tcp();
    server_.reuse_addr();
    server_.bind(h, p);
    server_.listen();
    port_ = server_.local_port();
    spawn([this] { accept_loop(); });
}

void TcpServerTransport::close() {
    server_.close();
    std::lock_guard<std::mutex> l(clients_mu_);
    for (auto& c : clients_) c->shutdown();
}

void TcpServerTransport::accept_loop() {
    std::vector<std::thread> workers;
    while (running_) {
        if (!server_.wait_readable(100)) continue;
        sockaddr_in peer{};
        net::Socket c = server_.accept(&peer);
        if (!c.valid()) continue;
        c.nodelay(true);
        auto sp = std::make_shared<net::Socket>(std::move(c));
        {
            std::lock_guard<std::mutex> l(clients_mu_);
            clients_.push_back(sp);
        }
        std::string from = net::addr_host(peer) + ":" + std::to_string(net::addr_port(peer));
        workers.emplace_back([this, sp, from] { client_loop(sp, from); });
        if (on_connect) on_connect();
    }
    for (auto& w : workers)
        if (w.joinable()) w.join();
}

void TcpServerTransport::client_loop(std::shared_ptr<net::Socket> c, std::string from) {
    std::vector<char> buf(65536);
    Bytes pending;
    while (running_) {
        if (!c->wait_readable(100)) continue;
        int n = c->recv(buf.data(), buf.size());
        if (n <= 0) break;
        deliver(reinterpret_cast<uint8_t*>(buf.data()), static_cast<size_t>(n), from, &pending);
    }
    std::lock_guard<std::mutex> l(clients_mu_);
    clients_.erase(std::remove(clients_.begin(), clients_.end(), c), clients_.end());
    c->close();
}

void TcpServerTransport::send_bytes(const Bytes& data) {
    std::lock_guard<std::mutex> l(clients_mu_);
    for (auto& c : clients_)
        if (!c->send_all(reinterpret_cast<const char*>(data.data()), data.size())) c->shutdown();
}

// ======================================================================= HTTP head
std::string HttpRequest::header(const std::string& name) const {
    for (auto& [k, v] : headers)
        if (k == name) return v;
    return "";
}

bool read_http_head(net::Socket& s, HttpRequest& req, std::string& rest, int timeout_ms) {
    std::string data;
    char buf[4096];
    auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
    while (data.find("\r\n\r\n") == std::string::npos) {
        if (std::chrono::steady_clock::now() > deadline || data.size() > 65536) return false;
        if (!s.wait_readable(100)) continue;
        int n = s.recv(buf, sizeof buf);
        if (n <= 0) return false;
        data.append(buf, static_cast<size_t>(n));
    }
    size_t end = data.find("\r\n\r\n");
    rest = data.substr(end + 4);
    std::string head = data.substr(0, end);
    size_t p = 0, nl = head.find("\r\n");
    std::string first = head.substr(0, nl);
    size_t s1 = first.find(' '), s2 = first.rfind(' ');
    if (s1 == std::string::npos || s2 == s1) return false;
    req.method = first.substr(0, s1);
    req.target = first.substr(s1 + 1, s2 - s1 - 1);
    req.version = first.substr(s2 + 1);
    p = nl == std::string::npos ? head.size() : nl + 2;
    while (p < head.size()) {
        size_t e = head.find("\r\n", p);
        if (e == std::string::npos) e = head.size();
        std::string line = head.substr(p, e - p);
        size_t c = line.find(':');
        if (c != std::string::npos) {
            std::string k = line.substr(0, c), v = line.substr(c + 1);
            for (auto& ch : k) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
            size_t a = v.find_first_not_of(' ');
            req.headers.emplace_back(k, a == std::string::npos ? "" : v.substr(a));
        }
        p = e + 2;
    }
    return true;
}

// ======================================================================= WebSocket
bool WebSocketTransport::Conn::send(const std::string& frame) {
    std::lock_guard<std::mutex> l(mu);
    if (!alive) return false;
    if (!sock.send_all(frame.data(), frame.size())) {
        alive = false;
        return false;
    }
    return true;
}

WebSocketTransport::WebSocketTransport(TransportConfig c, bool server) : Transport(std::move(c)), server_(server) {
    if (server_) {
        auto ep = parse_endpoint(cfg_.listen);
        host_ = ep.first;
        port_ = ep.second;
    } else {
        std::string url = cfg_.remote;
        if (url.rfind("ws://", 0) == 0) url = url.substr(5);
        size_t slash = url.find('/');
        if (slash != std::string::npos) {
            path_ = url.substr(slash);
            url = url.substr(0, slash);
        }
        auto ep = parse_endpoint(url, "127.0.0.1");
        host_ = ep.first;
        port_ = ep.second;
    }
}

std::string WebSocketTransport::describe() const {
    size_t n;
    {
        std::lock_guard<std::mutex> l(const_cast<std::mutex&>(conns_mu_));
        n = conns_.size();
    }
    if (server_) return "WebSocket server ws://" + host_ + ":" + std::to_string(port_) + " (" + std::to_string(n) + " clients)";
    return "WebSocket client -> ws://" + host_ + ":" + std::to_string(port_) + path_ + (n ? " (connected)" : " (connecting)");
}

bool WebSocketTransport::connected() const {
    std::lock_guard<std::mutex> l(const_cast<std::mutex&>(conns_mu_));
    for (auto& c : conns_)
        if (c->alive) return true;
    return false;
}

std::string WebSocketTransport::to_json(const Pdu& pdu, const Bytes& payload) {
    ValueMap v = decode_pdu(pdu, payload);
    Json values = Json::object();
    for (auto& s : pdu.signals) {
        const std::string& key = s.vss.empty() ? s.name : s.vss;
        double x = v[s.name];
        if (auto l = s.enum_label(x)) values[key] = *l;
        else values[key] = x;
    }
    Json j = Json::object();
    j["type"] = "signals";
    j["pdu"] = pdu.name;
    j["id"] = pdu.id;
    j["ts"] = std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
    j["seq"] = ++seq_;
    j["source"] = source_label;
    j["clock"] = "host";
    j["values"] = values;
    return j.dump();
}

void WebSocketTransport::send(const std::vector<std::pair<const Pdu*, Bytes>>& frames) {
    if (frames.empty() || !running_) return;
    std::vector<std::string> msgs;
    for (auto& [p, d] : frames) msgs.push_back(ws_frame(to_json(*p, d), WS_TEXT, !server_));
    std::vector<std::shared_ptr<Conn>> conns;
    {
        std::lock_guard<std::mutex> l(conns_mu_);
        conns = conns_;
    }
    size_t bytes = 0;
    for (auto& c : conns)
        for (auto& m : msgs)
            if (c->send(m)) bytes += m.size();
    count_tx(frames.size(), bytes);
}

void WebSocketTransport::open() {
    if (server_) {
        listener_ = net::Socket::tcp();
        listener_.reuse_addr();
        listener_.bind(host_, port_);
        listener_.listen();
        port_ = listener_.local_port();
        spawn([this] { accept_loop(); });
    } else {
        spawn([this] { client_loop(); });
    }
}

void WebSocketTransport::close() {
    listener_.close();
    std::lock_guard<std::mutex> l(conns_mu_);
    for (auto& c : conns_) {
        c->send(ws_frame(std::string("\x03\xe8", 2), WS_CLOSE, c->mask));
        c->alive = false;
        c->sock.shutdown();
    }
}

void WebSocketTransport::handle(Conn& c, uint8_t op, const std::string& payload) {
    if (op == WS_PING) { c.send(ws_frame(payload, WS_PONG, c.mask)); return; }
    if (op == WS_CLOSE) { c.alive = false; return; }
    if (op != WS_TEXT) return;
    Json msg;
    try {
        msg = Json::parse(payload);
    } catch (const JsonError& e) {
        error(e.what());
        return;
    }
    std::string type = msg.str("type");
    if ((type == "set" || type == "signals") && msg["values"].is_object()) {
        RxKey k;
        k.kind = RxKey::Kind::Json;
        k.pdu_name = msg.str("pdu");
        k.values = msg["values"];
        rx(k, Bytes(payload.begin(), payload.end()), c.from);
    } else if (type == "hello" && on_connect) {
        on_connect();
    }
}

void WebSocketTransport::serve(std::shared_ptr<Conn> c, const std::string& initial) {
    {
        std::lock_guard<std::mutex> l(conns_mu_);
        conns_.push_back(c);
    }
    if (on_connect) on_connect();
    std::vector<char> buf(65536);
    try {
        if (!initial.empty())
            for (auto& [op, p] : c->reader.feed(initial.data(), initial.size())) handle(*c, op, p);
        while (running_ && c->alive) {
            if (!c->sock.wait_readable(100)) continue;
            int n = c->sock.recv(buf.data(), buf.size());
            if (n <= 0) break;
            for (auto& [op, p] : c->reader.feed(buf.data(), static_cast<size_t>(n))) handle(*c, op, p);
        }
    } catch (const std::exception& e) {
        error(e.what());
    }
    c->alive = false;
    std::lock_guard<std::mutex> l(conns_mu_);
    conns_.erase(std::remove(conns_.begin(), conns_.end(), c), conns_.end());
}

void WebSocketTransport::accept_loop() {
    std::vector<std::thread> workers;
    while (running_) {
        if (!listener_.wait_readable(100)) continue;
        sockaddr_in peer{};
        net::Socket s = listener_.accept(&peer);
        if (!s.valid()) continue;
        auto c = std::make_shared<Conn>();
        c->sock = std::move(s);
        c->from = net::addr_host(peer) + ":" + std::to_string(net::addr_port(peer));
        workers.emplace_back([this, c] {
            HttpRequest req;
            std::string rest;
            if (!read_http_head(c->sock, req, rest) || req.method != "GET" || req.header("sec-websocket-key").empty()) {
                const char* bad = "HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n";
                c->sock.send_all(bad, std::strlen(bad));
                return;
            }
            std::string resp = "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                               "Sec-WebSocket-Accept: " + websocket_accept_key(req.header("sec-websocket-key")) + "\r\n\r\n";
            c->sock.send_all(resp.data(), resp.size());
            c->sock.nodelay(true);
            serve(c, rest);
        });
    }
    for (auto& w : workers)
        if (w.joinable()) w.join();
}

void WebSocketTransport::client_loop() {
    auto backoff = 250ms;
    while (running_) {
        try {
            auto c = std::make_shared<Conn>();
            c->sock = net::Socket::tcp();
            c->mask = true;
            c->from = host_ + ":" + std::to_string(port_);
            if (c->sock.connect(host_, port_, 2000)) {
                static thread_local std::mt19937 rng{std::random_device{}()};
                std::string nonce(16, '\0');
                for (auto& ch : nonce) ch = static_cast<char>(rng() & 0xFF);
                std::string key = base64_encode(nonce);
                std::string req = "GET " + path_ + " HTTP/1.1\r\nHost: " + host_ + ":" + std::to_string(port_) +
                                  "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: " + key +
                                  "\r\nSec-WebSocket-Version: 13\r\n\r\n";
                c->sock.send_all(req.data(), req.size());
                std::string resp, rest;
                char buf[4096];
                while (resp.find("\r\n\r\n") == std::string::npos && c->sock.wait_readable(3000)) {
                    int n = c->sock.recv(buf, sizeof buf);
                    if (n <= 0) break;
                    resp.append(buf, static_cast<size_t>(n));
                }
                size_t e = resp.find("\r\n\r\n");
                if (e != std::string::npos && resp.find(" 101 ") != std::string::npos &&
                    resp.find(websocket_accept_key(key)) != std::string::npos) {
                    rest = resp.substr(e + 4);
                    c->sock.nodelay(true);
                    backoff = 250ms;
                    serve(c, rest);
                } else {
                    error("WebSocket handshake refused by " + c->from);
                }
            }
        } catch (const std::exception& e) {
            error(e.what());
        }
        if (!running_) break;
        std::this_thread::sleep_for(backoff);
        backoff = std::min(backoff * 2, std::chrono::milliseconds(2000));
    }
}

// ======================================================================= loopback
void LoopbackTransport::send_bytes(const Bytes& data) {
    sent.push_back(data);
    if (peer_ && peer_->running()) peer_->deliver(data.data(), data.size(), "loopback");
}

std::unique_ptr<Transport> create_transport(const TransportConfig& cfg) {
    if (cfg.type == "udp") return std::make_unique<UdpTransport>(cfg);
    if (cfg.type == "tcp_client") return std::make_unique<TcpClientTransport>(cfg);
    if (cfg.type == "tcp_server") return std::make_unique<TcpServerTransport>(cfg);
    if (cfg.type == "websocket_server") return std::make_unique<WebSocketTransport>(cfg, true);
    if (cfg.type == "websocket_client") return std::make_unique<WebSocketTransport>(cfg, false);
    if (cfg.type == "loopback") return std::make_unique<LoopbackTransport>(cfg);
    if (cfg.type == "internal") return std::make_unique<InternalTransport>(cfg);
    throw DatabaseError("Unknown transport type '" + cfg.type + "'");
}

}  // namespace hmisim
