// Host test of lib/PubSubClient: a stalled or malformed packet closes the connection instead of being parsed on.
//   make -C test/host mqtt      (built with AddressSanitizer: an overrun of the client's buffer fails the run)
#include <deque>
#include <stdio.h>
#include <string>
#include <vector>
#include "PubSubClient.h"

static uint32_t g_now = 0;
uint32_t millis() { return g_now; }
void yield() { g_now += 10; }

class FakeClient : public Client {
public:
    std::deque<uint8_t> in;
    bool open = false;
    int connect(IPAddress, uint16_t) override { open = true; return 1; }
    int connect(const char*, uint16_t) override { open = true; return 1; }
    int available() override { return open ? (int)in.size() : 0; }
    int read() override { uint8_t b = in.front(); in.pop_front(); return b; }
    size_t write(uint8_t) override { return 1; }
    size_t write(const uint8_t*, size_t n) override { return n; }
    void flush() override {}
    void stop() override { open = false; in.clear(); }
    uint8_t connected() override { return open; }
    void feed(const std::vector<uint8_t>& v) { in.insert(in.end(), v.begin(), v.end()); }
};

static int fails = 0;
#define CHECK(c) do { if (!(c)) { printf("  FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)

static std::vector<std::string> g_topics, g_payloads;
static void onMessage(char* topic, uint8_t* payload, unsigned int len) {
    g_topics.push_back(topic);
    g_payloads.push_back(std::string((const char*)payload, len));
}

static std::vector<uint8_t> publishPacket(const std::string& topic, const std::string& payload, int qos = 0) {
    std::vector<uint8_t> p{(uint8_t)(0x30 | (qos << 1))};
    size_t len = 2 + topic.size() + (qos ? 2 : 0) + payload.size();
    do {
        uint8_t d = len & 127;
        len >>= 7;
        p.push_back(len ? d | 128 : d);
    } while (len);
    p.push_back((uint8_t)(topic.size() >> 8));
    p.push_back((uint8_t)topic.size());
    p.insert(p.end(), topic.begin(), topic.end());
    if (qos) { p.push_back(0); p.push_back(1); }
    p.insert(p.end(), payload.begin(), payload.end());
    return p;
}

struct Node {
    FakeClient sock;
    PubSubClient mqtt{sock};
    Node() {
        g_topics.clear();
        g_payloads.clear();
        mqtt.setServer("broker", 1883);
        mqtt.setBufferSize(4096);       // as MqttManager::begin()
        mqtt.setSocketTimeout(5);
        mqtt.setCallback(onMessage);
        sock.open = true;               // TCP already up, so that the CONNACK can be queued
        sock.feed({0x20, 2, 0, 0});
        CHECK(mqtt.connect("test"));
    }
};

static const char* const ICON = "led_matrix_node/display/icon";

int main() {
    const std::string icon(3072, 'F');   // the largest icon: 24x16 pixels

    { Node n;                            // whole messages, QoS 0 and 1
      n.sock.feed(publishPacket(ICON, icon));
      CHECK(n.mqtt.loop());
      n.sock.feed(publishPacket("a/b", "xy", 1));
      CHECK(n.mqtt.loop());
      CHECK(g_topics.size() == 2 && g_topics[0] == ICON && g_payloads[0] == icon);
      CHECK(g_topics.size() == 2 && g_topics[1] == "a/b" && g_payloads[1] == "xy"); }

    // A stall of more than the socket timeout, at every kind of place in a packet.
    const std::vector<uint8_t> whole = publishPacket(ICON, icon);
    for (size_t cut : {(size_t)1, (size_t)2, (size_t)3, (size_t)4, (size_t)5, (size_t)20, (size_t)1436, whole.size() - 1}) {
        Node n;
        n.sock.feed(std::vector<uint8_t>(whole.begin(), whole.begin() + cut));
        n.mqtt.loop();
        CHECK(!n.sock.open);                               // closed, not left half-read
        CHECK(!n.mqtt.connected());
        CHECK(n.mqtt.state() == MQTT_CONNECTION_TIMEOUT);
        // The rest arrives late: nothing of it may be parsed.
        n.sock.in.insert(n.sock.in.end(), whole.begin() + cut, whole.end());
        CHECK(!n.mqtt.loop());
        CHECK(g_topics.empty());
    }

    // Topic lengths pointing past the received bytes.
    const std::vector<std::vector<uint8_t>> bad = {
        {0x30, 4, 0x30, 0x30, 'a', 'b'},                   // topic length 12336 (two ASCII digits)
        {0x30, 4, 0x00, 0x03, 'a', 'b'},                   // one past the end
        {0x32, 4, 0x00, 0x02, 'a', 'b'},                   // QoS 1: no room for the message id
        {0x30, 1, 'x'},                                    // shorter than the topic length field
        {0x30, 0},
    };
    for (const auto& p : bad) {
        Node n;
        n.sock.feed(p);
        n.sock.feed(publishPacket("a/b", "next"));
        CHECK(!n.mqtt.loop());
        CHECK(!n.sock.open);
        CHECK(n.mqtt.state() == MQTT_DISCONNECTED);
        CHECK(g_topics.empty());
    }

    { Node n;                            // the exact fits are still delivered
      n.sock.feed({0x30, 4, 0x00, 0x02, 'a', 'b'});        // empty payload
      CHECK(n.mqtt.loop());
      n.sock.feed({0x32, 6, 0x00, 0x02, 'a', 'b', 0, 1});  // empty payload, QoS 1
      CHECK(n.mqtt.loop());
      CHECK(g_topics.size() == 2 && g_payloads[0].empty() && g_payloads[1].empty()); }

    { Node n;                            // longer than the buffer: dropped whole, the connection stays
      n.sock.feed(publishPacket(ICON, std::string(5000, 'F')));
      CHECK(n.mqtt.loop());
      CHECK(n.sock.open && g_topics.empty());
      n.sock.feed(publishPacket("a/b", "after"));
      CHECK(n.mqtt.loop());
      CHECK(g_topics.size() == 1 && g_payloads[0] == "after"); }

    printf(fails ? "%d FAILED\n" : "ALL PASSED\n", fails);
    return fails ? 1 : 0;
}
