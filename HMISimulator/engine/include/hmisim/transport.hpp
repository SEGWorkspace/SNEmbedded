// Ethernet transports. Each one frames PDUs with a wire protocol and reports received PDUs.
//
//   udp               unicast, broadcast or multicast; optional SOME/IP-SD offers + subscriptions
//   tcp_client        connects to remote, reconnects automatically
//   tcp_server        accepts many clients, sends to all
//   websocket_server  JSON VSS feed for an HMI runtime (ws://host:port)
//   websocket_client  same, but the simulator dials out
//   loopback          in-memory, for tests
#pragma once

#include <atomic>
#include <functional>
#include <memory>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <vector>

#include "hmisim/json.hpp"
#include "hmisim/net.hpp"
#include "hmisim/protocol.hpp"
#include "hmisim/signal_db.hpp"

namespace hmisim {

struct RxKey {
    enum class Kind { PduId, SomeIp, Raw, Json } kind = Kind::Raw;
    uint32_t pdu_id = 0;
    uint16_t service = 0, method = 0;
    std::string pdu_name;   // Json: optional PDU name
    Json values;            // Json: {signal-or-vss: value}
};

struct TransportStats {
    uint64_t tx_frames = 0, rx_frames = 0, tx_bytes = 0, rx_bytes = 0, errors = 0;
    std::string last_error;
};

using RxCallback = std::function<void(const RxKey&, const Bytes&, const std::string& from)>;

class Transport {
public:
    explicit Transport(TransportConfig cfg) : cfg_(std::move(cfg)) {}
    virtual ~Transport() = default;
    Transport(const Transport&) = delete;
    Transport& operator=(const Transport&) = delete;

    const std::string& name() const { return cfg_.name; }
    const TransportConfig& config() const { return cfg_; }
    virtual std::string describe() const = 0;

    void start(RxCallback on_rx);
    void stop();
    bool running() const { return running_; }
    virtual bool connected() const { return running_; }
    virtual uint16_t local_port() const { return 0; }

    // Send PDUs; with cfg.bundle several PDUs share one datagram.
    virtual void send(const std::vector<std::pair<const Pdu*, Bytes>>& frames);

    TransportStats stats() const;
    std::function<void()> on_connect;                // a peer connected: engine resends all TX PDUs
    std::string source_label = "simulated";          // websocket feed: simulated | replay
    std::vector<std::pair<uint16_t, uint16_t>> offered;   // SOME/IP-SD (service, instance)
    std::vector<std::pair<uint16_t, uint16_t>> offered_eventgroups;   // (service, eventgroup)

protected:
    virtual void open() = 0;
    virtual void close() {}
    virtual void send_bytes(const Bytes& data) = 0;

    Bytes frame(const Pdu& pdu, const Bytes& payload);
    // decode a datagram or stream chunk; buffer keeps partial TCP data
    void deliver(const uint8_t* data, size_t n, const std::string& from, Bytes* buffer = nullptr);
    void rx(const RxKey& key, const Bytes& payload, const std::string& from);
    virtual void on_sd(const SomeIpMessage&, const sockaddr_in&) {}
    void error(const std::string& what);
    void spawn(std::function<void()> fn);
    void count_tx(size_t frames, size_t bytes);

    TransportConfig cfg_;
    RxCallback on_rx_;
    std::atomic<bool> running_{false};
    std::vector<std::thread> threads_;
    mutable std::mutex mu_;
    TransportStats stats_;
    uint16_t session_ = 0;
};

class UdpTransport : public Transport {
public:
    explicit UdpTransport(TransportConfig c);
    std::string describe() const override;
    uint16_t local_port() const override { return port_; }
    std::set<std::pair<std::string, uint16_t>> subscribers() const;
    Bytes sd_offer_message();

protected:
    void open() override;
    void close() override;
    void send_bytes(const Bytes& data) override;
    void on_sd(const SomeIpMessage& m, const sockaddr_in& from) override;

private:
    void rx_loop();
    void sd_rx_loop();
    void sd_offer_loop();
    std::string local_ip() const;

    net::Socket sock_, sd_sock_;
    bool has_remote_ = false;
    sockaddr_in remote_{};
    uint16_t port_ = 0;
    uint16_t sd_session_ = 0;
    std::set<std::pair<std::string, uint16_t>> subs_;
};

class TcpClientTransport : public Transport {
public:
    explicit TcpClientTransport(TransportConfig c);
    std::string describe() const override;
    bool connected() const override { return connected_; }

protected:
    void open() override;
    void close() override;
    void send_bytes(const Bytes& data) override;

private:
    void loop();
    std::string host_;
    uint16_t port_ = 0;
    net::Socket sock_;
    std::mutex send_mu_;
    std::atomic<bool> connected_{false};
};

class TcpServerTransport : public Transport {
public:
    explicit TcpServerTransport(TransportConfig c);
    std::string describe() const override;
    bool connected() const override;
    uint16_t local_port() const override { return port_; }

protected:
    void open() override;
    void close() override;
    void send_bytes(const Bytes& data) override;

private:
    void accept_loop();
    void client_loop(std::shared_ptr<net::Socket> c, std::string from);
    net::Socket server_;
    uint16_t port_ = 0;
    std::vector<std::shared_ptr<net::Socket>> clients_;
    std::mutex clients_mu_;
};

class WebSocketTransport : public Transport {
public:
    WebSocketTransport(TransportConfig c, bool server);
    std::string describe() const override;
    bool connected() const override;
    uint16_t local_port() const override { return port_; }
    void send(const std::vector<std::pair<const Pdu*, Bytes>>& frames) override;
    std::string to_json(const Pdu& pdu, const Bytes& payload);

protected:
    void open() override;
    void close() override;
    void send_bytes(const Bytes&) override {}

private:
    struct Conn {
        net::Socket sock;
        std::string from;
        bool mask = false;
        std::mutex mu;
        std::atomic<bool> alive{true};
        WsFrameReader reader;
        bool send(const std::string& frame);
    };
    void accept_loop();
    void client_loop();
    void serve(std::shared_ptr<Conn> c, const std::string& initial);
    void handle(Conn& c, uint8_t op, const std::string& payload);
    bool server_;
    std::string host_, path_ = "/";
    uint16_t port_ = 0;
    net::Socket listener_;
    std::vector<std::shared_ptr<Conn>> conns_;
    std::mutex conns_mu_;
    uint64_t seq_ = 0;
};

class LoopbackTransport : public Transport {
public:
    explicit LoopbackTransport(TransportConfig c) : Transport(std::move(c)) {}
    std::string describe() const override { return "loopback"; }
    static void link(LoopbackTransport& a, LoopbackTransport& b) { a.peer_ = &b; b.peer_ = &a; }
    std::vector<Bytes> sent;

protected:
    void open() override {}
    void send_bytes(const Bytes& data) override;

private:
    LoopbackTransport* peer_ = nullptr;
};

// Transport that goes nowhere: used by the HMI-side engine when a vehicle connector owns the
// network link. Frames are counted (PDU status stays live) but not sent anywhere.
class InternalTransport : public Transport {
public:
    explicit InternalTransport(TransportConfig c) : Transport(std::move(c)) {}
    std::string describe() const override { return cfg_.remote.empty() ? "internal" : cfg_.remote; }

protected:
    void open() override {}
    void send_bytes(const Bytes&) override {}
};

std::unique_ptr<Transport> create_transport(const TransportConfig& cfg);

// HTTP request head reader shared by the WebSocket transport and the control server.
struct HttpRequest {
    std::string method, target, version;
    std::vector<std::pair<std::string, std::string>> headers;   // lower-case names
    std::string header(const std::string& name) const;
};
bool read_http_head(net::Socket& s, HttpRequest& req, std::string& rest, int timeout_ms = 5000);

}  // namespace hmisim
